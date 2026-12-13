"""M02-T02 snapshot resolution and maturity: synthetic sequences plus full-dataset invariants."""

from datetime import date

import pytest

from agent.config import REPO_ROOT
from agent.data import AsOfView, Repository
from agent.data.maturity import classify_definition, resolve_outcome, resolve_secondary
from agent.data.models import OutcomeReport, SecondaryReport

AS_OF = date(2030, 3, 10)
DL = "dl_1"


def o(rid, count, day, definition=None, settles=None, stage="outcome", event="ev"):
    return OutcomeReport(report_id=rid, delivery_id=DL, event=event, stage=stage, count=count,
                         reported_on=date(2030, 3, day), settles_on=settles, measurement_definition=definition)


def s(rid, num, den, day, settles=None, window=3):
    return SecondaryReport(report_id=rid, delivery_id=DL, metric="bad_rate", numerator=num, denominator=den,
                           window_days=window, reported_on=date(2030, 3, day), settles_on=settles)


def res(rows, as_of=AS_OF, deadline=None):
    return resolve_outcome(rows, DL, "ev", as_of, deadline)


# ------------------------------------------------------------------ outcome sequences
def test_signed_correction_with_lower_count_replaces_not_adds():
    r = res([o("r1", 140, 1), o("r2", 70, 5, "Signed review replacing the cumulative snapshot. Exclusions ...")])
    assert (r.status, r.count, r.source_id, r.superseded) == ("confirmed", 70, "r2", ("r1",))
    assert "signed_replacement" in r.flags and any("140 -> 70" in n for n in r.notes) and not r.warnings


def test_lower_count_without_replacement_wording_is_flagged():
    r = res([o("r1", 30, 1), o("r2", 20, 5)])
    assert r.count == 20 and any("without replacement wording" in w for w in r.warnings)


def test_pending_then_settled_and_cutoff_between():
    rows = [o("p", None, 4, "Qualification review still open for this cohort.", settles=date(2030, 3, 8)),
            o("f", 22, 8, "Final unique qualifying outcomes after reconciliation.")]
    assert (res(rows).status, res(rows).count, res(rows).superseded) == ("confirmed", 22, ("p",))
    mid = res(rows, as_of=date(2030, 3, 6), deadline=date(2030, 3, 9))
    assert (mid.status, mid.count, mid.source_id) == ("pending", None, "p")
    assert mid.settles_on == date(2030, 3, 8) and mid.settles_by_deadline is True
    assert any("after as_of" in n for n in mid.notes)  # the future final row was dropped, not used
    assert res(rows, as_of=date(2030, 3, 6), deadline=date(2030, 3, 7)).settles_by_deadline is False


def test_pending_after_a_count_does_not_fall_back_to_the_old_count():
    r = res([o("a", 12, 1), o("b", None, 4, "Migration reconciliation pending.", settles=date(2030, 3, 12))])
    assert (r.status, r.count, r.last_reported_count) == ("pending", None, 12) and r.warnings


def test_provisional_rows_never_become_outcomes():
    rows = [o("signed7", 23, 1, "Signed seven-day reconciliation. Complete cohort."),
            o("signed", 13, 2, "Signed review replacing the cumulative snapshot."),
            o("dash", 27, 3, "Operational dashboard export. Rolling 7-day submissions. Includes repeated ...")]
    r = res(rows)
    assert (r.count, r.source_id, r.ignored, r.superseded) == (13, "signed", ("dash",), ("signed7",))
    only = res([o("ph", 50, 1, "Dashboard placeholder. The signed qualifying outcome report controls the decision.")])
    assert only.status == "unavailable" and only.count is None and only.ignored == ("ph",)


def test_missing_funnel_only_and_future_only():
    assert res([]).status == "unavailable"
    assert res([o("f", 9, 1, stage="funnel")]).status == "unavailable"  # funnel rows are never outcomes
    fut = res([o("late", 9, 11)])
    assert fut.status == "unavailable" and any("after as_of" in n for n in fut.notes)


def test_measured_zero_is_confirmed_zero():
    r = res([o("z", 0, 2)])
    assert (r.status, r.count) == ("confirmed", 0)


def test_same_day_snapshots_flagged():
    r = res([o("a", 5, 2), o("b", 6, 2)])
    assert r.source_id == "b" and any("share a report date" in w for w in r.warnings)


# ------------------------------------------------------------------ secondary
def test_secondary_states():
    assert resolve_secondary([s("a", 3, 25, 4)], DL, "bad_rate", AS_OF).status == "confirmed"
    p = resolve_secondary([s("a", 85, 98, 1), s("b", None, 98, 4, settles=date(2030, 3, 12)), s("c", 85, 98, 12)],
                          DL, "bad_rate", AS_OF, deadline=date(2030, 3, 13))
    assert (p.status, p.last_reported_count, p.settles_by_deadline, p.superseded) == ("pending", 85, True, ("a",))
    z = resolve_secondary([s("z", 0, 0, 4)], DL, "bad_rate", AS_OF)
    assert z.status == "unavailable" and any("zero denominator" in n for n in z.notes)
    w = resolve_secondary([s("w", 1, 20, 4, window=7)], DL, "bad_rate", AS_OF, delivery_date=date(2030, 3, 1))
    assert w.status == "partial_window"
    assert resolve_secondary([], DL, "bad_rate", AS_OF).status == "unavailable"


# ------------------------------------------------------------------ phrase table
def test_classification_examples():
    assert classify_definition(None) == {"plain"}
    assert classify_definition("A paid chocolate gift order fulfilled within the advertised deadline.") == {"descriptive"}
    assert "provisional" in classify_definition("Provisional browser-session completions. Previews ...")
    assert "partial_window" in classify_definition("Engaged sessions. The final day is a partial export.")
    assert classify_definition("Interim estimate pending audit") == {"unrecognized_qualifier"}


@pytest.fixture(scope="module")
def real():
    repo = Repository(REPO_ROOT / "dataset")
    yield repo
    repo.close()


def test_every_real_definition_is_classified(real):
    defs = [d for (d,) in real._con.execute("SELECT DISTINCT measurement_definition FROM outcomes.outcome_reports")]
    flagged = [d for d in defs if "unrecognized_qualifier" in classify_definition(d)]
    assert len(defs) == 167 and flagged == []  # 166 texts + NULL


def test_full_dataset_resolution_invariants(real):
    pending_rows = resolved_pending = superseded_pending = 0
    for cid, req in real.requests.items():
        v = AsOfView.for_case(real, cid)
        for d in v.deliveries:
            r = resolve_outcome(v.outcome_reports, d.delivery_id, req.success_event, req.as_of)
            if r.source_id:
                row = next(x for x in v.outcome_reports if x.report_id == r.source_id)
                assert row.stage == "outcome" and "provisional" not in classify_definition(row.measurement_definition)
                assert row.reported_on <= req.as_of
            if req.split == "scored":
                for x in v.outcome_reports:
                    if x.delivery_id == d.delivery_id and x.event == req.success_event and x.count is None:
                        pending_rows += 1
                        if r.source_id == x.report_id:
                            assert r.status == "pending" and r.count is None
                            resolved_pending += 1
                        else:
                            assert x.report_id in r.superseded and r.status == "confirmed"
                            superseded_pending += 1
    assert pending_rows == 62 and resolved_pending + superseded_pending == 62


def test_dashboard_export_cases_resolve_to_signed_counts(real):
    """Dataset fact (executed query): in two cases an operational dashboard export is visible at the cutoff."""
    expected = {"delivery_1061": ("outcome-report_2200", 13), "delivery_923": ("outcome-report_1879", 23)}
    for cid in ("case_323", "case_164"):
        v = AsOfView.for_case(real, cid)
        for d in v.deliveries:
            if d.delivery_id in expected:
                r = resolve_outcome(v.outcome_reports, d.delivery_id, v.request.success_event, v.as_of)
                assert (r.source_id, r.count) == expected[d.delivery_id] and r.ignored
