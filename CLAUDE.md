# CLAUDE.md: HackerRank Orchestrate Dec 2026 "Are the Campaigns Working?"

## Objective
Build an evidence-driven, multimodal campaign-budget agent and an evaluator in `code/`. `python3 code/main.py` writes one plan per row of `dataset/marketing_requests.csv` to `output.csv` at the repo root.

## Source of truth (official, never edit)
`problem_statement.md` · `README.md` · `AGENTS.md` · `SUBMISSION.md` · `agent_trace_instructions.md` · `dataset/output_json.md`. On any conflict, **they win**.

## Every session
1. Follow **`AGENTS.md › Development transcript`**: append a `SESSION START` entry to `log.txt`, then one entry per user turn.
2. Read `docs/PROGRESS.md` (active task, blockers) and the active task file in `tasks/`.

## Every implementation request
Task file first (`tasks/TASK_TEMPLATE.md`), with no code before it → implement only that scope → run the tests → review the requirements and the `git diff` → update the task's validation results with **real** output, `docs/PROGRESS.md` and the ADRs touched → append `log.txt`. A task is DONE only when every acceptance criterion is verified.

## Non-negotiables (details in `.claude/rules/`)
- `as_of` is the evidence cutoff. `dataset/` is read-only ([data-integrity](.claude/rules/data-integrity.md)).
- No hardcoded case IDs or answers. `sample_output.csv` is evaluation-only. `output.csv` is never hand-edited.
- The LLM interprets, binds free-text constraints, selects evidence and decides. Code computes and validates ([architecture](.claude/rules/architecture.md)).
- **Approved external model spend: $0.** No real model calls, credentials in files, commits, pushes or uploads without explicit approval ([security-and-cost](.claude/rules/security-and-cost.md)).
- Never claim an unexecuted test passed ([testing](.claude/rules/testing.md)).

## Navigation
| Need | Read |
|---|---|
| Requirements, open questions (R-xx, OQ-x) | `docs/REQUIREMENTS.md` |
| Data facts, joins, temporal traps | `docs/DATASET_ANALYSIS.md` |
| Output schema | `docs/OUTPUT_CONTRACT.md` |
| Design, decisions | `docs/ARCHITECTURE.md`, `docs/DECISIONS.md` (ADR index) |
| Per-case lifecycle, tools | `docs/AGENT_FLOW.md`, `docs/TOOL_SPECIFICATION.md` |
| Evaluation | `docs/EVALUATION.md` |
| Plan, status | `docs/ROADMAP.md`, `docs/PROGRESS.md`, `tasks/` |
| Setup, run, config | `code/README.md` |
