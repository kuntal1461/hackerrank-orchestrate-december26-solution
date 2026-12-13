"""Benchmark record for a run, and comparison of a candidate run against a reference run (evaluation side).

Per run: budget utilisation, funded cases, constraint violations (allocation, unit-capacity and comparison checks,
re-derived from the as_of view), evidence correctness, unresolved requirements (from the runtime traces), and
comparisons produced. Against a reference (normally the offline deterministic baseline): allocation agreement
and the cases the candidate changes - "improved" means it places more money with zero violations, or resolves
requirements the reference left unresolved. None of this is recommendation accuracy; labels are not read here.

    python3 -m evaluation.benchmark CANDIDATE_DIR [REFERENCE_DIR]
"""

from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from agent.config import REPO_ROOT
from agent.data import AsOfView, Repository
from agent.experiments.ab import analyze_comparisons
from agent.metrics import compute_case_metrics
from agent.optimize.constraints import resolve_caps
from agent.output.writer import parse_cells
from agent.tracing import read_trace
from agent.validate.allocation import check_allocations
from agent.validate.plan_checks import check_comparisons, check_unit_capacity

OFFLINE = REPO_ROOT / "code" / ".work" / "offline"


def _latest_traces(out_dir: Path) -> dict[str, list]:
    latest: dict[str, list] = {}
    for f in sorted(p for p in (out_dir / "traces").glob("*/*.jsonl") if p.name != "usage.jsonl"):
        latest[f.stem] = read_trace(f)
    return latest


def _unresolved(events) -> list[str]:
    out = []
    for e in events:
        if e.type == "allocation":
            plan = e.data.get("plan", {})
            out += list(plan.get("unresolved_rules", []))
            out += [f"{k}: {v}" for k, v in plan.get("excluded", {}).items() if "unresolved" in v]
        if e.type == "validation" and e.data.get("stage") == "bind_constraints":
            out += [f"{u.get('source_id')}: {u.get('why')}" for u in e.data.get("unresolved", [])]
    return sorted(set(out))


def score_run(out_dir: Path, dataset: Path = REPO_ROOT / "dataset") -> dict:
    repo = Repository(dataset)
    traces = _latest_traces(out_dir)
    cases: dict[str, dict] = {}
    try:
        with (out_dir / "output.csv").open(encoding="utf-8", newline="") as fh:
            for cells in csv.DictReader(fh):
                row = parse_cells(cells)
                view = AsOfView.for_case(repo, row.case_id)
                metrics = compute_case_metrics(view)
                issues = check_allocations(view, row, resolve_caps(view)) + check_unit_capacity(view, row) + \
                    check_comparisons(view, row, analyze_comparisons(view, metrics))
                visible = view.source_ids()
                cases[row.case_id] = {
                    "budget": view.request.budget_usd, "allocated": row.allocated_usd,
                    "pairs": sorted((a.ad_variant_id, a.scope.scope_id, a.allocation_usd) for a in row.allocations),
                    "violations": [f"{i.code}: {i.message}" for i in issues],
                    "bad_evidence": [e.source_id for e in row.evidence_refs if e.source_id not in visible],
                    "comparisons": len(row.comparisons), "creative": len(row.creative_recommendations),
                    "unresolved": _unresolved(traces.get(row.case_id, [])),
                }
    finally:
        repo.close()
    budget = sum(c["budget"] for c in cases.values())
    allocated = sum(c["allocated"] for c in cases.values())
    return {
        "dir": str(out_dir), "cases": cases,
        "summary": {
            "records": len(cases), "budget_usd": round(budget, 2), "allocated_usd": round(allocated, 2),
            "budget_utilisation_pct": round(100 * allocated / budget, 2) if budget else None,
            "funded_cases": sum(bool(c["pairs"]) for c in cases.values()),
            "cases_with_violations": sum(bool(c["violations"]) for c in cases.values()),
            "violations": sum(len(c["violations"]) for c in cases.values()),
            "cases_with_bad_evidence": sum(bool(c["bad_evidence"]) for c in cases.values()),
            "cases_with_unresolved": sum(bool(c["unresolved"]) for c in cases.values()),
            "unresolved_items": sum(len(c["unresolved"]) for c in cases.values()),
            "cases_with_comparisons": sum(bool(c["comparisons"]) for c in cases.values()),
            "cases_with_creative": sum(bool(c["creative"]) for c in cases.values()),
        },
    }


def compare(candidate: dict, reference: dict) -> dict:
    cand, ref = candidate["cases"], reference["cases"]
    common = sorted(set(cand) & set(ref))
    same = [c for c in common if cand[c]["pairs"] == ref[c]["pairs"]]
    improved, regressed = [], []
    for c in common:
        a, b = cand[c], ref[c]
        if a["violations"] and not b["violations"]:
            regressed.append(c)
        elif not a["violations"] and (a["allocated"] > b["allocated"] + 1e-9 or len(a["unresolved"]) < len(b["unresolved"])
                                      or a["comparisons"] > b["comparisons"]):
            improved.append(c)
    return {"common": len(common), "allocation_agreement": len(same),
            "allocation_agreement_pct": round(100 * len(same) / len(common), 2) if common else None,
            "improved_cases": improved, "regressed_cases": regressed,
            "changed_cases": [c for c in common if c not in same]}


def write_report(candidate: dict, reference: dict | None, path: Path) -> None:
    lines = ["# Benchmark record (evaluation side; not recommendation accuracy)", "",
             f"Candidate: `{candidate['dir']}`", "", "| measure | candidate |" + (" reference |" if reference else ""),
             "|---|---|" + ("---|" if reference else "")]
    for k, v in candidate["summary"].items():
        lines.append(f"| {k} | {v} |" + (f" {reference['summary'][k]} |" if reference else ""))
    if reference:
        cmp_ = compare(candidate, reference)
        lines += ["", f"Reference: `{reference['dir']}`", "",
                  f"- Allocation agreement: {cmp_['allocation_agreement']}/{cmp_['common']} "
                  f"({cmp_['allocation_agreement_pct']}%)",
                  f"- Improved cases (more money placed or fewer unresolved items, zero violations): "
                  f"{len(cmp_['improved_cases'])} {cmp_['improved_cases'][:30]}",
                  f"- Regressed cases (new violations): {len(cmp_['regressed_cases'])} {cmp_['regressed_cases'][:30]}"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    cand_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else OFFLINE
    ref_dir = Path(sys.argv[2]) if len(sys.argv) > 2 else None
    cand = score_run(cand_dir)
    ref = score_run(ref_dir) if ref_dir else None
    write_report(cand, ref, cand_dir / "benchmark.md")
    print(json.dumps({"candidate": cand["summary"], "reference": ref["summary"] if ref else None,
                      "comparison": {k: (v if not isinstance(v, list) else len(v)) for k, v in
                                     compare(cand, ref).items()} if ref else None}, indent=2))
