"""Structural contract validator for ``output.csv`` (SUBMISSION.md › Output CSV, OUTPUT_CONTRACT.md §6).

Structural only: file format, header, IDs, JSON shape, documented field types and enums, null discipline,
budget arithmetic, and metric names/operator/limit echoing the request. Whether the *decision* is right
(eligibility, caps, metric values, evidence dates) is the evaluator's job (M06-T01).

CLI: ``python3 -m agent.validate.contract output.csv`` (from ``code/``).
"""

from __future__ import annotations

import csv
import io
import json
import math
import sys
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping

from pydantic import ValidationError

from agent.data.models import Request
from agent.output.models import COLUMNS, JSON_COLUMNS, PlanRow
from agent.output.writer import RowStore, parse_cells, row_hash, serialize_row

HEADER = ",".join(COLUMNS)
BUDGET_TOL = 0.01


@dataclass(frozen=True)
class Issue:
    case_id: str | None
    column: str | None
    code: str
    message: str

    def __str__(self) -> str:
        where = "/".join(x for x in (self.case_id, self.column) if x)
        return f"[{self.code}] {where}: {self.message}" if where else f"[{self.code}] {self.message}"


def _loc_column(loc: tuple) -> str | None:
    head = str(loc[0]) if loc else None
    return {"allocations": "allocations_json", "decision_metrics": "decision_metrics_json",
            "creative_recommendations": "creative_recommendations_json", "comparisons": "comparisons_json",
            "evidence_refs": "evidence_refs_json"}.get(head, head)


def validate_row(cells: Mapping[str, Any], request: Request | None = None) -> tuple[PlanRow | None, list[Issue]]:
    """Validate one row's cells. With ``request``, also check budget arithmetic and request echoes."""
    cid = cells.get("case_id") or None
    issues: list[Issue] = []
    missing = [c for c in COLUMNS if c not in cells or cells[c] is None]
    if missing:
        return None, [Issue(cid, None, "missing_column", f"missing {missing}")]
    for col in JSON_COLUMNS:
        cell = cells[col]
        try:
            parsed = json.loads(cell)
        except ValueError as exc:
            issues.append(Issue(cid, col, "invalid_json", str(exc)))
            continue
        if not isinstance(parsed, list) or not all(isinstance(x, dict) for x in parsed):
            issues.append(Issue(cid, col, "not_array_of_objects", "cell must be a JSON array of objects"))
        elif "\n" in cell or "\r" in cell or cell != json.dumps(parsed, separators=(",", ":"), ensure_ascii=False):
            issues.append(Issue(cid, col, "not_compact", "JSON must be compact and single-line"))
    try:
        unalloc = float(cells["unallocated_budget_usd"])
        if not math.isfinite(unalloc):
            raise ValueError
    except (TypeError, ValueError):
        issues.append(Issue(cid, "unallocated_budget_usd", "invalid_number", repr(cells["unallocated_budget_usd"])))
    if issues:
        return None, issues
    try:
        row = parse_cells(cells)
    except ValidationError as exc:
        for e in exc.errors():
            issues.append(Issue(cid, _loc_column(e["loc"]), "schema",
                                f"{'.'.join(map(str, e['loc']))}: {e['msg']}"))
        return None, issues
    if request is not None:
        issues += _request_checks(row, request)
    return row, issues


def _request_checks(row: PlanRow, req: Request) -> list[Issue]:
    out: list[Issue] = []
    cid = row.case_id
    if cid != req.case_id:
        out.append(Issue(cid, "case_id", "case_mismatch", f"row is for {cid}, request is {req.case_id}"))
    total = row.allocated_usd + row.unallocated_budget_usd
    if abs(total - req.budget_usd) > BUDGET_TOL:
        out.append(Issue(cid, "unallocated_budget_usd", "budget_mismatch",
                         f"allocations {row.allocated_usd:g} + unallocated {row.unallocated_budget_usd:g} "
                         f"!= budget {req.budget_usd:g}"))
    for i, m in enumerate(row.decision_metrics):
        if m.primary.name != req.objective:
            out.append(Issue(cid, "decision_metrics_json", "primary_name",
                             f"[{i}] primary.name {m.primary.name!r} != objective {req.objective!r}"))
        s = m.secondary
        if (s.name, s.operator) != (req.secondary_metric, req.secondary_operator) or \
                abs(s.limit - req.secondary_limit_pct) > 1e-9:
            out.append(Issue(cid, "decision_metrics_json", "secondary_echo",
                             f"[{i}] secondary {s.name} {s.operator} {s.limit:g} != request "
                             f"{req.secondary_metric} {req.secondary_operator} {req.secondary_limit_pct:g}"))
    return out


@dataclass
class Report:
    records: int
    issues: list[Issue]

    @property
    def ok(self) -> bool:
        return not self.issues


def validate_file(path: Path, requests: Mapping[str, Request]) -> Report:
    """Validate a whole ``output.csv`` against the scored requests (one record per scored case_id)."""
    issues: list[Issue] = []
    raw = path.read_bytes()
    if raw.startswith(b"\xef\xbb\xbf"):
        issues.append(Issue(None, None, "bom", "file must not start with a UTF-8 BOM"))
        raw = raw[3:]
    if b"\r" in raw:
        issues.append(Issue(None, None, "crlf", "line endings must be LF"))
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        return Report(0, issues + [Issue(None, None, "encoding", f"not UTF-8: {exc}")])
    if text.split("\n", 1)[0].rstrip("\r") != HEADER:
        issues.append(Issue(None, None, "header", f"header must be exactly: {HEADER}"))
    try:
        records = list(csv.DictReader(io.StringIO(text, newline="")))
    except csv.Error as exc:
        return Report(0, issues + [Issue(None, None, "csv", str(exc))])
    seen: set[str] = set()
    for rec in records:
        if None in rec:
            issues.append(Issue(rec.get("case_id"), None, "extra_cells", "record has more cells than the header"))
            continue
        cid = rec.get("case_id")
        if cid in seen:
            issues.append(Issue(cid, "case_id", "duplicate_id", "case_id appears more than once"))
            continue
        seen.add(cid)
        if cid not in requests:
            issues.append(Issue(cid, "case_id", "unknown_id", "not a scored request"))
            continue
        issues += validate_row(rec, requests[cid])[1]
    for cid in sorted(set(requests) - seen):
        issues.append(Issue(cid, "case_id", "missing_id", "no record for this scored request"))
    if len(records) != len(requests):
        issues.append(Issue(None, None, "record_count", f"{len(records)} records, expected {len(requests)}"))
    return Report(len(records), issues)


def record_case_row(case: Any, row: PlanRow, store: RowStore, request: Request) -> list[Issue]:
    """Validate a finished case's row, trace the result, and store it only if it is valid (resumable runs)."""
    cells = serialize_row(row)
    _, issues = validate_row(cells, request)
    case.event("validation", stage="contract", ok=not issues, issues=[asdict(i) for i in issues],
               row_hash=row_hash(cells))
    if not issues:
        store.put(row, getattr(getattr(case, "run", None), "run_id", None))
    return issues


def main(argv: list[str] | None = None) -> int:
    from agent.config import load_settings
    from agent.data import Repository

    argv = sys.argv[1:] if argv is None else argv
    settings = load_settings()
    path = Path(argv[0]) if argv else settings.resolve(settings.paths.output_csv)
    repo = Repository(settings.resolve(settings.paths.dataset_dir))
    try:
        scored = {c: r for c, r in repo.requests.items() if r.split == "scored"}
    finally:
        repo.close()
    report = validate_file(path, scored)
    for issue in report.issues[:50]:
        print(issue)
    print(f"{path}: {report.records} records, {len(report.issues)} issue(s) -> {'OK' if report.ok else 'FAIL'}")
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
