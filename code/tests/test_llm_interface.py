import pytest

from agent.config import CODE_DIR, ModelRole, load_settings
from agent.llm import (
    DisabledProvider,
    Message,
    MockProvider,
    ModelCallsDisabledError,
    ModelProvider,
    ModelRequest,
    build_provider,
    request_fingerprint,
)

EXAMPLE = CODE_DIR / "config" / "settings.example.toml"


def _req(text="hello", role=ModelRole.AGENT, purpose=""):
    return ModelRequest(role=role, messages=(Message(role="user", content=text),), purpose=purpose)


def test_default_providers_never_reach_network():
    s = load_settings(EXAMPLE, environ={})
    for role in ModelRole:
        p = build_provider(role, s)
        assert isinstance(p, ModelProvider)
        assert p.can_reach_network is False


@pytest.mark.parametrize("provider", ["anthropic", "openai_compatible", "ollama"])
def test_external_providers_gated_when_calls_disabled(provider):
    s = load_settings(EXAMPLE, environ={"ORCH_AGENT_PROVIDER": provider})
    p = build_provider(ModelRole.AGENT, s)
    assert isinstance(p, DisabledProvider)
    with pytest.raises(ModelCallsDisabledError, match="disabled"):
        p.complete(_req())


def test_paid_provider_still_gated_with_zero_budget():
    env = {"ORCH_AGENT_PROVIDER": "anthropic", "ORCH_MODEL_CALLS_ENABLED": "true"}
    p = build_provider(ModelRole.AGENT, load_settings(EXAMPLE, environ=env))
    assert isinstance(p, DisabledProvider) and "$0" in p.reason


def test_open_gate_ollama_is_local_only_and_paid_adapters_absent():
    env = {"ORCH_AGENT_PROVIDER": "ollama", "ORCH_MODEL_CALLS_ENABLED": "true",
           "ORCH_AGENT_BASE_URL": "http://203.0.113.5:11434"}
    with pytest.raises(ValueError, match="loopback"):
        build_provider(ModelRole.AGENT, load_settings(EXAMPLE, environ=env))
    env = {"ORCH_AGENT_PROVIDER": "anthropic", "ORCH_MODEL_CALLS_ENABLED": "true", "ORCH_LIMITS_MAX_RUN_USD": "1"}
    with pytest.raises(NotImplementedError):
        build_provider(ModelRole.AGENT, load_settings(EXAMPLE, environ=env))


def test_disabled_provider_kind():
    s = load_settings(EXAMPLE, environ={"ORCH_REASONING_PROVIDER": "disabled"})
    with pytest.raises(ModelCallsDisabledError):
        build_provider(ModelRole.REASONING, s).complete(_req(role=ModelRole.REASONING))


def test_mock_is_deterministic_and_scriptable():
    m = MockProvider(responses={"interpret_request": '{"asks": []}'})
    a, b = m.complete(_req("x")), m.complete(_req("x"))
    assert a.text == b.text and a.text.startswith("MOCK[agent:")
    assert m.complete(_req("y", purpose="interpret_request")).text == '{"asks": []}'
    assert len(m.calls) == 3 and a.usage.input_tokens > 0 and a.cached is False


def test_fingerprint_stable_and_sensitive():
    f1 = request_fingerprint("mock", "m", _req("a", purpose="p1"))
    assert f1 == request_fingerprint("mock", "m", _req("a", purpose="p2"))  # purpose is metadata only
    assert f1 != request_fingerprint("mock", "m", _req("b"))
    assert f1 != request_fingerprint("mock", "other", _req("a"))
