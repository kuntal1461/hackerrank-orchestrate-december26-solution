# M03-T04 Minimal local agent pipeline, model benchmark and pilot

**Status:** REVIEW (approved 2026-12-12)

## Objective
Genuine end-to-end AI predictions with local models. The LLM:
- interprets the request and classifies its sentences;
- binds free-text constraints (existing binder, ADR-015);
- selects evidence;
- judges comparisons, interprets creative findings, recommends, proposes experiments and explains unspent money.

Code validates every decision and enforces the money and constraint rules. Allocations always come from the executor.

## Scope
- `agent/agent_pipeline.py` (`--mode agent`) runs in phases, to avoid swapping models:
  1. creative descriptions (M04, cached);
  2. **decide** (agent model): bind, then execute, then compose. Compose returns structured JSON (rationale, analyzed and proposed comparisons, creative recommendations, evidence refs and why money stays unallocated), which is validated: evidence IDs against the ledger, comparisons against the A/B readouts with the plan checks, and proposed-test numbers computed by code from validated quotes. At most one correction attempt per call, on schema failure;
  3. **evaluate** (evaluator model): a semantic review of every draft against the context, giving pass or issues;
  4. **revise**: drafts with issues are revised at most once by the agent model, then re-checked.
- The final row is stored only after evaluation. The run is resumable through the fingerprint (ADR-014), with single-case (`--case`) and batch runs, traces and per-model usage.
- `evaluation/model_bench.py`: for each candidate model, a fixed probe set (structured binding on real limit and question texts with known grounded answers; native tool-call probe; JSON success; speed, load time, memory via `ollama ps`).
- A pilot on about 10 representative scored cases: plain allocation, ambiguous text, pending outcomes, unit capacity, an indivisible block, A/B, image, video and evaluation. It is benchmarked against the frozen baseline.

## Out of scope
The full 500-case run (after pilot review). Paid providers.

## Acceptance criteria
- [ ] Model benchmark measured on the installed models, with a selection justified by the numbers.
- [ ] Pilot: every row is contract-valid with 0 independent-check violations, every row is evaluated, and traces show real tokens and timings.
- [ ] Measured per-case time with an extrapolated 500-case duration; a benchmark comparison with the baseline.

## Validation results
- **Model bench** (micro-binder, 4 probe cases / 8 checks): mistral 8/8 (129 s), llama3.1:8b 8/8 (141 s), qwen3-vl 5/8 (77 s), qwen3:4b 5/8 (93 s); single-call binder 0–3/8. Roles: agent mistral, evaluator llama3.1:8b, creative qwen3-vl (`code/config/ollama.toml`).
- **10-case pilot pass 2** (`20261212T222236Z`): 10/10 final contract-valid rows, independent re-check 0 issues, 1,668 s wall. Pass 1 exposed 3 code bugs (fixed, tests added; see M03-T05).
- Mean per case: 6.6 calls; 8,363 / 1,412 tokens; decide 127 s, evaluate 44 s, revise 105 s. Estimated full run 18–38 h depending on the phases (docs/DEMO.md §5).
- **Open:** the evaluator does not discriminate (llama 10/10 revise, qwen3:4b 10/10 pass). Narrative/allocation inconsistencies. → M03-T06.
