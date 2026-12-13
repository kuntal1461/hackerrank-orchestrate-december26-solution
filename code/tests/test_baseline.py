"""M02-T06: constraint vocabulary, conservative baseline allocator safeguards and the independent allocation check."""

from datetime import date

import pytest

from agent.config import REPO_ROOT
from agent.data import AsOfView, Repository
from agent.data.maturity import ResolvedReport, classify_definition
from agent.data.models import AdLimit
from agent.metrics import compute_case_metrics
from agent.optimize.baseline import allocate
from agent.optimize.constraints import (AdCap, CapTable, QuestionRule, ScopeCap, _resolve_pair,
                                        classify_limit_reason, detect_question_rules, resolve_caps, whole_dollars)
from agent.output.models import PlanRow
from agent.validate.allocation import check_allocations
from tests import synthetic_dataset

REAL = REPO_ROOT / "dataset"


@pytest.fixture(scope="module")
def main_view(tmp_path_factory):
    repo = Repository(synthetic_dataset.build(REAL, tmp_path_factory.mktemp("syn")))
    try:
        yield AsOfView.for_case(repo, "c_main")
    finally:
        repo.close()


@pytest.fixture(scope="module")
def good(main_view):
    """The one fundable pair in the synthetic case: (ad_x, sc_a), CPO 50/8 = 6.25, bad_rate 1/20 = 5% <= 10%."""
    return next(m for m in compute_case_metrics(main_view) if (m.ad_id, m.scope_id) == ("ad_x", "sc_a"))


# ------------------------------------------------------------------ limit vocabulary
@pytest.mark.parametrize("text,kind", [
    ("Signed clearance.", "cap"),
    ("Regional approval for this placement.", "cap"),
    ("The partner can support $40 of additional spend in this window.", "cap"),  # phrasing not in the dataset
    ("Ops allows up to $25 for this creative.", "cap"),
    ("Next allocation window.", "future"),
    ("Preliminary figure pending the signed version.", "provisional"),
    ("Indivisible booking: no partial purchase.", "conditional"),
    ("Spend only if the artwork render passes.", "conditional"),
    ("Talk to Dana before deciding.", "unresolved"),  # nothing recognisable -> abstain
    ("", "unresolved"),
])
def test_limit_reason_kinds(text, kind):
    assert classify_limit_reason(text) == kind


def _lim(i, cap, eff, reason, units=None):
    return AdLimit(limit_id=i, scope_id="s", ad_id="a", max_spend_usd=cap, remaining_capacity=units,
                   effective_on=date.fromisoformat(eff), reported_on=date.fromisoformat(eff), reason=reason)


def test_pair_resolution_latest_cap_and_lower_on_same_day():
    assert _resolve_pair("s", "a", [_lim("l1", 50, "2030-01-01", "Approved."),
                                    _lim("l2", 20, "2030-02-01", "Approved.")]).cap_usd == 20
    same = _resolve_pair("s", "a", [_lim("l1", 50, "2030-02-01", "Approved."), _lim("l2", 30, "2030-02-01", "Cleared.")])
    assert same.cap_usd == 30 and "lower cap" in same.reason


def test_pair_resolution_blocking_and_ignored():
    blocked = _resolve_pair("s", "a", [_lim("l1", 50, "2030-01-01", "Approved."),
                                       _lim("l2", 10, "2030-01-02", "Who knows.")])
    assert blocked.status == "unresolved" and blocked.limit_ids == ("l2",)
    only_future = _resolve_pair("s", "a", [_lim("l1", 50, "2030-01-01", "Next booking window.")])
    assert only_future.status == "unresolved" and only_future.ignored == (("l1", "future"),)


def test_unit_capacity_zero_closes_and_nonzero_is_kept():
    closed = _resolve_pair("s", "a", [_lim("l1", 0, "2030-01-01", "Updated operations approval.", units=0)])
    assert (closed.status, closed.cap_usd, closed.unit_capacity) == ("cap", 0.0, 0)
    units = _resolve_pair("s", "a", [_lim("l1", 55, "2030-01-01", "Cleared up to $55.", units=12)])
    assert (units.status, units.cap_usd, units.unit_capacity) == ("cap", 55, 12)


def test_resolve_caps_on_synthetic_case(main_view):
    caps = resolve_caps(main_view)
    assert caps.scopes["sc_a"].status == "cap" and caps.scopes["sc_b"].status == "ineligible"
    pair = caps.ad_cap("sc_a", "ad_x")
    assert pair.cap_usd == 30 and pair.limit_ids == ("al_now",)  # al_sched is not yet in force
    assert caps.ad_cap("sc_a", "ad_y") is None  # al_late was reported after as_of


# ------------------------------------------------------------------ question rules
def test_question_rule_kinds_including_unseen_phrasing():
    kinds = [r.kind for r in detect_question_rules(
        "Which ad should get the money? Count only signed orders. Draft a two-arm test at $20 per-arm. "
        "Never fund a scope above its approved cap. Budget is tight this month.")]
    assert kinds == ["informational", "counting", "test_design", "binding", "informational"]
    assert [r.kind for r in detect_question_rules("Require a signed reconciliation before funding.")] == ["binding"]
    assert detect_question_rules("") == []


# ------------------------------------------------------------------ definitions: unknown wording is flagged
@pytest.mark.parametrize("text", ["Interim estimate awaiting audit.", "Unverified preliminary tally.",
                                  "Modelled extrapolation from a sampled panel."])
def test_unknown_risky_definitions_need_review(text):
    flags = classify_definition(text)
    assert flags & {"unrecognized_qualifier", "provisional", "pending_review"}
    r = ResolvedReport(kind="outcome", delivery_id="d", key="e", status="confirmed", flags=flags)
    if "unrecognized_qualifier" in flags:
        assert r.needs_review


# ------------------------------------------------------------------ allocator safeguards
def _caps(scope_caps: dict, ad_caps: dict | None = None) -> CapTable:
    scopes = {s: (ScopeCap(scope_id=s, status="cap", cap_usd=c) if isinstance(c, (int, float)) and c > 0
                  else ScopeCap(scope_id=s, status={0: "closed", None: "missing"}.get(c, c), cap_usd=None if c is None
                  else 0.0 if c == 0 else None)) for s, c in scope_caps.items()}
    return CapTable(scopes=scopes, ads=ad_caps or {})


def _plan(metrics, caps, budget=100.0, rules=(), objective="cost_per_outcome"):
    return allocate(list(metrics), caps, {"ad_x", "ad_y"}, objective, budget, list(rules))


def test_funds_the_good_pair_within_caps(good):
    plan = _plan([good], _caps({"sc_a": 100.0}))
    assert [(f.ad_id, f.amount_usd, f.binding_cap) for f in plan.funded] == [("ad_x", 100, "budget")]
    plan = _plan([good], _caps({"sc_a": 70.0}))
    assert plan.allocated_usd == 70 and plan.unallocated_usd == 30 and plan.funded[0].binding_cap == "scope_cap"


def test_shared_scope_cap_across_two_ads(good):
    other = good.model_copy(update={"ad_id": "ad_y"})
    plan = _plan([good, other], _caps({"sc_a": 60.0}))
    assert plan.allocated_usd == 60  # both ads draw on one scope cap
    assert all(f.scope_id == "sc_a" for f in plan.funded)


def test_ad_cap_and_unit_capacity_bind(good):
    capped = {("sc_a", "ad_x"): AdCap(scope_id="sc_a", ad_id="ad_x", status="cap", cap_usd=30, limit_ids=("l",))}
    plan = _plan([good], _caps({"sc_a": 100.0}, capped))
    assert plan.allocated_usd == 30 and plan.funded[0].cap_sources == ("sc_a", "l")
    units = {("sc_a", "ad_x"): AdCap(scope_id="sc_a", ad_id="ad_x", status="cap", cap_usd=90, limit_ids=("l",),
                                     unit_capacity=4)}
    plan = _plan([good], _caps({"sc_a": 100.0}, units))
    assert plan.allocated_usd == whole_dollars(4 * 6.25) == 25 and plan.funded[0].binding_cap == "unit_capacity"


@pytest.mark.parametrize("scope_cap,reason", [(None, "no stated cap"), (0, "closed"), ("ineligible", "not eligible")])
def test_scope_status_excludes(good, scope_cap, reason):
    plan = _plan([good], _caps({"sc_a": scope_cap}))
    assert plan.funded == () and reason in plan.excluded["ad_x|sc_a"]


def test_unresolved_ad_limit_excludes(good):
    ads = {("sc_a", "ad_x"): AdCap(scope_id="sc_a", ad_id="ad_x", status="unresolved", cap_usd=None, limit_ids=("l",))}
    plan = _plan([good], _caps({"sc_a": 100.0}, ads))
    assert plan.funded == () and "ad limit unresolved" in plan.excluded["ad_x|sc_a"]


@pytest.mark.parametrize("update,reason", [
    ({"eligible": False}, "not eligible"),
    ("pending_primary", "primary metric pending"),
    ("pending_secondary", "secondary metric pending"),
    ({"meets_limit": False}, "secondary limit not met"),
    ({"pooled": True}, "pooled"),
    ({"ad_id": "ad_foreign"}, "catalogue"),
])
def test_evidence_gates(good, update, reason):
    if update == "pending_primary":
        update = {"primary": good.primary.model_copy(update={"status": "pending", "value": None})}
    elif update == "pending_secondary":
        update = {"secondary": good.secondary.model_copy(update={"status": "pending"})}
    m = good.model_copy(update=update)
    plan = _plan([m], _caps({"sc_a": 100.0}))
    assert plan.funded == () and reason in plan.excluded[f"{m.ad_id}|{m.scope_id}"]


def test_report_needing_review_excludes(good):
    d = good.deliveries[0]
    flagged = d.outcome.model_copy(update={"flags": frozenset({"unrecognized_qualifier"})})
    m = good.model_copy(update={"deliveries": (d.model_copy(update={"outcome": flagged}),)})
    plan = _plan([m], _caps({"sc_a": 100.0}))
    assert plan.funded == () and "needs review" in plan.excluded["ad_x|sc_a"]


def test_unresolved_binding_rule_abstains_whole_case(good):
    rule = QuestionRule(kind="binding", sentence="Do not fund any placement without a signed order.")
    plan = _plan([good], _caps({"sc_a": 100.0}), rules=[rule])
    assert plan.funded == () and plan.abstained_case and plan.unresolved_rules == (rule.sentence,)
    assert plan.unallocated_usd == 100
    informational = QuestionRule(kind="informational", sentence="Budget is tight.")
    assert _plan([good], _caps({"sc_a": 100.0}), rules=[informational]).allocated_usd == 100


def test_whole_dollars_only(good):
    plan = _plan([good], _caps({"sc_a": 100.0}), budget=37.9)
    assert plan.allocated_usd == 37 and isinstance(plan.funded[0].amount_usd, int)
    assert whole_dollars(29.99) == 29 and whole_dollars(29.9999999999) == 30 and whole_dollars(30.0) == 30


# ------------------------------------------------------------------ independent allocation check
def _row(main_view, allocations):
    return PlanRow(case_id=main_view.case_id, allocations=allocations, unallocated_budget_usd=0, decision_metrics=[],
                   creative_recommendations=[], comparisons=[], evidence_refs=[], rationale="test")


def test_check_allocations_catches_violations(main_view):
    caps = resolve_caps(main_view)

    def codes(allocs):
        return {i.code for i in check_allocations(main_view, _row(main_view, allocs), caps)}

    def a(ad, scope, usd):
        return {"scope": {"scope_id": scope}, "ad_variant_id": ad, "allocation_usd": usd}

    assert codes([a("ad_x", "sc_a", 30)]) == set()
    assert "ad_cap" in codes([a("ad_x", "sc_a", 31)])
    assert "ineligible_scope" in codes([a("ad_x", "sc_b", 5)])
    assert "foreign_scope" in codes([a("ad_x", "sc_other", 5)])
    assert "foreign_ad" in codes([a("ad_foreign", "sc_a", 5)])
    assert "not_whole_dollars" in codes([a("ad_y", "sc_a", 5.5)])
    assert "scope_cap" in codes([a("ad_x", "sc_a", 30), a("ad_y", "sc_a", 71)])
    assert "over_budget" in codes([a("ad_x", "sc_a", 30), a("ad_y", "sc_a", 70), a("ad_x", "sc_b", 1)])
