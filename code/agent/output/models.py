"""Typed output rows for ``output.csv`` (problem_statement.md › Required Output, dataset/output_json.md).

Documented fields are typed. Extra keys are allowed, because the official guide permits forecasts, uncertainty
bounds and feasibility fields, and the official samples carry ``numerator``/``denominator``. These models
never add fields on their own. Fields that are not set are omitted from the output (``exclude_unset``); fields
set to ``None`` are written as JSON ``null``.

Only *structural* rules live here. Whether a decision is right (eligibility, caps, metric values, evidence
dates) is the evaluator's job (M06-T01).
"""

from __future__ import annotations

import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

COLUMNS = ("case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale")
JSON_COLUMNS = ("allocations_json", "decision_metrics_json", "creative_recommendations_json", "comparisons_json",
                "evidence_refs_json")

MetricStatus = Literal["confirmed", "pending", "unavailable", "partial_window", "projected"]
NonEmpty = Field(min_length=1)


class _Item(BaseModel):
    model_config = ConfigDict(extra="allow", frozen=True)

    @field_validator("*", mode="after")
    @classmethod
    def _finite(cls, v):
        if isinstance(v, float) and not math.isfinite(v):
            raise ValueError("numbers must be finite")
        return v


class ScopeRef(_Item):
    model_config = ConfigDict(extra="forbid", frozen=True)
    scope_id: str = NonEmpty


class Allocation(_Item):
    ad_variant_id: str = NonEmpty
    scope: ScopeRef
    allocation_usd: float = Field(gt=0)


class MetricValue(_Item):
    name: str = NonEmpty
    value: float | None
    unit: str = NonEmpty
    status: MetricStatus

    @model_validator(mode="after")
    def _null_discipline(self):
        if self.status in ("pending", "unavailable") and self.value is not None:
            raise ValueError(f"status '{self.status}' requires value null")
        if self.status == "confirmed" and self.value is None:
            raise ValueError("status 'confirmed' requires a value (use 0 for a measured zero)")
        return self


class SecondaryMetric(MetricValue):
    operator: Literal["<=", ">=", "<", ">"]
    limit: float
    meets_limit: bool | None

    @model_validator(mode="after")
    def _limit_discipline(self):
        if self.status != "confirmed" and self.meets_limit is not None:
            raise ValueError("meets_limit must be null unless the secondary metric is confirmed")
        if self.status == "confirmed":
            if self.meets_limit is None:
                raise ValueError("a confirmed secondary metric needs meets_limit true/false")
            v, lim = self.value, self.limit
            if abs(v - lim) >= 0.005:  # at the rounding boundary either answer can be right
                expected = {"<=": v <= lim, ">=": v >= lim, "<": v < lim, ">": v > lim}[self.operator]
                if expected != self.meets_limit:
                    raise ValueError(f"meets_limit={self.meets_limit} contradicts {v} {self.operator} {lim}")
        return self


class DecisionMetric(_Item):
    ad_variant_id: str = NonEmpty
    scope: ScopeRef
    primary: MetricValue
    secondary: SecondaryMetric
    spend_usd: float | None = Field(default=None, ge=0)
    qualifying_outcomes: int | None = Field(default=None, ge=0)


class CreativeRecommendation(_Item):
    ad_variant_id: str | None  # null = a new idea with no base variant
    element: str = NonEmpty
    proposed_change: str = NonEmpty
    reference: str | None = None
    reason: str | None = None
    source_id: str | None = None


class Comparison(_Item):
    status: Literal["analyzed", "proposed"]
    comparison_id: str | None
    arms: list[str] = Field(min_length=2)
    varied: list[str] = Field(min_length=1)
    held_fixed: list[str]
    finding: str | None = None
    decision_rule: str | None = None
    estimated_cost_usd: float | None = Field(default=None, ge=0)
    available_for_test_usd: float | None = None
    fits_budget: bool | None = None
    fits_deadline: bool | None = None

    @model_validator(mode="after")
    def _by_status(self):
        if self.status == "analyzed" and (not self.comparison_id or not self.finding):
            raise ValueError("an analyzed comparison needs its recorded comparison_id and a finding")
        if self.status == "proposed" and (self.comparison_id is not None or not self.decision_rule):
            raise ValueError("a proposed comparison needs comparison_id null and a decision_rule")
        return self


class EvidenceRef(_Item):
    source_id: str = NonEmpty
    detail: str = NonEmpty


class PlanRow(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    case_id: str = NonEmpty
    allocations: list[Allocation]
    unallocated_budget_usd: float = Field(ge=0)
    decision_metrics: list[DecisionMetric]
    creative_recommendations: list[CreativeRecommendation]
    comparisons: list[Comparison]
    evidence_refs: list[EvidenceRef]
    rationale: str = NonEmpty

    @model_validator(mode="after")
    def _row_rules(self):
        if not math.isfinite(self.unallocated_budget_usd):
            raise ValueError("unallocated_budget_usd must be finite")
        pairs = [(a.ad_variant_id, a.scope.scope_id) for a in self.allocations]
        if len(pairs) != len(set(pairs)):
            raise ValueError("duplicate (ad_variant_id, scope_id) allocation")
        cited = {e.source_id for e in self.evidence_refs}
        missing = sorted({c.source_id for c in self.creative_recommendations if c.source_id} - cited)
        if missing:
            raise ValueError(f"creative source_id not cited in evidence_refs_json: {missing}")
        return self

    @property
    def allocated_usd(self) -> float:
        return sum(a.allocation_usd for a in self.allocations)
