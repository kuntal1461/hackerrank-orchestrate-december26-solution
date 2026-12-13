import json
import os
import re
import shutil
import subprocess
import sys

import pytest

from agent.config import CODE_DIR, REPO_ROOT

FAKE_KEY = "sk-test-NOT-A-REAL-KEY-0987654321"
# Shapes of real provider keys (Anthropic `sk-ant-<kind>-…`, OpenAI project `sk-proj-…`).
KEY_SHAPE = re.compile(r"\bsk-(?:ant-[a-z0-9]+-|proj-)[A-Za-z0-9_\-]{20,}")


def test_key_scanner_detects_real_key_shapes():
    assert KEY_SHAPE.search("x = 'sk-ant-api03-" + "A1b2" * 8 + "'")
    assert KEY_SHAPE.search("sk-proj-" + "Z9" * 15)
    assert not KEY_SHAPE.search(FAKE_KEY)
OFFICIAL = [
    "README.md",
    "AGENTS.md",
    "problem_statement.md",
    "SUBMISSION.md",
    "agent_trace_instructions.md",
    "dataset",
]


def _run(*args, env_extra=None):
    env = {k: v for k, v in os.environ.items() if not k.startswith("ORCH_")}
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, str(CODE_DIR / "main.py"), *args],
        capture_output=True, text=True, cwd="/", env=env, timeout=60,
    )


def test_dry_run_reports_and_redacts():
    r = _run("--dry-run", env_extra={"ORCH_AGENT_API_KEY_ENV": "AGENT_API_KEY", "AGENT_API_KEY": FAKE_KEY})
    assert r.returncode == 0, r.stderr
    assert FAKE_KEY not in r.stdout + r.stderr
    report = json.loads(r.stdout)
    assert report["model_calls_enabled"] is False
    assert report["models"]["agent"]["api_key"] == "set"
    assert report["dataset_present"] is True
    assert all(p["can_reach_network"] is False for p in report["providers"].values())
    assert report["providers"]["agent"]["gate"].startswith("not applicable")


def test_dry_run_shows_gate_for_external_provider():
    r = _run("--dry-run", env_extra={"ORCH_AGENT_PROVIDER": "anthropic"})
    agent = json.loads(r.stdout)["providers"]["agent"]
    assert agent["effective"] == "DisabledProvider" and "disabled" in agent["gate"]


def test_agent_mode_refuses_mock_providers_and_writes_nothing():
    out = CODE_DIR.parent / "output.csv"
    before = out.stat().st_mtime_ns if out.exists() else None
    r = _run()
    assert r.returncode == 2 and "Ollama" in r.stderr
    assert (out.stat().st_mtime_ns if out.exists() else None) == before  # a refused run never writes it


def test_bad_config_exit_code():
    assert _run("--dry-run", env_extra={"ORCH_LIMITS_MAX_RUN_USD": "-5"}).returncode == 2


def test_no_credentials_or_label_access_in_code():
    """No literal keys anywhere in code/, and production code never references the evaluation labels."""
    for path in CODE_DIR.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts or ".cache" in path.parts:
            continue
        if path.suffix not in {".py", ".toml", ".txt", ".md", ".ini", ".example"} and path.name != ".env.example":
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        assert not KEY_SHAPE.search(text), path
        if path.is_relative_to(CODE_DIR / "agent") or path == CODE_DIR / "main.py":
            assert "sample_output" not in text, path


@pytest.mark.skipif(shutil.which("git") is None or not (REPO_ROOT / ".git").exists(), reason="git not available")
def test_official_files_unchanged():
    r = subprocess.run(["git", "diff", "--quiet", "HEAD", "--", *OFFICIAL], cwd=REPO_ROOT)
    assert r.returncode == 0, "official files or dataset differ from HEAD"
