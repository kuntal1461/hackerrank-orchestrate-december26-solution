"""Conservative reading of spending limits and question rules for the deterministic baseline (M02-T06).

This is a *semantic vocabulary* (kinds of constraint language), not a lookup of known cases. It only decides
what a deterministic step may safely do without understanding the text. Anything it does not positively recognise
is ``unresolved``, and the baseline abstains (leaves the money unallocated). Binding these texts into directives
is the model's job (M02-T03 / M03).
"""

from __future__ import annotations

import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict

from agent.data.asof import AsOfView
from agent.data.models import AdLimit

CONSTRAINT_RULES_VERSION = "constraints-v2"

LimitKind = Literal["cap", "provisional", "future", "conditional", "unresolved"]

_LIMIT_RULES: tuple[tuple[LimitKind, re.Pattern[str]], ...] = tuple((k, re.compile(p, re.I)) for k, p in (
    # Terms that change what a number means or attach conditions: not a plain dollar ceiling.
    ("conditional", r"\bindivisible\b|\bno partial\b|all[- ]or[- ]nothing|\bper arm\b|\bsetup (fee|charge)\b"
                    r"|\bfinance terms\b|\bcontribution\b|\bper (qualifying )?order\b|\bbackup\b|\bexcluded\b"
                    r"|\bmust\b|\bonly (the|cleared|if|when)\b|\btest slot\b|\bclearance\b[^.]*\bbegins\b"
                    r"|\bnames the other\b|\brender\b|\bcrop\b|\bartwork\b|\bminimum\b|\bat least\b"),
    # Applies to a later window, release or booking: not binding today.
    ("future", r"\bnext (allocation|release|cycle|flight|booking|window|placement)\b|\bnot approved for the current\b"
               r"|\bafter the (current|next)\b|\bnext-cycle\b"),
    # An earlier or provisional version that a signed/updated one replaces.
    ("provisional", r"\bprovisional\b|\bpreliminary\b|\bearlier\b|\bsupersed(ed|es)\b|\bbefore (the )?review\b"),
    # A current approved dollar ceiling.
    ("cap", r"\b(clearance|approval|approved|ceiling|cleared|supports only|spend limit|budget cap|can support)\b"
            r"|\bup to \$|\$\s?\d[\d,.]* of (additional |extra )?spend\b"),
))


def classify_limit_reason(reason: str) -> LimitKind:
    """Kind of limit language. Unit capacities (``remaining_capacity``) are handled separately in the cap table."""
    for kind, pat in _LIMIT_RULES:
        if pat.search(reason or ""):
            return kind
    return "unresolved"


class AdCap(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    scope_id: str
    ad_id: str
    status: Literal["cap", "unresolved"]
    cap_usd: float | None
    limit_ids: tuple[str, ...]  # the limit(s) the cap rests on
    unit_capacity: int | None = None  # remaining fulfilment units: outcomes bought must fit (amount <= units x CPO)
    ignored: tuple[tuple[str, str], ...] = ()  # (limit_id, kind) not binding today
    reason: str = ""


class ScopeCap(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    scope_id: str
    status: Literal["cap", "closed", "missing", "ineligible"]
    cap_usd: float | None


class CapTable(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    scopes: dict[str, ScopeCap]
    ads: dict[tuple[str, str], AdCap]  # only (scope, ad) pairs that have in-force limits

    def ad_cap(self, scope_id: str, ad_id: str) -> AdCap | None:
        return self.ads.get((scope_id, ad_id))


def _resolve_pair(scope_id: str, ad_id: str, limits: list[AdLimit]) -> AdCap:
    kinds = {lim.limit_id: classify_limit_reason(lim.reason) for lim in limits}
    blocking = [i for i, k in kinds.items() if k in ("conditional", "unresolved")]
    ignored = tuple((i, k) for i, k in kinds.items() if k in ("provisional", "future"))
    if blocking:
        return AdCap(scope_id=scope_id, ad_id=ad_id, status="unresolved", cap_usd=None, limit_ids=tuple(blocking),
                     ignored=ignored, reason="binding limit text needs interpretation")
    caps = [lim for lim in limits if kinds[lim.limit_id] == "cap" and lim.max_spend_usd is not None]
    if not caps:
        return AdCap(scope_id=scope_id, ad_id=ad_id, status="unresolved", cap_usd=None, limit_ids=(),
                     ignored=ignored, reason="only provisional/future limits are in force")
    latest = max(c.effective_on for c in caps)
    current = [c for c in caps if c.effective_on == latest]
    cap = min(c.max_spend_usd for c in current)  # same-day versions disagree: the lower one is the safe reading
    note = "" if len({c.max_spend_usd for c in current}) == 1 else "same-day limits disagree; lower cap used"
    units = [c.remaining_capacity for c in current if c.remaining_capacity is not None]
    unit_capacity = min(units) if units else None
    if unit_capacity == 0:
        cap, note = 0.0, (note + "; " if note else "") + "no remaining fulfilment capacity"
    return AdCap(scope_id=scope_id, ad_id=ad_id, status="cap", cap_usd=cap,
                 limit_ids=tuple(c.limit_id for c in current), unit_capacity=unit_capacity, ignored=ignored,
                 reason=note)


def resolve_caps(view: AsOfView) -> CapTable:
    scopes = {}
    for s in view.scopes:
        if s.eligible is not True:
            scopes[s.scope_id] = ScopeCap(scope_id=s.scope_id, status="ineligible", cap_usd=None)
        elif s.max_spend_usd is None:
            scopes[s.scope_id] = ScopeCap(scope_id=s.scope_id, status="missing", cap_usd=None)  # OQ-3: no invention
        elif s.max_spend_usd <= 0:
            scopes[s.scope_id] = ScopeCap(scope_id=s.scope_id, status="closed", cap_usd=0.0)
        else:
            scopes[s.scope_id] = ScopeCap(scope_id=s.scope_id, status="cap", cap_usd=s.max_spend_usd)
    pairs: dict[tuple[str, str], list[AdLimit]] = {}
    for lim in view.ad_limits:  # in force at as_of; scheduled limits are not binding today
        pairs.setdefault((lim.scope_id, lim.ad_id), []).append(lim)
    return CapTable(scopes=scopes, ads={k: _resolve_pair(k[0], k[1], v) for k, v in pairs.items()})


def whole_dollars(x: float) -> int:
    return int(math.floor(x + 1e-9))


# ------------------------------------------------------------------ question rules
RuleKind = Literal["counting", "test_design", "binding", "informational"]

_COUNTING = re.compile(r"\b(count|counts|counted|credit|divide)\b", re.I)
_TEST = re.compile(r"\b(recommend|propose|suggest|design|draft|sketch|plan)\b[^.]*\b(test|comparison|experiment)\b"
                   r"|\bcomparison requires\b|\bper[- ]arm\b", re.I)
_BINDING = re.compile(r"\b(require|requires|required|must|only if|spend only|at least|minimum|no more than|do not"
                      r"|don't|never|unless|only one|cannot|can't|not approved|no alternate|at or below|at or above"
                      r"|before spending|before funding)\b", re.I)


class QuestionRule(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: RuleKind
    sentence: str


def detect_question_rules(question: str) -> list[QuestionRule]:
    """Sort the question's sentences by what they mean for spending. Only ``binding`` ones constrain it."""
    out = []
    for s in (x.strip() for x in re.split(r"(?<=[.?!])\s+", question or "") if x.strip()):
        if _COUNTING.search(s) and not re.search(r"\bbefore (funding|spending)\b", s, re.I):
            kind: RuleKind = "counting"
        elif _TEST.search(s):
            kind = "test_design"
        elif _BINDING.search(s):
            kind = "binding"
        else:
            kind = "informational"
        out.append(QuestionRule(kind=kind, sentence=s))
    return out
