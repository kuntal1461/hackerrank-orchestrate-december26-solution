# Agent Flow (proposed)

This is the per-request lifecycle. Tool names refer to `docs/TOOL_SPECIFICATION.md`.

## 1. Lifecycle

```mermaid
flowchart TD
  A[1 Parse request row] --> B[2 Load brief + case scopes]
  B --> C[3 Build CaseContext at as_of<br/>deliveries, latest snapshots, limits, tests, segments]
  C --> D[4 Compute metrics per ad×scope<br/>from counts; maturity status]
  D --> E{{5 LLM: interpret request → RequestDirectives}}
  E --> F{{6 LLM tool loop ≤ 8 turns}}
  F -->|inspect_creative / get_video_segments| F
  F -->|analyze_comparison| F
  F -->|what_if / stress_test| F
  F -->|plan_test_feasibility| F
  F --> G[7 allocate_budget deterministic]
  G --> H{{8 LLM: compose plan fields}}
  H --> I[9 validate_plan]
  I -->|errors & revisions < 2| H
  I -->|ok or budget exhausted| J[10 Serialize row + trace]
```

Steps 1–4 and 7, 9, 10 are deterministic. Steps 5, 6 and 8 use the LLM.

## 2. Stage details

| # | Stage | Input → Output | Notes |
|---|---|---|---|
| 1 | Parse | CSV row → `Request` (pydantic) | Numbers normalized (`180.0` → 180). Empty optional fields → `None` |
| 2 | Brief | `campaign_id` → brief markdown | Matched by the `Campaign ID` line, not the filename |
| 3 | Context | `AsOfView` | Excludes rows with `reported_on`/`effective_on`/`delivery_date` > `as_of`. Keeps pending rows with `settles_on` |
| 4 | Metrics | `MetricRow(ad, scope, spend, outcomes, primary, secondary, status, sources)` | Primary uses `success_event` only. Funnel/dashboard events stay context |
| 5 | Interpret | question + brief + compact context → `RequestDirectives` | See §3. Structured output; no numbers invented |
| 6 | Investigate | directives → tool calls → ledger entries | The model chooses tools. Each result is added to the ledger |
| 7 | Allocate | candidates + directives → `Allocation[]`, `unallocated`, decision log | Greedy by objective. Scope caps → ad limits → budget. Request rules applied |
| 8 | Compose | all tool results → `PlanDraft` | Writes `finding`, `decision_rule`, `proposed_change`, evidence `detail`, `rationale` |
| 9 | Validate | `PlanDraft` → `ValidationReport` | Contract + business rules + citation/temporal checks |
| 10 | Emit | → CSV row, `traces/<case_id>.jsonl` | Usage tallied per call |

## 3. `RequestDirectives` (LLM-produced, schema-validated)

```text
asks: {allocation: bool, creative_rec: none|keep|edit|new_brief, analyzed_comparison: bool,
       proposed_test: bool, peer_benchmark: bool, stress_test: [{kind, delta}], ranking_order: bool,
       per_100_metric, conversion_share, cushion, ...}
rules: {min_confirmed_outcomes?, indivisible_alternatives?, projection_formula?, reference_delivery_id?,
        excluded_scopes/ads?, test_price_per_arm?, one_time_fees?, result_date?, min_per_arm?, account_notes[]}
limit_interpretations: [{limit_id, binding: bool, why}]   # for ambiguous ad_limits.reason text
counting_rule_summary: text                               # restated qualifying outcome
```

Every directive must cite the question span or `limit_id` it came from. The validator rejects directives that have no source.

## 4. Decision policy (default; request rules override)

1. **Candidate** = (ad, scope) with scope in the case, `eligible = 1`, cap > 0, and a delivery history visible at cutoff.
2. **Fundable** = primary confirmed (outcome count non-null at the latest snapshot) **and** secondary confirmed with `meets_limit = true` **and** it passes the request's rules (e.g. minimum outcomes).
3. **Rank** by objective: `cost_per_outcome` ascending. `net_value` by net per dollar, descending (unless the request says total). `max_confirmed_outcomes` by confirmed outcomes, descending. Ties break by secondary margin, then larger sample, then lower `ad_id` (deterministic).
4. **Fill**: for each ranked candidate, `amount = min(scope_cap − allocated_in_scope, ad_limit, budget_left)`. Whole dollars. Skip if ≤ 0. Indivisible blocks: fund all or nothing.
5. **Unallocated** = budget − Σ amounts. The rationale explains what would release it (pending report settles, cap reopens, …).

Assumptions A-3…A-6 behind this policy are validated against the 37 samples in M02-T06 before the LLM is involved.

## 5. Handling difficult evidence

| Situation | Handling |
|---|---|
| **Pending outcome/secondary** (`count`/`numerator` NULL, `settles_on` set) | `status:"pending"`, `value:null`, `meets_limit:null`. Not fundable. Cite the pending report and its `settles_on`. If `settles_on` > decision deadline, say it cannot change today's booking (sample case_01) |
| **Later report exists after cutoff** | Invisible by construction. Never cited |
| **Conflicting snapshots** | Latest visible snapshot wins. A "signed review replacing cumulative snapshot" overrides earlier larger counts |
| **Partial windows / incomplete denominators** | `status:"partial_window"`. Not used for fund/no-fund unless the request says so |
| **Small samples** | Reported with counts. Wilson interval when the request asks about uncertainty. Not a silent veto unless the request sets a minimum |
| **Zero denominator / missing report** | `status:"unavailable"`, `meets_limit:null` |
| **Ineligible scope that performs best** | Cited as the reason it is excluded (sample case_02/case_15). Never funded |
| **Multiple ad-limit versions** | Directive interpretation + deterministic precedence (signed/latest effective ≤ as_of over provisional/superseded). Recorded in the trace |
| **Unavailable creative asset / decoder failure** | Fall back to copy + CTA. Mark the creative claim as copy-only. Never describe unseen visuals |
| **Correlation vs causation** | Creative tags correlating with performance → "worth testing", never "caused". Causal credit only from an analyzed comparison whose `varied` list isolates that element |
| **Multi-element A/B** | Credit the full ad. Propose an isolating follow-up (sample case_32) |
| **Non-poolable arm deliveries** (refill, outside roster, different scope) | Excluded from arm totals. Exclusion stated in `finding` |
| **Peer benchmarks** | Used only if goal, audience and window are comparable. Otherwise "ideas only", with the reason |

## 6. Completed vs proposed experiments

- **Analyzed**: a row exists in `ab_tests` with `reported_on ≤ as_of`. It reports recorded IDs, both arms' primary and secondary results, the limit check per arm, and whether it changes today's allocation.
- **Proposed**: designed by the agent. `comparison_id: null`. Arms, varied, held_fixed, decision_rule (primary improves **and** secondary within limit after both arms settle). Cost/timing feasibility computed by `plan_test_feasibility` when the request provides prices or dates. **Proposed tests never change today's allocation or `unallocated_budget_usd`.**

## 7. Error handling and bounds

| Failure | Behaviour |
|---|---|
| LLM transport error | SDK retries (2). Then the case is marked failed in the trace. The run continues. The evaluator reports it. **No fabricated row**: the run is re-executed after a fix |
| Invalid structured output | 1 repair prompt with validator messages. Then deterministic fallback text for narrative fields |
| Tool exception | Returned to the model as `is_error` with a message. It counts toward the turn cap |
| Validation errors after 2 revisions | Emit a plan whose allocations come from the deterministic allocator (always contract-valid). Flag in the trace |
| Cost guard exceeded | Stop the run before the next case. Report. Resume from the cache |

## 8. What is traced (per case JSONL)

`case_start` (request hash, model IDs, prompt versions) → `context_built` (counts, excluded post-cutoff rows) → `llm_call` (purpose, tokens in/out/cache, latency, model) → `tool_call` (name, args, result summary, source_ids) → `allocation` (decision log) → `validation` (errors/warnings) → `case_end` (row hash, status). These traces are shipped in `code.zip` and consumed by the evaluator.
