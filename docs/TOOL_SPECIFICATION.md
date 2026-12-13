# Tool Specification (proposed)

These tools are exposed to the LLM in the investigate stage (`AGENT_FLOW.md` §2). Every tool:

- is **bound to the current case and `as_of`** by the orchestrator. The model cannot pass another case ID or cutoff.
- returns `{"data": …, "source_ids": [...], "warnings": [...]}`. `source_ids` are registered in the evidence ledger.
- is deterministic, except `inspect_creative`, which uses a cached vision description.
- returns errors as `{"error": code, "message": …}` (sent as `is_error` tool results).

Input schemas are JSON Schema with `additionalProperties: false`. They are summarized here.

| # | Tool | Purpose | Input | Output (data) | Evidence | Validation / failure |
|---|---|---|---|---|---|---|
| 1 | `get_case_overview` | Request fields, brief text, scopes (eligibility, caps), ads with copy/CTA/media kind, delivery list | `{}` | request, brief, scopes[], ads[], deliveries[] | `case_*`, `scope_*`, `ad_*`, `delivery_*` | Always available. Preloaded in context to save a turn |
| 2 | `get_performance` | Per (ad, scope) metrics at cutoff from counts | `{ad_ids?: [], scope_ids?: [], include_ineligible?: bool}` | rows: spend, outcomes, funnel counts, primary{value,status}, secondary{num,den,value,status,meets_limit,settles_on} | `delivery_*`, `outcome-report_*`, `secondary-report_*` | Unknown IDs → `UNKNOWN_ID`. Only the case's own scopes |
| 3 | `get_report_history` | All snapshots ≤ cutoff for one delivery (shows replacement/pending) | `{delivery_id}` | snapshots[] with measurement_definition | report IDs | Delivery not in case → `NOT_IN_CASE` |
| 4 | `get_limits` | Scope caps + ad-limit versions visible at cutoff with `reason` text | `{scope_id?}` | scopes[], ad_limits[] (with effective/reported dates) | `scope_*`, `ad-limit_*` | Post-cutoff versions never returned (count reported in warnings) |
| 5 | `compute_metric` | Exact arithmetic over chosen deliveries (pooling, per-$100, conversion share, cushion, net value) | `{metric, delivery_ids[], params?}` | value, numerator, denominator, formula | input deliveries' report IDs | Mixed scopes/ads are allowed but warned. Pending inputs → `status: pending` |
| 6 | `stress_test` | Rate after ±k events with the denominator fixed, or a reversed outcome | `{delivery_ids[], kind: secondary_add\|outcome_remove, k}` | before/after values, meets_limit | report IDs | k ≥ 1 |
| 7 | `analyze_comparison` | Completed A/B readout at cutoff | `{comparison_id}` | arms[]: deliveries, poolable flags + reasons, spend, outcomes, primary, secondary, pending flags; changed_element, held_fixed, isolates_single_element (heuristic + text) | `ab-test_*`, arm report IDs | Not visible at cutoff → `NOT_VISIBLE` |
| 8 | `list_comparisons` | Comparisons touching the case's deliveries or campaign | `{}` | ids, arms, changed_element summary, reported_on | `ab-test_*` | n/a |
| 9 | `get_video_segments` | Segment engagement for a delivery | `{delivery_id}` | segments[]: start/end ms + `mm:ss.s`, playbacks, retention, CTA per 100 starts | `video-segment_*` | No segments → empty + warning |
| 10 | `inspect_creative` | Description of an ad's copy, image(s) or video keyframes. Optional time window | `{ad_id, window_ms?: [start,end], focus?: text}` | copy lines, CTA, frames[{t, description}], detected elements (people, product, offer text, CTA visuals) | `ad_*` (+ `video-segment_*` if a window is aligned) | Missing/undecodable media → copy-only + `MEDIA_UNAVAILABLE` warning |
| 11 | `get_peer_benchmarks` | Peer ads for the campaign with comparability facts | `{}` | peers[]: brand, copy, event, window, audience, metrics, comparability flags | peer `ad_*`, `delivery_*`, report IDs | Comparable flag false → model must not benchmark |
| 12 | `plan_test_feasibility` | Cost and timing of a proposed test | `{per_arm_cost, arms:2, one_time_fees, rollout_total, budget, min_per_arm?, daily_assign?, review_days?, start_date?, result_date?}` | estimated_cost_usd, available_for_test_usd, fits_budget, shortfall, settle_date, fits_deadline? | the `ad-limit_*`/`case_*` carrying the prices | Missing price → `NO_PRICE` (feasibility fields omitted) |
| 13 | `allocate_budget` | Deterministic allocation under constraints + directives | `{directives}` (RequestDirectives subset) | allocations[], unallocated, decision_log[], excluded[{ad,scope,reason}] | `scope_*`, `ad-limit_*`, metric sources | Always contract-valid. Rules lacking a source are rejected |
| 14 | `validate_plan` | Run the validator on a draft | `{plan}` | errors[], warnings[] | n/a | Used by the orchestrator. Also available to the model for self-check |

## Notes

- **Not exposed**: raw SQL, file-system access, `sample_output.csv`, any evaluator code. This keeps evaluation labels out of reach (DATASET §13.5).
- **Preloading**: tools 1, 2 (eligible + ineligible), 4 and 8 are rendered into the initial context because almost every case needs them. That saves 3–4 round trips.
- **Units**: money in USD with 2 dp. Rates in percent with 2 dp. Timestamps as `mm:ss` or `mm:ss.s` plus the raw ms bounds.
