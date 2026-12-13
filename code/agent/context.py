"""Deterministic, compact case context for prompts (M02-T04). Sorted and stable (prompt-cache friendly); only the
as_of view and code-computed numbers. Free text that can bind spending (question, limit reasons) is kept whole.
"""

from __future__ import annotations

from agent.constraints.validate import split_sentences
from agent.data.asof import AsOfView
from agent.experiments.ab import ComparisonReadout
from agent.metrics.case_metrics import AdScopeMetrics
from agent.optimize.constraints import CapTable, classify_limit_reason

CONTEXT_VERSION = "context-v1"


def _v(x) -> str:
    if x is None:
        return "-"
    return f"{x:.2f}".rstrip("0").rstrip(".") if isinstance(x, float) else str(x)


def _clip(s: str | None, n: int) -> str:
    s = " ".join((s or "").split())
    return s if len(s) <= n else s[: n - 1] + "…"


def render_context(view: AsOfView, metrics: list[AdScopeMetrics], caps: CapTable,
                   readouts: list[ComparisonReadout] | None = None) -> str:
    r = view.request
    out = [f"CASE {r.case_id} | as_of {r.as_of} | decision deadline {r.decision_deadline} | budget ${_v(r.budget_usd)}"
           f" | objective {r.objective} | success_event {r.success_event} | secondary {r.secondary_metric} "
           f"{r.secondary_operator} {_v(r.secondary_limit_pct)}%"
           + (f" | outcome value ${_v(r.outcome_value_usd)}" if r.outcome_value_usd is not None else "")
           + (f" | incentive ${_v(r.incentive_cost_usd)}" if r.incentive_cost_usd is not None else ""),
           f"QUESTION SENTENCES (cite source_id {r.case_id}):"]
    out += [f"[{i}] {s}" for i, s in enumerate(split_sentences(r.question))]
    out.append("SCOPES: id | where/audience | channel | eligible | scope cap")
    for s in sorted(view.scopes, key=lambda x: x.scope_id):
        out.append(f"- {s.scope_id} | {s.region or s.country}; {_clip(s.audience, 60)} | {s.platform}/{s.channel} | "
                   f"{'eligible' if s.eligible else 'NOT eligible'} | {caps.scopes[s.scope_id].status}"
                   f"{' $' + _v(s.max_spend_usd) if s.max_spend_usd is not None else ''}")
    out.append("CAMPAIGN ADS: id | copy | CTA | media files")
    for a in sorted((a for a in view.ads.values() if a.campaign_id == r.campaign_id and a.ad_source == "campaign"),
                    key=lambda x: x.ad_id):
        out.append(f"- {a.ad_id} | {_clip(a.ad_copy, 110)} | {a.cta or '-'} | {len(a.media_paths)}")
    out.append("PLACEMENT RESULTS (code-computed at as_of): ad@scope | spend | confirmed outcomes | primary | "
               "secondary | meets limit | flags")
    for m in metrics:
        flags = [f for f, on in (("pooled", m.pooled), ("needs_review", any(
            d.outcome.needs_review or d.secondary.needs_review for d in m.deliveries))) if on]
        out.append(f"- {m.ad_id}@{m.scope_id} | ${_v(m.spend_usd)} | {_v(m.qualifying_outcomes)} | "
                   f"{m.primary.status} {_v(m.primary.value)} | {m.secondary.status} {_v(m.secondary.value)}% | "
                   f"{_v(m.meets_limit)} | {','.join(flags) or '-'} | sources {','.join(m.source_ids[:6])}")
    lims = sorted(view.ad_limits, key=lambda x: (x.scope_id, x.ad_id, x.effective_on, x.limit_id))
    out.append("AD LIMITS IN FORCE: id | ad@scope | max spend | remaining units | effective | code reading | reason")
    for lim in lims:
        out.append(f"- {lim.limit_id} | {lim.ad_id}@{lim.scope_id} | ${_v(lim.max_spend_usd)} | "
                   f"{_v(lim.remaining_capacity)} | {lim.effective_on} | {classify_limit_reason(lim.reason)} | "
                   f"{' '.join(lim.reason.split())}")
    if view.scheduled_ad_limits:
        out.append("AD LIMITS SCHEDULED (not in force at as_of):")
        for lim in sorted(view.scheduled_ad_limits, key=lambda x: (x.effective_on, x.limit_id)):
            out.append(f"- {lim.limit_id} | {lim.ad_id}@{lim.scope_id} | ${_v(lim.max_spend_usd)} | effective "
                       f"{lim.effective_on} | {' '.join(lim.reason.split())}")
    for c in readouts or []:
        out.append(f"COMPARISON {c.comparison_id} | analyzable {c.analyzable} | multi-element hint "
                   f"{_v(c.multi_element)}" + (f" | review: {'; '.join(c.needs_review)}" if c.needs_review else ""))
        for a in c.arms:
            dv = ", ".join(f"{d.delivery_id}:{d.pooling}" for d in a.deliveries)
            out.append(f"  {a.arm_id} [{dv}] | ${_v(a.spend_usd)} | {_v(a.qualifying_outcomes)} | {a.primary.status} "
                       f"{_v(a.primary.value)} | {a.secondary.status} {_v(a.secondary.value)}% meets {_v(a.meets_limit)}"
                       f" | changed: {_clip(a.changed_element, 160)} | fixed: {_clip(a.held_fixed, 140)}")
    if view.hidden:
        out.append(f"WITHHELD (after as_of, never usable): {dict(sorted(view.hidden.items()))}")
    return "\n".join(out)
