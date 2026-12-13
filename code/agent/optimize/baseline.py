"""Conservative deterministic baseline allocator (M02-T06, ADR-008).

EXPERIMENTAL BENCHMARK, NOT THE AI AGENT. It shows what numeric rules alone can support and leaves everything else
unallocated. A placement is funded only when every check below passes; each excluded (ad, scope) records why.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict

from agent.metrics.case_metrics import AdScopeMetrics
from agent.optimize.constraints import CapTable, QuestionRule, whole_dollars

BASELINE_VERSION = "baseline-v2"


class Funded(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ad_id: str
    scope_id: str
    amount_usd: int
    binding_cap: Literal["budget", "scope_cap", "ad_cap", "unit_capacity", "directive_cap", "indivisible_block"]
    cap_sources: tuple[str, ...]


class BaselinePlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    budget_usd: float
    funded: tuple[Funded, ...]
    excluded: dict[str, str]  # "ad|scope" -> reason
    abstained_case: str | None  # reason the whole case was left unallocated, if any
    unresolved_rules: tuple[str, ...] = ()

    @property
    def allocated_usd(self) -> int:
        return sum(f.amount_usd for f in self.funded)

    @property
    def unallocated_usd(self) -> float:
        return self.budget_usd - self.allocated_usd


def _gate(m: AdScopeMetrics, caps: CapTable, catalog: set[str], objective: str) -> str | None:
    """Return the reason this (ad, scope) cannot be funded, or None."""
    sc = caps.scopes.get(m.scope_id)
    if m.eligible is not True or sc is None or sc.status == "ineligible":
        return "scope not eligible"
    if m.ad_id not in catalog:
        return "ad not in this campaign's catalogue"
    if sc.status == "closed":
        return "scope cap is 0 (closed)"
    if sc.status == "missing":
        return "scope has no stated cap (not invented)"
    if m.primary.status != "confirmed" or m.primary.value is None:
        return f"primary metric {m.primary.status}"
    if objective == "net_value" and m.primary.value <= 0:
        return "net value not positive"
    if objective == "max_confirmed_outcomes" and m.primary.value <= 0:
        return "no confirmed outcomes"
    if m.secondary.status != "confirmed":
        return f"secondary metric {m.secondary.status}"
    if m.meets_limit is not True:
        return "secondary limit not met"
    if m.pooled:
        return "several deliveries pooled; pooling validity not established"
    if any(d.outcome.needs_review or d.secondary.needs_review for d in m.deliveries):
        return "ambiguous or unrecognised report evidence needs review"
    ad = caps.ad_cap(m.scope_id, m.ad_id)
    if ad is not None and ad.status == "unresolved":
        return f"ad limit unresolved: {ad.reason}"
    if ad is not None and ad.unit_capacity and not (m.qualifying_outcomes and m.spend_usd):
        return "unit capacity cannot be converted to dollars without a confirmed cost per outcome"
    return None


def _rank_key(m: AdScopeMetrics, objective: str):
    v = m.primary.value
    if objective == "cost_per_outcome":
        return (v, m.ad_id, m.scope_id)  # lower cost first
    if objective == "net_value":
        return (-(v / m.spend_usd if m.spend_usd else 0.0), m.ad_id, m.scope_id)  # net per dollar
    return (-v, -(m.qualifying_outcomes or 0) / (m.spend_usd or 1), m.ad_id, m.scope_id)  # volume, then efficiency


def allocate(metrics: list[AdScopeMetrics], caps: CapTable, catalog: set[str], objective: str, budget: float,
             rules: list[QuestionRule], rules_resolved: bool = False) -> BaselinePlan:
    binding = tuple(r.sentence for r in rules if r.kind == "binding")
    excluded = {f"{m.ad_id}|{m.scope_id}": r for m in metrics if (r := _gate(m, caps, catalog, objective))}
    if binding and not rules_resolved:
        return BaselinePlan(budget_usd=budget, funded=(), excluded=excluded, unresolved_rules=binding,
                            abstained_case="binding rule(s) in the request could not be resolved without the agent")
    candidates = sorted((m for m in metrics if f"{m.ad_id}|{m.scope_id}" not in excluded),
                        key=lambda m: _rank_key(m, objective))
    left = whole_dollars(budget)
    scope_left = {s: whole_dollars(c.cap_usd) for s, c in caps.scopes.items() if c.status == "cap"}
    funded = []
    for m in candidates:
        ad = caps.ad_cap(m.scope_id, m.ad_id)
        limits = {"budget": left, "scope_cap": scope_left[m.scope_id]}
        if ad is not None:
            limits["ad_cap"] = whole_dollars(ad.cap_usd)
            if ad.unit_capacity:  # outcomes bought at the confirmed cost per outcome must fit the units left
                limits["unit_capacity"] = whole_dollars(ad.unit_capacity * m.spend_usd / m.qualifying_outcomes)
        binding_cap = min(limits, key=limits.get)
        amount = limits[binding_cap]
        if amount < 1:
            excluded[f"{m.ad_id}|{m.scope_id}"] = f"no room left ({binding_cap})"
            continue
        sources = (m.scope_id,) + (ad.limit_ids if ad is not None else ())
        funded.append(Funded(ad_id=m.ad_id, scope_id=m.scope_id, amount_usd=amount, binding_cap=binding_cap,
                             cap_sources=sources))
        left -= amount
        scope_left[m.scope_id] -= amount
    return BaselinePlan(budget_usd=budget, funded=tuple(funded), excluded=excluded, abstained_case=None)
