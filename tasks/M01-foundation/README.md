# M01 Foundation

**Status:** DONE (2026-12-12). Post-cutoff rows invisible across all 537 cases; sample rows round-trip; `dataset/` unchanged; 89 tests pass.

**Objective:** a runnable, tested skeleton with leakage-proof data access, tracing and the output contract, before any agent logic.

**Dependencies:** Phase 0 approval.

**Deliverables:** `code/` package skeleton, `requirements.txt`, config templates, `.gitignore`, `Repository` + `AsOfView`, tracer + usage tracker, output models + writer + contract validator.

| Task | Title | Priority | Status |
|---|---|---|---|
| [M01-T01](T01-project-skeleton.md) | Project skeleton, configuration foundation, repo hygiene | P0 | DONE |
| [M01-T02](T02-readonly-repository-asof.md) | Read-only repository and AsOfView | P0 | DONE |
| [M01-T03](T03-tracing-and-usage.md) | Tracing and usage accounting | P0 | DONE |
| [M01-T04](T04-output-contract.md) | Output models, CSV writer, contract validator | P0 | DONE |

**Acceptance criteria (milestone):** `pytest code/tests` green. Post-cutoff rows invisible across all 500 cases. Sample rows round-trip through the output models. `dataset/` unchanged.
