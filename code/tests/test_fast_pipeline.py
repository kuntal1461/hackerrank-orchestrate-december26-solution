"""M03-T06: pilot-gap regressions and the independent evaluator (no model calls)."""

import json
from datetime import date

import pytest

from agent.config import REPO_ROOT
from agent.constraints.directives import ConstraintSet
from agent.constraints.micro_binder import _limit_directives, _sentence_directive
from agent.constraints.validate import validate_binding
from agent.data import AsOfView, Repository
from agent.evidence.ledger import EvidenceLedger
from agent.experiments.ab import analyze_comparisons
from agent.fast_pipeline import compose_fast, validated_deadline
from agent.metrics import compute_case_metrics
from agent.optimize.constraints import resolve_caps
from agent.optimize.executor import execute, resolved_caps
from agent.validate.independent_eval import PLACEHOLDER_RE, evaluate_row


@pytest.fixture(scope="module")
def real():
    repo = Repository(REPO_ROOT / "dataset")
    yield repo
    repo.close()


def _plan(view, cset):
    m, caps = compute_case_metrics(view), resolve_caps(view)
    limits = {x.limit_id: x for x in view.ad_limits}
    return m, caps, limits, execute(m, caps, limits, set(view.ads), view.request.objective, view.request.budget_usd,
                                    cset)


def test_one_placement_limit_picks_the_most_projected_outcomes_not_the_best_rate(real):
    """Pilot gap 1: with 'at most one block', a larger block at a lower rate can buy more outcomes."""
    view = AsOfView.for_case(real, "case_54")
    caps, ledger = resolve_caps(view), EvidenceLedger.from_view(view)
    sent = next(s for s in view.request.question.split(". ") if "at most one" in s.lower()).rstrip(".") + "."
    ds = [_sentence_directive({"rule": "max_funded_placements", "number": 1}, sent, view.case_id)]
    for lim in view.ad_limits:
        if "Signed indivisible" in lim.reason:
            ds += _limit_directives({"meaning": "current_cap", "amount_usd": None, "units": None, "test": None}, lim, [])
    cset = validate_binding(json.dumps({"directives": ds}), view, ledger, caps)
    m, caps, limits, plan = _plan(view, ConstraintSet(directives=cset.directives, source="model"))
    assert len(plan.funded) == 1
    f = plan.funded[0]
    rate = {(x.ad_id, x.scope_id): x.qualifying_outcomes / x.spend_usd for x in m}
    best = max(((a, s) for (a, s) in rate if (a, s) in {(f.ad_id, f.scope_id)} | {
        tuple(k.split("|")) for k in plan.excluded if "projected" in plan.excluded[k]}),
               key=lambda k: rate[k] * (f.amount_usd if k == (f.ad_id, f.scope_id) else 0))
    assert best == (f.ad_id, f.scope_id)
    assert any("projected outcomes" in v for v in plan.excluded.values())


def test_no_blocks_and_no_count_limit_keep_the_plain_greedy_plan(real):
    view = AsOfView.for_case(real, "case_43")
    _, _, _, plan = _plan(view, ConstraintSet(source="none"))
    assert not any("projected outcomes" in v for v in plan.excluded.values())


def test_deadline_is_accepted_only_when_the_request_states_it():
    q = "Report by March 15 whether the test is worth it."
    assert validated_deadline("2026-03-15", q, date(2026, 2, 1)) == date(2026, 3, 15)
    assert validated_deadline("2026-03-16", q, date(2026, 2, 1)) is None  # not the stated day
    assert validated_deadline("2026-03-15", "No date here.", date(2026, 2, 1)) is None
    assert validated_deadline("2026-03-15", q, date(2026, 4, 1)) is None  # already past at as_of
    assert validated_deadline("", q, date(2026, 2, 1)) is None


@pytest.mark.parametrize("text", ["Switch if cost is below $X.", "Budget [amount] per arm", "TBD", "{metric}"])
def test_placeholders_are_detected(text):
    assert PLACEHOLDER_RE.search(text)


def _compose(real, cid, out):
    view = AsOfView.for_case(real, cid)
    cset = ConstraintSet(source="none")
    m, caps, limits, plan = _plan(view, cset)
    readouts = analyze_comparisons(view, m)
    ledger = EvidenceLedger.from_view(view)
    row, notes = compose_fast(view, m, caps, plan, cset, readouts, None, None, out, {}, ledger)
    ev = evaluate_row(view, row, cset, plan, m, readouts, None, None, resolved_caps(caps, limits, cset), ledger, {},
                      {"binder": False, "judge": True}, judge_ok=True)
    return view, row, ev


def test_code_composed_plan_is_consistent_and_free_of_placeholders(real):
    out = {"analyzed": [{"comparison_id": "ab-test_71", "varied": ["opening framing"], "held_fixed": ["offer"],
                         "isolated": True}],
           "test": {"base_ad": "ad_201", "element": "opening scene", "variant": "product shown in the first second",
                    "held_fixed": ["audience", "CTA"]},
           "creative": {"ad_id": "ad_201", "element": "opening scene", "proposed_change": "show the product first",
                        "observed": "the clip opens on a wide shot"}}
    view, row, ev = _compose(real, "case_71", out)
    assert ev["verdict"] != "fail", ev["reasons"]
    for a in row.allocations:
        assert a.ad_variant_id in row.rationale
    proposed = [c for c in row.comparisons if c.status == "proposed"]
    assert proposed and not PLACEHOLDER_RE.search(proposed[0].decision_rule)
    assert proposed[0].fits_deadline is None  # no deadline stated -> key absent
    assert any(c["check"] == "creative_claim" and c["status"] == "uncertain" for c in ev["checks"])


def test_evaluator_fails_a_contradicting_or_over_budget_row(real):
    view, row, ev = _compose(real, "case_519", None)
    assert ev["verdict"] == "pass"
    a = row.allocations[0]
    bad = row.model_copy(update={"rationale": f"{a.ad_variant_id} in {a.scope.scope_id} is not funded and held back."})
    cset = ConstraintSet(source="none")
    m, caps, limits, plan = _plan(view, cset)
    ledger = EvidenceLedger.from_view(view)
    ev2 = evaluate_row(view, bad, cset, plan, m, [], None, None, resolved_caps(caps, limits, cset), ledger, {},
                       {}, None)
    assert ev2["verdict"] == "fail"
    assert any(c["check"] == "recommendation_consistency" and c["status"] == "fail" for c in ev2["checks"])
    over = row.model_copy(update={"unallocated_budget_usd": row.unallocated_budget_usd + 5})
    ev3 = evaluate_row(view, over, cset, plan, m, [], None, None, resolved_caps(caps, limits, cset), ledger, {},
                       {}, None)
    assert any(c["check"] == "budget" and c["status"] == "fail" for c in ev3["checks"])


def test_model_text_with_a_placeholder_is_dropped_not_shipped(real):
    out = {"creative": {"ad_id": "ad_201", "element": "end card", "proposed_change": "Add the link [URL] to the end card",
                        "observed": "end card shows the logo"},
           "test": {"base_ad": "ad_201", "element": "end card", "variant": "a shorter end card",
                    "held_fixed": ["audience"]}}
    view, row, ev = _compose(real, "case_71", out)
    assert not row.creative_recommendations
    assert [c for c in row.comparisons if c.status == "proposed"]
    assert all(c["status"] != "fail" for c in ev["checks"] if c["check"] == "placeholders_and_missing")
