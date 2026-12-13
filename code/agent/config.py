"""Configuration foundation.

Precedence (lowest → highest): built-in defaults < TOML settings file < ``ORCH_*`` environment variables.

Credentials are never configuration values. A model role names the *environment variable* that holds its
key (``api_key_env``). The key itself is read only when an adapter needs it (:func:`resolve_api_key`) and is
wrapped in :class:`pydantic.SecretStr` so it cannot leak through ``repr`` or dumps.
"""

from __future__ import annotations

import os
import tomllib
from enum import StrEnum
from pathlib import Path
from typing import Any, Mapping

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError, field_validator

REPO_ROOT = Path(__file__).resolve().parents[2]
CODE_DIR = REPO_ROOT / "code"
DEFAULT_SETTINGS_FILE = CODE_DIR / "config" / "settings.toml"
ENV_PREFIX = "ORCH_"
CONFIG_PATH_ENV = "ORCH_CONFIG"


class ConfigError(ValueError):
    """Raised when configuration cannot be loaded or is invalid."""


class ModelRole(StrEnum):
    """Separately configurable model roles (ADR-011)."""

    AGENT = "agent"  # primary marketing agent
    CREATIVE = "creative"  # creative / multimodal analysis
    EVALUATOR = "evaluator"  # independent evaluation
    REASONING = "reasoning"  # complex-case reasoning or correction


class ProviderKind(StrEnum):
    MOCK = "mock"  # offline, deterministic, zero cost
    DISABLED = "disabled"  # every call raises
    ANTHROPIC = "anthropic"
    OPENAI_COMPATIBLE = "openai_compatible"
    OLLAMA = "ollama"


#: Providers that can reach a model endpoint (network or local server) and are gated by ADR-004.
EXTERNAL_PROVIDERS = frozenset({ProviderKind.ANTHROPIC, ProviderKind.OPENAI_COMPATIBLE, ProviderKind.OLLAMA})


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, validate_default=True)


class RoleModelConfig(_Strict):
    provider: ProviderKind = ProviderKind.MOCK
    model: str = "mock-model"
    base_url: str | None = None
    api_key_env: str | None = None  # NAME of the env var holding the key, never the key
    max_input_tokens: int = Field(default=16_000, gt=0)
    max_output_tokens: int = Field(default=4_000, gt=0)
    timeout_s: float = Field(default=120.0, gt=0)
    # Local inference options (Ollama). Ignored by providers that do not use them.
    num_ctx: int | None = Field(default=None, gt=0)  # context window; None = model default
    temperature: float = Field(default=0.0, ge=0, le=2)
    seed: int | None = 7
    think: bool | None = False  # False disables thinking where the model supports it; None = model default
    keep_alive: str = "15m"  # keep the model loaded between requests of a phase
    max_retries: int = Field(default=1, ge=0, le=5)
    # Price per 1M tokens, used for estimates and guards. Unset until verified against official pricing (ADR-004).
    input_usd_per_mtok: float | None = Field(default=None, ge=0)
    output_usd_per_mtok: float | None = Field(default=None, ge=0)

    @field_validator("api_key_env")
    @classmethod
    def _looks_like_env_name(cls, v: str | None) -> str | None:
        if v is None:
            return v
        if not v.replace("_", "").isalnum() or not v[0].isalpha() or v.upper() != v:
            raise ValueError("api_key_env must be an ENVIRONMENT_VARIABLE name, not a credential value")
        return v


class Models(_Strict):
    agent: RoleModelConfig = RoleModelConfig()
    creative: RoleModelConfig = RoleModelConfig()
    evaluator: RoleModelConfig = RoleModelConfig()
    reasoning: RoleModelConfig = RoleModelConfig()

    def for_role(self, role: ModelRole | str) -> RoleModelConfig:
        return getattr(self, ModelRole(role).value)


class Limits(_Strict):
    """Cost and loop safeguards (ADR-010). Enforcement lands in M01-T03 / M03."""

    max_run_usd: float = Field(default=0.0, ge=0)  # approved external spend is $0
    max_case_usd: float = Field(default=0.0, ge=0)
    max_model_calls_per_case: int = Field(default=12, ge=0)
    max_tool_calls_per_case: int = Field(default=8, ge=0)
    max_revisions: int = Field(default=2, ge=0)
    max_input_tokens_per_call: int = Field(default=16_000, gt=0)
    max_output_tokens_per_call: int = Field(default=4_000, gt=0)
    dedupe_identical_calls: bool = True
    on_limit: str = Field(default="stop_gracefully", pattern="^(stop_gracefully|skip_case)$")


class Cache(_Strict):
    enabled: bool = True
    dir: Path = Path("code/.cache")


class Paths(_Strict):
    dataset_dir: Path = Path("dataset")
    requests_csv: Path = Path("dataset/marketing_requests.csv")
    output_csv: Path = Path("output.csv")
    traces_dir: Path = Path("code/traces")
    work_dir: Path = Path("code/.work")  # per-case validated rows for resumable runs (not shipped)


class Settings(_Strict):
    model_calls_enabled: bool = False
    paths: Paths = Paths()
    models: Models = Models()
    limits: Limits = Limits()
    cache: Cache = Cache()
    source: str = "defaults"  # where the settings came from (for reports)

    # Configuration may *name* an external provider while calls stay disabled; the factory enforces the gate.

    def resolve(self, path: Path) -> Path:
        """Resolve a configured path against the repository root."""
        return path if path.is_absolute() else (REPO_ROOT / path)


# ---------------------------------------------------------------------------------------------------- loading

_BOOL_TRUE = {"1", "true", "yes", "on"}
_BOOL_FALSE = {"0", "false", "no", "off"}


def _coerce_env(value: str) -> Any:
    low = value.strip().lower()
    if low in _BOOL_TRUE:
        return True
    if low in _BOOL_FALSE:
        return False
    return value  # pydantic coerces numeric strings


def _env_overrides(environ: Mapping[str, str]) -> dict[str, Any]:
    """Map ``ORCH_*`` env vars onto the settings tree.

    ``ORCH_MODEL_CALLS_ENABLED``, ``ORCH_<SECTION>_<FIELD>`` for paths/limits/cache and
    ``ORCH_<ROLE>_<FIELD>`` for model roles (e.g. ``ORCH_AGENT_MODEL``, ``ORCH_EVALUATOR_PROVIDER``).
    """
    out: dict[str, Any] = {}
    sections = {"PATHS": Paths, "LIMITS": Limits, "CACHE": Cache}
    roles = {r.value.upper(): r.value for r in ModelRole}
    for key, raw in environ.items():
        if not key.startswith(ENV_PREFIX) or key == CONFIG_PATH_ENV:
            continue
        rest = key[len(ENV_PREFIX):]
        if rest == "MODEL_CALLS_ENABLED":
            out["model_calls_enabled"] = _coerce_env(raw)
            continue
        head, _, field = rest.partition("_")
        field = field.lower()
        if head in sections:
            if field not in sections[head].model_fields:
                raise ConfigError(f"Unknown setting in env var {key}")
            out.setdefault(head.lower(), {})[field] = _coerce_env(raw)
        elif head in roles:
            if field not in RoleModelConfig.model_fields:
                raise ConfigError(f"Unknown setting in env var {key}")
            out.setdefault("models", {}).setdefault(roles[head], {})[field] = _coerce_env(raw)
        else:
            raise ConfigError(f"Unknown ORCH_ environment variable: {key}")
    return out


def _deep_merge(base: dict[str, Any], top: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for k, v in top.items():
        merged[k] = _deep_merge(merged[k], v) if isinstance(v, dict) and isinstance(merged.get(k), dict) else v
    return merged


def load_settings(config_path: Path | str | None = None, environ: Mapping[str, str] | None = None) -> Settings:
    """Load settings. A missing optional settings file is fine; an explicitly named missing file is an error."""
    environ = os.environ if environ is None else environ
    explicit = config_path or environ.get(CONFIG_PATH_ENV)
    path = Path(explicit) if explicit else DEFAULT_SETTINGS_FILE
    if explicit and not path.is_absolute():
        path = (Path.cwd() / path).resolve()

    data: dict[str, Any] = {}
    sources = ["defaults"]
    if path.exists():
        try:
            data = tomllib.loads(path.read_text(encoding="utf-8"))
        except tomllib.TOMLDecodeError as exc:
            raise ConfigError(f"Invalid TOML in {path}: {exc}") from exc
        sources.append(str(path))
    elif explicit:
        raise ConfigError(f"Settings file not found: {path}")

    env = _env_overrides(environ)
    if env:
        sources.append("env")
    data = _deep_merge(data, env)
    data["source"] = " < ".join(sources)
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(f"Invalid configuration ({data['source']}):\n{exc}") from exc


def resolve_api_key(role_cfg: RoleModelConfig, environ: Mapping[str, str] | None = None) -> SecretStr | None:
    """Read the credential for a role from its named env var at call time. Never stored in Settings."""
    if not role_cfg.api_key_env:
        return None
    environ = os.environ if environ is None else environ
    value = environ.get(role_cfg.api_key_env)
    return SecretStr(value) if value else None


def redacted_summary(settings: Settings, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
    """A report-safe view of the settings: shows whether credentials are set, never their values."""
    environ = os.environ if environ is None else environ
    summary = settings.model_dump(mode="json")
    for role in ModelRole:
        cfg = settings.models.for_role(role)
        summary["models"][role.value]["api_key"] = (
            "n/a" if not cfg.api_key_env else ("set" if environ.get(cfg.api_key_env) else "not set")
        )
    summary["resolved_paths"] = {
        name: str(settings.resolve(p)) for name, p in settings.paths.model_dump().items()
    } | {"cache_dir": str(settings.resolve(settings.cache.dir))}
    summary["dataset_present"] = settings.resolve(settings.paths.requests_csv).exists()
    return summary
