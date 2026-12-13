"""Evaluation-side check of the official worked samples against the output contract.

This module lives in ``code/evaluation/`` because it reads the official label file. The production agent
(``code/agent``) never imports it and cannot open that file (Repository whitelist + label-leak test).
"""

from __future__ import annotations

import csv
import json
from pathlib import Path

from agent.config import REPO_ROOT
from agent.data import Repository
from agent.output.models import JSON_COLUMNS
from agent.output.writer import parse_cells, serialize_row
from agent.validate.contract import Issue, validate_file, validate_row

SAMPLE_LABELS = REPO_ROOT / "dataset" / "sample_output.csv"


def sample_requests(dataset_dir: Path = REPO_ROOT / "dataset"):
    repo = Repository(dataset_dir)
    try:
        return {c: r for c, r in repo.requests.items() if r.split == "sample"}
    finally:
        repo.close()


def check_samples() -> dict:
    """Validate every sample row, round-trip it through the writer, and validate the file as a whole."""
    reqs = sample_requests()
    with SAMPLE_LABELS.open(encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    issues: list[Issue] = []
    roundtrip_diffs: list[str] = []
    for cells in rows:
        row, row_issues = validate_row(cells, reqs[cells["case_id"]])
        issues += row_issues
        if row is None:
            continue
        again = serialize_row(row)
        for col in JSON_COLUMNS + ("unallocated_budget_usd",):
            if json.loads(again[col]) != json.loads(cells[col]):
                roundtrip_diffs.append(f"{cells['case_id']}/{col}")
        if again["rationale"] != cells["rationale"] or parse_cells(again) != row:
            roundtrip_diffs.append(f"{cells['case_id']}/rationale-or-model")
    file_report = validate_file(SAMPLE_LABELS, reqs)
    return {"rows": len(rows), "issues": issues, "roundtrip_diffs": roundtrip_diffs, "file_report": file_report}


if __name__ == "__main__":
    result = check_samples()
    print(f"{result['rows']} sample rows; {len(result['issues'])} row issue(s); "
          f"{len(result['roundtrip_diffs'])} round-trip diff(s); file issues: {len(result['file_report'].issues)}")
    for i in result["issues"][:20] + result["file_report"].issues[:20]:
        print(i)
