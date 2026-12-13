"""Known-constraint check of a plan's allocations against the case evidence (independent of the allocator).

Checks: eligible scope of this case, ad from this campaign, whole positive dollars, Σ per scope ≤ stated scope cap
(no funding without a stated cap), per (scope, ad) ≤ every in-force numeric ad limit that is a current cap,
no funding where the cap table marks the pair unresolved, Σ ≤ budget.
"""

from __future__ import annotations

from collections import defaultdict

from agent.data.asof import AsOfView
from agent.optimize.constraints import CapTable
from agent.output.models import PlanRow
from agent.validate.contract import Issue


def check_allocations(view: AsOfView, row: PlanRow, caps: CapTable | None = None) -> list[Issue]:
    cid = view.case_id
    issues: list[Issue] = []

    def bad(code: str, msg: str) -> None:
        issues.append(Issue(cid, "allocations_json", code, msg))

    scopes = {s.scope_id: s for s in view.scopes}
    per_scope: dict[str, float] = defaultdict(float)
    for a in row.allocations:
        sid, ad = a.scope.scope_id, a.ad_variant_id
        s = scopes.get(sid)
        if s is None:
            bad("foreign_scope", f"{sid} is not a scope of this case")
            continue
        if s.eligible is not True:
            bad("ineligible_scope", f"{sid} is not eligible")
        if ad not in view.ads or view.ads[ad].campaign_id != view.request.campaign_id:
            bad("foreign_ad", f"{ad} is not an ad of campaign {view.request.campaign_id}")
        if a.allocation_usd != int(a.allocation_usd) or a.allocation_usd <= 0:
            bad("not_whole_dollars", f"{ad}/{sid}: {a.allocation_usd}")
        per_scope[sid] += a.allocation_usd
        if caps is not None:
            pair = caps.ad_cap(sid, ad)
            if pair is not None and pair.status == "unresolved":
                bad("unresolved_limit", f"{ad}/{sid} funded although its limit is unresolved")
            if pair is not None and pair.cap_usd is not None and a.allocation_usd > pair.cap_usd + 1e-9:
                bad("ad_cap", f"{ad}/{sid}: {a.allocation_usd:g} > ad cap {pair.cap_usd:g}")
    for sid, total in per_scope.items():
        cap = scopes[sid].max_spend_usd if sid in scopes else None
        if cap is None:
            bad("no_stated_cap", f"{sid} funded {total:g} without a stated cap")
        elif total > cap + 1e-9:
            bad("scope_cap", f"{sid}: total {total:g} > scope cap {cap:g}")
    if row.allocated_usd > view.request.budget_usd + 1e-9:
        bad("over_budget", f"allocated {row.allocated_usd:g} > budget {view.request.budget_usd:g}")
    return issues
