import sys
from pathlib import Path

import pytest

from agent.config import (
    CODE_DIR,
    REPO_ROOT,
    ConfigError,
    ModelRole,
    ProviderKind,
    load_settings,
    redacted_summary,
    resolve_api_key,
)

EXAMPLE = CODE_DIR / "config" / "settings.example.toml"
FAKE_KEY = "sk-test-NOT-A-REAL-KEY-1234567890"


def test_python_version_supported():
    assert sys.version_info >= (3, 11)


def test_defaults_without_file_or_env(tmp_path):
    s = load_settings(environ={}) if not (CODE_DIR / "config" / "settings.toml").exists() else None
    if s is None:
        pytest.skip("a local settings.toml exists; covered by explicit-path tests")
    assert s.model_calls_enabled is False
    assert s.limits.max_run_usd == 0.0
    assert all(s.models.for_role(r).provider is ProviderKind.MOCK for r in ModelRole)
    assert s.source == "defaults"


def test_example_file_loads_and_matches_safe_defaults():
    s = load_settings(EXAMPLE, environ={})
    assert s.model_calls_enabled is False
    assert s.limits.max_run_usd == 0.0
    assert s.limits.max_tool_calls_per_case == 8 and s.limits.max_revisions == 2
    assert str(EXAMPLE) in s.source


def test_missing_explicit_file_is_error(tmp_path):
    with pytest.raises(ConfigError, match="not found"):
        load_settings(tmp_path / "nope.toml", environ={})


def test_env_overrides_file(tmp_path):
    env = {
        "ORCH_AGENT_MODEL": "other-model",
        "ORCH_EVALUATOR_PROVIDER": "disabled",
        "ORCH_LIMITS_MAX_TOOL_CALLS_PER_CASE": "5",
        "ORCH_CACHE_ENABLED": "false",
    }
    s = load_settings(EXAMPLE, environ=env)
    assert s.models.agent.model == "other-model"
    assert s.models.evaluator.provider is ProviderKind.DISABLED
    assert s.models.creative.provider is ProviderKind.MOCK  # roles are independent
    assert s.limits.max_tool_calls_per_case == 5
    assert s.cache.enabled is False
    assert s.source.endswith("env")


@pytest.mark.parametrize(
    "env,msg",
    [
        ({"ORCH_LIMITS_MAX_RUN_USD": "-1"}, "max_run_usd"),
        ({"ORCH_AGENT_PROVIDER": "skynet"}, "provider"),
        ({"ORCH_LIMITS_ON_LIMIT": "explode"}, "on_limit"),
        ({"ORCH_UNKNOWN_THING": "1"}, "Unknown ORCH_"),
        ({"ORCH_AGENT_COLOUR": "red"}, "Unknown setting"),
    ],
)
def test_invalid_values_rejected(env, msg):
    with pytest.raises(ConfigError, match=msg):
        load_settings(EXAMPLE, environ=env)


def test_literal_key_in_file_rejected(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text(f'[models.agent]\nprovider = "anthropic"\napi_key = "{FAKE_KEY}"\n', encoding="utf-8")
    with pytest.raises(ConfigError):
        load_settings(f, environ={})


def test_api_key_env_must_be_a_name_not_a_value(tmp_path):
    f = tmp_path / "s.toml"
    f.write_text(f'[models.agent]\napi_key_env = "{FAKE_KEY}"\n', encoding="utf-8")
    with pytest.raises(ConfigError, match="api_key_env"):
        load_settings(f, environ={})


def test_invalid_toml_reported(tmp_path):
    f = tmp_path / "bad.toml"
    f.write_text("model_calls_enabled = [", encoding="utf-8")
    with pytest.raises(ConfigError, match="Invalid TOML"):
        load_settings(f, environ={})


def test_credentials_never_exposed():
    env = {"ORCH_AGENT_API_KEY_ENV": "AGENT_API_KEY", "AGENT_API_KEY": FAKE_KEY}
    s = load_settings(EXAMPLE, environ=env)
    key = resolve_api_key(s.models.agent, environ=env)
    assert key is not None and key.get_secret_value() == FAKE_KEY
    for text in (repr(s), str(s.model_dump()), s.model_dump_json(), repr(key), str(redacted_summary(s, env))):
        assert FAKE_KEY not in text
    assert redacted_summary(s, env)["models"]["agent"]["api_key"] == "set"
    assert resolve_api_key(s.models.creative, environ=env) is None


def test_paths_resolve_against_repo_root():
    s = load_settings(EXAMPLE, environ={})
    assert s.resolve(s.paths.output_csv) == REPO_ROOT / "output.csv"
    assert s.resolve(s.paths.requests_csv).exists()
    assert s.resolve(Path("/abs/x")) == Path("/abs/x")
