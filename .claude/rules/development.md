# Development process rules

- Code lives in `code/`. Entry point: `python3 code/main.py`. Tests: `cd code && python3 -m pytest`.
- One task at a time, from a task file based on `tasks/TASK_TEMPLATE.md`. Status flow: `TODO → IN_PROGRESS → REVIEW → DONE` (or `BLOCKED`).
- Don't create empty modules for future milestones. Add a package only when a task needs it.
- Small modules, typed boundaries (pydantic), pure functions for engines.
- New dependency → add it to `code/requirements*.txt`, record the reason in an ADR, and verify a fresh-venv install.
- Don't modify official files: root `*.md` from the organizers, `dataset/**`. Starter files under `code/` may be implemented.
- `log.txt` follows `AGENTS.md › Development transcript` exactly. It is append-only and never rewritten. Development transcripts (`log.txt`, `agent-trace/`) are separate from runtime agent traces (`code/traces/`).
- Git: no commit or push without explicit approval. Review `git status` / `git diff` before reporting a task complete.
