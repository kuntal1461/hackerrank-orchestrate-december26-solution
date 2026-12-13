# Documentation rules

- Keep `CLAUDE.md` short. Detail goes in `docs/`.
- Update `docs/PROGRESS.md` at the end of every task: phase, done, pending, blockers, validation, next action.
- Architecture changes → a new or updated ADR in `docs/DECISIONS.md` (never silently rewrite an accepted ADR; supersede it).
- Requirement references use IDs from `docs/REQUIREMENTS.md` (R-xx, N-xx, OQ-x) and official doc section names.
- Dataset claims must come from executed queries. Mark anything unverified as such.
- The solution README (`code/README.md`) must cover setup, one reproduce command, comparison usage, evaluator method, costs and nondeterminism (SUBMISSION.md).
