"""The model step that binds free-text constraints (M02-T03). The model interprets; ``validate.py`` decides what is
accepted. Every call goes through the ModelGateway (limits, cache, cost) and is traced.
"""

from __future__ import annotations

from agent.config import CODE_DIR, ModelRole
from agent.constraints.directives import ConstraintSet, reply_schema
from agent.constraints.validate import fallback_set, unresolved_limit_pairs, validate_binding
from agent.data.asof import AsOfView
from agent.evidence.ledger import EvidenceLedger
from agent.llm.gateway import ModelGateway
from agent.llm.types import Message, ModelRequest
from agent.optimize.constraints import CapTable, detect_question_rules
from agent.tracing.run import CaseContext, LimitReached

BIND_PROMPT_V1 = "bind_constraints.v1"


def needs_binding(view: AsOfView, caps: CapTable) -> bool:
    """Skip the call when there is nothing to bind: no binding-looking sentence and every limit readable."""
    return any(r.kind != "informational" for r in detect_question_rules(view.request.question)) or \
        bool(unresolved_limit_pairs(caps))


def bind(case: CaseContext, gateway: ModelGateway, view: AsOfView, ledger: EvidenceLedger, caps: CapTable,
         context_text: str, max_output_tokens: int = 1500) -> ConstraintSet:
    if not needs_binding(view, caps):
        cset = ConstraintSet(source="none")
        case.event("validation", stage="bind_constraints", skipped=True)
        return cset
    prompt = (CODE_DIR / "prompts" / f"{BIND_PROMPT_V1}.md").read_text(encoding="utf-8")
    req = ModelRequest(role=ModelRole.AGENT, messages=(Message(role="system", content=prompt),
                                                       Message(role="user", content=context_text)),
                       max_output_tokens=max_output_tokens, purpose="bind_constraints", json_schema=reply_schema(),
                       prompt_version=BIND_PROMPT_V1, case_id=view.case_id, as_of=view.as_of)
    try:
        reply = gateway.complete(case, req).text
        cset = validate_binding(reply, view, ledger, caps)
    except LimitReached as exc:
        cset = fallback_set(view, caps, f"model limit reached: {exc}")
    case.event("validation", stage="bind_constraints", source=cset.source,
               accepted=[d.model_dump(mode="json") for d in cset.directives],
               rejected=[r.model_dump(mode="json") for r in cset.rejected],
               unresolved=[u.model_dump(mode="json") for u in cset.unresolved],
               sentences=[s.model_dump() for s in cset.sentences])
    return cset
