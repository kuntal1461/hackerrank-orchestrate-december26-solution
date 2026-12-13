"""Provider-neutral model request/response types (ADR-004, ADR-011).

Structured output (``json_schema``), native tools (``tools`` / ``tool_calls``) and images (``Message.images``, file
paths) were added with the first real adapter (M03-T01, Ollama).
"""

from __future__ import annotations

import hashlib
import json
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from agent.config import ModelRole


class Message(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    role: Literal["system", "user", "assistant", "tool"]
    content: str
    images: tuple[str, ...] = ()  # absolute file paths; part of the cache key (frames are content-hash named)


class ModelRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    role: ModelRole
    messages: tuple[Message, ...]
    max_output_tokens: int | None = Field(default=None, gt=0)
    purpose: str = ""  # e.g. "interpret_request"; recorded in traces, not part of the key
    json_schema: dict | None = None  # constrain the reply to this JSON schema (structured output)
    tools: tuple[dict, ...] = ()  # native tool definitions (JSON schema function specs)
    prompt_version: str = ""  # versioned prompt id (code/prompts); part of the cache key
    # Case binding. ``case_id=None`` declares the request case-independent (e.g. a media description) and keys
    # it on content only; such a request must not contain case-specific or as_of-dependent context.
    case_id: str | None = None
    as_of: date | None = None


class TokenUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    estimated: bool = False  # True when counts are an offline estimate, not provider-reported

    @property
    def total(self) -> int:
        return self.input_tokens + self.output_tokens


class ModelResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    text: str
    provider: str
    model: str
    usage: TokenUsage = TokenUsage()
    cached: bool = False  # served from cache/dedupe, i.e. no billable call
    tool_calls: tuple[dict, ...] = ()  # native tool calls: {"name": ..., "arguments": {...}}
    meta: dict = {}  # provider timings: load_ms, prompt_ms, eval_ms, tokens_per_s, model_digest, done_reason


CACHE_SCHEMA = "v2"  # bump to invalidate every cached response after a format/semantics change


def request_fingerprint(provider: str, model: str, request: ModelRequest) -> str:
    """Stable hash of everything that determines a response; the dedupe and cache key.

    Covers provider, model, role, messages, output cap, prompt version, case and as_of, so a cached answer can
    never be replayed for another case or another cutoff. ``purpose`` is trace metadata only.
    """
    payload = {
        "schema": CACHE_SCHEMA,
        "provider": provider,
        "model": model,
        "request": request.model_dump(mode="json", exclude={"purpose"}),
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def estimate_tokens(text: str) -> int:
    """Rough offline estimate (~4 chars/token). Real counts come from provider usage fields."""
    return max(1, len(text) // 4) if text else 0
