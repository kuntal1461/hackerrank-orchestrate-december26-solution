"""ModelGateway: the only path from the agent to a model (ADR-004, ADR-010).

Order of operations for one request:
1. binding checks: role matches, the request is bound to this case and its as_of (or declared case-independent);
2. output cap applied (``min`` of role and run caps), the case/run still open;
3. in-run dedupe, then the on-disk response cache (replays cost $0 and are traced as such);
4. pre-call guards: model calls per case, input-token cap, verified price, worst-case cost vs case/run USD caps;
5. the provider call, then real usage/cost accounting, trace event, cache write.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from agent.config import ModelRole, ProviderKind
from agent.llm.providers import ModelProvider
from agent.llm.types import CACHE_SCHEMA, ModelRequest, ModelResponse, TokenUsage, estimate_tokens, request_fingerprint
from agent.tracing.redact import Redactor
from agent.tracing.run import CaseContext, RunContext
from agent.tracing.tracer import _jsonable, check_trace_dir
from agent.tracing.usage import UsageRecord, estimate_cost


class ResponseCache:
    """One JSON file per key. Entries are re-validated on read; anything unexpected is a miss."""

    def __init__(self, directory: Path, redactor: Redactor) -> None:
        self.dir = check_trace_dir(directory)
        self._redact = redactor

    def _path(self, key: str) -> Path:
        return self.dir / key[:2] / f"{key}.json"

    def get(self, key: str, request: ModelRequest) -> ModelResponse | None:
        try:
            entry = json.loads(self._path(key).read_text(encoding="utf-8"))
            ok = (entry["schema"] == CACHE_SCHEMA and entry["key"] == key and entry["case_id"] == request.case_id
                  and entry["as_of"] == (request.as_of.isoformat() if request.as_of else None)
                  and entry["prompt_version"] == request.prompt_version)
            return ModelResponse.model_validate(entry["response"]) if ok else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def put(self, key: str, request: ModelRequest, response: ModelResponse) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        entry = {"schema": CACHE_SCHEMA, "key": key, "case_id": request.case_id,
                 "as_of": request.as_of.isoformat() if request.as_of else None,
                 "prompt_version": request.prompt_version, "response": self._redact(_jsonable(response))}
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(entry, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, path)


class ModelGateway:
    def __init__(self, run: RunContext, role: ModelRole | str, provider: ModelProvider,
                 cache: ResponseCache | None = None) -> None:
        self.run, self.role, self.provider = run, ModelRole(role), provider
        self.cfg = run.settings.models.for_role(self.role)
        if cache is None and run.settings.cache.enabled:
            cache = ResponseCache(run.settings.resolve(run.settings.cache.dir) / "responses", run.redactor)
        self.cache = cache

    def complete(self, case: CaseContext, request: ModelRequest) -> ModelResponse:
        limits = self.run.limits
        if request.role is not self.role:
            raise ValueError(f"Request role {request.role} sent through the {self.role} gateway")
        if request.case_id is not None and (request.case_id != case.case_id or request.as_of != case.as_of):
            raise ValueError("Request is bound to another case or cutoff than the active case (contamination guard)")
        case.check_open()

        out_cap = min(self.cfg.max_output_tokens, limits.max_output_tokens_per_call)
        if request.max_output_tokens is None:
            request = request.model_copy(update={"max_output_tokens": out_cap})
        elif request.max_output_tokens > out_cap:
            case.hit("max_output_tokens_per_call", f"requested {request.max_output_tokens} > cap {out_cap}", "case")

        p, m = self.provider.provider, self.provider.model
        key = request_fingerprint(p, m, request)
        if limits.dedupe_identical_calls and key in self.run.dedupe:
            return self._replay(case, request, key, self.run.dedupe[key], "dedupe")
        if self.cache is not None and (hit := self.cache.get(key, request)) is not None:
            self.run.dedupe[key] = hit
            return self._replay(case, request, key, hit, "cache")

        # ---- pre-call guards (nothing billable has happened yet)
        if case.model_calls >= limits.max_model_calls_per_case:
            case.hit("max_model_calls_per_case", f"{case.model_calls} live calls already made", "case")
        in_est = self.estimate_input(request)
        in_cap = min(self.cfg.max_input_tokens, limits.max_input_tokens_per_call)
        if in_est > in_cap:
            case.hit("max_input_tokens_per_call", f"~{in_est} input tokens > cap {in_cap}", "case")
        price = self.run.pricing.lookup(p, m, self.cfg)
        if price is None and p != ProviderKind.MOCK.value:
            case.hit("unverified_price", f"no verified price for {p}/{m}; spend cannot be bounded", "run")
        worst = estimate_cost(TokenUsage(input_tokens=in_est, output_tokens=request.max_output_tokens), price) or 0.0
        if self.run.ledger.spent() + worst > limits.max_run_usd:
            case.hit("max_run_usd", f"spent {self.run.ledger.spent():.6f} + worst case {worst:.6f} "
                                    f"> {limits.max_run_usd}", "run")
        if self.run.ledger.spent(case.case_id) + worst > limits.max_case_usd:
            case.hit("max_case_usd", f"case spent {self.run.ledger.spent(case.case_id):.6f} + worst case "
                                     f"{worst:.6f} > {limits.max_case_usd}", "case")

        # ---- live call
        t0 = time.perf_counter()
        try:
            response = self.provider.complete(request)
        except Exception as exc:
            case.event("error", where="llm_call", purpose=request.purpose, provider=p, model=m,
                       error=f"{type(exc).__name__}: {exc}")
            raise
        latency = (time.perf_counter() - t0) * 1000
        if not response.usage.estimated and response.usage.input_tokens:  # TD-01: learn the real token ratio
            cal = self.run.__dict__.setdefault("token_calibration", {}).setdefault((p, m), [0, 0])
            cal[0] += response.usage.input_tokens
            cal[1] += self._raw_estimate(request)
        cost = estimate_cost(response.usage, price)
        self._account(case, request, key, response, "live", latency, cost)
        if self.run.ledger.spent() > limits.max_run_usd:  # estimate was exceeded: stop before the next call
            self.run.stop("max_run_usd")
        self.run.dedupe[key] = response
        if self.cache is not None:
            self.cache.put(key, request, response)
        return response

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _raw_estimate(request: ModelRequest) -> int:
        return estimate_tokens("\n".join(msg.content for msg in request.messages))

    def estimate_input(self, request: ModelRequest) -> int:
        """Pre-call input estimate (TD-01): ~4 chars/token, scaled by the ratio measured on this run's real calls
        to the same provider/model (never below the raw estimate's half, so a short history cannot collapse it)."""
        raw = self._raw_estimate(request)
        actual, est = self.run.__dict__.get("token_calibration", {}).get(
            (self.provider.provider, self.provider.model), (0, 0))
        ratio = max(actual / est, 0.5) if est else 1.0
        return max(1, int(raw * ratio + 0.999))
    def _replay(self, case: CaseContext, request: ModelRequest, key: str, response: ModelResponse,
                source: str) -> ModelResponse:
        response = response.model_copy(update={"cached": True})
        self._account(case, request, key, response, source, 0.0, 0.0)
        return response

    def _account(self, case: CaseContext, request: ModelRequest, key: str, response: ModelResponse, source: str,
                 latency_ms: float, cost: float | None) -> None:
        u = response.usage
        rec = UsageRecord(
            run_id=self.run.run_id, case_id=case.case_id, role=self.role.value, purpose=request.purpose,
            provider=response.provider, model=response.model, prompt_version=request.prompt_version, source=source,
            input_tokens=u.input_tokens, output_tokens=u.output_tokens, cache_read_tokens=u.cache_read_tokens,
            cache_write_tokens=u.cache_write_tokens, tokens_estimated=u.estimated, latency_ms=round(latency_ms, 3),
            cost_usd=cost, fingerprint=key, meta=response.meta if source == "live" else {})
        self.run.record_usage(rec)
        case.event("llm_call", **rec.model_dump(exclude={"run_id", "case_id"}),
                   request_case_id=request.case_id, max_output_tokens=request.max_output_tokens,
                   messages=[msg.model_dump() for msg in request.messages], response=response.text)
