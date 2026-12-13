"""Constraint binding as small focused model tasks (M03-T04; ADR-015 amended).

Measured on llama3.1:8b, one all-in-one binding reply scored 0/8 on unambiguous probes (wrong sources, numbers
outside quotes, over-classifying sentences as binding). Small local models do better on narrow questions, so:
  1. classify every question sentence (one call, fixed-length label list);
  2. for each sentence the model calls binding: which rule, which number, which scope/ad (IDs offered as an enum);
  3. for each limit the deterministic reader cannot resolve: what it means today, plus any test quote.
The model interprets; code attaches the citation (the exact source text) and maps answers to typed directives,
which then pass the unchanged grounding validator (ADR-015): numbers must appear in the cited text, IDs must
belong to the case, loosening a limit must be supported. Anything unclear stays unresolved.
"""

from __future__ import annotations

import json
from datetime import date

from agent.config import CODE_DIR, ModelRole
from agent.constraints.directives import ConstraintSet
from agent.constraints.validate import fallback_set, split_sentences, unresolved_limit_pairs, validate_binding
from agent.data.asof import AsOfView
from agent.evidence.ledger import EvidenceLedger
from agent.llm.gateway import ModelGateway
from agent.llm.types import Message, ModelRequest
from agent.optimize.constraints import CapTable, detect_question_rules
from agent.tracing.run import CaseContext, LimitReached

P_CLASSIFY, P_SENTENCE, P_LIMIT = "classify_sentences.v1", "bind_sentence.v2", "read_limit.v1"
KINDS = ["binding", "analytical", "explanation", "descriptive", "counting", "test_design"]
RULES = ["min_confirmed_outcomes", "max_funded_placements", "spend_cap", "reserve_budget", "exclude",
         "secondary_limit_met", "confirmed_outcomes_only", "eligible_scopes_only", "stated_caps_only",
         "supported_first", "other"]
BUILTINS = {"secondary_limit_met", "confirmed_outcomes_only", "eligible_scopes_only", "stated_caps_only",
            "supported_first"}
MEANINGS = ["current_cap", "future_window", "superseded", "indivisible_block", "unit_capacity", "unclear"]
_NUM = {"type": ["number", "null"]}
_INT = {"type": ["integer", "null"]}
TEST_SCHEMA = {"anyOf": [{"type": "null"}, {"type": "object", "properties": {
    "per_arm_usd": _NUM, "total_usd": _NUM, "fixed_fees_usd": _NUM, "min_per_arm": _INT, "available_per_arm": _INT,
    "per_arm_per_day": _INT, "review_days": _INT, "start_on": {"type": ["string", "null"]}},
    "required": ["per_arm_usd", "total_usd", "fixed_fees_usd", "min_per_arm", "available_per_arm",
                 "per_arm_per_day", "review_days", "start_on"]}]}


def _prompt(name: str) -> str:
    return (CODE_DIR / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def _ask(case: CaseContext, gw: ModelGateway, view: AsOfView, prompt: str, user: str, schema: dict, purpose: str,
         max_out: int) -> dict | None:
    req = ModelRequest(role=ModelRole.AGENT, messages=(Message(role="system", content=_prompt(prompt)),
                                                       Message(role="user", content=user)),
                       max_output_tokens=max_out, purpose=purpose, prompt_version=prompt, json_schema=schema,
                       case_id=view.case_id, as_of=view.as_of)
    try:
        out = json.loads(gw.complete(case, req).text)
        return out if isinstance(out, dict) else None
    except ValueError:
        return None  # malformed: the caller leaves the item unresolved


def bind_micro(case: CaseContext, gw: ModelGateway, view: AsOfView, ledger: EvidenceLedger,
               caps: CapTable) -> ConstraintSet:
    r = view.request
    sentences = split_sentences(r.question)
    fallback_kinds = [q.kind for q in detect_question_rules(r.question)]
    pairs = unresolved_limit_pairs(caps)
    if not pairs and all(k == "informational" for k in fallback_kinds):
        case.event("validation", stage="bind_constraints", skipped=True, reason="nothing to bind")
        return ConstraintSet(source="none")
    try:
        reply = _collect(case, gw, view, sentences, pairs)
    except LimitReached as exc:
        cset = fallback_set(view, caps, f"model limit reached: {exc}")
        case.event("validation", stage="bind_constraints", source=cset.source, error=str(exc))
        return cset
    cset = validate_binding(json.dumps(reply), view, ledger, caps)
    case.event("validation", stage="bind_constraints", source=cset.source, mode="micro",
               accepted=[d.model_dump(mode="json") for d in cset.directives],
               rejected=[x.model_dump(mode="json") for x in cset.rejected],
               unresolved=[u.model_dump(mode="json") for u in cset.unresolved],
               sentences=[s.model_dump() for s in cset.sentences],
               fallback_disagreements=[i for i, s in enumerate(cset.sentences) if
                                       (fallback_kinds[s.index] == "binding") != (s.kind == "binding")])
    return cset


def _collect(case, gw, view: AsOfView, sentences: list[str], pairs) -> dict:
    r = view.request
    scopes = sorted(s.scope_id for s in view.scopes)
    ads = sorted(a for a, ad in view.ads.items() if ad.campaign_id == r.campaign_id and ad.ad_source == "campaign")
    directives: list[dict] = []
    unresolved: list[dict] = []
    classes: list[dict] = []
    if sentences:
        schema = {"type": "object", "properties": {"kinds": {"type": "array", "items": {"enum": KINDS},
                                                             "minItems": len(sentences), "maxItems": len(sentences)}},
                  "required": ["kinds"]}
        user = "\n".join(f"[{i}] {s}" for i, s in enumerate(sentences))
        out = _ask(case, gw, view, P_CLASSIFY, user, schema, "classify_sentences", 20 + 8 * len(sentences))
        kinds = out.get("kinds") if out else None
        if isinstance(kinds, list) and len(kinds) == len(sentences) and all(k in KINDS for k in kinds):
            classes = [{"index": i, "kind": k} for i, k in enumerate(kinds)]
        # else: no classes -> the validator keeps the fallback reader's binding sentences binding
    scope_lines = "\n".join(f"- {s.scope_id}: {s.region or s.country}, {s.audience}, "
                            f"{'eligible' if s.eligible else 'NOT eligible'}" for s in view.scopes)
    for c in classes:
        if c["kind"] != "binding":
            continue
        s = sentences[c["index"]]
        schema = {"type": "object", "properties": {"rule": {"enum": RULES}, "number": _NUM,
                                                   "scope_id": {"enum": scopes + [None]}, "ad_id": {"enum": ads + [None]}},
                  "required": ["rule", "number", "scope_id", "ad_id"]}
        user = f"Sentence: {s}\nScopes:\n{scope_lines}\nCampaign ads: {', '.join(ads)}"
        out = _ask(case, gw, view, P_SENTENCE, user, schema, "bind_sentence", 60) or {}
        d = _sentence_directive(out, s, view.case_id)
        (directives if d else unresolved).append(d or {"source_id": view.case_id, "text": s,
                                                     "why": f"model could not map the rule ({out.get('rule')})"})
    limits = {lim.limit_id: lim for lim in view.ad_limits + view.scheduled_ad_limits}
    for (scope, ad), ids in sorted(pairs.items()):
        for lid in ids:
            lim = limits[lid]
            others = [o for o in limits.values() if (o.scope_id, o.ad_id) == (scope, ad) and o.limit_id != lid]
            user = (f"Case date (today): {r.as_of}\nPlacement: {ad} in {scope}\nThis note: {lid}, max spend "
                    f"{lim.max_spend_usd}, remaining units {lim.remaining_capacity}, effective {lim.effective_on}\n"
                    f"Note text: {lim.reason}\nOther notes on this placement: " +
                    ("; ".join(f"{o.limit_id} effective {o.effective_on}: {o.reason[:160]}" for o in others) or "none"))
            schema = {"type": "object", "properties": {"meaning": {"enum": MEANINGS}, "amount_usd": _NUM,
                                                       "units": _INT, "test": TEST_SCHEMA},
                      "required": ["meaning", "amount_usd", "units", "test"]}
            out = _ask(case, gw, view, P_LIMIT, user, schema, "read_limit", 160) or {}
            directives += _limit_directives(out, lim, others)
    return {"sentences": classes, "directives": directives, "unresolved": unresolved}


def _sentence_directive(out: dict, s: str, case_id: str) -> dict | None:
    rule, n = out.get("rule"), out.get("number")
    cite = {"source_id": case_id, "quote": s}
    if rule in BUILTINS:
        return {"type": "builtin", "rule": rule, "cite": cite}
    if rule in ("min_confirmed_outcomes", "max_funded_placements") and isinstance(n, (int, float)) and n == int(n):
        return {"type": rule, "n": int(n), "cite": cite}
    if rule == "spend_cap" and isinstance(n, (int, float)):
        return {"type": "spend_cap", "max_usd": n, "scope_id": out.get("scope_id"), "ad_id": out.get("ad_id"),
                "cite": cite}
    if rule == "reserve_budget" and isinstance(n, (int, float)):
        return {"type": "reserve_budget", "amount_usd": n, "purpose": "reserve", "cite": cite}
    if rule == "exclude" and (out.get("scope_id") or out.get("ad_id")):
        return {"type": "exclude", "scope_id": out.get("scope_id"), "ad_id": out.get("ad_id"), "reason": s,
                "cite": cite}
    return None


def _limit_directives(out: dict, lim, others) -> list[dict]:
    cite = {"source_id": lim.limit_id, "quote": lim.reason}
    meaning = out.get("meaning")
    ds: list[dict] = []
    if meaning == "current_cap" and lim.max_spend_usd is not None:
        ds.append({"type": "limit_status", "limit_id": lim.limit_id, "status": "binding", "cite": cite})
    elif meaning == "future_window":
        ds.append({"type": "limit_status", "limit_id": lim.limit_id, "status": "future", "cite": cite})
    elif meaning == "superseded":
        later = sorted((o for o in others if o.effective_on >= lim.effective_on), key=lambda o: o.effective_on)
        if later:
            ds.append({"type": "limit_status", "limit_id": lim.limit_id, "status": "superseded",
                       "superseded_by": later[-1].limit_id, "cite": cite})
    elif meaning == "indivisible_block":
        amt = out.get("amount_usd") or lim.max_spend_usd
        if amt:
            ds.append({"type": "indivisible_block", "scope_id": lim.scope_id, "ad_id": lim.ad_id, "amount_usd": amt,
                       "cite": cite})
    elif meaning == "unit_capacity" and isinstance(out.get("units"), int):
        ds.append({"type": "unit_capacity", "scope_id": lim.scope_id, "ad_id": lim.ad_id, "units": out["units"],
                   "cite": cite})
    t = out.get("test")
    if isinstance(t, dict) and ((t.get("per_arm_usd") is None) != (t.get("total_usd") is None)):
        q = {k: t.get(k) for k in ("per_arm_usd", "total_usd", "min_per_arm", "available_per_arm", "per_arm_per_day")}
        q = {k: v for k, v in q.items() if v is not None}
        try:
            start = date.fromisoformat(t["start_on"]).isoformat() if t.get("start_on") else None
        except ValueError:
            start = None
        ds.append({"type": "test_quote", "label": f"test on {lim.ad_id}@{lim.scope_id}", **q,
                   "fixed_fees_usd": t.get("fixed_fees_usd") or 0, "review_days": t.get("review_days") or 0,
                   "start_on": start, "cite": cite})
    return ds
