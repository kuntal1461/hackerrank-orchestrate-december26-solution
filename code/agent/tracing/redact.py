"""Redaction applied to everything the runtime writes to disk (traces, usage, summaries, cache).

Keys are never supposed to be in prompts or responses; this is the last line of defence, not the primary one.
"""

from __future__ import annotations

import os
import re
from typing import Any, Iterable, Mapping

MASK = "[REDACTED]"

_PATTERNS = [
    re.compile(r"\bsk-[A-Za-z0-9_\-]{16,}"),  # sk-..., sk-ant-..., sk-proj-...
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),  # AWS access key id
    re.compile(r"\b(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}"),
    re.compile(r"(?i)\bbearer\s+[A-Za-z0-9._\-]{16,}"),
    re.compile(r"(?i)\b(?:api[_-]?key|secret|password|access[_-]?token|auth[_-]?token)\b(\s*[=:]\s*)[\"']?[^\s\"',]{8,}"),
    re.compile(r"\b[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}\b"),  # e-mail (personal data)
]
_SENSITIVE_KEYS = {"api_key", "apikey", "authorization", "x-api-key", "password", "secret", "access_token",
                   "auth_token", "cookie"}
_SECRET_ENV_SUFFIXES = ("_API_KEY", "_KEY", "_TOKEN", "_SECRET", "_PASSWORD")


class Redactor:
    """Masks secret-shaped strings plus the literal values of known secret env vars."""

    def __init__(self, secret_env_names: Iterable[str] = (), environ: Mapping[str, str] | None = None) -> None:
        environ = os.environ if environ is None else environ
        names = set(secret_env_names) | {k for k in environ if k.upper().endswith(_SECRET_ENV_SUFFIXES)}
        # Longest first so a secret containing another is fully masked. Short values would mask ordinary text.
        self._literals = sorted({environ[n] for n in names if environ.get(n) and len(environ[n]) >= 8},
                                key=len, reverse=True)

    def text(self, s: str) -> str:
        for lit in self._literals:
            s = s.replace(lit, MASK)
        for pat in _PATTERNS:
            s = pat.sub(MASK, s)
        return s

    def __call__(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return self.text(obj)
        if isinstance(obj, Mapping):
            return {k: (MASK if str(k).lower() in _SENSITIVE_KEYS and v not in (None, "")
                        else self(v)) for k, v in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [self(v) for v in obj]
        return obj
