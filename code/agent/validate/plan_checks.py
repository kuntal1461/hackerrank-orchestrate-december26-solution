"""Independent plan checks (M02-T03/T05). They re-derive facts from the as_of view and never reuse the allocator's
intermediate results, so an allocator bug cannot validate itself.

- unit capacity: latest in-force limit with ``remaining_capacity`` per (scope, ad); allocation <= units x the
  confirmed cost per outcome recomputed from deliveries and resolved outcome counts (0 units = nothing);
- directives: indivisible blocks funded exactly or not at all, excluded / unresolved placements unfunded, case
  abstention honoured, placement count, reserved budget, directive caps;
- comparisons: analyzed IDs exist at as_of with the recorded arms; proposed tests carry no ID; a finding that quotes
  the cost per outcome of an arm pooled with excluded deliveries (and not the valid one) is invalid pooling.
"""

from __future__ import annotations

import re
from collections import defaultdict

from agent.constraints.directives import ConstraintSet
from agent.data.asof import AsOfView
from agent.data.maturity import resolve_outcome
from agent.experiments.ab import ComparisonReadout
from agent.output.models import PlanRow
from agent.validate.contract import Issue


def _cpo(view: AsOfView, scope_id: str, ad_id: str) -> float | None:
    req = view.request
    spend, outcomes = 0.0, 0
    ds = [d for d in view.deliveries if d.scope_id == scope_id and d.ad_id == ad_id]
    if not ds:
        return None
    for d in ds:
        r = resolve_outcome(view.outcome_reports, d.delivery_id, req.success_event, req.as_of, req.decision_deadline)
        if r.status != "confirmed" or r.count is None:
            return None
        spend += d.spend_usd
        outcomes += r.count
    return spend / outcomes if outcomes else None


def check_unit_capacity(view: AsOfView, row: PlanRow) -> list[Issue]:
    issues = []
    by_pair = defaultdict(list)
    for lim in view.ad_limits:
        by_pair[(lim.scope_id, lim.ad_id)].append(lim)
    for a in row.allocations:
        lims = by_pair.get((a.scope.scope_id, a.ad_variant_id), [])
        if not lims:
            continue
        latest = max(lim.effective_on for lim in lims)
        units = [lim.remaining_capacity for lim in lims if lim.effective_on == latest and lim.remaining_capacity is not None]
        if not units:
            continue
        u = min(units)
        if u == 0:
            issues.append(Issue(view.case_id, "allocations_json", "unit_capacity",
                                f"{a.ad_variant_id}/{a.scope.scope_id} funded with no remaining fulfilment capacity"))
            continue
        cpo = _cpo(view, a.scope.scope_id, a.ad_variant_id)
        if cpo is None:
            issues.append(Issue(view.case_id, "allocations_json", "unit_capacity_unverifiable",
                                f"{a.ad_variant_id}/{a.scope.scope_id}: no confirmed cost per outcome to convert {u} units"))
        elif a.allocation_usd > u * cpo + 1e-6:
            issues.append(Issue(view.case_id, "allocations_json", "unit_capacity",
                                f"{a.ad_variant_id}/{a.scope.scope_id}: ${a.allocation_usd:g} buys more than {u} units "
                                f"at ${cpo:.2f} per outcome"))
    return issues


def check_directives(view: AsOfView, row: PlanRow, cset: ConstraintSet) -> list[Issue]:
    cid = view.case_id
    issues: list[Issue] = []

    def bad(code: str, msg: str) -> None:
        issues.append(Issue(cid, "allocations_json", code, msg))

    funded = {(a.scope.scope_id, a.ad_variant_id): a.allocation_usd for a in row.allocations}
    if cset.case_blocked and funded:
        bad("unresolved_case", "case has unresolved binding constraints but money was allocated")
    for u in cset.unresolved:
        for (s, ad), usd in funded.items():
            if (u.scope_id and u.scope_id == s and u.ad_id in (None, ad)) or (u.ad_id and not u.scope_id and u.ad_id == ad):
                bad("unresolved_pair", f"{ad}/{s} funded although {u.source_id} is unresolved")
    for d in cset.directives:
        s, ad = getattr(d, "scope_id", None), getattr(d, "ad_id", None)
        hits = {k: v for k, v in funded.items() if s in (None, k[0]) and ad in (None, k[1])}
        if d.type == "indivisible_block":
            usd = funded.get((d.scope_id, d.ad_id))
            if usd is not None and abs(usd - d.amount_usd) > 1e-9:
                bad("indivisible_block", f"{d.ad_id}/{d.scope_id}: ${usd:g} is a partial ${d.amount_usd:g} block")
        elif d.type == "exclude" and (s or ad) and hits:
            bad("excluded_funded", f"{sorted(hits)} funded despite exclusion ({d.reason})")
        elif d.type == "spend_cap" and sum(hits.values()) > d.max_usd + 1e-9:
            bad("directive_cap", f"{ad or '*'}/{s or '*'}: ${sum(hits.values()):g} > ${d.max_usd:g}")
        elif d.type == "max_funded_placements" and len(funded) > d.n:
            bad("max_placements", f"{len(funded)} placements funded, at most {d.n} allowed")
    reserve = sum(d.amount_usd for d in cset.of("reserve_budget"))
    if reserve and row.allocated_usd > view.request.budget_usd - reserve + 1e-9:
        bad("reserve", f"allocated ${row.allocated_usd:g} leaves less than the reserved ${reserve:g}")
    return issues


def _money_values(text: str) -> set[float]:
    return {round(float(m.replace(",", "")), 2) for m in re.findall(r"\$(\d+(?:,\d{3})*(?:\.\d+)?)", text or "")}


def check_comparisons(view: AsOfView, row: PlanRow, readouts: list[ComparisonReadout]) -> list[Issue]:
    cid = view.case_id
    issues: list[Issue] = []
    recorded = defaultdict(set)
    for r in view.ab_tests:
        recorded[r.comparison_id].add(r.arm_id)
    by_id = {r.comparison_id: r for r in readouts}
    for c in row.comparisons:
        if c.status == "proposed":
            if c.comparison_id is not None:
                issues.append(Issue(cid, "comparisons_json", "proposed_with_id", f"{c.comparison_id}"))
            continue
        if c.comparison_id not in recorded:
            issues.append(Issue(cid, "comparisons_json", "unknown_comparison",
                                f"{c.comparison_id} is not a comparison visible for this case"))
            continue
        if set(c.arms) != recorded[c.comparison_id]:
            issues.append(Issue(cid, "comparisons_json", "wrong_arms",
                                f"{c.comparison_id}: {c.arms} vs recorded {sorted(recorded[c.comparison_id])}"))
        r = by_id.get(c.comparison_id)
        said = _money_values(c.finding or "")
        for arm in (r.arms if r else ()):
            if not any(v.pooling == "exclude" for v in arm.deliveries):
                continue
            valid, pooled = arm.primary.value, arm.all_delivery_primary_value
            if pooled is None or (valid is not None and abs(valid - pooled) < 0.005):
                continue
            pooled_said = any(abs(x - pooled) < 0.006 or abs(x - round(pooled)) < 1e-9 for x in said)
            valid_said = valid is not None and any(abs(x - valid) < 0.006 or abs(x - round(valid)) < 1e-9 for x in said)
            if pooled_said and not valid_said:
                issues.append(Issue(cid, "comparisons_json", "invalid_pooling",
                                    f"{c.comparison_id}/{arm.arm_id}: finding quotes ${pooled:.2f}, which pools "
                                    f"excluded deliveries (valid ${valid if valid is not None else float('nan'):.2f})"))
    return issues
