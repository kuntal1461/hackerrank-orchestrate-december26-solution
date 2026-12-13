"""Batch pipeline: request → evidence at as_of → resolved reports → metrics → plan → validation → row store → CSV.

Only ``offline-baseline`` mode exists so far (M02-T06). It is an EXPERIMENTAL DETERMINISTIC BENCHMARK, NOT THE AI
AGENT. Its plans come from the conservative baseline allocator; a mock model call exercises the model path only.
Everything it writes lives under ``<work_dir>/offline/``. It never writes the submission ``output.csv``.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from agent import __version__
from agent.config import CODE_DIR, REPO_ROOT, ModelRole, Settings
from agent.data import AsOfView, Repository
from agent.data.repository import ALLOWED_INPUTS
from agent.llm.gateway import ModelGateway, ResponseCache
from agent.llm.providers import MockProvider, build_provider
from agent.llm.types import Message, ModelRequest
from agent.metrics import AdScopeMetrics, compute_case_metrics, to_decision_metric
from agent.optimize.baseline import BASELINE_VERSION, BaselinePlan, allocate
from agent.optimize.constraints import CONSTRAINT_RULES_VERSION, CapTable, detect_question_rules, resolve_caps
from agent.output.models import COLUMNS, Allocation, EvidenceRef, PlanRow, ScopeRef
from agent.output.writer import RowStore, assemble_output
from agent.tracing import LimitReached, RunContext
from agent.tracing.run import CaseContext
from agent.tracing.tracer import write_json
from agent.validate.allocation import check_allocations
from agent.validate.contract import record_case_row, validate_file

MODE_OFFLINE = "offline-baseline"
PROMPTS_DIR = CODE_DIR / "prompts"
BIND_PROMPT = "bind_constraints.v0"
BASELINE_LABEL = "EXPERIMENTAL DETERMINISTIC BASELINE - not AI-generated predictions; never submit"


# ------------------------------------------------------------------ TD-06 fingerprint
def _hash_files(paths: list[Path], root: Path) -> str:
    h = hashlib.sha256()
    for p in sorted(paths):
        h.update(str(p.relative_to(root)).encode())
        h.update(p.read_bytes())
    return h.hexdigest()


def run_fingerprint(settings: Settings, mode: str) -> tuple[str, dict[str, Any]]:
    """Everything a stored prediction depends on. Any change regenerates rows (TD-06)."""
    dataset = settings.resolve(settings.paths.dataset_dir)
    inputs = []
    for name in ALLOWED_INPUTS:  # only files the agent may read (labels excluded)
        p = dataset / name
        inputs += [p] if p.is_file() else [x for x in p.rglob("*") if x.is_file()] if p.is_dir() else []
    components = {
        "dataset": _hash_files(inputs, dataset),
        "models": {r.value: f"{settings.models.for_role(r).provider.value}/{settings.models.for_role(r).model}"
                   for r in ModelRole},
        "prompts": _hash_files([p for p in PROMPTS_DIR.rglob("*") if p.is_file()], PROMPTS_DIR),
        "config": hashlib.sha256(json.dumps(settings.model_dump(
            mode="json", include={"model_calls_enabled", "limits", "models"}), sort_keys=True).encode()).hexdigest(),
        "decision_logic": _hash_files([p for p in (CODE_DIR / "agent").rglob("*.py")], CODE_DIR),
        "output_schema": hashlib.sha256(",".join(COLUMNS).encode()).hexdigest(),
        "mode": mode,
        "versions": {"agent": __version__, "baseline": BASELINE_VERSION, "constraints": CONSTRAINT_RULES_VERSION},
    }
    return hashlib.sha256(json.dumps(components, sort_keys=True).encode()).hexdigest(), components


# ------------------------------------------------------------------ row composition
def _fmt(x: float) -> str:
    return f"{x:,.2f}".rstrip("0").rstrip(".") if x != int(x) else f"{int(x):,}"


def _evidence(view: AsOfView, metrics: list[AdScopeMetrics], caps: CapTable, plan: BaselinePlan) -> list[EvidenceRef]:
    req = view.request
    refs: dict[str, str] = {}
    dates = {d.delivery_id: d.delivery_date for d in view.deliveries}
    for m in metrics:
        for d in m.deliveries:
            refs.setdefault(d.delivery_id, f"{m.ad_id} in {m.scope_id}: ${_fmt(d.spend_usd)} spend, "
                                           f"delivered {dates[d.delivery_id]}.")
            o, s = d.outcome, d.secondary
            if o.source_id:
                refs.setdefault(o.source_id, f"{o.count} confirmed {o.key} at the cutoff (latest authoritative report)."
                                if o.status == "confirmed" else f"{o.key} {o.status}"
                                + (f"; settles {o.settles_on}." if o.settles_on else "."))
            if s.source_id:
                refs.setdefault(s.source_id, f"{s.key} {s.count}/{s.denominator} = "
                                             f"{100 * s.count / s.denominator:.2f}% vs limit {req.secondary_operator} "
                                             f"{_fmt(req.secondary_limit_pct)}%." if s.status == "confirmed" else
                                f"{s.key} {s.status}" + (f"; settles {s.settles_on}." if s.settles_on else "."))
    for f in plan.funded:
        sc = caps.scopes[f.scope_id]
        refs.setdefault(f.scope_id, f"{f.scope_id} is eligible with a ${_fmt(sc.cap_usd)} scope cap.")
        ad = caps.ad_cap(f.scope_id, f.ad_id)
        for lid in (ad.limit_ids if ad else ()):
            # cap_usd is None when only the agent's validated directive resolved this limit (ADR-015)
            refs.setdefault(lid, f"In-force cap ${_fmt(ad.cap_usd)} for {f.ad_id} in {f.scope_id}."
                            if ad.cap_usd is not None else
                            f"Limit read by a validated directive; ${_fmt(f.amount_usd)} funded for {f.ad_id} in "
                            f"{f.scope_id} ({f.binding_cap}).")
        for lid in f.cap_sources:  # limits resolved by directives are cited too
            if lid != f.scope_id and lid not in refs:
                refs[lid] = f"Limit read by a validated directive; ${_fmt(f.amount_usd)} funded for {f.ad_id} in " \
                            f"{f.scope_id} ({f.binding_cap})."
    visible = view.source_ids()
    return [EvidenceRef(source_id=k, detail=v) for k, v in refs.items() if k in visible]


def compose_row(view: AsOfView, metrics: list[AdScopeMetrics], caps: CapTable, plan: BaselinePlan) -> PlanRow:
    req = view.request
    if plan.abstained_case:
        why = "a binding request rule needs the agent's interpretation"
    elif plan.funded:
        why = "no other placement had confirmed results within the limit and a stated cap" \
            if plan.unallocated_usd >= 1 else "budget fully placed"
    else:
        why = "no eligible placement had confirmed results within the limit and a stated, resolved cap"
    rationale = (f"Offline deterministic baseline, not the AI agent: {len(plan.funded)} placement(s) funded for "
                 f"${_fmt(plan.allocated_usd)}; ${_fmt(plan.unallocated_usd)} left unallocated because {why}.")
    return PlanRow(
        case_id=req.case_id,
        allocations=[Allocation(ad_variant_id=f.ad_id, scope=ScopeRef(scope_id=f.scope_id), allocation_usd=f.amount_usd)
                     for f in plan.funded],
        unallocated_budget_usd=plan.unallocated_usd,
        decision_metrics=[to_decision_metric(m, req.secondary_operator, req.secondary_limit_pct) for m in metrics],
        creative_recommendations=[], comparisons=[],
        evidence_refs=_evidence(view, metrics, caps, plan),
        rationale=rationale)


# ------------------------------------------------------------------ pipeline
class PipelineResult(BaseModel):
    run_id: str
    mode: str
    fingerprint: str
    total_cases: int
    processed: list[str]
    skipped_resumed: list[str]
    failed: dict[str, str]
    interrupted: bool
    output_csv: str | None
    contract_ok: bool | None
    contract_issues: list[str]


def _summarize(metrics: list[AdScopeMetrics]) -> list[dict]:
    return [{"ad": m.ad_id, "scope": m.scope_id, "eligible": m.eligible, "primary": [m.primary.status, m.primary.value],
             "secondary": [m.secondary.status, m.secondary.value], "meets_limit": m.meets_limit, "pooled": m.pooled,
             "needs_review": any(d.outcome.needs_review or d.secondary.needs_review for d in m.deliveries),
             "source_ids": list(m.source_ids), "excluded_source_ids": list(m.excluded_source_ids)} for m in metrics]


def _bind_constraints(case: CaseContext, gateway: ModelGateway, view: AsOfView, binding: list[str],
                      caps: CapTable) -> bool:
    """Mock model step (development only). Returns True only if the reply binds every constraint."""
    unresolved_limits = [f"{', '.join(a.limit_ids)}: {a.reason}" for a in caps.ads.values() if a.status == "unresolved"]
    if not binding and not unresolved_limits:
        return True
    prompt = (PROMPTS_DIR / f"{BIND_PROMPT}.md").read_text(encoding="utf-8")
    body = "Question sentences:\n" + "\n".join(f"- {b}" for b in binding) + "\nLimit notes:\n" + "\n".join(
        f"- {u}" for u in unresolved_limits)
    req = ModelRequest(role=ModelRole.AGENT, messages=(Message(role="system", content=prompt),
                                                       Message(role="user", content=body)),
                       purpose="bind_constraints", prompt_version=BIND_PROMPT, case_id=view.case_id, as_of=view.as_of)
    try:
        reply = json.loads(gateway.complete(case, req).text)
        resolved = isinstance(reply, dict) and not reply.get("unresolved") and bool(reply.get("directives"))
    except (ValueError, LimitReached):
        resolved = False
    case.event("validation", stage="bind_constraints", resolved=resolved,
               note="baseline never applies directives; unresolved rules mean abstention")
    return False  # the baseline does not apply model directives (M02-T03/M05); it always abstains on binding text


def _process(case: CaseContext, view: AsOfView, gateway: ModelGateway, store: RowStore) -> str:
    req = view.request
    case.event("context_built", scopes=len(view.scopes), deliveries=len(view.deliveries),
               outcome_reports=len(view.outcome_reports), secondary_reports=len(view.secondary_reports),
               ad_limits_in_force=len(view.ad_limits), ad_limits_scheduled=len(view.scheduled_ad_limits),
               hidden_after_cutoff=dict(view.hidden), warnings=list(view.warnings))
    held: dict[str, Any] = {}

    def metrics_tool(case_id: str) -> dict:
        held["metrics"] = compute_case_metrics(view)
        return {"pairs": _summarize(held["metrics"]),
                "source_ids": sorted({i for m in held["metrics"] for i in m.source_ids})}

    def caps_tool(case_id: str) -> dict:
        held["caps"] = resolve_caps(view)
        return {"scopes": {k: v.model_dump() for k, v in held["caps"].scopes.items()},
                "ads": [a.model_dump() for a in held["caps"].ads.values()],
                "source_ids": sorted({i for a in held["caps"].ads.values() for i in a.limit_ids})}

    def rules_tool(case_id: str) -> dict:
        held["rules"] = detect_question_rules(req.question)
        return {"rules": [r.model_dump() for r in held["rules"]]}

    for name, fn in (("compute_case_metrics", metrics_tool), ("resolve_caps", caps_tool),
                     ("detect_question_rules", rules_tool)):
        case.run_tool(name, {"case_id": req.case_id}, fn)
    metrics, caps, rules = held["metrics"], held["caps"], held["rules"]
    binding = [r.sentence for r in rules if r.kind == "binding"]
    resolved = _bind_constraints(case, gateway, view, binding, caps)
    plan = allocate(metrics, caps, {a for a in view.ads}, req.objective, req.budget_usd, rules, resolved)
    case.event("allocation", baseline=BASELINE_VERSION, plan=plan.model_dump(), allocated_usd=plan.allocated_usd,
               unallocated_usd=plan.unallocated_usd)
    row = compose_row(view, metrics, caps, plan)
    constraint_issues = check_allocations(view, row, caps)
    case.event("validation", stage="constraints", ok=not constraint_issues,
               issues=[str(i) for i in constraint_issues])
    if constraint_issues:
        return "invalid"
    contract_issues = record_case_row(case, row, store, req)
    return "ok" if not contract_issues else "invalid"


def run_pipeline(settings: Settings, mode: str = MODE_OFFLINE, case_ids: list[str] | None = None,
                 out_dir: Path | None = None, max_cases: int | None = None, resume: bool = True,
                 run_id: str | None = None) -> PipelineResult:
    if mode != MODE_OFFLINE:
        raise NotImplementedError("Only the offline baseline exists; the AI agent mode arrives with M03.")
    provider = build_provider(ModelRole.AGENT, settings)
    if not isinstance(provider, MockProvider):
        raise ValueError("offline-baseline mode runs with the mock provider only (approved spend is $0)")
    out_dir = (out_dir or settings.resolve(settings.paths.work_dir) / "offline").resolve()
    submission = settings.resolve(settings.paths.output_csv).resolve()
    if out_dir in (REPO_ROOT.resolve(), submission.parent) or (out_dir / "output.csv") == submission:
        raise ValueError(f"offline outputs must not go to {out_dir}; the submission output.csv is never touched")
    repo = Repository(settings.resolve(settings.paths.dataset_dir))
    try:
        scored = {c: r for c, r in repo.requests.items() if r.split == "scored"}
        ids = case_ids or list(scored)
        fp, components = run_fingerprint(settings, mode)
        store = RowStore(out_dir / "rows", fp, mode)
        run = RunContext(settings, run_id=run_id, traces_dir=out_dir / "traces")
        write_json(out_dir / "manifest.json", {"label": BASELINE_LABEL, "mode": mode, "fingerprint": fp,
                                               "components": components, "run_id": run.run_id}, run.redactor)
        gateway = ModelGateway(run, ModelRole.AGENT, provider, cache=ResponseCache(out_dir / "cache", run.redactor))
        done = store.done(ids) if resume else set()
        processed, failed, interrupted = [], {}, False
        for cid in ids:
            if cid in done:
                continue
            if max_cases is not None and len(processed) + len(failed) >= max_cases:
                interrupted = True
                break
            view = AsOfView.for_case(repo, cid)
            case = run.start_case(cid, view.as_of, mode=mode, label=BASELINE_LABEL, fingerprint=fp[:16],
                                  campaign_id=view.request.campaign_id, budget_usd=view.request.budget_usd,
                                  objective=view.request.objective, question=view.request.question)
            try:
                status = _process(case, view, gateway, store)
            except Exception as exc:  # traced, never papered over; the case gets no row and is retried next run
                case.event("error", where="pipeline", error=f"{type(exc).__name__}: {exc}")
                status = "error"
            case.end(status)
            if status == "ok":
                processed.append(cid)
            else:
                failed[cid] = status
        run.finish()
        out_csv, ok, issues = None, None, []
        if not interrupted and case_ids is None and store.done(ids) == set(ids):
            out_csv = out_dir / "output.csv"
            assemble_output(store, ids, out_csv)
            report = validate_file(out_csv, scored)
            ok, issues = report.ok, [str(i) for i in report.issues[:50]]
        return PipelineResult(run_id=run.run_id, mode=mode, fingerprint=fp, total_cases=len(ids),
                              processed=processed, skipped_resumed=sorted(done), failed=failed,
                              interrupted=interrupted, output_csv=str(out_csv) if out_csv else None,
                              contract_ok=ok, contract_issues=issues)
    finally:
        repo.close()
