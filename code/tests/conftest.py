import hashlib

import pytest

from agent.config import REPO_ROOT


def _dataset_digest() -> str:
    h = hashlib.sha256()
    for p in sorted((REPO_ROOT / "dataset").rglob("*")):
        if p.is_file():
            h.update(str(p.relative_to(REPO_ROOT)).encode())
            h.update(p.read_bytes())
    return h.hexdigest()


@pytest.fixture(scope="session", autouse=True)
def _dataset_untouched():
    """The supplied dataset must be byte-identical after the whole test session."""
    before = _dataset_digest()
    yield
    assert _dataset_digest() == before, "dataset/ was modified during tests"


@pytest.fixture(autouse=True)
def _isolate_env(monkeypatch):
    """Tests never inherit real ORCH_* settings or credentials from the developer's shell."""
    import os

    for key in list(os.environ):
        if key.startswith("ORCH_"):
            monkeypatch.delenv(key, raising=False)
