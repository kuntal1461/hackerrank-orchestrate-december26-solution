"""M02-T05: A/B readouts with pooling validity (real dataset, read-only) and the proposed-test calculator."""

from datetime import date

import pytest

from agent.config import REPO_ROOT
from agent.data import AsOfView, Repository
from agent.experiments.ab import analyze_comparisons
from agent.experiments.test_plan import TestQuote, estimate_test
from agent.metrics import compute_case_metrics


@pytest.fixture(scope="module")
def readout():
    repo = Repository(REPO_ROOT / "dataset")

    def get(case_id, comparison_id):
        view = AsOfView.for_case(repo, case_id)
        return next(r for r in analyze_comparisons(view, compute_case_metrics(view)) if r.comparison_id == comparison_id)
    yield get
    repo.close()


def _arms(r):
    return {a.arm_id: a for a in r.arms}


def test_ab01_video_cheaper_but_fails_limit(readout):
    a = _arms(readout("case_01", "ab-test_01"))
    assert (a["arm_01"].primary.value, a["arm_01"].secondary.value, a["arm_01"].meets_limit) == (6.0, 12.0, False)
    assert (a["arm_02"].primary.value, a["arm_02"].secondary.value, a["arm_02"].meets_limit) == (9.0, 4.0, True)
    assert a["arm_01"].spend_usd == 72 and a["arm_01"].qualifying_outcomes == 12


def test_ab32_two_elements_changed(readout):
    r = readout("case_32", "ab-test_32")
    a = _arms(r)
    assert (a["arm_01"].primary.value, a["arm_02"].primary.value) == (2.0, 3.0)
    assert a["arm_01"].spend_usd == a["arm_02"].spend_usd == 36
    assert r.multi_element is True  # no single-element credit


def test_ab219_refill_excluded_from_readout(readout):
    r = readout("case_219", "ab-test_219")
    arm = _arms(r)["arm_02"]
    v = {d.delivery_id: d for d in arm.deliveries}
    assert v["delivery_541"].pooling == "exclude" and "refill" in v["delivery_541"].reason
    assert v["delivery_540"].pooling == "include"
    assert "delivery_541" not in arm.source_ids
    assert arm.primary.value == pytest.approx(11.0017, abs=1e-3)  # valid readout
    assert arm.all_delivery_primary_value == pytest.approx(4.5842, abs=1e-3)  # what invalid pooling would show


def test_valid_multi_delivery_arm_is_pooled(readout):
    arm = _arms(readout("case_107", "ab-test_107"))["arm_02"]
    assert [d.pooling for d in arm.deliveries] == ["include", "include"] and arm.qualifying_outcomes == 168


def test_open_assignment_check_needs_review(readout):
    r = readout("case_58", "ab-test_58")
    assert not r.analyzable and len(r.needs_review) == 2
    assert _arms(r)["arm_02"].primary.status == "unavailable"  # nothing pooled without a verdict


def test_unknown_pooling_note_goes_to_review():
    from agent.experiments.ab import _verdicts
    from agent.data.models import AbTestRow

    def row(d, text):
        return AbTestRow(comparison_id="c", arm_id="arm_02", delivery_id=d, assignment_method=text,
                         changed_element="x", held_fixed="y", reported_on=date(2030, 1, 1))
    out = _verdicts([row("d1", "First batch."), row("d2", "Second batch from the partner list.")])
    assert [v.pooling for v in out] == ["review", "review"]


# ------------------------------------------------------------------ proposed-test calculator
def test_quote_from_limit_text_cost_and_timing():
    # "media floor is $22 for each arm and the experiment readout setup is $6 once. Each arm must book 15 distinct
    #  eligible recipients, with 34 available per arm in total and 18 assigned per arm per day. Allow two days ..."
    q = TestQuote(per_arm_usd=22, fixed_fees_usd=6, min_per_arm=15, available_per_arm=34, per_arm_per_day=18,
                  review_days=2, start_on=date(2026, 1, 28), result_deadline=date(2026, 1, 31))
    e = estimate_test(q, budget_usd=150, allocated_usd=110)
    assert e.estimated_cost_usd == 50 and e.available_for_test_usd == 40 and e.fits_budget is False
    assert e.affordable_per_arm_usd == 17 and e.shortfall_per_arm_usd == 5
    assert e.sample_feasible and e.delivery_days == 1 and e.result_on == date(2026, 1, 31) and e.fits_deadline is True


def test_quote_total_price_and_infeasible_sample():
    q = TestQuote(total_usd=22, min_per_arm=16, available_per_arm=15, per_arm_per_day=16, review_days=2,
                  start_on=date(2026, 2, 22))
    e = estimate_test(q, 100, 60)
    assert e.estimated_cost_usd == 22 and e.fits_budget and e.shortfall_per_arm_usd is None
    assert e.sample_feasible is False and e.fits_deadline is None  # no result deadline given -> not reported
    with pytest.raises(ValueError):
        TestQuote(per_arm_usd=1, total_usd=2)
