"""Typed, immutable rows for every input (schemas: docs/DATASET_ANALYSIS.md §2–§3).

Every evidence row exposes ``source_id``, the dataset identifier cited in ``evidence_refs_json``. Values are
kept exactly as stored. NULL stays ``None`` (never 0), so pending and measured-zero remain distinguishable.
"""

from __future__ import annotations

from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict

ReportStatus = Literal["pending", "reported"]


class _Row(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Request(_Row):
    case_id: str
    campaign_id: str
    question: str
    as_of: date
    decision_deadline: date
    budget_usd: float
    objective: str
    success_event: str
    outcome_value_usd: float | None
    incentive_cost_usd: float | None
    secondary_metric: str
    secondary_operator: Literal["<=", ">="]
    secondary_limit_pct: float
    split: Literal["scored", "sample"]

    @property
    def source_id(self) -> str:
        return self.case_id


class Brief(_Row):
    campaign_id: str
    title: str
    text: str
    path: str

    @property
    def source_id(self) -> str:
        return self.campaign_id


class Ad(_Row):
    ad_id: str
    campaign_id: str  # for peer ads: the client campaign they are benchmarked against
    ad_copy: str | None
    cta: str | None
    media_paths: tuple[str, ...]  # media_path may hold several newline-separated paths
    ad_source: Literal["campaign", "peer"]
    brand: str

    @property
    def source_id(self) -> str:
        return self.ad_id


class Scope(_Row):
    scope_id: str
    case_id: str | None  # None => peer scope
    country: str
    region: str | None
    audience: str
    platform: str
    channel: str
    device: str | None
    os: str | None
    language: str | None
    age_band: str | None
    eligible: bool | None  # None for peer scopes
    max_spend_usd: float | None  # None is NOT "unlimited": meaning unresolved (OQ-3)

    @property
    def source_id(self) -> str:
        return self.scope_id


class Delivery(_Row):
    delivery_id: str
    scope_id: str
    delivery_date: date
    impressions: int
    clicks: int
    interactions: int | None
    video_starts: int | None
    spend_usd: float
    ad_id: str

    @property
    def source_id(self) -> str:
        return self.delivery_id


class OutcomeReport(_Row):
    report_id: str
    delivery_id: str
    event: str
    stage: Literal["funnel", "outcome"]
    count: int | None
    reported_on: date
    settles_on: date | None
    measurement_definition: str | None

    @property
    def source_id(self) -> str:
        return self.report_id

    @property
    def status(self) -> ReportStatus:
        """Snapshot state only. Whether a reported value is final/usable is decided in M02-T02."""
        return "pending" if self.count is None else "reported"


class SecondaryReport(_Row):
    report_id: str
    delivery_id: str
    metric: str
    numerator: int | None
    denominator: int
    window_days: int
    reported_on: date
    settles_on: date | None

    @property
    def source_id(self) -> str:
        return self.report_id

    @property
    def status(self) -> ReportStatus:
        return "pending" if self.numerator is None else "reported"


class AdLimit(_Row):
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend_usd: float | None
    remaining_capacity: int | None
    effective_on: date
    reported_on: date
    reason: str

    @property
    def source_id(self) -> str:
        return self.limit_id


class AbTestRow(_Row):
    comparison_id: str
    arm_id: str
    delivery_id: str
    assignment_method: str
    changed_element: str
    held_fixed: str
    reported_on: date

    @property
    def source_id(self) -> str:
        return self.comparison_id


class VideoSegment(_Row):
    segment_report_id: str
    delivery_id: str
    segment_start_ms: int
    segment_end_ms: int
    playbacks_at_start: int
    playbacks_at_end: int
    cta_clicks: int | None
    reported_on: date

    @property
    def source_id(self) -> str:
        return self.segment_report_id
