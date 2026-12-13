# M02-T06 Thin end-to-end offline pipeline with a conservative baseline allocator

**Status:** DONE (approved by the user 2026-12-12)

## Objective
The first complete executable pipeline. It covers request loading → per-case evidence at `as_of` → authoritative report resolution → metrics → a **conservative deterministic baseline allocation** → evidence references → contract and constraint validation → runtime traces → resumable row store → CSV, for all 500 scored requests, offline. The baseline is an **experimental deterministic benchmark, not the AI agent**. It measures what rules alone can and cannot do; the model-driven steps (M02-T03, M03) replace its decisions.

## Requirement references
R-06, R-07, R-08, R-20–R-26, ADR-001, ADR-008, ADR-013, TD-06, DATASET_ANALYSIS §8, REQUIREMENTS OQ-3/OQ-6.

## Dataset facts behind the safeguards (executed queries, 2026-12-12)
- Ad-limit `reason` text (214 patterns) falls into generic kinds:
  - current approved caps (clearances, ceilings);
  - provisional or earlier versions superseded by a signed one;
  - future windows ("next release", "not approved for the current booking");
  - conditional terms (indivisible "no partial placement" bookings, finance terms changing outcome value, creative restrictions, per-arm test pricing, backup capacity);
  - unit capacities (`remaining_capacity`).
- Question sentences with rule words (36 patterns) are:
  - counting definitions ("Count … only if …"), already embodied in `success_event`;
  - test-design requests ("Recommend … test", "requires $N per arm");
  - **binding allocation rules** ("Require at least N confirmed outcomes before funding an unproven option", "Spend only if both safety checks pass", "can reserve only one", "must be at least N%").

## Scope
- `agent/optimize/constraints.py`: a versioned *semantic* vocabulary (not case lookups).
  - `classify_limit_reason` sorts each reason into `cap`, `provisional`, `future`, `conditional` or `unresolved` (anything not positively recognised).
  - `resolve_caps(view)` gives per (scope, ad) `none` / `cap` / `unresolved` and per scope `cap` / `closed` / `missing`.
  - `detect_question_rules` sorts sentences into counting, test design, binding or informational.
- `agent/optimize/baseline.py`: candidate gating, ranking by objective, nested greedy fill in whole dollars, case-level abstention, a decision log with an exclusion reason per (ad, scope).
  - A placement is funded only if **all** of these hold:
    - the scope is eligible;
    - the ad is in the case catalogue;
    - the primary metric is confirmed and useful (CPO defined, net value > 0, outcomes > 0);
    - the secondary metric is confirmed with `meets_limit = true`;
    - it is not pooled and needs no review;
    - the scope cap is stated and > 0;
    - the ad cap is not unresolved;
    - a unit capacity (`remaining_capacity`) can be converted to dollars at the confirmed cost per outcome (0 units = closed);
    - no binding question rule is unresolved.
  - Shared scope caps are respected and the rest stays unallocated.
- `agent/validate/allocation.py`: independent constraint check of a row against the view (eligible case scope, campaign ad, whole positive dollars, scope cap, ad cap, no funding where caps are unresolved or missing, budget).
- `agent/pipeline.py`: batch run in request-file order, with tracing (`case_start`, `context_built`, `tool_call`, `llm_call` (mock), `allocation`, `validation`, `case_end`).
  - **Mock model step** (`bind_constraints`, `code/prompts/bind_constraints.v0.md`) goes through the `ModelGateway`. Mock replies yield no directives, so binding rules stay unresolved.
  - Resume from `RowStore`. Output to `code/.work/offline/` (rows, traces, manifest, `output.csv`). The repo-root `output.csv` is refused.
- **TD-06**: the run fingerprint covers the agent-visible dataset bytes, provider/model per role, prompt files, decision-relevant configuration, decision-logic source, output schema and execution mode. Stored rows with another fingerprint are redone. Offline rows carry their mode and can never be assembled as agent predictions.
- ADR-013 follow-up:
  - the phrase table is generalised to semantic categories;
  - unknown risk wording sets `needs_review`, and the baseline never funds it;
  - novel-phrasing tests are added.
- `main.py --mode offline-baseline [--max-cases N] [--no-resume]`. The default mode (AI agent) is still not implemented and writes nothing.
- `evaluation/baseline_vs_samples.py` (evaluation side): the pipeline runs on the 37 samples, and its allocations and unallocated amounts are compared with the official plans, with a diagnosed cause per case.

## Out of scope
LLM interpretation of rules and limits (M02-T03, M03). Comparisons and creative recommendations (left empty by the baseline). A/B pooling validity (M02-T05).

## Acceptance criteria
- [x] Full offline run on 500 scored requests: 500 unique IDs, contract-valid file, no missing or duplicate cases, Σ allocations + unallocated = budget.
- [x] Constraint check passes for every row: eligibility, caps, shared scope caps, unresolved limits, binding rules, campaign ads.
- [x] Every evidence reference is a dataset ID visible at `as_of`. Every case trace has `case_start` … `case_end`.
- [x] Resume: an interrupted run continues without redoing stored cases. A configuration change (or mode/prompt/code change) invalidates stored rows.
- [x] The repo-root `output.csv` is never written in offline mode. Offline rows are labelled and isolated.
- [x] Baseline vs samples report produced on the evaluation side with per-case causes. The production pipeline never reads labels.
- [x] Unit tests for every safeguard. Full suite passes. $0 spend (mock only).

## Validation results
All commands executed 2026-12-12 (UTC). Model API spend: $0 (mock provider only).

| Check | Command | Result |
|---|---|---|
| Unit + integration tests | `cd code && python3 -m pytest -p no:asyncio -o addopts=""` | **157 passed** (113 earlier + 35 `test_baseline.py` + 9 `test_pipeline.py`) |
| Fresh venv | `<scratch venv>/bin/python -m pytest -o addopts=""` | **157 passed** |
| Full offline run | `python3 code/main.py --mode offline-baseline` | 500 processed, failed `{}`, `contract_ok: true`, `code/.work/offline/output.csv` |
| Independent checks | `cd code && python3 -m evaluation.offline_check` | 500 records, 500 unique; `constraint_issues: []`, `evidence_issues: []`, `trace_gaps: []`; 313 cases funded; $40,346 of $70,136 allocated; model cost $0.0 |
| Interrupt + config change | `ORCH_LIMITS_MAX_REVISIONS=3 python3 code/main.py --mode offline-baseline --max-cases 50` | new fingerprint `5e7c68e2…`; 50 processed, 0 resumed, `interrupted: true`, no CSV |
| Resume | same env, full run | 450 processed, **50 resumed**, `contract_ok: true` |
| Invalidation back to default | `python3 code/main.py --mode offline-baseline` | fingerprint `c8b7d74d…`; **500 recomputed, 0 resumed** |
| Unchanged rerun | same | 0 processed, 500 resumed |
| Decision-logic change | after the constraints-v2/baseline-v2 edit | 500 recomputed, 0 resumed |
| Submission file untouched | `ls output.csv` (repo root) | does not exist |
| Samples (evaluation side) | `cd code && python3 -m evaluation.baseline_vs_samples` | allocations + unallocated: **36 exact, 1 miss** (case_33, conservative abstention); before v2: 32 exact / 1 partial / 4 miss |

Unallocated reasons across 500 scored cases: budget fully placed 235; no eligible placement with confirmed results, met limit and a stated, resolved cap 102; binding request rule needs the agent 85; no other placement qualified 78.

**Overfitting note.** The v2 vocabulary changes (unit capacity as its own constraint, "up to $N" / "$N of additional spend" / "can support" as caps, "draft/sketch/plan … test" and "per-arm" as test design) were found by looking at sample misses. They are generic phrasings, but on the 500 scored cases they changed **no** allocation (313 funded and $40,346 before and after). The 36/37 sample match therefore says little about the scored set; it is not evidence of generalisation.
