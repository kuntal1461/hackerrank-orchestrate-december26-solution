"""M03-T04 / M04: pure pieces of the local agent (no model): micro-binder mapping, compose merge + validation,
number grounding, media keyframes. Real-model behaviour is measured by evaluation/model_bench.py and the pilot."""

import json

import pytest

from agent.config import REPO_ROOT
from agent.agent_pipeline import _merge, _ungrounded
from agent.constraints.micro_binder import _limit_directives, _sentence_directive
from agent.constraints.validate import validate_binding
from agent.data import AsOfView, Repository
from agent.evidence.ledger import EvidenceLedger
from agent.experiments.ab import analyze_comparisons
from agent.metrics import compute_case_metrics
from agent.optimize.constraints import resolve_caps


@pytest.fixture(scope="module")
def real():
    repo = Repository(REPO_ROOT / "dataset")
    yield repo
    repo.close()


def test_sentence_mapping_cites_the_sentence_and_needs_grounded_numbers(real):
    view = AsOfView.for_case(real, "case_43")
    s = "Require at least 9 confirmed outcomes before funding an unproven option."
    ok = _sentence_directive({"rule": "min_confirmed_outcomes", "number": 9}, s, "case_43")
    bad = _sentence_directive({"rule": "min_confirmed_outcomes", "number": 12}, s, "case_43")
    other = _sentence_directive({"rule": "other", "number": None}, s, "case_43")
    assert other is None
    cset = validate_binding(json.dumps({"directives": [ok, bad]}), view, EvidenceLedger.from_view(view),
                            resolve_caps(view))
    assert [d.n for d in cset.directives] == [9] and "numbers not stated" in cset.rejected[0].why


def test_limit_mapping_current_cap_future_and_test_quote(real):
    view = AsOfView.for_case(real, "case_50")
    lim = next(x for x in view.ad_limits if x.limit_id == "ad-limit_10")
    out = {"meaning": "current_cap", "amount_usd": 47, "units": None,
           "test": {"per_arm_usd": 22, "total_usd": None, "fixed_fees_usd": 6, "min_per_arm": 15,
                    "available_per_arm": 34, "per_arm_per_day": 18, "review_days": 2, "start_on": "2026-01-28"}}
    ds = _limit_directives(out, lim, [])
    assert [d["type"] for d in ds] == ["limit_status", "test_quote"]
    cset = validate_binding(json.dumps({"directives": ds}), view, EvidenceLedger.from_view(view), resolve_caps(view))
    assert len(cset.directives) == 2 and not cset.rejected and not cset.unresolved
    # an invented test number is rejected even though the citation is attached by code
    out["test"]["per_arm_usd"] = 25
    cset = validate_binding(json.dumps({"directives": _limit_directives(out, lim, [])}), view,
                            EvidenceLedger.from_view(view), resolve_caps(view))
    assert len(cset.rejected) == 1
    # "unclear" produces nothing -> stays unresolved
    assert _limit_directives({"meaning": "unclear", "test": None}, lim, []) == []


def test_merge_keeps_code_numbers_and_validates_model_parts(real):
    from agent.optimize.executor import execute
    from agent.constraints.validate import fallback_set
    from agent.pipeline import compose_row
    view = AsOfView.for_case(real, "case_219")
    m, caps = compute_case_metrics(view), resolve_caps(view)
    ro = analyze_comparisons(view, m)
    plan = execute(m, caps, {}, set(view.ads), view.request.objective, view.request.budget_usd, fallback_set(view, caps))
    base = compose_row(view, m, caps, plan)
    out = {"rationale": "Treatment cost $11.00 per order.", "evidence": [{"source_id": "delivery_539", "detail": "x"},
                                                                         {"source_id": "made_up_9", "detail": "y"}],
           "analyzed": [{"comparison_id": "ab-test_219", "varied": ["opening"], "held_fixed": ["audience"],
                         "finding": "Treatment $11.00 per order vs control $8.46."},
                        {"comparison_id": "ab-test_01", "varied": ["x"], "held_fixed": [], "finding": "y"}],
           "proposed": [{"arms": ["a", "b"], "varied": ["hook"], "held_fixed": ["offer"],
                         "decision_rule": "Switch if cost per order falls and the limit holds."}],
           "creative": []}
    row, notes = _merge(view, base, out, ro, EvidenceLedger.from_view(view), None, [])
    assert row.allocations == base.allocations and row.unallocated_budget_usd == base.unallocated_budget_usd
    assert [c.comparison_id for c in row.comparisons] == ["ab-test_219", None]
    assert row.comparisons[0].arms == ["arm_01", "arm_02"]  # arms come from the record, not the model
    assert "dropped evidence made_up_9" in notes and "dropped analyzed entry ab-test_01" in notes
    assert _ungrounded("costs $11.00 and $999", {11.0016, 8.46}) == [999.0]


def test_video_keyframes_and_audio_probe(tmp_path):
    from agent.creative.media import _frame, probe
    src = REPO_ROOT / "dataset/media/jbl/soundgear-sisters-training-1022795287549995.mp4"
    dur, audio = probe(src)
    assert 53 < dur < 55 and audio is True
    f = _frame(src, tmp_path / "f.jpg", 10.0)
    assert f.stat().st_size > 1000


def test_merge_cites_the_ad_behind_each_creative_recommendation(real):
    """Pilot regression: a creative recommendation on a campaign ad must be backed by an evidence ref."""
    from agent.optimize.executor import execute
    from agent.constraints.validate import fallback_set
    from agent.pipeline import compose_row
    view = AsOfView.for_case(real, "case_219")
    m, caps = compute_case_metrics(view), resolve_caps(view)
    plan = execute(m, caps, {}, set(view.ads), view.request.objective, view.request.budget_usd, fallback_set(view, caps))
    base = compose_row(view, m, caps, plan)
    ad = sorted(a for a, x in view.ads.items() if x.campaign_id == view.request.campaign_id
                and x.ad_source == "campaign")[0]
    out = {"rationale": "r", "evidence": [], "analyzed": [], "proposed": [], "creative": [
        {"ad_id": ad, "element": "opening line", "proposed_change": "lead with the product", "reason": "x"},
        {"ad_id": None, "element": "new idea", "proposed_change": "y", "reason": "z"}]}
    row, _ = _merge(view, base, out, [], EvidenceLedger.from_view(view), None, [])
    assert [c.source_id for c in row.creative_recommendations] == [ad, None]
    assert ad in {e.source_id for e in row.evidence_refs}


def test_compose_row_handles_a_limit_resolved_only_by_a_directive(real):
    """Pilot regression: the model resolves a limit the code reader left open; evidence must not crash on cap=None."""
    from agent.constraints.directives import ConstraintSet
    from agent.optimize.executor import execute
    from agent.pipeline import compose_row
    view = AsOfView.for_case(real, "case_50")
    lim = next(x for x in view.ad_limits if x.limit_id == "ad-limit_10")
    m, caps = compute_case_metrics(view), resolve_caps(view)
    ledger = EvidenceLedger.from_view(view)
    cset = validate_binding(json.dumps({"directives": _limit_directives(
        {"meaning": "current_cap", "amount_usd": 47, "units": None, "test": None}, lim, [])}), view, ledger, caps)
    cset = ConstraintSet(directives=cset.directives, source="model")
    plan = execute(m, caps, {x.limit_id: x for x in view.ad_limits}, set(view.ads), view.request.objective,
                   view.request.budget_usd, cset)
    row = compose_row(view, m, caps, plan)
    assert plan.funded and "ad-limit_10" in {e.source_id for e in row.evidence_refs}
