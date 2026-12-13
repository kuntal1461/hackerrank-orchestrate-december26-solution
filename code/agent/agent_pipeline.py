"""Local AI agent pipeline (M03-T04): genuine predictions with local Ollama models, run in phases so each model is
loaded once per phase (16 GB machine):

  creative  - describe each campaign media file once (vision model, cached; M04)
  decide    - agent model: classify + bind constraints (micro-binder) -> executor allocates -> compose the
              narrative (findings, proposed test, creative ideas, evidence, why money stays unallocated)
  evaluate  - evaluator model: independent semantic review of every draft
  revise    - agent model: drafts the evaluator rejected are recomposed once; then every evaluated draft becomes a
              final row (contract-validated, resumable, fingerprinted; ADR-014)

The model interprets and writes; code computes every number, enforces constraints and validates everything.
Allocation never comes from model text. A failed model step is traced and visible in the row's status - never
replaced by mock output.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

from pydantic import BaseModel

from agent.config import CODE_DIR, REPO_ROOT, ModelRole, ProviderKind, Settings
from agent.constraints.directives import ConstraintSet
from agent.constraints.micro_binder import bind_micro
from agent.context import render_context
from agent.creative.media import describe, load_descriptions
from agent.data import AsOfView, Repository
from agent.evidence.ledger import EvidenceLedger, numbers_in
from agent.fast_pipeline import decide_fast, judge_needs, needs_judge
from agent.experiments.ab import analyze_comparisons
from agent.experiments.test_plan import TestQuote, estimate_test
from agent.llm.gateway import ModelGateway
from agent.llm.providers import build_provider
from agent.llm.types import Message, ModelRequest
from agent.metrics import compute_case_metrics
from agent.optimize.constraints import resolve_caps
from agent.optimize.executor import execute, resolved_caps
from agent.output.models import Comparison, CreativeRecommendation, EvidenceRef, PlanRow
from agent.output.writer import RowStore, assemble_output
from agent.progress import Progress
from agent.pipeline import compose_row, run_fingerprint
from agent.tracing import LimitReached, RunContext
from agent.validate.allocation import check_allocations
from agent.validate.contract import record_case_row, validate_file
from agent.validate.plan_checks import check_comparisons, check_directives, check_unit_capacity

MODE_AGENT = "agent"
P_COMPOSE, P_EVAL = "compose_plan.v1", "evaluate_plan.v1"
PHASES = ("creative", "decide", "evaluate", "revise", "fast")
PRODUCTION_PHASES = "creative,fast"


class AgentResult(BaseModel):
    fingerprint: str
    phases: dict[str, dict]
    total_cases: int
    final_rows: int
    output_csv: str | None
    contract_ok: bool | None
    contract_issues: list[str]
    submission_written: bool


# ------------------------------------------------------------------ helpers
def _prompt(name: str) -> str:
    return (CODE_DIR / "prompts" / f"{name}.md").read_text(encoding="utf-8")


def _gateway(run: RunContext, role: ModelRole, settings: Settings) -> ModelGateway:
    provider = build_provider(role, settings)
    if provider.provider != ProviderKind.OLLAMA.value:
        raise ValueError(f"agent mode needs a local Ollama model for the {role.value} role (got "
                         f"{provider.provider}); the mock provider is for tests and the offline baseline only")
    return ModelGateway(run, role, provider)


def _unload(gw: ModelGateway) -> None:
    subprocess.run(["ollama", "stop", gw.provider.model], capture_output=True)


def _json(path: Path) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    tmp.replace(path)


def _money(x: float) -> str:
    return f"${x:,.2f}".replace(".00", "")


def _creative_block(view: AsOfView, descs: dict) -> str:
    lines = []
    for a in sorted((a for a in view.ads.values() if a.campaign_id == view.request.campaign_id
                     and a.ad_source == "campaign"), key=lambda x: x.ad_id):
        for p in a.media_paths:
            d = descs.get(p)
            if d is None or d.status != "described":
                lines.append(f"- {a.ad_id} {p}: not inspected")
                continue
            f = d.facts
            lines.append(f"- {a.ad_id} {d.kind} ({p.rsplit('/', 1)[-1]}): {f.summary} | text: "
                         f"{'; '.join(f.visible_text[:4]) or '-'} | claims: {'; '.join(f.promotional_claims[:3]) or '-'}"
                         f" | CTA: {f.call_to_action or '-'}" + (f" | audio {d.audio}" if d.kind == "video" else ""))
    return "\n".join(lines) or "none"


def _allocation_block(view: AsOfView, plan, cset: ConstraintSet, est) -> str:
    r = view.request
    out = [f"Budget {_money(r.budget_usd)}; allocated {_money(plan.allocated_usd)}; unallocated "
           f"{_money(plan.unallocated_usd)}."]
    out += [f"- funded {f.ad_id}@{f.scope_id}: {_money(f.amount_usd)} (bound by {f.binding_cap})" for f in plan.funded]
    if plan.abstained_case:
        out.append(f"- whole case held back: {plan.abstained_case}")
    out += [f"- not funded {k.replace('|', '@')}: {v}" for k, v in sorted(plan.excluded.items())]
    out += [f"- unresolved restriction ({u.source_id}): {u.text[:140]} - {u.why}" for u in cset.unresolved]
    out += [f"- applied restriction {d.type} from {d.cite.source_id}" for d in cset.directives
            if d.type not in ("test_quote",)]
    if est is not None:
        out.append(f"- requested test priced by code: cost {_money(est.estimated_cost_usd)}, available "
                   f"{_money(est.available_for_test_usd)}, fits budget {est.fits_budget}, per-arm affordable "
                   f"{_money(est.affordable_per_arm_usd)}" + (f", shortfall per arm {_money(est.shortfall_per_arm_usd)}"
                                                              if est.shortfall_per_arm_usd else "")
                   + (f", result date {est.result_on}, fits deadline {est.fits_deadline}" if est.result_on else ""))
    return "\n".join(out)


def _compose_schema(ledger: EvidenceLedger, analyzable: list[str], ads: list[str]) -> dict:
    ids = ledger.ids()
    s = {"type": "array", "items": {"type": "string"}, "maxItems": 6}
    return {"type": "object", "required": ["rationale", "evidence", "analyzed", "proposed", "creative"], "properties": {
        "rationale": {"type": "string"},
        "evidence": {"type": "array", "maxItems": 8, "items": {"type": "object", "required": ["source_id", "detail"],
                                                               "properties": {"source_id": {"enum": ids},
                                                                              "detail": {"type": "string"}}}},
        "analyzed": {"type": "array", "maxItems": len(analyzable), "items": {
            "type": "object", "required": ["comparison_id", "varied", "held_fixed", "finding"],
            "properties": {"comparison_id": {"enum": analyzable or ["none"]}, "varied": s, "held_fixed": s,
                           "finding": {"type": "string"}}}},
        "proposed": {"type": "array", "maxItems": 1, "items": {
            "type": "object", "required": ["arms", "varied", "held_fixed", "decision_rule"],
            "properties": {"arms": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2},
                           "varied": s, "held_fixed": s, "decision_rule": {"type": "string"}}}},
        "creative": {"type": "array", "maxItems": 2, "items": {
            "type": "object", "required": ["ad_id", "element", "proposed_change", "reason"],
            "properties": {"ad_id": {"enum": ads + [None]}, "element": {"type": "string"},
                           "proposed_change": {"type": "string"}, "reason": {"type": "string"}}}}}}


def _ungrounded(text: str, grounded: set[float]) -> list[float]:
    return sorted({n for n in numbers_in(text) if n >= 10 and not any(abs(n - g) < 0.006 or abs(n - round(g)) < 1e-9
                                                                      for g in grounded)})


# ------------------------------------------------------------------ per-case decide
def _decide(case, gw: ModelGateway, view: AsOfView, descs: dict, revise_issues: list[str] | None = None,
            saved: dict | None = None) -> dict:
    r = view.request
    ledger = EvidenceLedger.from_view(view)
    metrics, caps = compute_case_metrics(view), resolve_caps(view)
    readouts = analyze_comparisons(view, metrics)
    if saved is None:
        cset = bind_micro(case, gw, view, ledger, caps)
    else:
        cset = ConstraintSet.model_validate(saved["cset"])
    limits = {x.limit_id: x for x in view.ad_limits}
    plan = execute(metrics, caps, limits, set(view.ads), r.objective, r.budget_usd, cset)
    case.event("allocation", executor="executor-v1", plan=plan.model_dump(), allocated_usd=plan.allocated_usd,
               unallocated_usd=plan.unallocated_usd)
    quotes = cset.of("test_quote")
    est = None
    if quotes:
        q = quotes[0]
        est = estimate_test(TestQuote(**q.model_dump(exclude={"type", "cite", "label"})), r.budget_usd,
                            plan.allocated_usd)
    base = compose_row(view, metrics, caps, plan)
    analyzable = [c.comparison_id for c in readouts if c.analyzable]
    campaign_ads = sorted(a for a, ad in view.ads.items() if ad.campaign_id == r.campaign_id and ad.ad_source == "campaign")
    ctx = render_context(view, metrics, caps, readouts)
    alloc = _allocation_block(view, plan, cset, est)
    creative = _creative_block(view, descs)
    user = f"CONTEXT\n{ctx}\n\nALLOCATION (computed by code)\n{alloc}\n\nCREATIVE FACTS\n{creative}"
    if revise_issues:
        user += "\n\nREVIEWER ISSUES TO FIX\n" + "\n".join(f"- {i}" for i in revise_issues)
    req = ModelRequest(role=ModelRole.AGENT, messages=(Message(role="system", content=_prompt(P_COMPOSE)),
                                                       Message(role="user", content=user)),
                       json_schema=_compose_schema(ledger, analyzable, campaign_ads), max_output_tokens=900,
                       purpose="compose_plan" if not revise_issues else "revise_plan", prompt_version=P_COMPOSE,
                       case_id=r.case_id, as_of=r.as_of)
    out, compose_error = None, None
    for attempt in range(2):  # one correction attempt on malformed output
        try:
            out = json.loads(gw.complete(case, req).text)
            break
        except ValueError as exc:
            compose_error = f"malformed compose reply: {exc}"
            req = req.model_copy(update={"max_output_tokens": 1200})
    row, notes = _merge(view, base, out, readouts, ledger, est, quotes)
    grounded = numbers_in(user)
    code_issues = [str(i) for i in check_allocations(view, row, resolved_caps(caps, limits, cset))
                   + check_unit_capacity(view, row)
                   + check_directives(view, row, cset) + check_comparisons(view, row, readouts)]
    ung = _ungrounded(row.rationale + " " + " ".join(c.finding or "" for c in row.comparisons), grounded)
    if ung:
        code_issues.append(f"numbers not found in the case evidence: {ung}")
    if out is None:
        code_issues.append(compose_error or "compose failed")
    case.event("validation", stage="decide", code_issues=code_issues, notes=notes)
    return {"row": json.loads(row.model_dump_json()), "cset": json.loads(cset.model_dump_json()),
            "code_issues": code_issues, "compose_ok": out is not None, "context": ctx, "allocation": alloc,
            "creative": creative}


def _merge(view, base: PlanRow, out: dict | None, readouts, ledger: EvidenceLedger, est, quotes):
    notes: list[str] = []
    if not out:
        return base.model_copy(update={"rationale": "Model composition failed; allocation computed under the "
                                                     "validated constraints. " + base.rationale.split(": ", 1)[-1]}), \
            ["compose failed"]
    rec = {c.comparison_id: c for c in readouts}
    comps: list[Comparison] = []
    for a in out.get("analyzed") or []:
        c = rec.get(a.get("comparison_id"))
        if c is None or not c.analyzable or not a.get("varied") or not a.get("finding"):
            notes.append(f"dropped analyzed entry {a.get('comparison_id')}")
            continue
        comps.append(Comparison(status="analyzed", comparison_id=c.comparison_id, arms=[x.arm_id for x in c.arms],
                                varied=a["varied"], held_fixed=a.get("held_fixed") or [], finding=a["finding"]))
    for p in (out.get("proposed") or [])[:1]:
        if not p.get("varied") or not p.get("decision_rule") or len(p.get("arms") or []) < 2:
            notes.append("dropped incomplete proposed test")
            continue
        extra = {}
        if est is not None:
            extra = {"estimated_cost_usd": est.estimated_cost_usd, "available_for_test_usd": est.available_for_test_usd,
                     "fits_budget": est.fits_budget}
            if quotes and quotes[0].result_deadline is not None:
                extra["fits_deadline"] = est.fits_deadline
        comps.append(Comparison(status="proposed", comparison_id=None, arms=p["arms"][:2], varied=p["varied"],
                                held_fixed=p.get("held_fixed") or [], decision_rule=p["decision_rule"], **extra))
    creative = [CreativeRecommendation(ad_variant_id=c.get("ad_id"), element=c["element"],
                                       proposed_change=c["proposed_change"], reason=c.get("reason"),
                                       source_id=c.get("ad_id")) for c in (out.get("creative") or [])
                if c.get("element") and c.get("proposed_change")]
    refs = {e.source_id: e for e in base.evidence_refs}
    for e in out.get("evidence") or []:
        if e.get("source_id") in ledger and e.get("detail"):
            refs.setdefault(e["source_id"], EvidenceRef(source_id=e["source_id"], detail=e["detail"]))
        else:
            notes.append(f"dropped evidence {e.get('source_id')}")
    for c in comps:
        if c.comparison_id:
            refs.setdefault(c.comparison_id, EvidenceRef(source_id=c.comparison_id, detail="Completed comparison readout."))
    kept = []
    for c in creative:  # a creative recommendation's ad must be a cited, visible source
        if c.source_id is None:
            kept.append(c)
        elif c.source_id in ledger:
            refs.setdefault(c.source_id, EvidenceRef(source_id=c.source_id,
                                                     detail=f"Campaign ad inspected (copy and media): {c.element}."))
            kept.append(c)
        else:
            notes.append(f"dropped creative recommendation for unknown ad {c.source_id}")
    creative = kept
    rationale = (out.get("rationale") or "").strip() or base.rationale
    row = base.model_copy(update={"comparisons": comps, "creative_recommendations": creative,
                                  "evidence_refs": list(refs.values()), "rationale": rationale})
    return PlanRow.model_validate(row.model_dump()), notes


def _evaluate(case, gw: ModelGateway, view: AsOfView, draft: dict) -> dict:
    row = draft["row"]
    summary = {"allocations": row["allocations"], "unallocated_budget_usd": row["unallocated_budget_usd"],
               "rationale": row["rationale"], "comparisons": row["comparisons"],
               "creative_recommendations": row["creative_recommendations"]}
    user = (f"CONTEXT\n{draft['context']}\n\nALLOCATION (computed by code)\n{draft['allocation']}\n\nDECISION TO "
            f"REVIEW\n{json.dumps(summary, ensure_ascii=False)}\n\nAUTOMATIC CHECKS\n"
            + ("\n".join(draft["code_issues"]) or "none"))
    schema = {"type": "object", "required": ["verdict", "issues"], "properties": {
        "verdict": {"enum": ["pass", "revise"]}, "issues": {"type": "array", "items": {"type": "string"}, "maxItems": 4}}}
    req = ModelRequest(role=ModelRole.EVALUATOR, messages=(Message(role="system", content=_prompt(P_EVAL)),
                                                           Message(role="user", content=user)),
                       json_schema=schema, max_output_tokens=250, purpose="evaluate_plan", prompt_version=P_EVAL,
                       case_id=view.case_id, as_of=view.as_of)
    try:
        out = json.loads(gw.complete(case, req).text)
        verdict = out.get("verdict") if out.get("verdict") in ("pass", "revise") else "revise"
        res = {"verdict": verdict, "issues": [str(i) for i in out.get("issues") or []][:4], "ok": True}
    except (ValueError, AttributeError) as exc:
        res = {"verdict": "error", "issues": [f"evaluator reply unusable: {exc}"], "ok": False}
    if draft["code_issues"] and res["verdict"] == "pass":  # code findings always need a fix attempt
        res["verdict"], res["issues"] = "revise", res["issues"] + draft["code_issues"][:2]
    case.event("validation", stage="evaluate", **res)
    return res


def _media_relevant(repo: Repository, cid: str) -> bool:
    """Fast mode describes media only for cases whose request needs a judgement (creative, test or A/B review)."""
    view = AsOfView.for_case(repo, cid)
    return needs_judge(judge_needs(view, analyze_comparisons(view, compute_case_metrics(view))))


# ------------------------------------------------------------------ orchestration
def run_agent(settings: Settings, case_ids: list[str] | None = None, out_dir: Path | None = None,
              phases: tuple[str, ...] = PHASES, write_submission: bool = False) -> AgentResult:
    need = {"creative": ModelRole.CREATIVE, "decide": ModelRole.AGENT, "evaluate": ModelRole.EVALUATOR,
            "revise": ModelRole.AGENT, "fast": ModelRole.AGENT}
    for ph in phases:  # refuse before anything is written
        cfg = settings.models.for_role(need[ph])
        if cfg.provider is not ProviderKind.OLLAMA or not settings.model_calls_enabled:
            raise ValueError(f"phase {ph!r} needs a local Ollama model for the {need[ph].value} role with "
                             "model_calls_enabled = true (use --config code/config/ollama.toml); mock providers "
                             "are for tests and the offline baseline only")
    out_dir = (out_dir or settings.resolve(settings.paths.work_dir) / "agent").resolve()
    if out_dir == REPO_ROOT.resolve():
        raise ValueError("agent work files never go to the repository root")
    dataset = settings.resolve(settings.paths.dataset_dir)
    repo = Repository(dataset)
    cache_dir = settings.resolve(settings.cache.dir) / "creative"
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    stats: dict[str, dict] = {}
    try:
        scored = {c: r for c, r in repo.requests.items() if r.split == "scored"}
        ids = case_ids or list(scored)
        unknown = [c for c in ids if c not in repo.requests]
        if unknown:
            raise ValueError(f"unknown case IDs: {unknown}")
        fp, components = run_fingerprint(settings, MODE_AGENT)
        drafts, evals, finals = out_dir / "drafts", out_dir / "evals", out_dir / "rows"
        store = RowStore(finals, fp, MODE_AGENT)

        prog = Progress(out_dir)

        def phase_run(name: str) -> RunContext:
            return RunContext(settings, run_id=f"{stamp}-{name}", traces_dir=out_dir / "traces")

        def fresh(path: Path) -> dict | None:
            d = _json(path)
            return d if d and d.get("fingerprint") == fp else None

        if "creative" in phases:
            run = phase_run("creative")
            gw = _gateway(run, ModelRole.CREATIVE, settings)
            paths = sorted({p for c in ids if "fast" not in phases or _media_relevant(repo, c)
                            for a in AsOfView.for_case(repo, c).ads.values()
                            if a.campaign_id == repo.requests[c].campaign_id and a.ad_source == "campaign"
                            for p in a.media_paths})
            t0, n_ok, n_fail = time.perf_counter(), 0, 0
            prog.phase("creative", gw.provider.model, len(paths))
            for p in paths:
                prog.start(p)
                d = describe(dataset / p, dataset, run, gw, cache_dir)
                n_ok, n_fail = n_ok + (d.status == "described"), n_fail + (d.status != "described")
                prog.done(p, "ok" if d.status == "described" else d.status)
            prog.end()
            run.finish()
            _unload(gw)
            stats["creative"] = {"files": len(paths), "described": n_ok, "failed": n_fail,
                                 "seconds": round(time.perf_counter() - t0, 1)}
        descs = load_descriptions(cache_dir)

        if "decide" in phases:
            run = phase_run("decide")
            gw = _gateway(run, ModelRole.AGENT, settings)
            t0, done = time.perf_counter(), 0
            prog.phase("decide", gw.provider.model, len(ids))
            for cid in ids:
                if store.get(cid) or fresh(drafts / f"{cid}.json"):
                    prog.skip(cid, "draft or row already done")
                    continue
                prog.start(cid)
                view = AsOfView.for_case(repo, cid)
                case = run.start_case(cid, view.as_of, mode=MODE_AGENT, campaign_id=view.request.campaign_id,
                                      budget_usd=view.request.budget_usd, question=view.request.question)
                try:
                    d = _decide(case, gw, view, descs)
                    _write(drafts / f"{cid}.json", {"fingerprint": fp, "revised": False, **d})
                    case.end("ok")
                    done += 1
                    prog.done(cid, "ok")
                except LimitReached:
                    case.end("limit")
                    prog.done(cid, "limit")
                except Exception as exc:  # traced; the case has no draft and is retried next run
                    case.event("error", where="decide", error=f"{type(exc).__name__}: {exc}"[:400])
                    case.end("error")
                    prog.done(cid, f"error {type(exc).__name__}")
            prog.end()
            run.finish()
            _unload(gw)
            stats["decide"] = {"cases": done, "seconds": round(time.perf_counter() - t0, 1)}

        if "evaluate" in phases:
            run = phase_run("evaluate")
            gw = _gateway(run, ModelRole.EVALUATOR, settings)
            t0, done = time.perf_counter(), 0
            prog.phase("evaluate", gw.provider.model, len(ids))
            for cid in ids:
                draft = fresh(drafts / f"{cid}.json")
                if draft is None or store.get(cid) or fresh(evals / f"{cid}.json"):
                    prog.skip(cid, "no draft" if draft is None else "already evaluated")
                    continue
                prog.start(cid)
                view = AsOfView.for_case(repo, cid)
                case = run.start_case(cid, view.as_of, mode=MODE_AGENT, phase="evaluate")
                try:
                    _write(evals / f"{cid}.json", {"fingerprint": fp, **_evaluate(case, gw, view, draft)})
                    case.end("ok")
                    done += 1
                    prog.done(cid, "ok")
                except Exception as exc:
                    case.event("error", where="evaluate", error=f"{type(exc).__name__}: {exc}"[:400])
                    case.end("error")
                    prog.done(cid, f"error {type(exc).__name__}")
            prog.end()
            run.finish()
            _unload(gw)
            stats["evaluate"] = {"cases": done, "seconds": round(time.perf_counter() - t0, 1)}

        if "revise" in phases:
            run = phase_run("revise")
            gw = None
            t0, revised, final = time.perf_counter(), 0, 0
            prog.phase("revise", settings.models.for_role(ModelRole.AGENT).model, len(ids))
            for cid in ids:
                draft, ev = fresh(drafts / f"{cid}.json"), fresh(evals / f"{cid}.json")
                if draft is None or ev is None or store.get(cid):
                    prog.skip(cid, "row already final" if store.get(cid) else "no draft or evaluation")
                    continue
                prog.start(cid)
                view = AsOfView.for_case(repo, cid)
                case = run.start_case(cid, view.as_of, mode=MODE_AGENT, phase="revise")
                try:
                    if ev["verdict"] == "revise" and not draft["revised"] and settings.limits.max_revisions > 0:
                        gw = gw or _gateway(run, ModelRole.AGENT, settings)
                        case.record_revision("evaluator", issues=ev["issues"])
                        d = _decide(case, gw, view, descs, revise_issues=ev["issues"], saved=draft)
                        draft = {"fingerprint": fp, "revised": True, **d}
                        _write(drafts / f"{cid}.json", draft)
                        revised += 1
                    row = PlanRow.model_validate(draft["row"])
                    issues = record_case_row(case, row, store, view.request)
                    case.event("validation", stage="final", evaluator=ev["verdict"], revised=draft["revised"],
                               remaining_code_issues=draft["code_issues"])
                    final += not issues
                    case.end("ok" if not issues else "invalid")
                    prog.done(cid, "ok" if not issues else "invalid")
                except Exception as exc:
                    case.event("error", where="revise", error=f"{type(exc).__name__}: {exc}"[:400])
                    case.end("error")
                    prog.done(cid, f"error {type(exc).__name__}")
            prog.end()
            run.finish()
            if gw is not None:
                _unload(gw)
            stats["revise"] = {"revised": revised, "final_rows": final, "seconds": round(time.perf_counter() - t0, 1)}

        if "fast" in phases:
            run = phase_run("fast")
            holder: dict = {}

            def get_gw() -> ModelGateway:
                if "gw" not in holder:
                    holder["gw"] = _gateway(run, ModelRole.AGENT, settings)
                return holder["gw"]
            t0, final, failed, n_ai = time.perf_counter(), 0, 0, 0
            verdicts: dict[str, int] = {}
            prog.phase("fast", settings.models.for_role(ModelRole.AGENT).model, len(ids))
            for cid in ids:
                if store.get(cid) and fresh(evals / f"{cid}.json"):
                    prog.skip(cid, "row already final")
                    continue
                prog.start(cid)
                view = AsOfView.for_case(repo, cid)
                case = run.start_case(cid, view.as_of, mode=MODE_AGENT, phase="fast",
                                      campaign_id=view.request.campaign_id, budget_usd=view.request.budget_usd,
                                      question=view.request.question)
                try:
                    d = decide_fast(case, holder.get("gw"), view, descs, get_gw=get_gw)
                    row = PlanRow.model_validate(d["row"])
                    issues = record_case_row(case, row, store, view.request)
                    ev = {"fingerprint": fp, "case_id": cid, **d["eval"], "ai": d["ai"], "flags": d["flags"],
                          "deadline": d["deadline"], "notes": d["notes"],
                          "contract_issues": [str(i) for i in issues]}
                    _write(evals / f"{cid}.json", ev)
                    n_ai += d["ai"]["binder"] or d["ai"]["judge"]
                    verdicts[d["eval"]["verdict"]] = verdicts.get(d["eval"]["verdict"], 0) + 1
                    final += not issues
                    failed += bool(issues)
                    case.end("ok" if not issues else "invalid")
                    prog.done(cid, f"{'ok' if not issues else 'invalid'} {d['eval']['verdict']}"
                              f"{' ai' if d['ai']['binder'] or d['ai']['judge'] else ''}")
                except LimitReached:
                    case.end("limit")
                    failed += 1
                    prog.done(cid, "limit")
                except Exception as exc:  # traced; the case has no row and is retried next run
                    case.event("error", where="fast", error=f"{type(exc).__name__}: {exc}"[:400])
                    case.end("error")
                    failed += 1
                    prog.done(cid, f"error {type(exc).__name__}")
            prog.end()
            run.finish()
            if "gw" in holder:
                _unload(holder["gw"])
            stats["fast"] = {"final_rows": final, "failed": failed, "cases_with_model_calls": n_ai,
                             "verdicts": verdicts, "seconds": round(time.perf_counter() - t0, 1)}

        out_csv, ok, issues, wrote = None, None, [], False
        if case_ids is None and store.done(ids) == set(ids):
            out_csv = out_dir / "output.csv"
            assemble_output(store, ids, out_csv)
            report = validate_file(out_csv, scored)
            ok, issues = report.ok, [str(i) for i in report.issues[:50]]
            if write_submission and ok:
                shutil.copyfile(out_csv, settings.resolve(settings.paths.output_csv))
                wrote = True
        return AgentResult(fingerprint=fp, phases=stats, total_cases=len(ids), final_rows=len(store.done(ids)),
                           output_csv=str(out_csv) if out_csv else None, contract_ok=ok, contract_issues=issues,
                           submission_written=wrote)
    finally:
        repo.close()
