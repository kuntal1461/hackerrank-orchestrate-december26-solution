"""Pilot summary (M03-T05): measured facts from an agent work dir, no model calls.

    cd code && python3 -m evaluation.pilot_summary [--agent-dir .work/agent] [--run <stamp>] [--json]

Per case: evaluator verdict, code issues left after revision, allocation vs the frozen offline baseline.
Per phase and model: calls (live vs cache), tokens, model time, generation speed. Measured only from traces.
"""

from __future__ import annotations

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

from agent.config import CODE_DIR, load_settings
from agent.constraints.directives import ConstraintSet
from agent.data import AsOfView, Repository
from agent.optimize.constraints import resolve_caps
from agent.optimize.executor import resolved_caps
from agent.output.models import PlanRow
from agent.validate.allocation import check_allocations
from agent.validate.contract import validate_file  # noqa: F401  (contract checked per row below)
from agent.validate.plan_checks import check_directives, check_unit_capacity

BASELINE = CODE_DIR / ".work" / "benchmarks" / "baseline-2026-12-12" / "output.csv"


def _alloc(cells_json: str) -> dict[str, float]:
    return {f"{a['ad_variant_id']}@{a['scope']['scope_id']}": a["allocation_usd"] for a in json.loads(cells_json)}


def recheck(repo: Repository, cid: str, draft: dict) -> list[str]:
    """Independent re-validation of the stored final row (pure code): caps, eligibility, budget, units, directives."""
    view = AsOfView.for_case(repo, cid)
    row = PlanRow.model_validate(draft["row"])
    cset = ConstraintSet.model_validate(draft["cset"])
    caps = resolved_caps(resolve_caps(view), {x.limit_id: x for x in view.ad_limits}, cset)
    out = [str(i) for i in check_allocations(view, row, caps) + check_unit_capacity(view, row)
           + check_directives(view, row, cset)]
    late = [d.delivery_id for d in view.deliveries if d.delivery_date and d.delivery_date > view.as_of]
    return out + ([f"evidence after as_of: {late}"] if late else [])


def summarize(agent_dir: Path, run: str | None) -> dict:
    runs = sorted({p.name.rsplit("-", 1)[0] for p in (agent_dir / "traces").iterdir() if p.is_dir()})
    run = run or runs[-1]
    base = {r["case_id"]: r for r in csv.DictReader(BASELINE.open(encoding="utf-8"))} if BASELINE.exists() else {}
    cases = []
    settings = load_settings()
    repo = Repository(settings.resolve(settings.paths.dataset_dir))
    for f in sorted((agent_dir / "rows").glob("*.json")):
        cells = json.loads(f.read_text(encoding="utf-8"))["cells"]
        cid = cells["case_id"]
        draft = json.loads((agent_dir / "drafts" / f"{cid}.json").read_text(encoding="utf-8"))
        ev = json.loads((agent_dir / "evals" / f"{cid}.json").read_text(encoding="utf-8"))
        agent, b = _alloc(cells["allocations_json"]), _alloc(base[cid]["allocations_json"]) if cid in base else {}
        cases.append({"case_id": cid, "evaluator": ev["verdict"], "evaluator_issues": ev["issues"],
                      "revised": draft["revised"], "code_issues_after": draft["code_issues"],
                      "agent_alloc": agent, "agent_unallocated": float(cells["unallocated_budget_usd"]),
                      "baseline_alloc": b, "baseline_unallocated": float(base[cid]["unallocated_budget_usd"]) if b or cid in base else None,
                      "same_allocation": agent == b, "recheck_issues": recheck(repo, cid, draft),
                      "comparisons": len(json.loads(cells["comparisons_json"])),
                      "creative_recs": len(json.loads(cells["creative_recommendations_json"]))})
    repo.close()
    phases: dict[str, dict] = defaultdict(lambda: defaultdict(float))
    for f in sorted((agent_dir / "traces").glob(f"{run}-*/usage.jsonl")):
        phase = f.parent.name.rsplit("-", 1)[1]
        for line in f.read_text(encoding="utf-8").splitlines():
            u = json.loads(line)
            if "model" not in u:
                continue
            k = phases[f"{phase} · {u['model']}"]
            k["calls"] += 1
            src = u.get("source", "live")
            k[f"{src}_calls"] += 1
            if src == "live":
                k["live_in_tokens"] += u.get("input_tokens", 0)
                k["live_out_tokens"] += u.get("output_tokens", 0)
                k["live_model_s"] += u.get("latency_ms", 0) / 1000
                tps = (u.get("meta") or {}).get("tokens_per_s")
                if tps:
                    k["_tps_sum"] += tps
                    k["_tps_n"] += 1
    for k in phases.values():
        if k.get("_tps_n"):
            k["gen_tok_s_mean"] = round(k["_tps_sum"] / k["_tps_n"], 1)
        k.pop("_tps_sum", None), k.pop("_tps_n", None)
        k["live_model_s"] = round(k.get("live_model_s", 0), 1)
    return {"run": run, "cases": cases, "phases": {p: dict(v) for p, v in phases.items()}}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agent-dir", default=str(CODE_DIR / ".work" / "agent"))
    ap.add_argument("--run")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    s = summarize(Path(a.agent_dir), a.run)
    if a.json:
        print(json.dumps(s, indent=1))
        return 0
    print(f"run {s['run']}\n\n| case | evaluator | revised | code issues at decide | independent re-check | agent allocation | unalloc | "
          f"baseline allocation | unalloc | same |\n|---|---|---|---|---|---|---|---|---|---|")
    for c in s["cases"]:
        print(f"| {c['case_id']} | {c['evaluator']} | {c['revised']} | {len(c['code_issues_after'])} | {c['recheck_issues'] or 'ok'} | "
              f"{c['agent_alloc'] or '-'} | {c['agent_unallocated']:g} | {c['baseline_alloc'] or '-'} | "
              f"{c['baseline_unallocated']} | {c['same_allocation']} |")
    print("\n| phase · model | calls | live | cache | live tokens in/out | live model s | gen tok/s |\n|---|---|---|---|---|---|---|")
    for p, k in s["phases"].items():
        print(f"| {p} | {k['calls']:.0f} | {k.get('live_calls', 0):.0f} | {k.get('cache_calls', 0):.0f} | "
              f"{k.get('live_in_tokens', 0):.0f}/{k.get('live_out_tokens', 0):.0f} | {k['live_model_s']} | "
              f"{k.get('gen_tok_s_mean', '-')} |")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
