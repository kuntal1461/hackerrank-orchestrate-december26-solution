"""Serialize plan rows to ``output.csv`` (SUBMISSION.md › Output CSV).

UTF-8 without BOM, LF line endings, RFC-4180 quoting, exact header, compact single-line JSON. Numbers are rounded
to 2 dp and whole numbers are written as integers, as in the official samples. The file is written atomically.
``output.csv`` is only ever produced from validated rows; it is never patched by hand (CLAUDE.md).
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
import os
from pathlib import Path
from typing import Any, Iterable, Mapping

from agent.output.models import COLUMNS, PlanRow
from agent.tracing.tracer import safe_name


def _num(v: Any) -> Any:
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        if isinstance(v, dict):
            return {k: _num(x) for k, x in v.items()}
        if isinstance(v, list):
            return [_num(x) for x in v]
        return v
    r = round(float(v), 2)
    return int(r) if r.is_integer() else r


def compact(obj: Any) -> str:
    return json.dumps(_num(obj), separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def serialize_row(row: PlanRow) -> dict[str, str]:
    """One plan row → the eight CSV cells (single-case output)."""
    d = row.model_dump(mode="json", exclude_unset=True)
    return {
        "case_id": row.case_id,
        "allocations_json": compact(d.get("allocations", [])),
        "unallocated_budget_usd": compact(row.unallocated_budget_usd),
        "decision_metrics_json": compact(d.get("decision_metrics", [])),
        "creative_recommendations_json": compact(d.get("creative_recommendations", [])),
        "comparisons_json": compact(d.get("comparisons", [])),
        "evidence_refs_json": compact(d.get("evidence_refs", [])),
        "rationale": row.rationale,
    }


def parse_cells(cells: Mapping[str, str]) -> PlanRow:
    """The eight CSV cells → a validated :class:`PlanRow` (raises ``ValueError``/``ValidationError``)."""
    return PlanRow.model_validate({
        "case_id": cells["case_id"],
        "allocations": json.loads(cells["allocations_json"]),
        "unallocated_budget_usd": json.loads(cells["unallocated_budget_usd"]),
        "decision_metrics": json.loads(cells["decision_metrics_json"]),
        "creative_recommendations": json.loads(cells["creative_recommendations_json"]),
        "comparisons": json.loads(cells["comparisons_json"]),
        "evidence_refs": json.loads(cells["evidence_refs_json"]),
        "rationale": cells["rationale"],
    })


def row_hash(cells: Mapping[str, str]) -> str:
    return hashlib.sha256(json.dumps([cells[c] for c in COLUMNS], ensure_ascii=False).encode()).hexdigest()


def render_csv(rows: Iterable[Mapping[str, str]]) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLUMNS, lineterminator="\n", quoting=csv.QUOTE_MINIMAL, extrasaction="raise")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue()


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    with tmp.open("w", encoding="utf-8", newline="") as fh:  # newline="" keeps LF exactly
        fh.write(text)
    os.replace(tmp, path)


def write_csv(path: Path, rows: Iterable[PlanRow | Mapping[str, str]]) -> int:
    """Batch output. Rows are written in the order given (callers pass request-file order)."""
    cells = [serialize_row(r) if isinstance(r, PlanRow) else dict(r) for r in rows]
    _atomic_write(path, render_csv(cells))
    return len(cells)


class RowStore:
    """One validated row per case on disk, so an interrupted run can resume without redoing finished cases.

    Each entry records the run ``fingerprint`` (dataset, models, prompts, configuration, decision logic, output
    schema, mode; TD-06) and the execution ``mode``. A store opened with another fingerprint treats those rows as
    absent, so changed inputs always regenerate predictions and offline rows are never reused in another mode.
    """

    def __init__(self, directory: Path, fingerprint: str | None = None, mode: str | None = None) -> None:
        self.dir = directory
        self.fingerprint, self.mode = fingerprint, mode
        self.dir.mkdir(parents=True, exist_ok=True)

    def _path(self, case_id: str) -> Path:
        return self.dir / f"{safe_name(case_id)}.json"

    def put(self, row: PlanRow, run_id: str | None = None) -> dict[str, str]:
        cells = serialize_row(row)
        _atomic_write(self._path(row.case_id), json.dumps({
            "run_id": run_id, "mode": self.mode, "fingerprint": self.fingerprint, "row_hash": row_hash(cells),
            "cells": cells}, ensure_ascii=False))
        return cells

    def get(self, case_id: str) -> dict[str, str] | None:
        """Stored cells, or ``None`` if absent, unreadable, altered or made under another fingerprint/mode."""
        try:
            entry = json.loads(self._path(case_id).read_text(encoding="utf-8"))
            cells = entry["cells"]
            ok = (row_hash(cells) == entry["row_hash"] and cells["case_id"] == case_id
                  and entry.get("fingerprint") == self.fingerprint and entry.get("mode") == self.mode)
            return cells if ok else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def done(self, case_ids: Iterable[str]) -> set[str]:
        return {c for c in case_ids if self.get(c) is not None}


def assemble_output(store: RowStore, case_ids: list[str], path: Path) -> int:
    """Write ``output.csv`` from stored rows in request order. Refuses an incomplete set (no filler rows)."""
    missing = [c for c in case_ids if store.get(c) is None]
    if missing:
        raise ValueError(f"{len(missing)} case(s) have no validated row yet, e.g. {missing[:5]}; "
                         "rerun them instead of filling the file")
    return write_csv(path, [store.get(c) for c in case_ids])
