import sqlite3
from datetime import date

import pytest

from agent.config import REPO_ROOT
from agent.data import AsOfView, DataAccessError, Repository
from tests import synthetic_dataset

REAL = REPO_ROOT / "dataset"


@pytest.fixture(scope="module")
def syn(tmp_path_factory):
    d = synthetic_dataset.build(REAL, tmp_path_factory.mktemp("syn"))
    repo = Repository(d)
    yield repo
    repo.close()


@pytest.fixture(scope="module")
def main(syn):
    return AsOfView.for_case(syn, "c_main")


def ids(rows):
    return {r.source_id for r in rows}


# ------------------------------------------------------------------ temporal boundaries (synthetic)
def test_cutoff_day_is_inclusive_and_next_day_hidden(main):
    assert ids(main.deliveries) == {"dl_1", "dl_2", "dl_inel", "dl_bad"}  # dl_2 dated as_of; dl_future hidden
    assert "or_1b" in ids(main.outcome_reports) and "or_1c" not in ids(main.outcome_reports)
    assert "or_fut" not in ids(main.outcome_reports)  # report of a hidden delivery
    assert "sr_2f" not in ids(main.secondary_reports)
    assert ids(main.ab_tests) == {"ab_1"} and ids(main.video_segments) == {"vs_1"}


def test_limits_split_in_force_scheduled_and_hidden(main):
    assert ids(main.ad_limits) == {"al_now"}
    assert ids(main.scheduled_ad_limits) == {"al_sched"}  # known at cutoff, effective later
    assert "al_late" not in ids(main.ad_limits) | ids(main.scheduled_ad_limits)


def test_hidden_counts_reported(main):
    assert main.hidden["deliveries"] == 1
    assert main.hidden["outcome_reports"] == 2  # or_1c, or_fut
    assert main.hidden["secondary_reports"] == 1 and main.hidden["ad_limits"] == 1
    assert main.hidden["ab_tests"] == 1 and main.hidden["video_segments"] == 1


def test_all_snapshots_kept_unresolved(main):
    snaps = [r for r in main.outcome_reports if r.delivery_id == "dl_1" and r.event == "good_event"]
    assert [(r.report_id, r.count) for r in snaps] == [("or_1", 10), ("or_1b", 8)]


def test_pending_vs_measured_zero(main):
    by = {r.report_id: r for r in main.outcome_reports}
    assert by["or_2"].status == "pending" and by["or_2"].count is None and by["or_2"].settles_on == date(2030, 3, 14)
    assert by["or_2z"].status == "reported" and by["or_2z"].count == 0
    assert {r.report_id: r.status for r in main.secondary_reports} == {"sr_1": "reported", "sr_2p": "pending"}


# ------------------------------------------------------------------ isolation & missing data (synthetic)
def test_case_and_campaign_isolation(main):
    assert {s.scope_id for s in main.scopes} == {"sc_a", "sc_b"}
    assert "dl_other" not in ids(main.deliveries) and "or_other" not in ids(main.outcome_reports)
    assert "al_other" not in ids(main.ad_limits)
    assert set(main.ads) == {"ad_x", "ad_y"}  # foreign ad excluded even though it was delivered
    assert any("ad_foreign" in w for w in main.warnings)
    assert ids(main.peers.ads) == {"ad_peer"} and ids(main.peers.deliveries) == {"dl_peer"}
    assert all(s.case_id is None for s in main.peers.scopes)


def test_other_case_has_own_cutoff(syn):
    v = AsOfView.for_case(syn, "c_other")
    assert ids(v.deliveries) == {"dl_other"} and v.as_of == date(2030, 3, 1)
    assert ids(v.peers.outcome_reports) == set()  # peer report dated 03-04 > this case's cutoff


def test_missing_data_not_invented(syn, main):
    empty = AsOfView.for_case(syn, "c_empty")
    assert empty.brief is None and not empty.scopes and not empty.deliveries
    assert any("No brief" in w for w in empty.warnings) and any("no scopes" in w for w in empty.warnings)
    sb = next(s for s in main.scopes if s.scope_id == "sc_b")
    assert sb.max_spend_usd is None and sb.eligible is False and sb.language is None
    req = main.request
    assert req.outcome_value_usd is None and req.incentive_cost_usd is None
    with pytest.raises(DataAccessError, match="Unknown case_id"):
        AsOfView.for_case(syn, "c_nope")


def test_multi_asset_media_split(main):
    assert main.ads["ad_x"].media_paths == ("media/x.mp4", "media/x2.jpg")
    assert main.ads["ad_y"].media_paths == ()


def test_labels_and_non_inputs_unreachable(syn):
    for name in ("sample_output.csv", "output.csv", "../code/main.py", "campaign_briefs/../sample_output.csv"):
        with pytest.raises(DataAccessError):
            syn.path(name)


def test_source_ids_cover_view(main):
    s = main.source_ids()
    assert {"c_main", "camp_1", "sc_a", "dl_1", "or_1", "sr_1", "al_now", "ab_1", "vs_1", "ad_peer"} <= s
    assert not {"dl_future", "or_1c", "al_late", "dl_other"} & s


# ------------------------------------------------------------------ read-only guarantees (real dataset)
@pytest.fixture(scope="module")
def real():
    repo = Repository(REAL)
    yield repo
    repo.close()


def test_writes_impossible(real):
    for stmt in ("INSERT INTO scopes.case_scopes (scope_id, country, audience, platform, channel) "
                 "VALUES ('x','US','a','p','c')", "DELETE FROM delivery.delivery_report"):
        with pytest.raises(sqlite3.OperationalError):
            real._con.execute(stmt)


# ------------------------------------------------------------------ real dataset: sample case_01 anchors
def test_case_01_anchors(real):
    v = AsOfView.for_case(real, "case_01")
    sec = {r.report_id: r for r in v.secondary_reports}
    assert "secondary-report_05" not in sec  # settled 0/28 row dated 2026-06-08 > as_of 2026-06-05
    assert sec["secondary-report_04"].status == "pending" and sec["secondary-report_04"].settles_on == date(2026, 6, 8)
    assert ids(v.ad_limits) == {"ad-limit_01"} and v.ad_limits[0].max_spend_usd == 55.0
    assert {s.scope_id: s.max_spend_usd for s in v.scopes} == {"scope_29": 110.0, "scope_110": 70.0}
    assert ids(v.ab_tests) == {"ab-test_01"} and v.brief and "Starbucks" in v.brief.title
    assert v.hidden["secondary_reports"] == 1


# ------------------------------------------------------------------ real dataset: invariants for all cases
def _independent_counts(case_id: str, as_of: str) -> dict[str, int]:
    """Re-derive visible row counts with separate raw SQL (not the repository code)."""
    con = sqlite3.connect(f"file:{REAL / 'case_scopes.sqlite'}?mode=ro", uri=True)
    for alias, db in (("d", "delivery_report"), ("o", "outcome_reports"), ("r", "secondary_reports"),
                      ("l", "ad_limits"), ("t", "ab_tests"), ("v", "video_segment_metrics")):
        con.execute(f"ATTACH 'file:{REAL / (db + '.sqlite')}?mode=ro' AS {alias}")
    dsub = ("SELECT d.delivery_id FROM d.delivery_report d JOIN case_scopes c USING(scope_id) "
            "WHERE c.case_id=:c AND d.delivery_date<=:a")
    q = {
        "deliveries": f"SELECT COUNT(*) FROM ({dsub})",
        "outcome_reports": f"SELECT COUNT(*) FROM o.outcome_reports WHERE delivery_id IN ({dsub}) AND reported_on<=:a",
        "secondary_reports": f"SELECT COUNT(*) FROM r.secondary_reports WHERE delivery_id IN ({dsub}) AND reported_on<=:a",
        "ab_tests": f"SELECT COUNT(*) FROM t.ab_tests WHERE delivery_id IN ({dsub}) AND reported_on<=:a",
        "video_segments": f"SELECT COUNT(*) FROM v.video_segment_metrics WHERE delivery_id IN ({dsub}) AND reported_on<=:a",
        "limits_known": "SELECT COUNT(*) FROM l.ad_limits l JOIN case_scopes c USING(scope_id) WHERE c.case_id=:c AND l.reported_on<=:a",
    }
    try:
        return {k: con.execute(sql, {"c": case_id, "a": as_of}).fetchone()[0] for k, sql in q.items()}
    finally:
        con.close()


def test_invariants_all_cases(real):
    totals_hidden = {"outcome_reports": 0, "secondary_reports": 0, "ad_limits": 0}
    for case_id, req in real.requests.items():
        v = AsOfView.for_case(real, case_id)
        a = req.as_of
        scope_ids = {s.scope_id for s in v.scopes}
        dids = {d.delivery_id for d in v.deliveries}
        # temporal
        assert all(d.delivery_date <= a for d in v.deliveries + v.peers.deliveries)
        for rows in (v.outcome_reports, v.secondary_reports, v.ab_tests, v.video_segments,
                     v.peers.outcome_reports, v.peers.secondary_reports, v.scheduled_ad_limits):
            assert all(r.reported_on <= a for r in rows), case_id
        assert all(x.reported_on <= a and x.effective_on <= a for x in v.ad_limits)
        assert all(x.effective_on > a for x in v.scheduled_ad_limits)
        # isolation
        assert scope_ids and all(s.case_id == case_id for s in v.scopes)
        assert all(d.scope_id in scope_ids for d in v.deliveries)
        for rows in (v.outcome_reports, v.secondary_reports, v.ab_tests, v.video_segments):
            assert all(r.delivery_id in dids for r in rows)
        assert all(x.scope_id in scope_ids for x in v.ad_limits + v.scheduled_ad_limits)
        assert all(ad.campaign_id == req.campaign_id and ad.ad_source == "campaign" for ad in v.ads.values())
        assert all(d.ad_id in v.ads for d in v.deliveries)
        assert all(p.campaign_id == req.campaign_id and p.ad_source == "peer" for p in v.peers.ads)
        assert v.brief is not None and not v.warnings, (case_id, v.warnings)
        # completeness vs independent SQL
        ind = _independent_counts(case_id, a.isoformat())
        assert (len(v.deliveries), len(v.outcome_reports), len(v.secondary_reports), len(v.ab_tests),
                len(v.video_segments), len(v.ad_limits) + len(v.scheduled_ad_limits)) == (
            ind["deliveries"], ind["outcome_reports"], ind["secondary_reports"], ind["ab_tests"],
            ind["video_segments"], ind["limits_known"]), case_id
        if req.split == "scored":
            for k in totals_hidden:
                totals_hidden[k] += v.hidden[k]
    # cross-check with Phase 0 findings (DATASET_ANALYSIS §7): 54 outcome, 11 secondary, 116 limits reported late
    assert totals_hidden == {"outcome_reports": 54, "secondary_reports": 11, "ad_limits": 116}
    assert len(real.requests) == 537 and len(real.briefs) == 30


def test_source_ids_exist_in_dataset(real):
    con = real._con
    known = set()
    for sql in ("SELECT scope_id FROM scopes.case_scopes", "SELECT ad_id FROM ads.ads",
                "SELECT delivery_id FROM delivery.delivery_report", "SELECT report_id FROM outcomes.outcome_reports",
                "SELECT report_id FROM secondary.secondary_reports", "SELECT limit_id FROM limits.ad_limits",
                "SELECT comparison_id FROM ab.ab_tests", "SELECT segment_report_id FROM video.video_segment_metrics"):
        known.update(r[0] for r in con.execute(sql))
    known.update(real.requests)
    known.update(real.briefs)
    for case_id in ("case_01", "case_32", "case_36", "case_643"):
        assert AsOfView.for_case(real, case_id).source_ids() <= known
