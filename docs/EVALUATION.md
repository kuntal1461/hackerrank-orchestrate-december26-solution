# Evaluation Methodology (proposed)

Official requirement: an evaluator that runs over the agent's full scored run and gives **one verdict per scored `case_id`** in `evaluation/evaluation.md`, covering **Evidence, Reasoning and Decision** (PS › evaluation.md). A usage report goes in `evaluation/usage_report.md`.

## 1. Data splits and label hygiene

| Set | Use | Labels? |
|---|---|---|
| **Dev samples** (~27 of 37) | Development regression, checker calibration, prompt iteration | Yes, **evaluator only** |
| **Held-out samples** (~10 of 37) | Touched only at checkpoints (end of M03, M04, M05 and before model selection). Never used for prompt or rule tuning | Yes, evaluator only |
| 500 scored (`marketing_requests.csv`) | Final run. Label-free evaluation (invariants + trace review) | No |
| **Synthetic regression cases** | Constructed edge conditions: post-cutoff rows, pending vs zero, signed replacement snapshots, ineligible best performer, zero/NULL caps, nested ad limits, indivisible blocks, non-poolable A/B arms, `>=` operators, multi-asset ads | Constructed (expected outcome derived from rules, not from samples) |

The split is fixed once, deterministically (sha256 of `case_id`, stratified so the held-out set includes cases with comparisons, creative asks and each objective), and recorded in `code/evaluation/splits.json` in M06-T02. Tuning only against the 37 samples is explicitly avoided.

**Two separate outputs.** (1) *Internal validation* (sample regression, held-out scores, synthetic suite) lives in `code/evaluation/reports/` and docs. (2) The *official evaluator output* is `evaluation/evaluation.md` (500 verdicts) and `evaluation/usage_report.md`, in the submission schema.

**Independence.** Numerical checks recompute values from raw dataset counts through their own read-only queries. They never reuse the agent's metric engine or its reported numbers. Evaluator code shares only the dataset reader with the agent.

Rules: the agent package never imports `sample_output.csv`. No case IDs or expected values are hardcoded. Prompts contain no sample answers (few-shot examples, if used, must be synthetic, not copied from `sample_output.csv`). This is enforced by a test that greps `code/agent` and `code/prompts` for sample-only IDs and values.

## 2. Check families

| Family | Checks (deterministic unless noted) | Maps to |
|---|---|---|
| **E1 Tool retrieval** | Trace shows brief + performance retrieval. Every scope of the case considered. Creative inspected when the directives asked for creative. Comparisons listed when the case has them | R-01, R-14 |
| **E2 Temporal validity** | No cited record dated > `as_of`. Pending rows reported as pending, never as confirmed. Latest valid snapshot used. Replaced reports not double-counted | R-02 |
| **E3 Numerical correctness** | Recompute every `decision_metrics_json` value from cited counts (±0.01). Comparison finding numbers match the arm readout. Feasibility arithmetic recomputed | R-03, R-13 |
| **E4 Eligibility** | Allocations only on eligible scopes of the case. Ad exists and belongs to the campaign | R-04 |
| **E5 Budget compliance** | Σ allocations + unallocated = budget. Scope caps, ad limits, indivisible rules | R-06, R-07 |
| **E6 Secondary compliance** | Each funded (ad, scope) has confirmed secondary with `meets_limit=true` under the request operator. `meets_limit` consistent with value | R-05, R-25 |
| **E7 Comparison validity** | Analyzed: recorded IDs, both arms, pooling exclusions respected, element credit only if isolated. Proposed: arms/varied/held_fixed/decision_rule present, references primary and secondary. Feasibility keys present iff prices/deadline given | R-09–R-13 |
| **E8 Creative grounding** | Each creative rec cites an existing `ad_*`/`video-segment_*`. Timestamps inside the video duration and segment bounds. Quoted copy lines exist verbatim in `ad_copy` | R-14–R-18 |
| **E9 Citation integrity** | Every `source_id` exists. Every referenced ID appears in `evidence_refs_json`. Every allocation has its scope + metric sources cited | R-03 |
| **E10 Output contract** | Full `OUTPUT_CONTRACT.md` §6 checklist at file level | R-20–R-23 |
| **E11 Reasoning quality** (optional LLM judge, approval needed) | Rationale consistent with the allocation. The request's specific questions answered. No causal over-claims. Peer use justified | R-08, R-10, R-17 |

## 3. Verdicts

Per case: `PASS` (no errors), `PASS_WITH_WARNINGS`, or `FAIL` (any error in E2, E4, E5, E6, E9, E10, or an E3 mismatch). Each verdict lists the failed check IDs, a one-line reason and the trace steps involved (tool call indices), as SUB › Code ZIP requires ("verdict … with its reason and relevant steps").

`evaluation.md` layout: run metadata (commit, model, run ID, date) → summary table by family → **one section/row per scored case_id (500)** → appendix of recurring failure patterns.

## 4. Sample regression (development)

For each of the 37 samples, compare agent output vs worked plan:

- Allocation set match (ad, scope) and amount match. Unallocated exact match.
- Decision-metric values for shared (ad, scope) pairs.
- Presence/type of creative recs and comparisons (analyzed vs proposed). Feasibility booleans.
- Evidence recall: share of the sample's `source_id`s that the agent cited.
- Rationale: optional LLM-judge similarity (not a gate).

Report as a dashboard table plus per-case diffs. Targets proposed for "done" in M06: 100% contract validity, ≥ 90% allocation exact-match, 100% budget/eligibility/secondary compliance.

## 5. Regression tests

- `pytest` unit tests per engine (temporal filter, snapshot resolution, metrics, constraint resolver, allocator, feasibility, serializer).
- Golden tests: deterministic pipeline (no LLM) on samples → expected allocations derived from `sample_output.csv` (evaluator-side fixtures only).
- Replay tests: recorded LLM responses (cache) make orchestrator tests deterministic and free.
- Contract test on the produced `output.csv`.

## 6. Usage report

Generated from traces of the **final full run that produced the submitted `output.csv`**: providers, model names, number of calls, input/output (and cache) tokens per model and overall, total tokens, average per request (÷ 500), estimated cost total and per request, with the pricing table and date used. Cached replays are reported separately (0 cost) so the numbers reflect that run honestly.
