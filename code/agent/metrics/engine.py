"""Deterministic marketing metrics recomputed from counts (M02-T01, DATASET_ANALYSIS §6).

Every rate is a ratio of *sums* (weighted), never a mean of per-delivery ratios. Stored or quoted rates are
never used. Values keep full precision; rounding to 2 dp happens only when the output row is written.
A zero denominator gives ``None`` (status ``unavailable``), while a measured zero stays ``0``.
"""

from __future__ import annotations

import math
from typing import Iterable, Literal

from pydantic import BaseModel, ConfigDict

Status = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
# For a value combined from several inputs, the weakest input decides the status.
_STATUS_ORDER = ("unavailable", "pending", "partial_window", "projected", "confirmed")
UNITS = {"cost_per_outcome": "USD", "net_value": "USD", "max_confirmed_outcomes": "count"}


class Metric(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str
    value: float | None
    unit: str
    status: Status
    inputs: dict[str, float | int | None] = {}
    source_ids: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()


def combine_status(statuses: Iterable[str]) -> Status:
    statuses = list(statuses)
    if not statuses:
        return "unavailable"
    return min(statuses, key=_STATUS_ORDER.index)  # type: ignore[return-value]


# ---------------------------------------------------------------------------------------------- pure formulas
def safe_div(num: float, den: float) -> float | None:
    return None if den == 0 else num / den


def cost_per_outcome(spend: float, outcomes: int) -> float | None:
    return safe_div(spend, outcomes)


def net_value(outcomes: int, spend: float, outcome_value: float, incentive_cost: float | None = None) -> float:
    return outcomes * (outcome_value - (incentive_cost or 0.0)) - spend


def outcomes_per_100(outcomes: int, spend: float) -> float | None:
    r = safe_div(outcomes, spend)
    return None if r is None else 100 * r


def net_per_dollar(net: float, spend: float) -> float | None:
    return safe_div(net, spend)


def rate_pct(numerator: int, denominator: int) -> float | None:
    r = safe_div(numerator, denominator)
    return None if r is None else 100 * r


def pooled_rate_pct(pairs: Iterable[tuple[int, int]]) -> float | None:
    """Weighted pooled rate: 100 × Σnum / Σden."""
    pairs = list(pairs)
    return rate_pct(sum(n for n, _ in pairs), sum(d for _, d in pairs))


def meets_limit(value: float | None, operator: str, limit: float) -> bool | None:
    if value is None:
        return None
    return {"<=": value <= limit, ">=": value >= limit, "<": value < limit, ">": value > limit}[operator]


def cushion_pp(value: float, operator: str, limit: float) -> float:
    """Room left before the limit is breached, in percentage points (negative = already breached)."""
    return limit - value if operator in ("<=", "<") else value - limit


def stress_rate_pct(numerator: int, denominator: int, extra_events: int) -> float | None:
    """Rate if ``extra_events`` more bad events arrive with the denominator held fixed."""
    return rate_pct(numerator + extra_events, denominator)


def share(part: int, whole: int) -> float | None:
    return safe_div(part, whole)


def ctr_pct(clicks: int, impressions: int) -> float | None:
    return rate_pct(clicks, impressions)


def wilson_interval(successes: int, n: int, z: float = 1.96) -> tuple[float, float] | None:
    """Wilson score interval for a proportion, as fractions in [0, 1]."""
    if n == 0:
        return None
    p = successes / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return max(0.0, centre - half), min(1.0, centre + half)


# ---------------------------------------------------------------------------------------------- metric builders
def primary_metric(objective: str, spend: float, outcomes: int | None, outcome_status: str,
                   outcome_value_usd: float | None = None, incentive_cost_usd: float | None = None,
                   source_ids: tuple[str, ...] = ()) -> Metric:
    """The request's objective metric from pooled spend and pooled confirmed outcomes."""
    if objective not in UNITS:
        raise ValueError(f"Unknown objective: {objective!r}")
    inputs = {"spend_usd": spend, "qualifying_outcomes": outcomes}
    notes: list[str] = []
    status = outcome_status
    value: float | None = None
    if outcome_status == "confirmed" and outcomes is not None:
        if objective == "cost_per_outcome":
            value = cost_per_outcome(spend, outcomes)
            if value is None:
                status, notes = "unavailable", ["zero confirmed outcomes: cost per outcome is undefined"]
        elif objective == "net_value":
            if outcome_value_usd is None:
                status, notes = "unavailable", ["request gives no outcome value"]
            else:
                value = net_value(outcomes, spend, outcome_value_usd, incentive_cost_usd)
                inputs |= {"outcome_value_usd": outcome_value_usd, "incentive_cost_usd": incentive_cost_usd or 0.0}
        else:
            value = float(outcomes)
    elif outcome_status != "confirmed":
        status = outcome_status
    return Metric(name=objective, value=value, unit=UNITS[objective], status=status,  # type: ignore[arg-type]
                  inputs=inputs, source_ids=source_ids, notes=tuple(notes))


def secondary_metric(name: str, numerator: int | None, denominator: int | None, status: str, operator: str,
                     limit: float, source_ids: tuple[str, ...] = ()) -> tuple[Metric, bool | None]:
    """Secondary rate (percent) and its limit check. ``meets_limit`` is only decided for a confirmed rate."""
    value = rate_pct(numerator, denominator) if status in ("confirmed", "partial_window") and \
        numerator is not None and denominator else None
    if status in ("confirmed", "partial_window") and value is None:
        status = "unavailable"
    m = Metric(name=name, value=value, unit="percent", status=status,  # type: ignore[arg-type]
               inputs={"numerator": numerator, "denominator": denominator}, source_ids=source_ids)
    return m, (meets_limit(value, operator, limit) if status == "confirmed" else None)
