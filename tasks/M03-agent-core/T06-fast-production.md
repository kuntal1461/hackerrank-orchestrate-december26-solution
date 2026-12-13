# M03-T06 Fast production mode, pilot fixes and independent evaluator

Status: REVIEW (approved 2026-12-13: "Final Production Strategy — Deadline-Critical", Option 2)

## Objective
Produce all 500 genuine plans before the 18:00 IST deadline (target run 4–5 h) without reducing the LLM to a
formatter. Fix the four pilot gaps, replace the broad LLM evaluator with independent Python checks, and run the
model only where interpretation is needed.

## Scope
1. Pilot fixes (general, no case IDs):
   - indivisible blocks / placement-count limits: choose the plan with the most projected qualifying outcomes
     (net value for `net_value`), not the first by historical rate (`optimize/executor.py`);
   - rationale composed by code from the executed plan, so it cannot contradict the allocation;
   - no placeholders: decision rules are composed by code from computed values; a placeholder check fails the case;
   - proposed-test timing: the request's decision deadline is read by the model, validated against the question
     text, and `fits_deadline` is computed by code.
2. Independent evaluator (`validate/independent_eval.py`): budget, eligibility, metrics recomputation, limits,
   evidence refs and cutoff, projected outcomes, A/B numbers, test affordability/timing, recommendation and
   allocation consistency, missing values and placeholders. Semantic/visual claims are reported `uncertain`.
   One verdict with reasons per scored case. The LLM evaluator stays as an optional experimental phase.
3. Fast production phase `fast` (`agent/fast_pipeline.py`):
   - micro-binder (mistral) only where binding text or unreadable limits exist;
   - one short judgement call (mistral) where the request needs interpretation: completed A/B tests needing
     review, test design, creative change, decision deadline;
   - creative descriptions (qwen3-vl) only for media of cases that need judgement; caches reused;
   - code composes the narrative from verified decisions; one final row per case, checkpointed.
4. Fresh-case pilot (cases not used for tuning), measured estimate, then the full run if it fits (approved).

## Acceptance criteria
- [x] Regression tests for block ranking, placeholders, deadline, rationale consistency, evaluator checks.
- [x] `pytest` green.
- [x] Fresh pilot: every row contract-valid; evaluator has no `fail`; measured estimate ≤ 5 h.
- [x] Full run: 500 rows, contract-valid `output.csv`, 500 verdicts, traces and usage.

## Validation results
- `cd code && python3 -m pytest -q -o addopts=""` → **217 passed** (208 earlier + 9 in `tests/test_fast_pipeline.py`).
- Block ranking on the 10 tuned pilot drafts (stored directive sets, no model): only case_54 changes,
  ad_42 $71 (about 7 projected orders) → ad_41 $150 (about 11). The other 9 allocations are unchanged.
- Throughput check: 1/2/3 concurrent mistral requests gave 9.1/8.4/9.1 tok/s total, so the run stays serial.
- Fresh pilot (12 cases drawn with seed 20261213 from scored cases not used for tuning: case_237, case_555,
  case_416, case_519, case_385, case_366, case_209, case_571, case_124, case_195, case_454, case_480):
  - pass 1 (run 20261213T054630Z): creative 13/13 media described in 678 s. On case_237 the judgement prompt was
    1,693 tokens (38 s) and its creative change copied the existing on-screen text. The run was stopped and fixed:
    judgement context trimmed, a check added that rejects a "change" restating existing copy, and the rule names
    corrected in the rationale.
  - pass 2 (run 20261213T060031Z, `--phases fast`): **12/12 final rows contract-valid, 0 failed; verdicts
    pass 3, pass_with_uncertainty 9, fail 0**. 11/12 cases used the model. 303.6 s in total.
    Live calls: judge_case 7 (243 s, mean 35 s), classify 4, bind_sentence 5, read_limit 4 (8 binder calls
    replayed from the pass-1 cache).
- Estimate for 500 cases: about 299 judgement calls × 35 s ≈ 2.9 h, binder for about 169 cases ≈ 0.7 h, 41
  remaining media ≈ 0.6 h → **about 4.1 h**, within the 4–5 h target. The full run was started at 06:06 UTC
  (11:36 IST) under the approval in the task request.
- Full run (`python3 code/main.py --config code/config/ollama.toml --write-submission`, 06:05–09:59 UTC):
  - creative: 74 files, 71 described, 3 failed (looping output truncated, e.g. grocery-feeding-a-household.mp4;
    those ads count as not inspected), 1,717 s;
  - fast: 500/500 final rows, 0 failed, 12,332.7 s (205.5 min). 400 cases used the model (binder 169,
    judgement 299). Verdicts: pass 208, pass_with_uncertainty 276, fail 4 (12 pilot rows were reused under the
    same fingerprint). Contract OK; `output.csv` written.
  - The 4 failures (case_126, case_228: "[URL]"; case_333: "<b>"; case_377: "[FUNKY MUSIC]") were all
    model-written text that the placeholder check caught. Fix: `_without_placeholders` drops such items (test
    `test_model_text_with_a_placeholder_is_dropped_not_shipped`).
- Regeneration (`--phases fast --write-submission`, run 20261213T100149Z-fast): 964/964 calls replayed from the
  cache, 0 live, 4.7 s. Diff against the backup (`code/.work/backup-run-20261213T060545Z/`): allocations
  identical in all 500 rows; only the 4 cases above changed. **Final: pass 213, pass_with_uncertainty 287,
  fail 0; `python3 -m agent.validate.contract output.csv` → 500 records, 0 issues.**
- Usage (live): 968 calls, 719,829 input / 83,151 output tokens, 236.1 model-minutes, $0.
- `pytest`: 218 passed. Extracted `code.zip`: dry run OK, 217 passed, 1 skipped; secret scan clean.
