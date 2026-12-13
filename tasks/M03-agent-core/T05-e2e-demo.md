# M03-T05 End-to-end demo and qwen3:4b verification

**Status:** REVIEW

## Objective
Show the complete agent workflow on three representative requests using genuine local Ollama inference. Decide, by measurement, whether the newly installed `qwen3:4b` should replace a selected model.

## Requirement references
- problem_statement.md (multimodal evidence, constraints, A/B, structured plan). SUBMISSION.md (README / reproducibility).
- ADR-001 (LLM decides, Python computes), ADR-004 (local only, $0), ADR-015, ADR-016.

## Scope
- `ollama list`, plus a focused micro-binder bench of `qwen3:4b` vs `mistral:latest` and `llama3.1:8b`. Same probes, prompts and checks (`evaluation/model_bench.py`), one model loaded at a time.
- Three demo cases taken from the running 10-case pilot (no re-inference where the pilot already produced the result):
  - a straightforward allocation;
  - natural-language constraints;
  - multimodal creative plus A/B.
- `code/evaluation/demo_report.py`: reads the real pilot traces, drafts, evals, rows and media descriptions for given cases and prints a markdown walkthrough. It labels each step as LLM or Python.
- `docs/DEMO.md`: Mermaid flow, exact commands, inputs, real model calls, evidence, recommendations, baseline vs agent, evaluation, tokens and time, limitations.

## Out of scope
- Full 500-case run (needs review first). Any frontend or new infrastructure.

## Dependencies
- M03-T01 (adapter), M03-T04 (pipeline), M04-T02 (media). Pilot run in progress.

## Proposed implementation approach
- Do not interrupt the pilot. Benchmark `qwen3:4b` after the pilot unloads its models (16 GB RAM).
- The demo report is generated from artefacts on disk only. It makes no model calls and invents nothing; a missing artefact is printed as missing.

## Expected files to create or modify
- `code/evaluation/demo_report.py` (new), `docs/DEMO.md` (new), `code/README.md`, `docs/PROGRESS.md`, this task, `log.txt`.

## Acceptance criteria
- [x] `ollama list` recorded. `qwen3:4b` benchmarked with the same probes; the selection is changed only on a measured improvement.
- [x] Three demo cases walked through from real traces: request, brief, evidence, LLM calls (prompt id, model, tokens, timings, reply), constraint directives, creative findings, Python metrics and allocation, evaluator verdict, final row.
- [x] Every `llm_call` in the demo comes from an Ollama provider (no mock), with a non-empty model digest; cache replays are shown linked to the live call that produced them.
- [x] Final rows pass the independent checks (contract, caps, directives). Evidence dates ≤ `as_of`.
- [x] External spend $0. Repo-root `output.csv` untouched by the demo/pilot.
- [x] `docs/DEMO.md` with exact, runnable commands.

## Testing strategy
- `cd code && python3 -m pytest -q -o addopts=""`. Demo generator run on the pilot artefacts. Presence check of repo-root `output.csv` before and after (it did not exist, so there was nothing to checksum).

## Implementation notes
- Demo cases taken from the 10-case pilot: case_37 (plain allocation), case_50 (limit + priced test), case_71 (video + A/B).
- **The pilot found three code bugs, all fixed with regression tests:**
  1. Creative recommendations cited ads missing from `evidence_refs`, so PlanRow rejected the row. `_merge` now adds the ad as evidence; a recommendation without a base ad is kept.
  2. `compose_row` crashed (`int(None)`) when only a validated directive resolved a limit. The offline baseline never funds such a pair, so this path was untested.
  3. `check_allocations` received the unresolved cap table and flagged directive-resolved limits as violations. It now receives `resolved_caps(...)`.
- Added `agent/progress.py`: live `progress.log` and `status.json` per run (user request, 2026-12-13).
- Added `evaluation/pilot_summary.py` (with an independent re-check of the stored rows), `evaluation/evaluator_bench.py` and `evaluation/demo_report.py`.
- **Decisions:**
  - The models stay as they are (no measured gain from qwen3:4b).
  - The evaluator is the weakest part (see DEMO.md §3); this is an open question for the user.
- **Known gaps** (DEMO.md §9): narrative/allocation consistency, block ranking by projected outcomes (case_54), deadline extraction, audio.

## Validation results
- **`ollama list`** (2026-12-13): qwen3:4b 359d7dd4bcda, qwen3-vl:4b-instruct, llama3.1:8b, mistral:latest, phi3:3.8b, nomic-embed-text, qwen2.5-coder:1.5b-base.
- **`BENCH_BINDER=micro python3 -m evaluation.model_bench qwen3:4b`** → `.work/bench/20261212T225312Z`:
  - qwen3:4b: 5/8 checks; native tool call failed; 93.3 s; 15.3 tok/s.
  - Previous run `20261212T214135Z` (after the bind_sentence.v2 change): mistral 8/8 (129 s), llama3.1:8b 8/8 (141 s), qwen3-vl 5/8 (77 s).
- **`python3 -m evaluation.evaluator_bench llama3.1:8b qwen3:4b mistral:latest`** → `.work/bench/evaluator-20261212T225446Z`:
  - llama 0 pass / 10 revise / 39 issues, 403 s;
  - qwen3:4b 10 pass / 0 issues, 122 s;
  - mistral 2 pass / 8 revise, 296 s.
  - **Result: no selection change.**
- **Pilot runs:**
  - Pass 1 (`20261212T214806Z`): 2,053 s wall; 1 draft; 8 cases hit bugs 1–2; case_58's revision hit bug 1.
  - Pass 2 (`20261212T222236Z`), after the fixes: 1,668 s wall; 10/10 drafts, 10/10 evaluated, 10 revised, **10/10 final rows**.
- **`python3 -m evaluation.pilot_summary`**:
  - Independent re-check: 0 issues on all 10 rows.
  - 6/10 allocations equal the frozen baseline; 4 differ (43, 50, 62 judged improvements, 54 judged likely wrong; see DEMO.md §6).
  - Mean per case: 6.6 calls, 8,363 in / 1,412 out tokens; decide 127 s, evaluate 44 s, revise 105 s.
- **`python3 -m evaluation.demo_report case_37 case_50 case_71`**:
  - non_ollama `[]`, no_digest 0, refs_outside_asof_view `[]` for all three.
  - Calls/tokens: 5 / 7,770 in for case_37; 9 / 11,782 in for case_50; 9 / 18,851 in for case_71.
- **Repo-root `output.csv`:** absent before (`ls: output.csv: No such file or directory`) and after the demo.
- **`cd code && python3 -m pytest -q -o addopts=""`** → `208 passed`.
