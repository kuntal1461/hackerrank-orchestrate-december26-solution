"""Completed A/B comparisons (M02-T05): per-arm readouts at ``as_of`` with explicit pooling validity.

Code computes arm totals and flags; it does not write findings. Pooling verdicts come from delivery-level wording
about *how subjects were assigned* (a refill / supplemental / retry delivery under the treatment label, an unlinked
or out-of-roster population) - a semantic vocabulary, not case lookups. Anything not recognised on a multi-delivery
arm is ``review``: it never enters the arm totals, and the agent must judge it.
"""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Literal

from pydantic import BaseModel, ConfigDict

from agent.data.asof import AsOfView
from agent.metrics.case_metrics import AdScopeMetrics, DeliveryMetrics
from agent.metrics.engine import Metric, combine_status, primary_metric, secondary_metric

AB_RULES_VERSION = "ab-v1"

Pooling = Literal["include", "exclude", "review"]

# A delivery that is not part of the randomized assignment (it carries its own label in the dataset).
_EXCLUDE_DELIVERY = re.compile(
    r"\b(refill|supplemental|supplementary|retry|replacement|backfill|top-up|make-up)\s+(delivery|batch|block)\b"
    r"[^.]*\b(under|outside|separate)|\brecorded separately from the main panel\b"
    r"|\boutside (of )?the (assignment )?roster\b|\bnot (part of )?the randomi[sz]ed\b", re.I)
# Arm-level notes that make pooling *every* delivery invalid unless the extra one is identified above.
_CONTAMINATION = re.compile(
    r"\bnever used the [\w\s-]*roster\b|\bunlinked roster\b|\bcannot be joined\b|\bcannot clear\b|\boverlap\b"
    r"|\brepeat (shoppers|users|customers)\b|\baudience expansion\b|\breplenished\b|\bnot deduplicated\b", re.I)
# Notes that positively establish one valid assignment across deliveries.
_POOL_OK = re.compile(
    r"\bone eligible assignment per subject\b|\bdisjoint subjects\b|\bpassed deduplication\b"
    r"|\bsame (assignment )?roster\b[^.]*\bdisjoint\b", re.I)
_OPEN = re.compile(r"\b(still open|pending|in progress|not yet (reconciled|verified))\b", re.I)
_RANDOM = re.compile(r"\brandom(ly|ized|ised)?\b|\bat random\b|\brandomized share\b", re.I)
# Several elements changed at once (no single-element credit). Absence is NOT proof of isolation.
_MULTI = re.compile(r"\bin both\b|\bboth [\w\s-]+ and\b|\b(as well as|along with|together with)\b"
                    r"|\band (also )?(the )?(headline|copy|cta|offer|image|video|price|caption|flavou?r)\b", re.I)


class DeliveryVerdict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    delivery_id: str
    pooling: Pooling
    reason: str


class ArmReadout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    arm_id: str
    ad_ids: tuple[str, ...]
    scope_ids: tuple[str, ...]
    deliveries: tuple[DeliveryVerdict, ...]
    spend_usd: float  # included deliveries only
    qualifying_outcomes: int | None
    primary: Metric
    secondary: Metric
    meets_limit: bool | None
    pending: bool
    randomized: bool | None
    changed_element: str
    held_fixed: str
    source_ids: tuple[str, ...]
    all_delivery_spend_usd: float  # if every delivery were pooled (used to detect invalid pooling downstream)
    all_delivery_primary_value: float | None


class ComparisonReadout(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    comparison_id: str
    arms: tuple[ArmReadout, ...]
    complete: bool  # every recorded arm is visible with at least one included delivery
    analyzable: bool  # complete and every arm has a confirmed primary result
    multi_element: bool | None  # True: several elements changed; None: isolation needs judgement
    needs_review: tuple[str, ...]
    notes: tuple[str, ...]


def _verdicts(rows) -> list[DeliveryVerdict]:
    if len(rows) == 1:
        r = rows[0]
        if _EXCLUDE_DELIVERY.search(r.assignment_method):
            return [DeliveryVerdict(delivery_id=r.delivery_id, pooling="exclude", reason="not randomized assignment")]
        return [DeliveryVerdict(delivery_id=r.delivery_id, pooling="include", reason="single delivery")]
    out = []
    flagged = [r for r in rows if _EXCLUDE_DELIVERY.search(r.assignment_method)]
    for r in rows:
        text = r.assignment_method
        if r in flagged:
            out.append(DeliveryVerdict(delivery_id=r.delivery_id, pooling="exclude",
                                       reason="delivery outside the randomized assignment (refill/out-of-roster)"))
        elif _OPEN.search(text):
            out.append(DeliveryVerdict(delivery_id=r.delivery_id, pooling="review", reason="assignment check open"))
        elif _CONTAMINATION.search(text) and not flagged:
            out.append(DeliveryVerdict(delivery_id=r.delivery_id, pooling="review",
                                       reason="assignment problem noted but the affected delivery is not identified"))
        elif _POOL_OK.search(text) or flagged or _RANDOM.search(text):
            out.append(DeliveryVerdict(delivery_id=r.delivery_id, pooling="include",
                                       reason="same randomized assignment" if not flagged else
                                       "original randomized delivery; the extra delivery is excluded"))
        else:
            out.append(DeliveryVerdict(delivery_id=r.delivery_id, pooling="review",
                                       reason="pooling validity not stated"))
    return out


def _aggregate(view: AsOfView, dms: list[DeliveryMetrics]) -> tuple[float, int | None, Metric, Metric, bool | None]:
    req = view.request
    spend = sum(d.spend_usd for d in dms)
    o_status = combine_status(d.outcome.status for d in dms) if dms else "unavailable"
    outcomes = sum(d.outcome.count for d in dms) if dms and o_status == "confirmed" else None
    o_ids = tuple(d.delivery_id for d in dms) + tuple(i for d in dms for i in d.outcome.used_source_ids)
    primary = primary_metric(req.objective, spend, outcomes, o_status, req.outcome_value_usd,
                             req.incentive_cost_usd, o_ids)
    s_status = combine_status(d.secondary.status for d in dms) if dms else "unavailable"
    ok = s_status in ("confirmed", "partial_window")
    num = sum(d.secondary.count for d in dms) if ok else None
    den = sum(d.secondary.denominator or 0 for d in dms) if ok else None
    s_ids = tuple(i for d in dms for i in d.secondary.used_source_ids)
    secondary, meets = secondary_metric(req.secondary_metric, num, den, s_status, req.secondary_operator,
                                        req.secondary_limit_pct, s_ids)
    return spend, outcomes, primary, secondary, meets


def analyze_comparisons(view: AsOfView, metrics: list[AdScopeMetrics]) -> list[ComparisonReadout]:
    by_delivery = {d.delivery_id: d for m in metrics for d in m.deliveries}
    groups: dict[str, dict[str, list]] = defaultdict(lambda: defaultdict(list))
    for r in view.ab_tests:
        groups[r.comparison_id][r.arm_id].append(r)
    out = []
    for cid in sorted(groups):
        arms, review, notes = [], [], []
        for arm_id in sorted(groups[cid]):
            rows = sorted(groups[cid][arm_id], key=lambda r: r.delivery_id)
            verdicts = _verdicts(rows)
            inc = [by_delivery[v.delivery_id] for v in verdicts if v.pooling == "include" and v.delivery_id in by_delivery]
            alld = [by_delivery[r.delivery_id] for r in rows if r.delivery_id in by_delivery]
            missing = [r.delivery_id for r in rows if r.delivery_id not in by_delivery]
            if missing:
                notes.append(f"{arm_id}: deliveries {missing} not visible for this case")
            review += [f"{arm_id}/{v.delivery_id}: {v.reason}" for v in verdicts if v.pooling == "review"]
            spend, outcomes, primary, secondary, meets = _aggregate(view, inc)
            all_spend, _, all_primary, _, _ = _aggregate(view, alld)
            arms.append(ArmReadout(
                arm_id=arm_id, ad_ids=tuple(sorted({d.ad_id for d in alld})),
                scope_ids=tuple(sorted({d.scope_id for d in alld})), deliveries=tuple(verdicts), spend_usd=spend,
                qualifying_outcomes=outcomes, primary=primary, secondary=secondary, meets_limit=meets,
                pending=primary.status == "pending" or secondary.status == "pending",
                randomized=True if any(_RANDOM.search(r.assignment_method) for r in rows) else None,
                changed_element=rows[0].changed_element, held_fixed=rows[0].held_fixed,
                source_ids=tuple(dict.fromkeys((cid,) + primary.source_ids + secondary.source_ids)),
                all_delivery_spend_usd=all_spend, all_delivery_primary_value=all_primary.value))
        complete = len(arms) >= 2 and all(a.spend_usd > 0 or a.qualifying_outcomes is not None for a in arms) \
            and all(any(v.pooling == "include" for v in a.deliveries) for a in arms)
        texts = " ".join(a.changed_element for a in arms)
        out.append(ComparisonReadout(
            comparison_id=cid, arms=tuple(arms), complete=complete,
            analyzable=complete and all(a.primary.status == "confirmed" for a in arms),
            multi_element=True if _MULTI.search(texts) else None, needs_review=tuple(review), notes=tuple(notes)))
    return out
