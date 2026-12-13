"""Typed business constraints (M02-T03). The LLM proposes them from free text; ``validate.py`` checks grounding;
``optimize/executor.py`` enforces them. Directives can only tighten spending or resolve a limit that code could not
read; they can never create eligibility, raise a stated cap, or invent a number absent from the cited text.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field

DIRECTIVES_VERSION = "directives-v1"


class Cite(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_id: str  # the case ID for question text, a limit ID for limit text, ...
    quote: str  # verbatim span of that source's text that states the constraint


class _D(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    cite: Cite


class SpendCap(_D):
    type: Literal["spend_cap"]
    scope_id: str | None = None  # None = whole case
    ad_id: str | None = None
    max_usd: float = Field(ge=0)


class UnitCapacity(_D):
    type: Literal["unit_capacity"]
    scope_id: str
    ad_id: str
    units: int = Field(ge=0)  # outcomes that can still be fulfilled; converted at the confirmed cost per outcome


class IndivisibleBlock(_D):
    type: Literal["indivisible_block"]
    scope_id: str
    ad_id: str
    amount_usd: float = Field(gt=0)  # fund exactly this amount or nothing


class Exclude(_D):
    type: Literal["exclude"]
    scope_id: str | None = None
    ad_id: str | None = None
    reason: str


class MinConfirmedOutcomes(_D):
    type: Literal["min_confirmed_outcomes"]
    n: int = Field(ge=1)
    scope_id: str | None = None
    ad_id: str | None = None


class MaxFundedPlacements(_D):
    type: Literal["max_funded_placements"]
    n: int = Field(ge=0)


class ReserveBudget(_D):
    type: Literal["reserve_budget"]
    amount_usd: float = Field(ge=0)
    purpose: str


class LimitStatus(_D):
    type: Literal["limit_status"]
    limit_id: str
    status: Literal["binding", "superseded", "future", "not_a_cap"]
    superseded_by: str | None = None


class TestQuoteDirective(_D):
    __test__ = False
    type: Literal["test_quote"]
    label: str = "test"
    arms: int = Field(default=2, ge=2)
    per_arm_usd: float | None = Field(default=None, ge=0)
    total_usd: float | None = Field(default=None, ge=0)
    fixed_fees_usd: float = Field(default=0.0, ge=0)
    min_per_arm: int | None = Field(default=None, ge=1)
    available_per_arm: int | None = Field(default=None, ge=0)
    per_arm_per_day: int | None = Field(default=None, ge=1)
    review_days: int = Field(default=0, ge=0)
    start_on: date | None = None
    result_deadline: date | None = None


class Builtin(_D):
    """A binding rule the deterministic gates already enforce for every case (no new number needed)."""
    type: Literal["builtin"]
    rule: Literal["secondary_limit_met", "confirmed_outcomes_only", "eligible_scopes_only", "stated_caps_only",
                  "whole_dollars", "campaign_ads_only", "supported_first"]


Directive = Annotated[Union[Builtin, SpendCap, UnitCapacity, IndivisibleBlock, Exclude, MinConfirmedOutcomes,
                            MaxFundedPlacements, ReserveBudget, LimitStatus, TestQuoteDirective],
                      Field(discriminator="type")]

SentenceKind = Literal["binding", "analytical", "explanation", "descriptive", "counting", "test_design"]


class SentenceClass(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    index: int = Field(ge=0)  # position in the numbered question sentences
    kind: SentenceKind


class Unresolved(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    source_id: str
    text: str
    why: str
    scope_id: str | None = None  # governs only this scope/ad; None = whole case
    ad_id: str | None = None


class BindingReply(BaseModel):
    """What the model must return."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    sentences: list[SentenceClass] = []
    directives: list[dict] = []  # validated one by one (a bad item must not sink the good ones)
    unresolved: list[Unresolved] = []


class Rejected(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    item: dict
    why: str


class ConstraintSet(BaseModel):
    """Validated result. ``unresolved`` items with no scope/ad make the whole case abstain."""
    model_config = ConfigDict(extra="forbid", frozen=True)
    directives: tuple[Directive, ...] = ()
    unresolved: tuple[Unresolved, ...] = ()
    rejected: tuple[Rejected, ...] = ()
    sentences: tuple[SentenceClass, ...] = ()
    source: Literal["none", "model", "fallback"] = "none"

    def of(self, kind: str) -> list:
        return [d for d in self.directives if d.type == kind]

    @property
    def case_blocked(self) -> bool:
        return any(u.scope_id is None and u.ad_id is None for u in self.unresolved)


class StrictBindingReply(BaseModel):
    """JSON schema handed to the model for constrained decoding (validation still goes item by item)."""
    model_config = ConfigDict(extra="forbid")
    sentences: list[SentenceClass]
    directives: list[Directive]
    unresolved: list[Unresolved]


def reply_schema() -> dict:
    return StrictBindingReply.model_json_schema()
