"""Local Ollama provider (M03-T01, ADR-004 revised). Standard library only (``urllib``).

Local-only by construction: the base URL must be loopback and cloud-hosted models are refused, so campaign data
never leaves the machine. A model that is missing or a reply that fails is an error - never a mock substitute.
"""

from __future__ import annotations

import base64
import ipaddress
import json
import socket
import time
import urllib.error
import urllib.request
from urllib.parse import urlparse

from agent.config import ProviderKind, RoleModelConfig
from agent.llm.types import ModelRequest, ModelResponse, TokenUsage

DEFAULT_BASE_URL = "http://127.0.0.1:11434"


class ModelUnavailableError(RuntimeError):
    """The local server is unreachable or the configured model is not installed."""


class ModelReplyError(RuntimeError):
    """The server answered but the reply is unusable (HTTP error, malformed body)."""


def check_local(base_url: str, model: str) -> None:
    """TD-04: only a loopback Ollama server and locally stored models are allowed."""
    host = urlparse(base_url).hostname or ""
    try:
        loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        loopback = False
    if not loopback:
        raise ValueError(f"Ollama base_url must be a loopback address (got host {host!r}); remote and cloud "
                         "endpoints are not allowed")
    name = model.lower()
    if name.endswith("-cloud") or ":cloud" in name or "-cloud:" in name:
        raise ValueError(f"model {model!r} is an Ollama Cloud model; only local models are allowed")


class OllamaProvider:
    can_reach_network = True  # loopback only (enforced)

    def __init__(self, cfg: RoleModelConfig, verify: bool = True) -> None:
        self.provider = ProviderKind.OLLAMA.value
        self.model = cfg.model
        self.cfg = cfg
        self.base_url = (cfg.base_url or DEFAULT_BASE_URL).rstrip("/")
        check_local(self.base_url, self.model)
        self.digest: str | None = None
        self.capabilities: tuple[str, ...] = ()
        if verify:
            self._verify()

    # ------------------------------------------------------------------ HTTP
    def _post(self, path: str, body: dict, timeout: float) -> dict:
        data = json.dumps(body).encode("utf-8")
        req = urllib.request.Request(self.base_url + path, data=data, headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (loopback enforced)
                raw = resp.read()
        except urllib.error.HTTPError as exc:
            detail = exc.read().decode("utf-8", "replace")[:300]
            if exc.code == 404:
                raise ModelUnavailableError(f"{self.model}: {detail}") from exc
            raise ModelReplyError(f"HTTP {exc.code}: {detail}") from exc
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError) as exc:
            raise ModelUnavailableError(f"Ollama at {self.base_url} unreachable: {exc}") from exc
        try:
            return json.loads(raw)
        except ValueError as exc:
            raise ModelReplyError(f"malformed JSON from Ollama: {raw[:200]!r}") from exc

    def _verify(self) -> None:
        tags = self._post_get("/api/tags")
        found = {m["name"]: m.get("digest") for m in tags.get("models", [])}
        name = self.model if ":" in self.model else self.model + ":latest"
        if name not in found:
            raise ModelUnavailableError(f"model {self.model!r} is not installed locally (ollama pull {self.model})")
        self.digest = found[name]
        show = self._post("/api/show", {"model": self.model}, timeout=30)
        self.capabilities = tuple(show.get("capabilities") or ())

    def _post_get(self, path: str) -> dict:
        try:
            with urllib.request.urlopen(self.base_url + path, timeout=10) as resp:  # noqa: S310
                return json.loads(resp.read())
        except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, ValueError) as exc:
            raise ModelUnavailableError(f"Ollama at {self.base_url} unreachable: {exc}") from exc

    # ------------------------------------------------------------------ chat
    def build_body(self, request: ModelRequest) -> dict:
        msgs = []
        for m in request.messages:
            msg: dict = {"role": m.role, "content": m.content}
            if m.images:
                if self.capabilities and "vision" not in self.capabilities:
                    raise ModelReplyError(f"{self.model} has no vision capability; images cannot be sent")
                msg["images"] = [base64.b64encode(open(p, "rb").read()).decode("ascii") for p in m.images]
            msgs.append(msg)
        options = {"temperature": self.cfg.temperature, "num_predict": request.max_output_tokens or
                   self.cfg.max_output_tokens}
        if self.cfg.num_ctx:
            options["num_ctx"] = self.cfg.num_ctx
        if self.cfg.seed is not None:
            options["seed"] = self.cfg.seed
        body: dict = {"model": self.model, "messages": msgs, "stream": False, "options": options,
                      "keep_alive": self.cfg.keep_alive}
        if request.json_schema is not None:
            body["format"] = request.json_schema
        if request.tools:
            body["tools"] = list(request.tools)
        if self.cfg.think is not None and "thinking" in self.capabilities:
            body["think"] = self.cfg.think
        return body

    def complete(self, request: ModelRequest) -> ModelResponse:
        body = self.build_body(request)
        last: Exception | None = None
        for attempt in range(self.cfg.max_retries + 1):
            try:
                t0 = time.perf_counter()
                out = self._post("/api/chat", body, timeout=self.cfg.timeout_s)
                wall = (time.perf_counter() - t0) * 1000
                break
            except ModelUnavailableError as exc:
                if "not found" in str(exc) or "not installed" in str(exc):
                    raise
                last = exc
            except ModelReplyError as exc:
                last = exc
            time.sleep(min(2 ** attempt, 8))
        else:
            raise last  # type: ignore[misc]
        if "error" in out:
            raise ModelReplyError(str(out["error"])[:300])
        message = out.get("message") or {}
        calls = tuple({"name": c.get("function", {}).get("name"), "arguments": c.get("function", {}).get("arguments")}
                      for c in message.get("tool_calls") or ())
        ns = 1e6
        eval_ms = (out.get("eval_duration") or 0) / ns
        usage = TokenUsage(input_tokens=int(out.get("prompt_eval_count") or 0),
                           output_tokens=int(out.get("eval_count") or 0), estimated=False)
        meta = {"load_ms": round((out.get("load_duration") or 0) / ns, 1),
                "prompt_ms": round((out.get("prompt_eval_duration") or 0) / ns, 1),
                "eval_ms": round(eval_ms, 1), "total_ms": round((out.get("total_duration") or 0) / ns, 1),
                "wall_ms": round(wall, 1),
                "tokens_per_s": round(usage.output_tokens / (eval_ms / 1000), 2) if eval_ms else None,
                "model_digest": self.digest, "done_reason": out.get("done_reason"), "attempts": attempt + 1}
        return ModelResponse(text=message.get("content") or "", provider=self.provider, model=self.model,
                             usage=usage, tool_calls=calls, meta=meta)
