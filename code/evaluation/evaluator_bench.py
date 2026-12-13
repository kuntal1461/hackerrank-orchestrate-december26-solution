"""Evaluator comparison (M03-T05): the same saved pilot drafts reviewed by several local models.

    cd code && python3 -m evaluation.evaluator_bench --config config/ollama.toml llama3.1:8b mistral:latest qwen3:4b

For each model and draft: verdict, number of issues, numbers cited in issues that appear nowhere in the case
evidence given to the evaluator (an ungrounded-claim signal), wall time and tokens. Real local inference only;
results go to code/.work/bench/evaluator-<stamp>/. Models are stopped after their run (one loaded at a time).
"""

from __future__ import annotations

import argparse
import json
import subprocess
import time
from pathlib import Path

from agent.agent_pipeline import _evaluate, _ungrounded
from agent.config import CODE_DIR, ModelRole, load_settings
from agent.data import AsOfView, Repository
from agent.evidence.ledger import numbers_in
from agent.llm.gateway import ModelGateway
from agent.llm.ollama import OllamaProvider
from agent.tracing import RunContext
from evaluation.pilot_summary import recheck


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("models", nargs="+")
    ap.add_argument("--config", default=str(CODE_DIR / "config" / "ollama.toml"))
    ap.add_argument("--agent-dir", default=str(CODE_DIR / ".work" / "agent"))
    a = ap.parse_args()
    settings = load_settings(a.config)
    drafts = sorted(Path(a.agent_dir, "drafts").glob("*.json"))
    out_dir = CODE_DIR / ".work" / "bench" / f"evaluator-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}"
    repo = Repository(settings.resolve(settings.paths.dataset_dir))
    results = []
    try:
        for model in a.models:
            s = load_settings(a.config, environ={"ORCH_EVALUATOR_MODEL": model, "ORCH_CACHE_ENABLED": "false"})
            run = RunContext(s, run_id=model.replace(":", "_"), traces_dir=out_dir, environ={})
            gw = ModelGateway(run, ModelRole.EVALUATOR, OllamaProvider(s.models.evaluator), cache=None)
            per = []
            t_model = time.perf_counter()
            for f in drafts:
                draft = json.loads(f.read_text(encoding="utf-8"))
                cid = f.stem
                draft["code_issues"] = recheck(repo, cid, draft)  # current independent checks, same for every model
                view = AsOfView.for_case(repo, cid)
                case = run.start_case(cid, view.as_of, phase="evaluator_bench")
                t0 = time.perf_counter()
                res = _evaluate(case, gw, view, draft)
                case.end("ok")
                grounded = numbers_in(draft["context"] + " " + draft["allocation"] + " " + json.dumps(draft["row"]))
                ung = sorted({n for i in res["issues"] for n in _ungrounded(i, grounded)})
                per.append({"case_id": cid, "verdict": res["verdict"], "issues": res["issues"],
                            "ungrounded_numbers": ung, "seconds": round(time.perf_counter() - t0, 1)})
            summary = run.finish()
            subprocess.run(["ollama", "stop", model], capture_output=True)
            n = len(per)
            results.append({
                "model": model, "cases": n, "pass": sum(p["verdict"] == "pass" for p in per),
                "revise": sum(p["verdict"] == "revise" for p in per), "error": sum(p["verdict"] == "error" for p in per),
                "issues": sum(len(p["issues"]) for p in per),
                "cases_with_ungrounded_numbers": sum(1 for p in per if p["ungrounded_numbers"]), "wall_s": round(time.perf_counter() - t_model, 1),
                "summary": json.loads(summary.model_dump_json()) if hasattr(summary, "model_dump_json") else None,
                "per_case": per})
            print(json.dumps({k: v for k, v in results[-1].items() if k not in ("per_case", "summary")}), flush=True)
    finally:
        repo.close()
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "evaluator_bench.json").write_text(json.dumps(results, indent=1, default=str), encoding="utf-8")
    print(out_dir)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
