"""Local model benchmark (M03-T04). Real inference through the gateway; every call is traced with real tokens and
timings under code/.work/bench/<run_id>/. Probes use scored cases whose correct reading is unambiguous from the
text itself (no labels): checks are on grounded numbers and directive types, scored by validated output only.

    python3 -m evaluation.model_bench llama3.1:8b mistral:latest phi3:3.8b qwen3-vl:4b-instruct
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
from pathlib import Path

from agent.config import REPO_ROOT, ModelRole, Paths, Settings, load_settings
from agent.constraints.binder import bind
from agent.constraints.micro_binder import bind_micro
import os
from agent.context import render_context
from agent.data import AsOfView, Repository
from agent.evidence.ledger import EvidenceLedger
from agent.experiments.ab import analyze_comparisons
from agent.llm.gateway import ModelGateway
from agent.llm.ollama import OllamaProvider
from agent.llm.types import Message, ModelRequest
from agent.metrics import compute_case_metrics
from agent.optimize.constraints import resolve_caps
from agent.tracing.run import RunContext

BENCH = REPO_ROOT / "code" / ".work" / "bench"


def _has(cset, kind, **want) -> bool:
    for d in cset.directives:
        if d.type == kind and all(abs(getattr(d, k) - v) < 1e-9 if isinstance(v, (int, float)) and
                                  not isinstance(v, bool) else getattr(d, k) == v for k, v in want.items()):
            return True
    return False


def _resolves(cset, limit_id) -> bool:
    return any((d.type == "limit_status" and d.limit_id == limit_id and d.status == "binding")
               or (d.type == "spend_cap" and d.cite.source_id == limit_id and abs(d.max_usd - 47) < 1e-9)
               for d in cset.directives)


PROBES = {  # case -> list of (check name, predicate on the validated ConstraintSet)
    "case_50": [
        ("limit ad-limit_10 resolved as current $47 cap", lambda c: _resolves(c, "ad-limit_10")),
        ("test quote numbers grounded (22/6/15/34/18/2)", lambda c: _has(c, "test_quote", per_arm_usd=22,
                                                                         fixed_fees_usd=6, min_per_arm=15,
                                                                         per_arm_per_day=18, review_days=2)),
        ("sentence 0 not binding", lambda c: all(s.kind != "binding" for s in c.sentences if s.index == 0)),
        ("case not blocked", lambda c: not c.case_blocked),
    ],
    "case_43": [("min_confirmed_outcomes = 9", lambda c: _has(c, "min_confirmed_outcomes", n=9)),
                ("case not blocked", lambda c: not c.case_blocked)],
    "case_477": [("max_funded_placements = 1", lambda c: _has(c, "max_funded_placements", n=1))],
    "case_429": [("'spend only if both safety checks pass' covered", lambda c: not c.case_blocked)],
}

TOOL = {"type": "function", "function": {
    "name": "get_ad_limit", "description": "Return the full text of one spending limit by its ID.",
    "parameters": {"type": "object", "properties": {"limit_id": {"type": "string"}}, "required": ["limit_id"]}}}
ACTION_SCHEMA = {"type": "object", "properties": {"action": {"enum": ["get_ad_limit", "get_comparisons", "finish"]},
                                                  "limit_id": {"type": ["string", "null"]}},
                 "required": ["action", "limit_id"]}


def _ps() -> str:
    out = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout.strip().splitlines()
    return out[1] if len(out) > 1 else ""


def settings_for(model: str, out: Path, num_ctx: int = 8192) -> Settings:
    base = load_settings(environ={"ORCH_MODEL_CALLS_ENABLED": "true", "ORCH_CACHE_ENABLED": "false",
                                  "ORCH_AGENT_PROVIDER": "ollama", "ORCH_AGENT_MODEL": model,
                                  "ORCH_AGENT_NUM_CTX": str(num_ctx), "ORCH_AGENT_TIMEOUT_S": "600",
                                  "ORCH_AGENT_KEEP_ALIVE": "2m", "ORCH_LIMITS_MAX_OUTPUT_TOKENS_PER_CALL": "1500",
                                  "ORCH_LIMITS_MAX_MODEL_CALLS_PER_CASE": "12"})
    return base.model_copy(update={"paths": base.paths.model_copy(update={"traces_dir": out})})


def bench_model(model: str, repo: Repository, out: Path) -> dict:
    s = settings_for(model, out)
    run = RunContext(s, run_id=model.replace(":", "_").replace("/", "_"), traces_dir=out, environ={})
    provider = OllamaProvider(s.models.agent)
    gw = ModelGateway(run, ModelRole.AGENT, provider, cache=None)
    res = {"binder": os.environ.get("BENCH_BINDER", "micro"), "model": model, "digest": provider.digest, "capabilities": list(provider.capabilities), "probes": {}}
    t0 = time.perf_counter()
    for cid, checks in PROBES.items():
        view = AsOfView.for_case(repo, cid)
        m, caps = compute_case_metrics(view), resolve_caps(view)
        case = run.start_case(cid, view.as_of)
        ctx = render_context(view, m, caps, analyze_comparisons(view, m))
        t = time.perf_counter()
        try:
            if os.environ.get("BENCH_BINDER", "micro") == "micro":
                cset = bind_micro(case, gw, view, EvidenceLedger.from_view(view), caps)
            else:
                cset = bind(case, gw, view, EvidenceLedger.from_view(view), caps, ctx)
            res["probes"][cid] = {"source": cset.source, "accepted": len(cset.directives),
                                  "rejected": [r.why for r in cset.rejected],
                                  "checks": {name: bool(f(cset)) for name, f in checks},
                                  "seconds": round(time.perf_counter() - t, 1)}
            if cid == "case_50":
                res["loaded"] = _ps()
        except Exception as exc:  # recorded, never papered over
            res["probes"][cid] = {"error": f"{type(exc).__name__}: {exc}"[:300]}
        case.end("ok")
    # native tool calling vs. validated structured action selection
    case = run.start_case("tool_probe", None)
    ask = "Before deciding, look up the spending limit ad-limit_10. Use the tool."
    try:
        r = gw.complete(case, ModelRequest(role=ModelRole.AGENT, messages=(Message(role="user", content=ask),),
                                           tools=(TOOL,), max_output_tokens=200, purpose="tool_probe"))
        res["native_tool_call_ok"] = any(c["name"] == "get_ad_limit" and (c["arguments"] or {}).get("limit_id") ==
                                         "ad-limit_10" for c in r.tool_calls)
    except Exception as exc:
        res["native_tool_call_ok"] = f"error: {type(exc).__name__}: {str(exc)[:120]}"
    try:
        r = gw.complete(case, ModelRequest(role=ModelRole.AGENT, messages=(Message(
            role="user", content=ask.replace("Use the tool.", "Reply with the next action as JSON.")),),
            json_schema=ACTION_SCHEMA, max_output_tokens=100, purpose="action_probe"))
        a = json.loads(r.text)
        res["structured_action_ok"] = a.get("action") == "get_ad_limit" and a.get("limit_id") == "ad-limit_10"
    except Exception as exc:
        res["structured_action_ok"] = f"error: {type(exc).__name__}: {str(exc)[:120]}"
    case.end("ok")
    run.finish()
    live = [r for r in run.ledger.records if r.source == "live"]
    res["wall_s"] = round(time.perf_counter() - t0, 1)
    res["calls"] = len(live)
    res["input_tokens"] = sum(r.input_tokens for r in live)
    res["output_tokens"] = sum(r.output_tokens for r in live)
    tps = [r.meta.get("tokens_per_s") for r in live if r.meta.get("tokens_per_s")]
    res["gen_tokens_per_s_mean"] = round(sum(tps) / len(tps), 1) if tps else None
    pms = [(r.input_tokens / (r.meta["prompt_ms"] / 1000)) for r in live if r.meta.get("prompt_ms")]
    res["prompt_tokens_per_s_mean"] = round(sum(pms) / len(pms), 1) if pms else None
    res["load_ms_first"] = live[0].meta.get("load_ms") if live else None
    checks = [v for p in res["probes"].values() for v in p.get("checks", {}).values()]
    res["checks_passed"] = f"{sum(checks)}/{sum(len(c) for c in PROBES.values())}"
    res["schema_ok"] = sum(p.get("source") == "model" for p in res["probes"].values())
    return res


if __name__ == "__main__":
    models = sys.argv[1:] or ["llama3.1:8b"]
    out = BENCH / time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    repo = Repository(REPO_ROOT / "dataset")
    results = []
    try:
        for mdl in models:
            r = bench_model(mdl, repo, out)
            results.append(r)
            print(json.dumps(r, indent=1), flush=True)
            subprocess.run(["ollama", "stop", mdl], capture_output=True)  # one model in memory at a time
    finally:
        repo.close()
    out.mkdir(parents=True, exist_ok=True)
    (out / "bench.json").write_text(json.dumps(results, indent=1), encoding="utf-8")
