"""Model providers and the gated factory.

Approved external spend is $0 (ADR-004). The factory therefore never returns a provider that can reach a model
endpoint unless ``model_calls_enabled`` is true *and* (for paid providers) ``limits.max_run_usd > 0``. Even then,
the only real adapter is the local Ollama one (ADR-004 revised 2026-12-12); paid adapters raise
``NotImplementedError``.
"""

from __future__ import annotations

from typing import Callable, Mapping, Protocol, runtime_checkable

from agent.config import EXTERNAL_PROVIDERS, ModelRole, ProviderKind, RoleModelConfig, Settings
from agent.llm.types import ModelRequest, ModelResponse, TokenUsage, estimate_tokens, request_fingerprint


class ModelCallsDisabledError(RuntimeError):
    """Raised when a model call is attempted while calls are disabled for that role."""


@runtime_checkable
class ModelProvider(Protocol):
    provider: str
    model: str
    can_reach_network: bool

    def complete(self, request: ModelRequest) -> ModelResponse: ...


Responder = Callable[[ModelRequest], str]


class MockProvider:
    """Offline, deterministic provider for development and tests. Zero cost, no I/O.

    ``responses`` maps a request fingerprint or a ``purpose`` string to canned text. ``responder`` is a callable
    fallback. Without either, it returns a deterministic placeholder that names the fingerprint.
    """

    can_reach_network = False

    def __init__(
        self,
        model: str = "mock-model",
        responses: Mapping[str, str] | None = None,
        responder: Responder | None = None,
    ) -> None:
        self.provider = ProviderKind.MOCK.value
        self.model = model
        self._responses = dict(responses or {})
        self._responder = responder
        self.calls: list[ModelRequest] = []

    def complete(self, request: ModelRequest) -> ModelResponse:
        self.calls.append(request)
        fp = request_fingerprint(self.provider, self.model, request)
        if fp in self._responses:
            text = self._responses[fp]
        elif request.purpose and request.purpose in self._responses:
            text = self._responses[request.purpose]
        elif self._responder is not None:
            text = self._responder(request)
        else:
            text = f"MOCK[{request.role.value}:{fp[:12]}]"
        prompt = "\n".join(m.content for m in request.messages)
        usage = TokenUsage(input_tokens=estimate_tokens(prompt), output_tokens=estimate_tokens(text), estimated=True)
        return ModelResponse(text=text, provider=self.provider, model=self.model, usage=usage)


class DisabledProvider:
    """Placeholder for a role whose calls are not allowed. Every call raises."""

    can_reach_network = False

    def __init__(self, provider: str, model: str, reason: str) -> None:
        self.provider = provider
        self.model = model
        self.reason = reason

    def complete(self, request: ModelRequest) -> ModelResponse:
        raise ModelCallsDisabledError(
            f"Model call refused for role '{request.role.value}' ({self.provider}/{self.model}): {self.reason}"
        )


def gate_reason(settings: Settings, cfg: RoleModelConfig) -> str | None:
    """Why an external provider may not be used, or ``None`` if the gate is open."""
    if cfg.provider not in EXTERNAL_PROVIDERS:
        return None
    if not settings.model_calls_enabled:
        return "model calls are disabled (set model_calls_enabled = true only after approval)"
    paid = cfg.provider is not ProviderKind.OLLAMA
    if paid and settings.limits.max_run_usd <= 0:
        return "limits.max_run_usd is 0; approved external spend is $0 (ADR-004)"
    return None


def build_provider(role: ModelRole | str, settings: Settings) -> ModelProvider:
    """Create the provider for a role, enforcing the ADR-004 gate."""
    cfg = settings.models.for_role(role)
    if cfg.provider is ProviderKind.MOCK:
        return MockProvider(model=cfg.model)
    if cfg.provider is ProviderKind.DISABLED:
        return DisabledProvider(cfg.provider.value, cfg.model, "provider set to 'disabled'")
    reason = gate_reason(settings, cfg)
    if reason:
        return DisabledProvider(cfg.provider.value, cfg.model, reason)
    if cfg.provider is ProviderKind.OLLAMA:  # local only (loopback enforced inside); $0 external spend
        from agent.llm.ollama import OllamaProvider
        return OllamaProvider(cfg)
    raise NotImplementedError(
        f"Adapter for provider '{cfg.provider.value}' is not implemented yet (planned in M03-T01)."
    )
