"""M02-T03: typed directives, grounding validation, the binder through the gateway, the executor and the
independent plan checks. Model replies are scripted with MockProvider ($0, no network)."""

import json
from datetime import date

import pytest

from agent.config import REPO_ROOT, load_settings
from agent.constraints.binder import bind
from agent.constraints.directives import ConstraintSet, IndivisibleBlock, Cite
from agent.constraints.validate import fallback_set, validate_binding
from agent.context import render_context
from agent.data import AsOfView, Repository
from agent.evidence.ledger import EvidenceLedger
from agent.experiments.ab import analyze_comparisons
from agent.experiments.test_plan import TestQuote, estimate_test
from agent.llm.gateway import ModelGateway
from agent.llm.providers import MockProvider
from agent.metrics import compute_case_metrics
from agent.optimize.baseline import allocate
from agent.optimize.constraints import AdCap, CapTable, ScopeCap, detect_question_rules, resolve_caps
from agent.optimize.executor import execute
from agent.output.models import PlanRow
from agent.tracing.run import RunContext
from agent.validate.plan_checks import check_comparisons, check_directives, check_unit_capacity
from tests import synthetic_dataset

REAL = REPO_ROOT / "dataset"
EXAMPLE = REPO_ROOT / "code" / "config" / "settings.example.toml"
LIMIT10 = "ad-limit_10"
Q10 = ("The agreed media floor is $22 for each arm and the experiment readout setup is $6 once. Each arm must book "
       "15 distinct eligible recipients, with 34 available per arm in total and 18 assigned per arm per day. Allow "
       "two days after delivery")


@pytest.fixture(scope="module")
def real():
    repo = Repository(REAL)
    yield repo
    repo.close()


@pytest.fixture(scope="module")
def case50(real):
    view = AsOfView.for_case(real, "case_50")
    return view, EvidenceLedger.from_view(view), resolve_caps(view), compute_case_metrics(view)


def _reply(**kw):
    return json.dumps({"sentences": kw.get("sentences", []), "directives": kw.get("directives", []),
                       "unresolved": kw.get("unresolved", [])})


GOOD = [
    {"type": "limit_status", "limit_id": LIMIT10, "status": "binding",
     "cite": {"source_id": LIMIT10, "quote": "Signed placement clearance for the current rollout."}},
    {"type": "test_quote", "label": "NYC dresser check", "per_arm_usd": 22, "fixed_fees_usd": 6, "min_per_arm": 15,
     "available_per_arm": 34, "per_arm_per_day": 18, "review_days": 2, "start_on": "2026-01-28",
     "result_deadline": "2026-01-31", "cite": {"source_id": LIMIT10, "quote": Q10}},
]


def test_valid_directives_accepted_and_limit_resolved(case50):
    view, ledger, caps, metrics = case50
    cset = validate_binding(_reply(directives=GOOD), view, ledger, caps)
    assert [d.type for d in cset.directives] == ["limit_status", "test_quote"] and not cset.rejected
    assert not cset.unresolved  # every sentence here is informational/counting; the limit is now resolved
    plan = execute(metrics, caps, {lim.limit_id: lim for lim in view.ad_limits}, set(view.ads),
                   view.request.objective, view.request.budget_usd, cset)
    got = {(f.ad_id, f.scope_id): (f.amount_usd, f.binding_cap) for f in plan.funded}
    assert got == {("ad_01", "scope_287"): (47, "directive_cap"), ("ad_05", "scope_288"): (68, "scope_cap")}
    base = allocate(metrics, caps, set(view.ads), view.request.objective, view.request.budget_usd,
                    detect_question_rules(view.request.question))
    assert base.allocated_usd == 68  # the deterministic baseline cannot read the limit text
    # the proposed test: $22 x 2 + $6 = $50 against the $51 left; day 0 = Jan 28, +1 delivery day, +2 review days
    q = cset.of("test_quote")[0]
    est = estimate_test(TestQuote(**q.model_dump(exclude={"type", "cite", "label"})), view.request.budget_usd,
                        plan.allocated_usd)
    assert (est.estimated_cost_usd, est.available_for_test_usd, est.fits_budget) == (50, 51, True)
    assert (est.result_on, est.fits_deadline) == (date(2026, 1, 31), True)


@pytest.mark.parametrize("mutate,why", [
    (lambda d: d["cite"].update(quote="Signed clearance for every future rollout."), "not verbatim"),
    (lambda d: d.update(per_arm_usd=25), "numbers not stated"),
    (lambda d: d["cite"].update(source_id="ad-limit_99999"), "not visible"),
    (lambda d: d.update(type="magic_override"), "schema"),
])
def test_fabrications_rejected(case50, mutate, why):
    view, ledger, caps, _ = case50
    bad = json.loads(json.dumps(GOOD[1]))
    mutate(bad)
    cset = validate_binding(_reply(directives=[GOOD[0], bad]), view, ledger, caps)
    assert len(cset.rejected) == 1 and why in cset.rejected[0].why
    assert len(cset.directives) == 1  # one bad item does not sink the good one


def test_foreign_ids_and_unsupported_loosening_rejected(case50):
    view, ledger, caps, _ = case50
    items = [
        {"type": "spend_cap", "scope_id": "scope_999", "ad_id": "ad_01", "max_usd": 47,
         "cite": {"source_id": LIMIT10, "quote": "The agreed media floor is $22"}},
        {"type": "limit_status", "limit_id": LIMIT10, "status": "superseded", "superseded_by": LIMIT10,
         "cite": {"source_id": LIMIT10, "quote": "Signed placement clearance"}},
        {"type": "spend_cap", "scope_id": "scope_288", "ad_id": "ad_05", "max_usd": 22,
         "cite": {"source_id": LIMIT10, "quote": "The agreed media floor is $22"}},  # cites another placement's limit
    ]
    cset = validate_binding(_reply(directives=items), view, ledger, caps)
    assert not cset.directives and len(cset.rejected) == 3
    assert any(u.source_id == LIMIT10 and u.scope_id == "scope_287" for u in cset.unresolved)  # stays unresolved


def test_garbage_or_mock_reply_falls_back_to_abstention(case50):
    view, ledger, caps, _ = case50
    for text in ("MOCK[agent:abc]", "{not json", json.dumps({"directives": "x"})):
        cset = validate_binding(text, view, ledger, caps)
        assert cset.source == "fallback" and not cset.directives
        assert any(u.source_id == LIMIT10 for u in cset.unresolved)


def test_uncovered_binding_sentence_blocks_the_case(real):
    view = AsOfView.for_case(real, "case_50")
    ledger, caps = EvidenceLedger.from_view(view), resolve_caps(view)
    # the model says sentence 1 binds but gives no directive for it -> case-level unresolved, nothing spent
    cset = validate_binding(_reply(sentences=[{"index": 1, "kind": "binding"}], directives=GOOD), view, ledger, caps)
    assert cset.case_blocked
    m = compute_case_metrics(view)
    plan = execute(m, caps, {x.limit_id: x for x in view.ad_limits}, set(view.ads), view.request.objective,
                   view.request.budget_usd, cset)
    assert plan.funded == () and plan.abstained_case
    # covering it with a built-in rule that code enforces anyway resolves it
    builtin = {"type": "builtin", "rule": "stated_caps_only", "cite": {"source_id": "case_50", "quote":
               "Reserve the supported rollout in New York City and Chicago first."}}
    cset2 = validate_binding(_reply(sentences=[{"index": 1, "kind": "binding"}], directives=GOOD + [builtin]),
                             view, ledger, caps)
    assert not cset2.case_blocked


def test_executor_with_fallback_equals_baseline(case50):
    view, _, caps, m = case50
    lims = {x.limit_id: x for x in view.ad_limits}
    e = execute(m, caps, lims, set(view.ads), view.request.objective, view.request.budget_usd,
                fallback_set(view, caps))
    b = allocate(m, caps, set(view.ads), view.request.objective, view.request.budget_usd,
                 detect_question_rules(view.request.question))
    assert [(f.ad_id, f.scope_id, f.amount_usd) for f in e.funded] == [(f.ad_id, f.scope_id, f.amount_usd)
                                                                       for f in b.funded]


def test_binder_through_gateway_traced(case50, tmp_path):
    view, ledger, caps, m = case50
    s = load_settings(EXAMPLE, environ={"ORCH_CACHE_ENABLED": "false"})
    run = RunContext(s, run_id="bind", traces_dir=tmp_path / "traces", environ={})
    gw = ModelGateway(run, "agent", MockProvider(responses={"bind_constraints": _reply(directives=GOOD)}))
    case = run.start_case("case_50", view.as_of)
    ctx = render_context(view, m, caps, analyze_comparisons(view, m))
    cset = bind(case, gw, view, ledger, caps, ctx)
    case.end("ok")
    run.finish()
    assert cset.source == "model" and len(cset.directives) == 2
    events = [json.loads(x) for p in (tmp_path / "traces").rglob("case_50.jsonl") for x in p.read_text().splitlines()]
    v = [e for e in events if e["type"] == "validation" and e["data"].get("stage") == "bind_constraints"]
    assert v and len(v[0]["data"]["accepted"]) == 2
    assert any(e["type"] == "llm_call" for e in events)


# ------------------------------------------------------------------ executor directive semantics (synthetic caps)
@pytest.fixture(scope="module")
def good(tmp_path_factory):
    repo = Repository(synthetic_dataset.build(REAL, tmp_path_factory.mktemp("syn")))
    view = AsOfView.for_case(repo, "c_main")
    m = next(x for x in compute_case_metrics(view) if (x.ad_id, x.scope_id) == ("ad_x", "sc_a"))
    repo.close()
    return m  # CPO 6.25


def _unresolved_caps():
    return CapTable(scopes={"sc_a": ScopeCap(scope_id="sc_a", status="cap", cap_usd=100.0)},
                    ads={("sc_a", "ad_x"): AdCap(scope_id="sc_a", ad_id="ad_x", status="unresolved", cap_usd=None,
                                                 limit_ids=("l1",))})


def _block(amount):
    return IndivisibleBlock(type="indivisible_block", scope_id="sc_a", ad_id="ad_x", amount_usd=amount,
                            cite=Cite(source_id="l1", quote=f"${amount:g}"))


@pytest.mark.parametrize("budget,amount,funded", [(100, 60, 60), (50, 60, 0)])
def test_indivisible_block_all_or_nothing(good, budget, amount, funded):
    plan = execute([good], _unresolved_caps(), {}, {"ad_x"}, "cost_per_outcome", budget,
                   ConstraintSet(directives=(_block(amount),)))
    assert plan.allocated_usd == funded
    if not funded:
        assert "indivisible" in plan.excluded["ad_x|sc_a"]


def test_directives_only_tighten(good):
    from agent.constraints.directives import MaxFundedPlacements, MinConfirmedOutcomes, ReserveBudget
    c = Cite(source_id="c_main", quote="x")
    caps = CapTable(scopes={"sc_a": ScopeCap(scope_id="sc_a", status="cap", cap_usd=100.0)}, ads={})
    run = lambda *ds: execute([good], caps, {}, {"ad_x"}, "cost_per_outcome", 100, ConstraintSet(directives=ds))  # noqa: E731
    assert run().allocated_usd == 100
    assert run(ReserveBudget(type="reserve_budget", amount_usd=40, purpose="test", cite=c)).allocated_usd == 60
    assert run(MinConfirmedOutcomes(type="min_confirmed_outcomes", n=9, cite=c)).allocated_usd == 0  # only 8
    assert run(MaxFundedPlacements(type="max_funded_placements", n=0, cite=c)).allocated_usd == 0


# ------------------------------------------------------------------ independent checks
def _row(case_id, allocs, comparisons=()):
    return PlanRow(case_id=case_id, allocations=list(allocs), unallocated_budget_usd=0, decision_metrics=[],
                   creative_recommendations=[], comparisons=list(comparisons), evidence_refs=[], rationale="t")


def _a(ad, scope, usd):
    return {"scope": {"scope_id": scope}, "ad_variant_id": ad, "allocation_usd": usd}


def test_unit_capacity_checked_from_raw_records(real):
    view = AsOfView.for_case(real, "case_01")  # sample case: ad-limit_01 has 12 units left on ad_12@scope_110
    lim = next(x for x in view.ad_limits if x.limit_id == "ad-limit_01")
    assert lim.remaining_capacity == 12
    ok = check_unit_capacity(view, _row("case_01", [_a(lim.ad_id, lim.scope_id, 55)]))
    over = check_unit_capacity(view, _row("case_01", [_a(lim.ad_id, lim.scope_id, 500)]))
    assert ok == [] and [i.code for i in over] == ["unit_capacity"]


def test_directive_checks_detect_violations(good):
    cset = ConstraintSet(directives=(_block(60),))
    from types import SimpleNamespace
    view = SimpleNamespace(case_id="c", request=SimpleNamespace(budget_usd=100.0))
    assert [i.code for i in check_directives(view, _row("c", [_a("ad_x", "sc_a", 30)]), cset)] == ["indivisible_block"]
    assert check_directives(view, _row("c", [_a("ad_x", "sc_a", 60)]), cset) == []
    from agent.constraints.directives import Unresolved
    cs2 = ConstraintSet(unresolved=(Unresolved(source_id="c", text="t", why="w"),))
    assert "unresolved_case" in {i.code for i in check_directives(view, _row("c", [_a("ad_x", "sc_a", 5)]), cs2)}


def test_comparison_checks_detect_unknown_arms_and_invalid_pooling(real):
    view = AsOfView.for_case(real, "case_219")
    ro = analyze_comparisons(view, compute_case_metrics(view))

    def comp(cid, arms, finding):
        return {"status": "analyzed", "comparison_id": cid, "arms": arms, "varied": ["x"], "held_fixed": [],
                "finding": finding}

    def codes(c):
        return {i.code for i in check_comparisons(view, _row("case_219", [], [c]), ro)}
    assert codes(comp("ab-test_219", ["arm_01", "arm_02"], "Treatment cost $11.00 per outcome.")) == set()
    assert "invalid_pooling" in codes(comp("ab-test_219", ["arm_01", "arm_02"], "Treatment cost $4.58 per outcome."))
    assert "unknown_comparison" in codes(comp("ab-test_01", ["arm_01", "arm_02"], "x"))
    assert "wrong_arms" in codes(comp("ab-test_219", ["arm_01", "arm_03"], "x"))
    proposed = {"status": "proposed", "comparison_id": "ab-test_219", "arms": ["a", "b"], "varied": ["x"],
                "held_fixed": [], "decision_rule": "switch if cheaper"}
    with pytest.raises(ValueError):  # the output model already refuses it (contract layer)
        _row("case_219", [], [proposed])
