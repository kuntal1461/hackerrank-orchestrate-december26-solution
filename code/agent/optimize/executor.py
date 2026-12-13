"""Deterministic executor of validated directives (M02-T03, ADR-008).

It starts from the baseline's evidence gates and only *tightens* them, or funds a placement whose limit text code
could not read once an accepted directive resolves every blocking limit on it. With an empty constraint set from
the fallback reader it reproduces the baseline exactly.
"""

from __future__ import annotations

from agent.constraints.directives import ConstraintSet
from agent.data.models import AdLimit
from agent.metrics.case_metrics import AdScopeMetrics
from agent.optimize.baseline import BaselinePlan, Funded, _gate, _rank_key
from agent.optimize.constraints import AdCap, CapTable, whole_dollars

EXECUTOR_VERSION = "executor-v1"


def _resolve_pairs(caps: CapTable, limits: dict[str, AdLimit], cset: ConstraintSet) -> tuple[CapTable, dict]:
    """Turn unresolved (scope, ad) limits into caps where accepted directives resolve every blocking limit."""
    blocked_pairs = {(u.scope_id, u.ad_id) for u in cset.unresolved if u.scope_id and u.ad_id}
    blocks: dict[tuple[str, str], float] = {}
    ads = dict(caps.ads)
    for key, pair in caps.ads.items():
        scope, ad = key
        if pair.status != "unresolved" or key in blocked_pairs or not pair.limit_ids:
            continue
        cap: float | None = None
        units: int | None = None
        excluded = False
        ok = True
        for lid in pair.limit_ids:
            ds = [d for d in cset.directives if d.cite.source_id == lid
                  or (d.type == "limit_status" and d.limit_id == lid)]
            if not ds:
                ok = False
                break
            for d in ds:
                if d.type == "limit_status" and d.status == "binding":
                    lim = limits.get(lid)
                    if lim is None or lim.max_spend_usd is None:
                        ok = False
                    else:
                        cap = lim.max_spend_usd if cap is None else min(cap, lim.max_spend_usd)
                elif d.type == "spend_cap":
                    cap = d.max_usd if cap is None else min(cap, d.max_usd)
                elif d.type == "unit_capacity":
                    units = d.units if units is None else min(units, d.units)
                elif d.type == "indivisible_block":
                    blocks[key] = min(blocks.get(key, d.amount_usd), d.amount_usd)
                    cap = d.amount_usd if cap is None else min(cap, d.amount_usd)
                elif d.type == "exclude":
                    excluded = True
        if not ok or excluded or (cap is None and key not in blocks and units is None):
            continue  # stays unresolved: nothing is spent on it
        if units == 0:
            cap = 0.0
        ads[key] = AdCap(scope_id=scope, ad_id=ad, status="cap", cap_usd=cap if cap is not None else 0.0,
                         limit_ids=pair.limit_ids, unit_capacity=units, ignored=pair.ignored,
                         reason="resolved by validated directives")
    return CapTable(scopes=caps.scopes, ads=ads), blocks


def resolved_caps(caps: CapTable, limits: dict[str, AdLimit], cset: ConstraintSet) -> CapTable:
    """The cap table after validated directives resolved limits the code reader left open (used by the checks)."""
    return _resolve_pairs(caps, limits, cset)[0]


def execute(metrics: list[AdScopeMetrics], caps: CapTable, limits: dict[str, AdLimit], catalog: set[str],
            objective: str, budget: float, cset: ConstraintSet) -> BaselinePlan:
    binding_left = tuple(u.text for u in cset.unresolved if u.scope_id is None and u.ad_id is None)
    excluded: dict[str, str] = {}
    caps2, blocks = _resolve_pairs(caps, limits, cset)
    # Directive caps/units on pairs the deterministic reader *could* resolve tighten them (never loosen).
    for d in cset.directives:
        if d.type in ("spend_cap", "unit_capacity") and d.scope_id and d.ad_id:
            cur = caps2.ad_cap(d.scope_id, d.ad_id)
            if cur is not None and cur.status == "cap" and cur.reason != "resolved by validated directives":
                upd = {"cap_usd": min(cur.cap_usd, d.max_usd)} if d.type == "spend_cap" else \
                    {"unit_capacity": d.units if cur.unit_capacity is None else min(cur.unit_capacity, d.units)}
                caps2.ads[(d.scope_id, d.ad_id)] = cur.model_copy(update=upd)
    for m in metrics:
        key = f"{m.ad_id}|{m.scope_id}"
        reason = _gate(m, caps2, catalog, objective)
        if reason is None:
            for u in cset.unresolved:
                if u.scope_id and (u.scope_id == m.scope_id) and (u.ad_id in (None, m.ad_id)):
                    reason = f"unresolved constraint: {u.why}"
                elif u.ad_id and u.scope_id is None and u.ad_id == m.ad_id:
                    reason = f"unresolved constraint: {u.why}"
        if reason is None:
            for d in cset.directives:
                hit = (getattr(d, "scope_id", None) in (None, m.scope_id)) and (getattr(d, "ad_id", None) in (None, m.ad_id))
                if d.type == "exclude" and hit and (d.scope_id or d.ad_id):
                    reason = f"excluded by directive: {d.reason}"
                elif d.type == "min_confirmed_outcomes" and hit and (m.qualifying_outcomes or 0) < d.n:
                    reason = f"fewer than {d.n} confirmed outcomes required"
        if reason:
            excluded[key] = reason
    if binding_left:
        return BaselinePlan(budget_usd=budget, funded=(), excluded=excluded, unresolved_rules=binding_left,
                            abstained_case="binding rule(s) in the request could not be resolved")
    reserve = sum(d.amount_usd for d in cset.of("reserve_budget"))
    case_caps = [d.max_usd for d in cset.of("spend_cap") if d.scope_id is None and d.ad_id is None]
    left = whole_dollars(min([budget - reserve] + case_caps))
    scope_left = {s: whole_dollars(c.cap_usd) for s, c in caps2.scopes.items() if c.status == "cap"}
    for d in cset.of("spend_cap"):
        if d.scope_id and d.ad_id is None and d.scope_id in scope_left:
            scope_left[d.scope_id] = min(scope_left[d.scope_id], whole_dollars(d.max_usd))
    max_n = min([d.n for d in cset.of("max_funded_placements")], default=None)
    by_key = {f"{m.ad_id}|{m.scope_id}": m for m in metrics}
    candidates = sorted((m for m in metrics if f"{m.ad_id}|{m.scope_id}" not in excluded),
                        key=lambda m: _rank_key(m, objective))
    # Indivisible blocks make greedy ranking by historical rate unsafe (a cheaper rate on a small block can buy fewer
    # outcomes than a larger block). Compare the greedy plan with plans that skip block placements and keep the one
    # with the most projected qualifying outcomes (net value for net_value); ties keep the plain greedy order.
    # The same holds when the request limits how many placements may be funded: the first-ranked placement is not
    # necessarily the one that buys the most.
    block_keys = [f"{m.ad_id}|{m.scope_id}" for m in candidates
                  if (m.scope_id, m.ad_id) in blocks or max_n is not None]
    best = None
    for mask in range(1 << min(len(block_keys), 6)):
        skip = {k for i, k in enumerate(block_keys) if mask >> i & 1}
        funded, why = _greedy(candidates, caps2, blocks, left, scope_left, max_n, skip)
        score = round(sum(f.amount_usd * _yield(by_key[f"{f.ad_id}|{f.scope_id}"], objective) for f in funded), 6)
        if best is None or score > best[0] + 1e-9:
            best = (score, funded, why)
    _, funded, why = best
    excluded.update(why)
    return BaselinePlan(budget_usd=budget, funded=tuple(funded), excluded=excluded, abstained_case=None)


def _yield(m: AdScopeMetrics, objective: str) -> float:
    """Projected result per dollar from recomputed history: qualifying outcomes per dollar, or net value per dollar."""
    if not m.spend_usd:
        return 0.0
    if objective == "net_value":
        return (m.primary.value or 0.0) / m.spend_usd
    return (m.qualifying_outcomes or 0) / m.spend_usd


def _greedy(candidates, caps2: CapTable, blocks: dict, left: float, scope_left: dict, max_n, skip: set[str]):
    scope_left = dict(scope_left)
    funded: list[Funded] = []
    excluded: dict[str, str] = {}
    for m in candidates:
        key = f"{m.ad_id}|{m.scope_id}"
        if key in skip:
            excluded[key] = "not chosen: another placement buys more projected outcomes within the block or placement limit"
            continue
        if max_n is not None and len(funded) >= max_n:
            excluded[key] = f"at most {max_n} placement(s) may be funded"
            continue
        ad = caps2.ad_cap(m.scope_id, m.ad_id)
        lim = {"budget": max(left, 0), "scope_cap": scope_left[m.scope_id]}
        if ad is not None:
            lim["ad_cap" if ad.reason != "resolved by validated directives" else "directive_cap"] = \
                whole_dollars(ad.cap_usd)
            if ad.unit_capacity:
                lim["unit_capacity"] = whole_dollars(ad.unit_capacity * m.spend_usd / m.qualifying_outcomes)
        binding_cap = min(lim, key=lim.get)
        amount = lim[binding_cap]
        block = blocks.get((m.scope_id, m.ad_id))
        if block is not None:
            if block != int(block) or block > amount:
                excluded[key] = f"indivisible block ${block:g} does not fit ({binding_cap} allows ${amount})"
                continue
            amount, binding_cap = int(block), "indivisible_block"
        if amount < 1:
            excluded[key] = f"no room left ({binding_cap})"
            continue
        sources = (m.scope_id,) + (ad.limit_ids if ad is not None else ())
        funded.append(Funded(ad_id=m.ad_id, scope_id=m.scope_id, amount_usd=amount, binding_cap=binding_cap,
                             cap_sources=sources))
        left -= amount
        scope_left[m.scope_id] -= amount
    return funded, excluded
