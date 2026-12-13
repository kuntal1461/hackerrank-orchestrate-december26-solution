"""Independent verification of an offline-baseline run (reads the produced CSV and traces, never the labels).

Checks every row: contract, budget arithmetic, known constraints, evidence visible at as_of; checks that each
processed case has a complete trace; summarises allocations and abstention reasons.
"""

from __future__ import annotations

import collections
import csv
import json
import sys
from pathlib import Path

from agent.config import REPO_ROOT
from agent.data import AsOfView, Repository
from agent.optimize.constraints import resolve_caps
from agent.output.writer import parse_cells
from agent.tracing import read_trace
from agent.validate.allocation import check_allocations
from agent.validate.contract import validate_file

REQUIRED_EVENTS = ("case_start", "context_built", "tool_call", "allocation", "validation", "case_end")


def check(out_dir: Path, dataset: Path = REPO_ROOT / "dataset") -> dict:
    repo = Repository(dataset)
    try:
        scored = {c: r for c, r in repo.requests.items() if r.split == "scored"}
        csv_path = out_dir / "output.csv"
        report = validate_file(csv_path, scored)
        with csv_path.open(encoding="utf-8", newline="") as fh:
            rows = list(csv.DictReader(fh))
        ids = [r["case_id"] for r in rows]
        constraint_issues, evidence_issues = [], []
        funded_cases, allocated, budget, reasons = 0, 0.0, 0.0, collections.Counter()
        for cells in rows:
            row = parse_cells(cells)
            view = AsOfView.for_case(repo, row.case_id)
            constraint_issues += [str(i) for i in check_allocations(view, row, resolve_caps(view))]
            visible = view.source_ids()
            evidence_issues += [f"{row.case_id}: {e.source_id}" for e in row.evidence_refs if e.source_id not in visible]
            funded_cases += bool(row.allocations)
            allocated += row.allocated_usd
            budget += view.request.budget_usd
            reasons[row.rationale.split(" because ", 1)[-1].rstrip(".")] += 1
        # traces: the latest event stream per case across runs
        latest: dict[str, list] = {}
        for f in sorted(p for p in (out_dir / "traces").glob("*/*.jsonl") if p.name != "usage.jsonl"):
            latest[f.stem] = read_trace(f)
        trace_gaps = [c for c in ids if c not in latest
                      or not all(any(e.type == t for e in latest[c]) for t in REQUIRED_EVENTS)
                      or latest[c][-1].type != "case_end"]
        summaries = [json.loads(p.read_text()) for p in sorted((out_dir / "traces").glob("*/run_summary.json"))]
        spend = sum(s["usage"]["cost_usd"] for s in summaries)
        return {
            "records": report.records, "unique_ids": len(set(ids)), "contract_ok": report.ok,
            "contract_issues": [str(i) for i in report.issues[:20]],
            "constraint_issues": constraint_issues, "evidence_issues": evidence_issues, "trace_gaps": trace_gaps,
            "funded_cases": funded_cases, "allocated_usd": round(allocated, 2), "budget_usd": round(budget, 2),
            "unallocated_reasons": dict(reasons.most_common()),
            "model_calls": sum(s["usage"]["calls_total"] for s in summaries),
            "model_cost_usd": spend, "runs": len(summaries),
        }
    finally:
        repo.close()


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else REPO_ROOT / "code" / ".work" / "offline"
    print(json.dumps(check(out), indent=2))
