"""Evaluation side only: run the offline baseline on the 37 sample requests and compare with the official plans.

The production pipeline runs exactly as for scored cases (it never sees labels). This module then reads the label
file and the run's traces to classify each case (exact / partial / miss) and diagnose every difference from the
baseline's own decision log.
"""

from __future__ import annotations

import collections
import csv
import json
from pathlib import Path

from agent.config import REPO_ROOT, load_settings
from agent.data import Repository
from agent.pipeline import run_pipeline
from agent.tracing import read_trace

SAMPLE_LABELS = REPO_ROOT / "dataset" / "sample_output.csv"
OUT = REPO_ROOT / "code" / ".work" / "offline" / "samples"


def _alloc(cells_json: str) -> dict[tuple[str, str], float]:
    return {(a["ad_variant_id"], a["scope"]["scope_id"]): float(a["allocation_usd"]) for a in json.loads(cells_json)}


def compare(out_dir: Path = OUT) -> dict:
    repo = Repository(REPO_ROOT / "dataset")
    sample_ids = [c for c, r in repo.requests.items() if r.split == "sample"]
    repo.close()
    result = run_pipeline(load_settings(), case_ids=sample_ids, out_dir=out_dir)
    labels = {r["case_id"]: r for r in csv.DictReader(SAMPLE_LABELS.open(encoding="utf-8", newline=""))}
    traces = {f.stem: read_trace(f) for f in sorted((out_dir / "traces").glob("*/*.jsonl")) if f.name != "usage.jsonl"}
    rows = {}
    for f in (out_dir / "rows").glob("*.json"):
        cells = json.loads(f.read_text())["cells"]
        rows[cells["case_id"]] = cells
    cases, causes = [], collections.Counter()
    for cid in sample_ids:
        exp, got = _alloc(labels[cid]["allocations_json"]), _alloc(rows[cid]["allocations_json"])
        plan = next(e.data["plan"] for e in traces[cid] if e.type == "allocation")
        if exp == got:
            verdict = "exact"
        elif set(exp) & set(got):
            verdict = "partial"
        else:
            verdict = "miss"
        diffs = []
        if plan["abstained_case"]:
            diffs.append(f"case abstained: {plan['abstained_case']} ({'; '.join(plan['unresolved_rules'])[:160]})")
            causes["binding request rule (needs agent)"] += bool(exp)
        for key in sorted(set(exp) | set(got)):
            e, g = exp.get(key), got.get(key)
            if e == g:
                continue
            why = plan["excluded"].get(f"{key[0]}|{key[1]}", "")
            if g is None and not plan["abstained_case"]:
                diffs.append(f"{key}: sample funds ${e:g}, baseline excluded it ({why or 'not a candidate'})")
                causes[why.split(":")[0] or "not a candidate"] += 1
            elif e is None:
                binding = next((f["binding_cap"] for f in plan["funded"]
                                if (f["ad_id"], f["scope_id"]) == key), "")
                diffs.append(f"{key}: baseline funds ${g:g} ({binding}), sample does not")
                causes["baseline funds what the sample does not"] += 1
            elif g is not None:
                diffs.append(f"{key}: amount ${g:g} vs sample ${e:g}")
                causes["amount differs"] += 1
        cases.append({"case_id": cid, "verdict": verdict,
                      "sample_unallocated": float(labels[cid]["unallocated_budget_usd"]),
                      "baseline_unallocated": float(rows[cid]["unallocated_budget_usd"]), "differences": diffs})
    verdicts = collections.Counter(c["verdict"] for c in cases)
    return {"pipeline_failed": result.failed, "verdicts": dict(verdicts), "causes": dict(causes.most_common()),
            "cases": cases}


def write_report(r: dict, path: Path) -> None:
    lines = ["# Offline baseline vs official samples (evaluation side, experimental benchmark)", "",
             f"Verdicts: {r['verdicts']}", "", "Difference causes: " + json.dumps(r["causes"]), "",
             "| case | verdict | unallocated (baseline / sample) | differences |", "|---|---|---|---|"]
    for c in r["cases"]:
        d = "<br>".join(c["differences"]) or "none"
        lines.append(f"| {c['case_id']} | {c['verdict']} | {c['baseline_unallocated']:g} / {c['sample_unallocated']:g} "
                     f"| {d} |")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    report = compare()
    write_report(report, OUT / "baseline_vs_samples.md")
    print(json.dumps({k: report[k] for k in ("pipeline_failed", "verdicts", "causes")}, indent=2))
    print(f"report: {OUT / 'baseline_vs_samples.md'}")
