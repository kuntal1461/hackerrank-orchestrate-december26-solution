"""Proposed-test arithmetic (M02-T05). The LLM extracts a quote (as a validated ``test_quote`` directive); code does
the money and calendar arithmetic. A proposed test never changes today's allocation or ``unallocated_budget_usd``.
"""

from __future__ import annotations

import math
from datetime import date, timedelta

from pydantic import BaseModel, ConfigDict, Field, model_validator


class TestQuote(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    __test__ = False  # not a pytest test class
    arms: int = Field(default=2, ge=2)
    per_arm_usd: float | None = Field(default=None, ge=0)  # media per arm
    total_usd: float | None = Field(default=None, ge=0)  # a quoted all-in media price instead of per arm
    fixed_fees_usd: float = Field(default=0.0, ge=0)  # one-off setup / readout fees
    min_per_arm: int | None = Field(default=None, ge=1)  # required sample per arm
    available_per_arm: int | None = Field(default=None, ge=0)  # total supply per arm
    per_arm_per_day: int | None = Field(default=None, ge=1)  # assignment / delivery rate
    review_days: int = Field(default=0, ge=0)  # full days after delivery before results settle
    start_on: date | None = None  # day zero
    result_deadline: date | None = None  # only when the request gives one for the test result

    @model_validator(mode="after")
    def _price(self):
        if (self.per_arm_usd is None) == (self.total_usd is None):
            raise ValueError("give exactly one of per_arm_usd or total_usd")
        return self


class TestEstimate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    estimated_cost_usd: float
    available_for_test_usd: float
    fits_budget: bool
    affordable_per_arm_usd: float  # media each arm could get from the balance after fixed fees
    shortfall_per_arm_usd: float | None  # vs the per-arm minimum (None when priced in total)
    sample_feasible: bool | None  # supply covers the required sample
    delivery_days: int | None
    result_on: date | None
    fits_deadline: bool | None  # only when the quote carries a result deadline


def estimate_test(q: TestQuote, budget_usd: float, allocated_usd: float) -> TestEstimate:
    cost = (q.per_arm_usd * q.arms if q.per_arm_usd is not None else q.total_usd) + q.fixed_fees_usd
    available = round(budget_usd - allocated_usd, 2)
    affordable = max(0.0, (available - q.fixed_fees_usd) / q.arms)
    shortfall = round(max(0.0, q.per_arm_usd - affordable), 2) if q.per_arm_usd is not None else None
    feasible = None if q.min_per_arm is None or q.available_per_arm is None else q.available_per_arm >= q.min_per_arm
    days = math.ceil(q.min_per_arm / q.per_arm_per_day) if q.min_per_arm and q.per_arm_per_day else None
    result = q.start_on + timedelta(days=days + q.review_days) if q.start_on and days is not None else None
    fits_deadline = None
    if q.result_deadline is not None:
        fits_deadline = bool(result is not None and result <= q.result_deadline and feasible is not False)
    return TestEstimate(estimated_cost_usd=round(cost, 2), available_for_test_usd=available,
                        fits_budget=cost <= available + 1e-9, affordable_per_arm_usd=round(affordable, 2),
                        shortfall_per_arm_usd=shortfall, sample_feasible=feasible, delivery_days=days,
                        result_on=result, fits_deadline=fits_deadline)
