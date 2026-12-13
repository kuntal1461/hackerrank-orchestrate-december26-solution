# Progress

## Current phase
**M03-T06 Production run complete (REVIEW, 2026-12-13).**
- `output.csv`: 500 rows, contract-valid, all local inference, $0.
- Independent evaluator: pass 213, pass_with_uncertainty 287, fail 0 (`code/evaluation/evaluation.md`).
- `code.zip` and `chat_transcript.zip` built at the repo root. Upload waits for user approval.
- Known gaps: generic creative and test ideas from the 7B model; 43 judgement calls malformed (code-only
  fallback, reported `uncertain`); 3 media files not described; evaluator checks structure, not recommendation
  accuracy.

## Milestones
| Milestone | Status |
|---|---|
| M00 Phase 0 | DONE, approved 2026-12-12 (`tasks/M00-phase0/README.md`) |
| M01 Foundation | DONE (T01–T04) |
| M02 Data intelligence | DONE (T01–T06, approved 2026-12-13) |
| M03 Agent core | T01, T04, T05 REVIEW; T06 REVIEW (fast production mode, independent evaluator, full run done); T07 superseded by ADR-004 revised |
| M04 Creative | T02 REVIEW (media descriptions) |
| M05–M07 | TODO |

## Completed
- **2026-12-12 Phase 0**: analysis, architecture, knowledge base (see M00).
- **2026-12-12 M01-T01**: `code/` skeleton, config layer (defaults < TOML < `ORCH_*` env), four model roles, `[limits]` safeguards config, provider-neutral interface (`MockProvider`, `DisabledProvider`, gated factory), CLI `--dry-run`, tests, `.gitignore`, `code/README.md`.
- Docs revised after Phase 0 approval: ADR index + ADR-004/006/010/011/012, OQ ownership and abstention policy, held-out/synthetic evaluation split, `tasks/TASK_TEMPLATE.md`, trimmed CLAUDE.md.

- **2026-12-12 M01-T02**: `agent/data` (frozen row models with `source_id` and pending/reported status; read-only `Repository` with `mode=ro` + `query_only` + input whitelist; `AsOfView.for_case` with SQL-level `as_of` filtering, in-force vs scheduled ad limits, hidden counts, warnings, peer evidence). Tests on the real dataset (all 537 cases) and on a synthetic dataset built from the real schemas.
- **2026-12-12 M01-T03**: `agent/tracing` (redaction, per-case JSONL tracer, usage ledger + verified pricing table, run/case contexts with ADR-010 limits) and `agent/llm/gateway.py` (dedupe, case/as_of-keyed disk cache, pre-call guards, real-usage cost accounting). `on_limit` semantics recorded in ADR-010.
- **2026-12-12 M01-T04**: `agent/output` (typed `PlanRow` and item models, compact-JSON CSV writer, resumable `RowStore`, `assemble_output`), `agent/validate/contract.py` (structural validator + CLI, `record_case_row` with trace event), `evaluation/sample_contract.py` (evaluation-side check of the official samples). `paths.work_dir` added.
- **2026-12-12 M02-T01 + M02-T02**: `agent/data/maturity.py` (latest *authoritative* snapshot resolution, ADR-013; versioned phrase table; pending/unavailable/partial-window; settle-by-deadline flag; ambiguity warnings) and `agent/metrics/` (count-based formulas, weighted pooling, status combination, per-(ad, scope) case metrics with used/excluded source IDs, conversion to output items). `evaluation/sample_metrics.py` recomputes all sample metrics.
- **2026-12-12 M02-T06 (REVIEW)**: thin offline pipeline (`agent/pipeline.py`, `main.py --mode offline-baseline`).
  - It loads requests, then builds the `as_of` view, metrics, the cap table (`agent/optimize/constraints.py`, semantic vocabulary v2) and question rules.
  - The mock bind step goes through the gateway, then the conservative baseline allocator runs (`agent/optimize/baseline.py`, abstains when unsure).
  - Evidence refs come next. The row is checked against the contract and the constraints (`agent/validate/allocation.py`), then traced and stored for resume.
  - CSV output goes to `code/.work/offline/`.
  - TD-06 is resolved by the run fingerprint (ADR-014). `maturity-v2` adds `needs_review` (ADR-013 follow-up).
  - Evaluation side: `evaluation/offline_check.py` and `evaluation/baseline_vs_samples.py`.

- **2026-12-12 M02-T03/T04/T05 (REVIEW)**:
  - evidence ledger and prompt context;
  - A/B readouts with pooling verdicts, and the proposed-test calculator;
  - typed directives, grounding validation, a binder through the gateway (`bind_constraints.v1`) and the directive executor;
  - independent plan checks (unit capacity, directives, comparisons and pooling);
  - `evaluation/benchmark.py`.

  ADR-015 and ADR-016 were added.

- **2026-12-12/13 M03-T01, M03-T04, M04-T02, M03-T05 (REVIEW)**:
  - local Ollama adapter (loopback only, cloud models refused, real usage and timing);
  - micro-binder (bind_sentence.v2, builtin `supported_first`; ADR-015 amendment);
  - phased agent pipeline (creative → decide → evaluate → revise) with media descriptions;
  - model and evaluator benchmarks, a 10-case pilot, live progress logging (`progress.log`, `status.json`), and the end-to-end demo `docs/DEMO.md`;
  - roles: agent mistral:latest, evaluator llama3.1:8b, creative qwen3-vl:4b-instruct.

## Latest validation results (M03, 2026-12-13)
- `cd code && python3 -m pytest -q -o addopts=""`: **208 passed**.
- **Bench (micro-binder):** mistral 8/8, llama3.1:8b 8/8, qwen3-vl 5/8, qwen3:4b 5/8 (tool probe failed). phi3 rejected.
- **Evaluator bench:**
  - llama3.1:8b 0 pass / 10 revise;
  - qwen3:4b 10 pass / 0 issues;
  - mistral 2 pass / 8 revise;
  - **none discriminates**.
- **Pilot pass 2:**
  - 10/10 final rows, independent re-check 0 issues;
  - 6/10 allocations equal the baseline; 3 judged improvements (case_43, case_50, case_62), 1 judged likely wrong (case_54, block ranking).
- **Per case:** 6.6 calls; 8,363 / 1,412 tokens; decide 127 s, evaluate 44 s, revise 105 s.
- **Full run estimate:** 18 h (decide only) to 38 h (all phases), plus about 55 min of creative.
- **Memory:** one model resident (4.4–5.8 GB); Python peak 56 MB.
- **Spend:** $0 external. Repo-root `output.csv` not written.

## Earlier validation results (M02)
- `cd code && python3 -m pytest -p no:asyncio`: **185 passed** (system 3.11.5 and fresh venv).
- With no model, the executor equals the baseline on all 537 cases. The independent checks find 0 issues on 500 baseline rows. Context size: p50 762, p95 1,304 estimated tokens.
- Baseline benchmark (frozen at `code/.work/benchmarks/baseline-2026-12-12/`): 57.53% of budget used, 313 cases funded, 0 violations, 144 cases with 197 unresolved items.
- Offline baseline on 500 scored cases:
  - 500 unique IDs, contract valid;
  - 0 constraint issues, 0 evidence issues, 0 trace gaps;
  - 313 cases funded, $40,346 of $70,136 allocated;
  - $0 model cost.
- Verified on the real run:
  - interrupt (50 cases) then resume (50 resumed, 450 processed);
  - a config change recomputes all 500 rows;
  - an unchanged rerun resumes all 500.
- Samples (evaluation side): allocations match in 36 of 37 cases. The miss (case_33) is a conservative abstention. The v2 vocabulary changes did not change any scored-set allocation, so do not read the sample match as generalisation.
- All 270 decision-metric items of the 37 official samples recomputed with 0 differences (evaluation side).
- All 37 official sample rows pass the contract validator and round-trip through the writer with no differences.
- `dataset/` sha256 unchanged across the test session. Post-cutoff counts match Phase 0 (outcome 54, secondary 11, limits 116 hidden; 68 scheduled).
- Official files unchanged (`git diff` empty). Secret scan clean. Ignore rules verified.
- Model API expenditure to date: **$0** (no model calls made).

## Technical debt (from M01-T03 review, assigned 2026-12-12)
| ID | Item | Assigned to |
|---|---|---|
| TD-01 | Improve pre-call token and cost estimation (today: ~4 chars/token + full output cap). Use provider token counting when an adapter exists | **Resolved** M03-T01 (calibration from real usage; test) |
| TD-02 | Test a real post-call budget overshoot (actual cost above the pre-call estimate stops the run before the next call) | **Resolved** M03-T01 (test) |
| TD-03 | Assert the `limit` trace event and summary entry for every limit branch (today asserted for the model-call cap and the run caps) | **Resolved** M03-T01 (test covers every branch) |
| TD-04 | Distinguish local Ollama from potentially paid Ollama Cloud. Today `ollama` is gated as unpaid and priced $0 by wildcard; no adapter exists yet, so no call is possible | **Resolved** M03-T01 (loopback-only host check, `-cloud`/`:cloud` models refused; tests) |
| TD-06 | Saved prediction rows (`RowStore`, `code/.work`) must be invalidated when the dataset, model, prompts, configuration or decision logic change (store a run fingerprint and reject mismatches) | **Resolved** in M02-T06 (ADR-014) |
| TD-05 | Review trace duplication (replayed calls repeat the full prompt) without dropping anything the official trace requirements need | M07-T01 (before the final run) |

## Blockers / pending decisions
| Item | Owner |
|---|---|
| Review of the pilot and demo before any 500-case run (18–38 h locally) | User |
| Evaluator design: no local model discriminates. Options: advisory-only (saves about 105 s/case), narrow checkable questions, or drop the revise loop | User → M03-T06 |
| Narrative/allocation consistency checks; block ranking by projected outcomes; test-deadline extraction | M03-T06 |
| OQ-4 audio (no local speech model) | M04-T03 |

## Next recommended action
1. User review of `docs/DEMO.md`, the pilot and the M03 tasks.
2. M03-T06: consistency checks between the rationale and the allocation, placeholder rejection, block projection, deadline extraction, evaluator redesign. Re-pilot on a fresh set of cases (not the tuned ones).
3. Describe all 74 media files (about 55 min), then the full 500-case run, only after approval.
4. M06 evaluation report, M07 packaging.
