"""Grounding validation of model-proposed directives (M02-T03). Code never trusts a directive it cannot check.

Accepted only if: the schema parses; the cited source is visible for this case; the quote is verbatim in it; every
number the directive uses appears in the quote; scope/ad/limit IDs belong to the case and match the cited limit;
loosening a limit is supported by the record. Anything binding that is not covered by an accepted directive
becomes ``unresolved`` - the executor then spends nothing on what it governs.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import TypeAdapter, ValidationError

from agent.constraints.directives import (BindingReply, ConstraintSet, Directive, Rejected, SentenceClass,
                                          Unresolved)
from agent.data.asof import AsOfView
from agent.evidence.ledger import EvidenceLedger
from agent.optimize.constraints import CapTable, classify_limit_reason, detect_question_rules

_ADAPTER = TypeAdapter(Directive)

_NUMBER_FIELDS = {
    "spend_cap": ("max_usd",), "unit_capacity": ("units",), "indivisible_block": ("amount_usd",),
    "min_confirmed_outcomes": ("n",), "max_funded_placements": ("n",), "reserve_budget": ("amount_usd",),
    "test_quote": ("per_arm_usd", "total_usd", "fixed_fees_usd", "min_per_arm", "available_per_arm",
                   "per_arm_per_day", "review_days"),
}
_RESOLVES_LIMIT = {"limit_status", "indivisible_block", "unit_capacity", "spend_cap", "exclude"}


def split_sentences(question: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.?!])\s+", question or "") if s.strip()]


def _parse(text: str) -> dict | None:
    text = (text or "").strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if m:
        text = m.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        return None
    try:
        obj = json.loads(text[start:end + 1])
    except ValueError:
        return None
    return obj if isinstance(obj, dict) else None


def unresolved_limit_pairs(caps: CapTable) -> dict[tuple[str, str], tuple[str, ...]]:
    """(scope, ad) -> blocking limit IDs the deterministic reader could not resolve."""
    return {k: a.limit_ids for k, a in caps.ads.items() if a.status == "unresolved" and a.limit_ids}


def fallback_set(view: AsOfView, caps: CapTable, why: str = "no model interpretation") -> ConstraintSet:
    """What the deterministic reader alone supports: binding text and unreadable limits stay unresolved."""
    unresolved = [Unresolved(source_id=view.case_id, text=r.sentence, why=why)
                  for r in detect_question_rules(view.request.question) if r.kind == "binding"]
    for (scope, ad), ids in unresolved_limit_pairs(caps).items():
        unresolved += [Unresolved(source_id=i, text="limit text not resolved", why=why, scope_id=scope, ad_id=ad)
                       for i in ids]
    return ConstraintSet(unresolved=tuple(unresolved), source="fallback")


def validate_binding(reply_text: str, view: AsOfView, ledger: EvidenceLedger, caps: CapTable) -> ConstraintSet:
    raw = _parse(reply_text)
    if raw is None:
        return fallback_set(view, caps, "model reply was not valid JSON")
    try:
        reply = BindingReply.model_validate({k: raw.get(k, []) for k in ("sentences", "directives", "unresolved")})
    except ValidationError as exc:
        return fallback_set(view, caps, f"model reply failed the schema: {exc.errors()[0]['msg']}")

    sentences = split_sentences(view.request.question)
    scopes = {s.scope_id for s in view.scopes}
    ads = {a for a, ad in view.ads.items() if ad.campaign_id == view.request.campaign_id}
    limits = {lim.limit_id: lim for lim in view.ad_limits + view.scheduled_ad_limits}
    accepted, rejected = [], []

    def reject(item: Any, why: str) -> None:
        rejected.append(Rejected(item=item if isinstance(item, dict) else {"value": str(item)}, why=why))

    for item in reply.directives:
        try:
            d = _ADAPTER.validate_python(item)
        except ValidationError as exc:
            reject(item, f"schema: {exc.errors()[0]['msg']}")
            continue
        why = _check(d, ledger, scopes, ads, limits, view)
        if why:
            reject(item, why)
        else:
            accepted.append(d)

    classes = [c for c in reply.sentences if c.index < len(sentences)]
    rejected += [Rejected(item=c.model_dump(), why="sentence index out of range")
                 for c in reply.sentences if c.index >= len(sentences)]
    model_kind = {c.index: c.kind for c in classes}

    unresolved = []
    for u in reply.unresolved:  # the model's own "cannot bind safely" list is honoured, never dropped
        scoped = (u.scope_id is None or u.scope_id in scopes) and (u.ad_id is None or u.ad_id in ads)
        unresolved.append(u if scoped else u.model_copy(update={"scope_id": None, "ad_id": None}))

    # Coverage of binding question sentences. A sentence the fallback reader marks binding and the model never
    # classified stays binding; a model classification is recorded (disagreements are visible in the trace).
    fallback_binding = {i for i, r in enumerate(detect_question_rules(view.request.question)) if r.kind == "binding"}
    for i, s in enumerate(sentences):
        kind = model_kind.get(i, "binding" if i in fallback_binding else None)
        if kind != "binding":
            continue
        covered = any(d.cite.source_id == view.case_id and _within(d.cite.quote, s) for d in accepted)
        listed = any(_within(u.text, s) or _within(s, u.text) for u in unresolved)
        if not covered and not listed:
            unresolved.append(Unresolved(source_id=view.case_id, text=s, why="binding sentence not covered by an "
                                                                             "accepted directive"))
    # Coverage of limits the deterministic reader could not resolve.
    for (scope, ad), ids in unresolved_limit_pairs(caps).items():
        for lid in ids:
            covered = any(d.type in _RESOLVES_LIMIT and d.cite.source_id == lid for d in accepted)
            if not covered and not any(u.source_id == lid for u in unresolved):
                unresolved.append(Unresolved(source_id=lid, text=limits[lid].reason if lid in limits else lid,
                                             why="limit not resolved by an accepted directive", scope_id=scope,
                                             ad_id=ad))
    return ConstraintSet(directives=tuple(accepted), unresolved=tuple(unresolved), rejected=tuple(rejected),
                         sentences=tuple(classes), source="model")


def _within(quote: str, sentence: str) -> bool:
    n = lambda x: re.sub(r"\s+", " ", (x or "").replace("’", "'")).strip().lower()  # noqa: E731
    return bool(n(quote)) and n(quote) in n(sentence)


def _check(d, ledger: EvidenceLedger, scopes: set[str], ads: set[str], limits: dict, view: AsOfView) -> str | None:
    c = d.cite
    if c.source_id not in ledger:
        return f"cited source {c.source_id} is not visible for this case"
    if not ledger.quote_ok(c.source_id, c.quote):
        return "quote is not verbatim in the cited source"
    # zero defaults ("no setup charge", no review delay) need no number in the text
    values = []
    for f in _NUMBER_FIELDS.get(d.type, ()):
        v = getattr(d, f)
        if not (f in ("fixed_fees_usd", "review_days") and v == 0):
            values.append(v)
    missing = ledger.numbers_grounded(c.quote, values)
    if missing:
        return f"numbers not stated in the quote: {missing}"
    scope, ad = getattr(d, "scope_id", None), getattr(d, "ad_id", None)
    if scope is not None and scope not in scopes:
        return f"scope {scope} is not a scope of this case"
    if ad is not None and ad not in ads:
        return f"ad {ad} is not in this campaign"
    lim = limits.get(c.source_id)
    if lim is not None and d.type in _RESOLVES_LIMIT and d.type != "limit_status":
        if (scope, ad) != (lim.scope_id, lim.ad_id) and not (d.type == "exclude" and ad is None and scope == lim.scope_id):
            return f"directive targets {ad}@{scope} but cites a limit on {lim.ad_id}@{lim.scope_id}"
    if d.type == "limit_status":
        target = limits.get(d.limit_id)
        if target is None:
            return f"limit {d.limit_id} is not visible for this case"
        if c.source_id not in (d.limit_id, d.superseded_by):
            return "a limit status must cite the limit itself or its replacement"
        if d.status == "superseded":
            new = limits.get(d.superseded_by or "")
            if new is None or (new.scope_id, new.ad_id) != (target.scope_id, target.ad_id) \
                    or new.effective_on < target.effective_on or new.limit_id == target.limit_id:
                return "superseded requires a later visible limit on the same placement"
        if d.status == "future" and target.effective_on <= view.as_of and \
                classify_limit_reason(target.reason) not in ("future", "conditional", "unresolved"):
            return "limit is in force and its text is a current cap"
        if d.status == "not_a_cap" and classify_limit_reason(target.reason) == "cap":
            return "limit text reads as a current cap"
    return None
