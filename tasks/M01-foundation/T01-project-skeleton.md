# M01-T01 Project skeleton, configuration foundation and repository hygiene

**Status:** DONE (2026-12-12, awaiting user review)

## Objective
A minimal, runnable `code/` package with a validated configuration layer (paths, per-role model settings, cost safeguards), a provider-neutral model interface that makes **no real calls by default**, a test setup and repository hygiene. Later tasks build on it.

## Requirement references
- R-40 (implementation in `code/`, dataset intact). AGENTS.md › Start here
- R-42 (log, traces, generated submission files out of VCS). AGENTS.md › Submission
- R-43/R-44 (dependency manifests, config templates, README with setup). SUBMISSION.md › Code ZIP
- R-46 (no credentials in files). problem_statement.md › Token Usage; SUBMISSION.md
- N-01 reproducibility, N-02 cost control. ADR-004, ADR-010, ADR-011

## Scope
- `code/main.py` CLI entry (`python3 code/main.py`, README.md › Quick Start) with `--dry-run` config report. The full pipeline is not implemented yet and exits clearly.
- `code/agent/config.py`: typed settings: paths, `model_calls_enabled`, per-role model config (agent / creative / evaluator / reasoning), cost limits, cache. Precedence: defaults < TOML file < `ORCH_*` env vars.
- `code/agent/llm/`: request/response/usage types, `ModelProvider` protocol, `MockProvider`, `DisabledProvider`, factory that gates real providers.
- `code/requirements.txt`, `code/requirements-dev.txt`, `code/pytest.ini`, `code/.env.example`, `code/config/settings.example.toml`, `code/README.md` (prerequisites, install, run, test, config).
- Root `.gitignore` (superset of the organizers' removed one at `20b20e6^`).
- Tests for config, the LLM interface, CLI, Python version, repo hygiene and label isolation.

## Out of scope
- Real provider adapters (M03-T01), tracing/usage enforcement (M01-T03), data access (M01-T02), output models (M01-T04).
- Empty modules for future milestones (explicitly excluded by the approval).
- Installing `imageio-ffmpeg` (ADR-006 verification belongs to M04-T03).

## Dependencies
Phase 0 approval (granted 2026-12-12).

## Proposed implementation approach
- Python 3.11 stdlib `tomllib` for config files. Pydantic v2 models with `extra="forbid"` so a stray `api_key = "..."` in a file is rejected.
- Credentials are never config values: a role names the **env var** holding its key (`api_key_env`). The key is read only when an adapter needs it and is held in `SecretStr`.
- Real providers (`anthropic`, `openai_compatible`, `ollama`) are refused unless `model_calls_enabled = true` **and** `max_run_usd > 0` (Ollama exempt from the USD check, still gated). Even then, M01 raises `NotImplementedError`.
- Request fingerprint (sha256 of canonical JSON) is defined now for later dedupe/caching.

## Expected files to create or modify
`.gitignore`, `code/main.py` (starter, was empty), `code/README.md`, `code/requirements.txt`, `code/requirements-dev.txt`, `code/pytest.ini`, `code/.env.example`, `code/config/settings.example.toml`, `code/agent/__init__.py`, `code/agent/config.py`, `code/agent/llm/__init__.py`, `code/agent/llm/types.py`, `code/agent/llm/providers.py`, `code/tests/*.py`.

## Acceptance criteria
- [ ] Python version: runs on 3.11. A friendly error on < 3.11.
- [ ] Imports: every package imports.
- [ ] Config loading: defaults, example TOML, env overrides, invalid values rejected, unknown keys rejected.
- [ ] Missing optional config: no settings file and no env → valid defaults.
- [ ] Credentials: no key in repo files. Keys never appear in `repr`, dumps or `--dry-run` output.
- [ ] Model calls disabled by default: the factory returns no network-capable provider unless explicitly enabled with a budget.
- [ ] Dependency installation: `pip install -r code/requirements-dev.txt` in a fresh venv, then the tests pass there.
- [ ] Test suite runs and passes.
- [ ] Official files unchanged (`git diff` on tracked official files is empty).
- [ ] `log.txt` entry for this turn follows AGENTS.md.
- [ ] Git diff reviewed.

## Testing strategy
`pytest` (from `code/`), a fresh-venv install test in the scratchpad, `python3 code/main.py --dry-run` with a fake key in the environment, `git status` / `git diff` review.

## Implementation notes
- `.gitignore` is a superset of the organizers' removed one (`git show 20b20e6^:.gitignore`). See ADR-012.
- Config precedence: defaults < TOML (`code/config/settings.toml` or `--config`/`ORCH_CONFIG`) < `ORCH_*` env. Unknown keys and unknown `ORCH_*` variables are errors (typo safety). `api_key_env` must look like an env-var name, so a pasted key is rejected.
- Gate: external providers become `DisabledProvider` unless `model_calls_enabled`. Paid providers also need `max_run_usd > 0`. With the gate open, M01 raises `NotImplementedError` (adapters in M03-T01).
- Deviation from Phase 0 plan: no empty subpackages for future milestones (per approval). The `[limits]` safeguards are configuration only; enforcement is in M01-T03.
- Fixes during implementation: the secret-scan test first matched its own literal, so it now uses a key-shape regex plus a positive-control test. The dry-run `gate` label for offline providers changed from a misleading "open" to "not applicable (offline provider)".

## Validation results (executed 2026-12-12)
| Criterion | Command | Result |
|---|---|---|
| Python version | `python3 code/main.py --dry-run` (3.11.5); `/usr/bin/python3 code/main.py --dry-run` (3.9.6) | exit 0; 3.9.6 → "Python 3.11+ is required (found 3.9.6)." exit 1 |
| Imports | `python3 -c "import agent, agent.config, agent.llm, …"` | ok 0.1.0 |
| Config loading / invalid values / unknown keys | `tests/test_config.py` | pass |
| Missing optional config | `test_defaults_without_file_or_env`; dry-run with no settings.toml | defaults load, `source = defaults` |
| Credentials not exposed | `test_credentials_never_exposed`, `test_dry_run_reports_and_redacts`; manual dry-run with a fake key in env, then `grep -c` | key absent from repr/dumps/report (grep count 0); report shows `"set"` |
| Model calls disabled by default | `tests/test_llm_interface.py`; dry-run report | every role `MockProvider`, `can_reach_network=false`; external kinds → `DisabledProvider` |
| Dependency installation | fresh venv in scratchpad: `pip install -r code/requirements-dev.txt`, then `pytest` | pydantic 2.14.4, pytest 8.4.2 installed; **31 passed** |
| Test suite | `cd code && python3 -m pytest` | **31 passed** in 0.96 s |
| Official files unchanged | `git diff --stat HEAD -- README.md AGENTS.md problem_statement.md SUBMISSION.md agent_trace_instructions.md dataset code/evaluation` + `test_official_files_unchanged` | empty / pass |
| Secrets | regex scan over CLAUDE.md, .claude, docs, tasks, code, .gitignore | none found |
| Ignore rules | `git check-ignore` on log.txt, output.csv, code.zip, agent-trace/, caches, traces, .env, settings.toml | all ignored; `.env.example` and `settings.example.toml` not ignored |
| Git diff reviewed | `git status`, `git diff --stat HEAD` | only tracked change: `code/main.py` (empty starter → CLI). All else new files |
| log.txt per AGENTS.md | label/placeholder check after appending | see log.txt entry for this turn |

**Status → DONE** (all criteria verified above).
