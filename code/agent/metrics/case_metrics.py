"""Per-delivery and per-(ad, scope) metrics for one case, built only from its ``AsOfView``.

Pooling several deliveries of the same (ad, scope) uses Σspend/Σoutcomes and Σnum/Σden. The pool is flagged,
because whether pooling is valid for an A/B arm (refills, roster) is judged in M02-T05 and by the agent.
"""

from __future__ import annotations

from collections import defaultdict

from pydantic import BaseModel, ConfigDict

from agent.data.asof import AsOfView
from agent.data.maturity import ResolvedReport, resolve_outcome, resolve_secondary
from agent.metrics.engine import Metric, combine_status, primary_metric, secondary_metric
from agent.output.models import DecisionMetric, MetricValue, ScopeRef, SecondaryMetric


class DeliveryMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    delivery_id: str
    ad_id: str
    scope_id: str
    spend_usd: float
    impressions: int
    clicks: int
    outcome: ResolvedReport
    secondary: ResolvedReport


class AdScopeMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    ad_id: str
    scope_id: str
    eligible: bool | None
    deliveries: tuple[DeliveryMetrics, ...]
    pooled: bool
    spend_usd: float
    qualifying_outcomes: int | None  # Σ confirmed outcomes, None unless every delivery is confirmed
    primary: Metric
    secondary: Metric
    meets_limit: bool | None
    source_ids: tuple[str, ...]  # records the values rest on
    excluded_source_ids: tuple[str, ...]  # superseded / provisional snapshots, never counted
    warnings: tuple[str, ...] = ()


def compute_case_metrics(view: AsOfView) -> list[AdScopeMetrics]:
    req = view.request
    scopes = {s.scope_id: s for s in view.scopes}
    per_pair: dict[tuple[str, str], list[DeliveryMetrics]] = defaultdict(list)
    for d in view.deliveries:
        per_pair[(d.ad_id, d.scope_id)].append(DeliveryMetrics(
            delivery_id=d.delivery_id, ad_id=d.ad_id, scope_id=d.scope_id, spend_usd=d.spend_usd,
            impressions=d.impressions, clicks=d.clicks,
            outcome=resolve_outcome(view.outcome_reports, d.delivery_id, req.success_event, req.as_of,
                                    req.decision_deadline),
            secondary=resolve_secondary(view.secondary_reports, d.delivery_id, req.secondary_metric, req.as_of,
                                        d.delivery_date, req.decision_deadline)))
    out = []
    for (ad, scope), dms in sorted(per_pair.items()):
        out.append(_pair_metrics(view, ad, scope, scopes[scope].eligible if scope in scopes else None, dms))
    return out


def _pair_metrics(view: AsOfView, ad: str, scope: str, eligible: bool | None,
                  dms: list[DeliveryMetrics]) -> AdScopeMetrics:
    req = view.request
    spend = sum(d.spend_usd for d in dms)
    o_status = combine_status(d.outcome.status for d in dms)
    outcomes = sum(d.outcome.count for d in dms) if o_status == "confirmed" else None
    delivery_ids = tuple(d.delivery_id for d in dms)
    o_ids = delivery_ids + tuple(i for d in dms for i in d.outcome.used_source_ids)
    primary = primary_metric(req.objective, spend, outcomes, o_status, req.outcome_value_usd,
                             req.incentive_cost_usd, o_ids)
    s_status = combine_status(d.secondary.status for d in dms)
    num = sum(d.secondary.count for d in dms) if s_status in ("confirmed", "partial_window") else None
    den = sum(d.secondary.denominator or 0 for d in dms) if s_status in ("confirmed", "partial_window") else None
    s_ids = tuple(i for d in dms for i in d.secondary.used_source_ids)
    secondary, meets = secondary_metric(req.secondary_metric, num, den, s_status, req.secondary_operator,
                                        req.secondary_limit_pct, s_ids)
    warnings = tuple(w for d in dms for w in d.outcome.warnings + d.secondary.warnings)
    if len(dms) > 1:
        warnings += (f"{len(dms)} deliveries pooled for ({ad}, {scope}); check pooling validity",)
    return AdScopeMetrics(
        ad_id=ad, scope_id=scope, eligible=eligible, deliveries=tuple(dms), pooled=len(dms) > 1, spend_usd=spend,
        qualifying_outcomes=outcomes, primary=primary, secondary=secondary, meets_limit=meets,
        source_ids=tuple(dict.fromkeys(o_ids + s_ids)),
        excluded_source_ids=tuple(i for d in dms for i in d.outcome.excluded_source_ids
                                  + d.secondary.excluded_source_ids),
        warnings=warnings)


def to_decision_metric(m: AdScopeMetrics, operator: str, limit: float) -> DecisionMetric:
    """Convert to the output item. ``qualifying_outcomes`` is included only when confirmed."""
    extra = {"qualifying_outcomes": m.qualifying_outcomes} if m.qualifying_outcomes is not None else {}
    return DecisionMetric(
        ad_variant_id=m.ad_id, scope=ScopeRef(scope_id=m.scope_id), spend_usd=m.spend_usd, **extra,
        primary=MetricValue(name=m.primary.name, value=m.primary.value, unit=m.primary.unit, status=m.primary.status),
        secondary=SecondaryMetric(name=m.secondary.name, value=m.secondary.value, unit=m.secondary.unit,
                                  status=m.secondary.status, operator=operator, limit=limit,
                                  meets_limit=m.meets_limit))
