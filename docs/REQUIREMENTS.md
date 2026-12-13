# Requirements Analysis

The source of truth is the official repo docs at HEAD `44cc3a7`. Abbreviations used for sources: **PS** = `problem_statement.md`, **RM** = `README.md`, **AG** = `AGENTS.md`, **SUB** = `SUBMISSION.md`, **ATI** = `agent_trace_instructions.md`, **OJ** = `dataset/output_json.md`. If this document ever disagrees with those files, the official files win.

## 1. Objective

Build an **agent** that, for each of 500 scored marketing requests, recommends which ads to fund, in which scopes, and how much, using evidence available at `as_of`. It explains the plan against the client's primary objective and secondary limit, adds creative recommendations and A/B findings or proposals where relevant, and leaves unsupported money unallocated. Also build an **evaluator** that reviews the agent's full scored run (PS › What You Need to Build).

## 2. Mandatory requirements

### 2.1 Agent behaviour

| ID | Requirement | Source | Acceptance criterion |
|---|---|---|---|
| R-01 | Tools to retrieve the client brief, query performance, and inspect creative details | PS › What You Need to Build | Trace shows tool calls for brief, performance and (when relevant) creative |
| R-02 | Use `as_of` as the cutoff for historical evidence | AG › Checks; PS › When to use an A/B comparison | No cited record has `reported_on`/`effective_on`/`delivery_date` > `as_of` |
| R-03 | Cite the records behind each claim | AG › Checks; PS › Required Output | Every metric, limit and claim has a resolvable `source_id` in `evidence_refs_json` |
| R-04 | Check eligible markets, audiences, channels (placements) | AG › Checks; PS › Files Provided | No allocation to a scope with `eligible = 0` or outside the case |
| R-05 | Respect the primary metric (objective) and the secondary limit with its operator | AG › Checks; PS intro | Funded rows have a confirmed secondary that meets the limit |
| R-06 | Reconcile to remaining budget: Σ allocations + unallocated = `budget_usd` | AG › Checks; RM › Evaluation | Exact equality (2-dp tolerance) |
| R-07 | Respect scope caps and ad-specific spend/fulfilment limits | PS › Files Provided (`case_scopes`, `ad_limits`) | Per-(scope) and per-(scope, ad) sums ≤ applicable caps |
| R-08 | Leave unsupported spending unallocated and explain what would change the plan | PS intro | Unfundable remainder stays in `unallocated_budget_usd`; rationale states the trigger |
| R-09 | Use completed A/B comparisons available by the cutoff: both arms, what changed, how both metrics moved, whether it changes the recommendation | PS › When to use an A/B comparison | `status:"analyzed"` entry with recorded IDs and per-arm primary/secondary |
| R-10 | Credit a specific element only when the comparison isolates it; otherwise compare full ads | PS › When to use an A/B comparison | Finding text respects `varied` set |
| R-11 | Language comparisons check both ad copy language and audience language setting | PS › When to use an A/B comparison | Language claims cite both `ads.ad_copy` and `case_scopes.language` |
| R-12 | Propose a future A/B test when more evidence would change the decision: what to compare, what is held fixed, the decision rule on primary and secondary | PS; OJ › comparisons_json | `status:"proposed"`, `comparison_id: null`, `arms`, `varied`, `held_fixed`, `decision_rule` |
| R-13 | Test cost = both arms + one-time fees, compared to the budget left after the recommended rollout. Include delivery + reporting time when a result date is given. The estimate lives in the comparison, and `unallocated_budget_usd` comes from rollout allocations only | PS › When to use an A/B comparison; OJ | `estimated_cost_usd`, `available_for_test_usd`, `fits_budget` (+ `fits_deadline` only if a deadline is given) |
| R-14 | Inspect copy/image/video when a creative detail could change the recommendation. Cite exact timestamp, image detail or line of copy | PS › Match the creative…; How to use creatives… | `reference` populated + `source_id` cited |
| R-15 | Video timestamps measured from the start of the linked original video. Include window bounds when the request depends on which portion played | PS › How to use creatives… | Timestamps match `video_segment_metrics` ms bounds |
| R-16 | Segment engagement informs what to test. Qualifying outcomes decide funding | PS › How to use creatives… | No funding decision justified by segment engagement alone |
| R-17 | Peer ads used as a benchmark only when goal, audience and measurement window are comparable | PS › How to use creatives… | Peer use is justified, or explicitly declined |
| R-18 | When a new creative is requested, give a usable brief: scene, headline/copy, CTA, with cited inspirations | PS › How to use creatives… | Creative rec with `ad_variant_id: null` and the brief fields |
| R-19 | Follow the request's own counting rule for the qualifying outcome (stated in `question` + `success_event`) | PS › What you can compare; sample cases | The metric uses the `success_event` outcome, never a funnel/dashboard proxy |

### 2.2 Output contract (see `docs/OUTPUT_CONTRACT.md`)

| ID | Requirement | Source |
|---|---|---|
| R-20 | `output.csv` at repo root, header exactly `case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale` | RM › Output; PS › Required Output |
| R-21 | Exactly 500 data rows, one per scored `case_id`, all IDs matched | RM › Output; SUB › Output CSV |
| R-22 | Each `_json` cell is an array of objects. `[]` when empty. `null` for pending/undefined. `0` for a measured zero | RM; OJ; SUB |
| R-23 | UTF-8, LF line endings, compact single-line JSON | SUB › Output CSV |
| R-24 | Generated by running the solution. **No hand edits, row patches, gap-filling or post-processing to force a match** | SUB › Output CSV; AG › Start here |
| R-25 | Decision-metric statuses limited to `confirmed`, `pending`, `unavailable`, `partial_window`, `projected`. The secondary carries `operator`, `limit`, `meets_limit` true/false/null | OJ › decision_metrics_json |
| R-26 | Add forecasts, uncertainty bounds or test-feasibility fields when the request calls for them | PS › Required Output |

### 2.3 Evaluator and reporting

| ID | Requirement | Source |
|---|---|---|
| R-30 | Build and run an evaluator on the agent's full scored run: evidence retrieval, reasoning, decision | PS › evaluation.md; RM › Evaluation |
| R-31 | `evaluation/evaluation.md` inside `code.zip`: **one verdict per scored `case_id`** with reason and relevant steps | PS; SUB › Code ZIP |
| R-32 | `evaluation/usage_report.md`: providers, model names, number of calls, input/output tokens, totals, average per request, estimated total and per-request cost, per-model breakdowns. Taken from the final full run that produced the submitted CSV | PS › Token Usage and Cost Analysis |
| R-33 | Scored agent traces included in `code.zip` | RM › Packaging; SUB › Code ZIP |
| R-34 | Use sample requests and worked plans to develop the checks | PS › evaluation.md |

### 2.4 Process, packaging, transcript

| ID | Requirement | Source |
|---|---|---|
| R-40 | Implementation lives in `code/`. Keep `dataset/` intact | AG › Start here |
| R-41 | Append-only `log.txt` beside `AGENTS.md`: session-start entry + one entry per user turn with `User Prompt`, `Agent Response Summary`, `Actions`, `Context`. UTF-8, LF. Redactions labelled. No secrets | AG › Development transcript |
| R-42 | Keep log, staged traces and generated submission files out of version control | AG › Submission |
| R-43 | `code.zip`: runnable agent, evaluator, tools, prompts, dependency manifests, config templates, solution README, scored traces, both reports. No `.git`, venvs, caches, dataset, generated submissions, secrets. No nested archives | SUB › Code ZIP; RM |
| R-44 | Solution README: setup, **one command** to reproduce `output.csv`, how comparisons are used, how the evaluator reviews decisions, model costs, nondeterminism | SUB › Code ZIP; RM |
| R-45 | `chat_transcript.zip` containing `log.txt` and `agent-trace.zip` at its root | SUB; ATI |
| R-46 | No API keys or credentials in any submission file | PS; SUB |
| R-47 | Submission via manual upload or MCP-assisted upload. Give deadlines with timezone only from the official source | AG › Submission |

## 3. Non-functional requirements

| ID | Requirement | Source / rationale |
|---|---|---|
| N-01 | Reproducibility: one documented command, nondeterminism disclosed | SUB |
| N-02 | Cost and token efficiency (batching, caching) is encouraged | PS (last paragraph) |
| N-03 | Deterministic verification is encouraged | PS (last paragraph) |
| N-04 | Robustness: one failing case must not abort the batch. Failures surface in the evaluator, never as fabricated rows | derived from R-21 + R-24 |
| N-05 | Traceability: per-case trace of tool calls, evidence, validation and usage | R-30, R-33 |

## 4. Optional enhancements (encouraged but not required)

- Forecasts and uncertainty bounds (e.g. projected outcomes, Wilson intervals on secondary rates) when a request calls for them (PS › Required Output).
- Evidence-retrieval, multimodal-interpretation and plan-generation improvements (PS last paragraph).
- LLM-as-judge layer inside the evaluator, in addition to deterministic checks.
- MCP-assisted submission (AG › Submission).

## 5. Proposed architectural decisions (ours, not official)

See `docs/DECISIONS.md` (ADR-001…012, each individually traceable).

## 6. Assumptions (to be validated in M02 against the 37 samples)

| ID | Assumption | Evidence so far |
|---|---|---|
| A-1 | Latest snapshot with `reported_on <= as_of` wins per (delivery, event/metric), including lower "signed replacement" counts | Schema UNIQUE + DATASET §7 |
| A-2 | A pending secondary (`numerator NULL`) makes a candidate unfundable today | Samples case_01, case_13, case_19, case_24 |
| A-3 | Scope `max_spend_usd` caps the total allocation in the scope. Ad limits cap the (scope, ad) pair within it | Samples case_16, case_26 |
| A-4 | Allocation = greedy fill by the objective's efficiency ranking among fundable candidates | All 37 samples consistent so far (unverified programmatically) |
| A-5 | Allocations are whole dollars | All sample values integral |
| A-6 | `net_value` uses `outcome_value_usd − incentive_cost_usd` per outcome, minus spend. Ranking is per dollar | Sample case_12; scored case_245 text |
| A-7 | Statuses `partial_window` / `projected` apply to incomplete-window denominators and projections the request asks for | OJ + measurement definitions |
| A-8 | Request-text rules (minimum outcomes, projection formulas, indivisible blocks, account notes) override default heuristics | Scored question survey (DATASET §8) |

## 7. Open questions

Each open question is resolved **through evidence** in its owning task. Where evidence is insufficient, the ambiguity is documented and the agent **abstains** (the money stays unallocated, with the reason given) rather than inventing a value.

| ID | Question | Owner | Investigation plan (no default assumption) |
|---|---|---|---|
| OQ-1 | Scoring rubric and weights not published (RM › Evaluation is qualitative) | M06 | Optimize all listed facets. Held-out sample regression as proxy |
| OQ-2 | Several visible ad-limit versions: which binds? | M02-T03 | Examine timestamp ordering, replacement semantics, explicit supersession language in `reason` and sample evidence. **The latest timestamp is not assumed to win.** The LLM binds the prose and the trace records the choice |
| OQ-3 | `max_spend_usd IS NULL` on 80 eligible scopes | M02-T03 | Distinguish explicitly unlimited vs unknown vs missing record (scope text, limits, brief, samples). No invented cap, no assumed unlimited. Abstain if unresolved |
| OQ-4 | Does video audio matter? | M04-T03 | Extract and inspect audio for cases whose decisions depend on creative. Mandatory transcription only if audio carries claims, offer conditions or CTAs that change decisions |
| OQ-5 | LLM provider/model and spend | M03-T07 | ADR-004 checklist. **Approved spend currently $0** |
| OQ-6 | `remaining_capacity` (fulfilment units) → dollars; tie-breaking | M02-T03 / M05-T01 | Use official metric definitions and performance evidence only. No conversion when the information is insufficient (abstain) |
| OQ-7 | Verified December challenge URL/deadline | M07 | Official page/MCP at submission time only (AG) |
