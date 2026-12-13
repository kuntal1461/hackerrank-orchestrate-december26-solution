"""Usage and cost accounting (R-32). Every figure comes from a recorded call; nothing is estimated after the fact.

Costs are computed from provider-reported token counts and a verified price table. Mock token counts are
offline estimates and are flagged ``tokens_estimated`` so they are never reported as measured usage.
"""

from __future__ import annotations

import tomllib
from collections import defaultdict
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agent.config import CODE_DIR, ConfigError, RoleModelConfig
from agent.llm.types import TokenUsage

DEFAULT_PRICING_FILE = CODE_DIR / "config" / "pricing.toml"
MTOK = 1_000_000


class Price(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider: str
    model: str
    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_read: float = Field(default=0.0, ge=0)
    cache_write: float = Field(default=0.0, ge=0)
    source: str = Field(min_length=1)
    verified_on: str = Field(min_length=10)


class PricingTable:
    def __init__(self, prices: list[Price]) -> None:
        self._by_key = {(p.provider, p.model): p for p in prices}

    @classmethod
    def load(cls, path: Path = DEFAULT_PRICING_FILE) -> "PricingTable":
        try:
            raw = tomllib.loads(path.read_text(encoding="utf-8"))
            return cls([Price.model_validate(p) for p in raw.get("price", [])])
        except (OSError, tomllib.TOMLDecodeError, ValueError) as exc:
            raise ConfigError(f"Invalid pricing file {path}: {exc}") from exc

    def lookup(self, provider: str, model: str, role_cfg: RoleModelConfig | None = None) -> Price | None:
        """Role-config prices (both set) win; then an exact table entry; then the provider wildcard."""
        if role_cfg and role_cfg.input_usd_per_mtok is not None and role_cfg.output_usd_per_mtok is not None:
            return Price(provider=provider, model=model, input=role_cfg.input_usd_per_mtok,
                         output=role_cfg.output_usd_per_mtok, source="role configuration", verified_on="configured")
        return self._by_key.get((provider, model)) or self._by_key.get((provider, "*"))


def estimate_cost(usage: TokenUsage, price: Price | None) -> float | None:
    """USD for one call. ``None`` when no verified price exists, never a guessed number.

    ``input_tokens`` are the uncached input tokens; cache reads and writes are billed at their own rates.
    """
    if price is None:
        return None
    return (usage.input_tokens * price.input + usage.output_tokens * price.output
            + usage.cache_read_tokens * price.cache_read + usage.cache_write_tokens * price.cache_write) / MTOK


Source = Literal["live", "cache", "dedupe"]


class UsageRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    run_id: str
    case_id: str | None
    role: str
    purpose: str
    provider: str
    model: str
    prompt_version: str
    source: Source  # live = billable call; cache/dedupe = replayed, no new spend
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    tokens_estimated: bool
    latency_ms: float
    cost_usd: float | None
    fingerprint: str
    meta: dict = {}  # provider timings (load/prompt/eval ms, tokens per second, model digest)


class UsageLedger:
    def __init__(self) -> None:
        self.records: list[UsageRecord] = []

    def add(self, record: UsageRecord) -> None:
        self.records.append(record)

    def spent(self, case_id: str | None = None) -> float:
        return sum(r.cost_usd or 0.0 for r in self.records
                   if r.source == "live" and (case_id is None or r.case_id == case_id))

    def live_calls(self, case_id: str) -> int:
        return sum(1 for r in self.records if r.source == "live" and r.case_id == case_id)

    def summary(self) -> dict:
        """Totals by provider/model, ready for usage_report.md (M06-T04)."""
        per_model: dict[str, dict] = defaultdict(lambda: defaultdict(int))
        for r in self.records:
            m = per_model[f"{r.provider}/{r.model}"]
            m["calls_" + r.source] += 1
            if r.source == "live":
                for k in ("input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens"):
                    m[k] += getattr(r, k)
                m["cost_usd"] += r.cost_usd or 0.0
                m["cost_unknown_calls"] += r.cost_usd is None
                m["tokens_estimated_calls"] += r.tokens_estimated
        live = [r for r in self.records if r.source == "live"]
        cases = {r.case_id for r in self.records if r.case_id}
        return {
            "calls_total": len(self.records),
            "calls_live": len(live),
            "calls_replayed": len(self.records) - len(live),
            "input_tokens": sum(r.input_tokens for r in live),
            "output_tokens": sum(r.output_tokens for r in live),
            "cache_read_tokens": sum(r.cache_read_tokens for r in live),
            "cache_write_tokens": sum(r.cache_write_tokens for r in live),
            "tokens_estimated": any(r.tokens_estimated for r in live),
            "cost_usd": self.spent(),
            "cost_complete": all(r.cost_usd is not None for r in live),
            "cases_with_calls": len(cases),
            "per_model": {k: dict(v) for k, v in sorted(per_model.items())},
        }
