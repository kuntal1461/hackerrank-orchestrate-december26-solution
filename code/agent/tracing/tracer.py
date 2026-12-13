"""Per-case JSONL runtime traces (AGENT_FLOW §8). Shipped in code.zip for the final run (R-33).

These are *runtime* traces of the marketing agent. Development transcripts (``log.txt``, ``agent-trace/``) are a
different artifact, and :func:`check_trace_dir` refuses to write runtime traces there.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from agent.config import REPO_ROOT
from agent.tracing.redact import Redactor

EventType = Literal["case_start", "context_built", "llm_call", "tool_call", "allocation", "validation", "limit",
                    "error", "case_end"]
_SAFE_NAME = re.compile(r"^[A-Za-z0-9_.\-]+$")
_FORBIDDEN = ("log.txt", "agent-trace", "dataset", "chat_transcript")


class TraceEvent(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    run_id: str
    case_id: str
    step: int = Field(ge=0)
    ts: str
    type: EventType
    data: dict[str, Any] = {}


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def check_trace_dir(path: Path) -> Path:
    """Refuse destinations that belong to development transcripts or the read-only dataset."""
    path = path.resolve()
    try:
        first = path.relative_to(REPO_ROOT.resolve()).parts[:1]
    except ValueError:
        first = ()
    if any(part in _FORBIDDEN for part in path.parts[-3:]) or (first and first[0] in _FORBIDDEN):
        raise ValueError(f"Runtime traces must not be written to {path} (development transcript or dataset)")
    return path


def safe_name(name: str) -> str:
    if not _SAFE_NAME.match(name):
        raise ValueError(f"Unsafe trace file name: {name!r}")
    return name


class CaseTracer:
    """Append-only JSONL writer for one case. Every event is redacted and schema-validated before writing."""

    def __init__(self, run_dir: Path, run_id: str, case_id: str, redactor: Redactor) -> None:
        self.run_id, self.case_id = run_id, case_id
        self.path = run_dir / f"{safe_name(case_id)}.jsonl"
        self._redact = redactor
        self._step = 0

    def emit(self, type: EventType, **data: Any) -> TraceEvent:
        event = TraceEvent(run_id=self.run_id, case_id=self.case_id, step=self._step, ts=utc_now(), type=type,
                           data=self._redact(_jsonable(data)))
        with self.path.open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(event.model_dump_json() + "\n")
        self._step += 1
        return event


def read_trace(path: Path) -> list[TraceEvent]:
    return [TraceEvent.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def _jsonable(obj: Any) -> Any:
    """Make data JSON-safe (dates, paths, pydantic models, sets) without losing information."""
    return json.loads(json.dumps(obj, default=_default, ensure_ascii=False))


def _default(o: Any) -> Any:
    if isinstance(o, BaseModel):
        return o.model_dump(mode="json")
    if isinstance(o, (set, frozenset)):
        return sorted(o, key=str)
    return str(o)


def write_json(path: Path, obj: Any, redactor: Redactor) -> None:
    path.write_text(json.dumps(redactor(_jsonable(obj)), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
