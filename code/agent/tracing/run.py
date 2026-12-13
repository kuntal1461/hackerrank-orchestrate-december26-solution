"""Run and case contexts: the limits of ADR-010, tool-call tracing and the run summary.

Limit semantics:
* run-level limits (``max_run_usd``) always stop the run: later model calls are refused;
* case-level limits (model/tool calls, revisions, token caps, ``max_case_usd``) end that case's agent loop.
  With ``on_limit = "skip_case"`` the run continues with the next case; with ``"stop_gracefully"`` the run also
  stops making model calls. Either way the orchestrator still writes a row and records the reason (no crash).
"""

from __future__ import annotations

import json
import secrets
import time
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Literal, Mapping

from agent import __version__
from agent.config import ModelRole, Settings, redacted_summary
from agent.llm.types import CACHE_SCHEMA
from agent.tracing.redact import Redactor
from agent.tracing.tracer import CaseTracer, check_trace_dir, safe_name, utc_now, write_json, _jsonable
from agent.tracing.usage import PricingTable, UsageLedger, UsageRecord

Scope = Literal["case", "run"]


class LimitReached(RuntimeError):
    def __init__(self, limit: str, detail: str, scope: Scope) -> None:
        super().__init__(f"{limit}: {detail}")
        self.limit, self.detail, self.scope = limit, detail, scope


def new_run_id() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(2)


class RunContext:
    def __init__(self, settings: Settings, run_id: str | None = None, traces_dir: Path | None = None,
                 pricing: PricingTable | None = None, environ: Mapping[str, str] | None = None) -> None:
        self.settings = settings
        self.limits = settings.limits
        self.run_id = safe_name(run_id or new_run_id())
        base = check_trace_dir(traces_dir or settings.resolve(settings.paths.traces_dir))
        self.dir = base / self.run_id
        self.dir.mkdir(parents=True, exist_ok=False)  # a run never appends to another run's traces
        key_envs = [settings.models.for_role(r).api_key_env for r in ModelRole]
        self.redactor = Redactor([n for n in key_envs if n], environ)
        self.pricing = pricing or PricingTable.load()
        self.ledger = UsageLedger()
        self.stop_reason: str | None = None
        self.cases: dict[str, dict[str, Any]] = {}
        self.dedupe: dict[str, Any] = {}  # fingerprint -> ModelResponse, shared by every role in the run
        self.started_at = utc_now()
        write_json(self.dir / "run.json", {
            "run_id": self.run_id, "started_at": self.started_at, "agent_version": __version__,
            "cache_schema": CACHE_SCHEMA, "settings": redacted_summary(settings, environ),
        }, self.redactor)

    # ------------------------------------------------------------------ cases
    def start_case(self, case_id: str, as_of: date | None = None, **data: Any) -> "CaseContext":
        if case_id in self.cases:
            raise ValueError(f"Case {case_id} already started in run {self.run_id}")
        case = CaseContext(self, case_id, as_of)
        self.cases[case_id] = {"status": "running"}
        case.event("case_start", as_of=as_of, **data)
        return case

    # ------------------------------------------------------------------ usage
    def record_usage(self, rec: UsageRecord) -> None:
        self.ledger.add(rec)
        with (self.dir / "usage.jsonl").open("a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(self.redactor(_jsonable(rec)), ensure_ascii=False) + "\n")

    def stop(self, reason: str) -> None:
        self.stop_reason = self.stop_reason or reason

    def finish(self) -> dict[str, Any]:
        summary = {
            "run_id": self.run_id, "started_at": self.started_at, "ended_at": utc_now(),
            "status": "stopped" if self.stop_reason else "completed", "stop_reason": self.stop_reason,
            "limits": self.limits.model_dump(mode="json"), "cases": self.cases, "usage": self.ledger.summary(),
        }
        write_json(self.dir / "run_summary.json", summary, self.redactor)
        return summary


class CaseContext:
    def __init__(self, run: RunContext, case_id: str, as_of: date | None) -> None:
        self.run, self.case_id, self.as_of = run, case_id, as_of
        self.tracer = CaseTracer(run.dir, run.run_id, case_id, run.redactor)
        self.tool_calls = 0
        self.revisions = 0
        self.limit: LimitReached | None = None

    def event(self, type: Any, **data: Any) -> None:
        self.tracer.emit(type, **data)

    @property
    def model_calls(self) -> int:
        return self.run.ledger.live_calls(self.case_id)

    # ------------------------------------------------------------------ limits
    def check_open(self) -> None:
        if self.limit is not None:
            raise self.limit
        if self.run.stop_reason:
            self.hit("run_stopped", f"run stopped earlier: {self.run.stop_reason}", "run", stop_run=False)

    def hit(self, limit: str, detail: str, scope: Scope, stop_run: bool = True) -> None:
        """Record a limit, update case/run state per ``on_limit``, and raise :class:`LimitReached`."""
        exc = LimitReached(limit, detail, scope)
        if stop_run and (scope == "run" or self.run.limits.on_limit == "stop_gracefully"):
            self.run.stop(limit)
        self.limit = exc
        self.run.cases[self.case_id] = {"status": "limited", "limit": limit}
        self.event("limit", limit=limit, scope=scope, detail=detail, on_limit=self.run.limits.on_limit)
        raise exc

    # ------------------------------------------------------------------ tools and revisions
    def run_tool(self, name: str, args: dict[str, Any], fn: Callable[..., Any]) -> Any:
        """Execute a tool under the per-case cap and trace the call with its result and source_ids."""
        self.check_open()
        if self.tool_calls >= self.run.limits.max_tool_calls_per_case:
            self.hit("max_tool_calls_per_case", f"{self.tool_calls} tool calls already made", "case")
        self.tool_calls += 1
        t0 = time.perf_counter()
        try:
            result = fn(**args)
        except Exception as exc:  # traced, then re-raised: never papered over
            self.event("tool_call", name=name, args=args, error=f"{type(exc).__name__}: {exc}",
                       latency_ms=round((time.perf_counter() - t0) * 1000, 3))
            raise
        source_ids = result.get("source_ids") if isinstance(result, Mapping) else getattr(result, "source_ids", None)
        self.event("tool_call", name=name, args=args, result=result, source_ids=source_ids,
                   latency_ms=round((time.perf_counter() - t0) * 1000, 3))
        return result

    def record_revision(self, reason: str, **data: Any) -> int:
        self.check_open()
        if self.revisions >= self.run.limits.max_revisions:
            self.hit("max_revisions", f"{self.revisions} revisions already made", "case")
        self.revisions += 1
        self.event("validation", revision=self.revisions, reason=reason, **data)
        return self.revisions

    def end(self, status: str = "ok", **data: Any) -> None:
        if self.limit is not None:
            status = "limited"
        usage = [r for r in self.run.ledger.records if r.case_id == self.case_id]
        info = {"status": status, "model_calls": self.model_calls, "replayed_calls": len(usage) - self.model_calls,
                "tool_calls": self.tool_calls, "revisions": self.revisions,
                "cost_usd": self.run.ledger.spent(self.case_id)}
        if self.limit is not None:
            info["limit"] = self.limit.limit
        self.run.cases[self.case_id] = info
        self.event("case_end", **info, **data)
