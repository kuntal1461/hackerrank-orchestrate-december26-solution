# M02-T01 Metric engine

**Status:** DONE (2026-12-12, together with M02-T02)

## Objective
Deterministic metrics recomputed from counts (never from stored rates), with status, unit, inputs and source IDs, per delivery and per (ad, scope), for every objective and secondary metric.

## Requirement references
R-05, R-19, R-25, DATASET_ANALYSIS §6, `dataset/output_json.md`.

## Scope
- `agent/metrics/engine.py`: pure functions: `cost_per_outcome = Σspend/Σoutcomes`, `net_value = outcomes × (value − incentive) − spend`, `max_confirmed_outcomes`, outcomes per $100, net per dollar, `rate_pct = 100 × Σnum/Σden`, limit check per operator, cushion in percentage points, stress test `(num + k)/den`, share/CTR, Wilson interval. Status combination for pooled values: `unavailable` > `pending` > `partial_window` > `confirmed`.
  - Zero outcomes make CPO `unavailable` (zero denominator); a measured `0` stays `0`. A missing `outcome_value_usd` makes `net_value` `unavailable`. A missing incentive counts as 0.
- `agent/metrics/case_metrics.py`: `compute_case_metrics(view)` produces per-delivery resolved reports (M02-T02) and per-(ad, scope) weighted pooled metrics. A pool of several deliveries is flagged; whether pooling is valid for A/B is M02-T05. It also records used vs excluded source IDs, and `to_decision_metric()` converts to the output model.
- Rounding: full precision in the engine, 2 dp only at output (writer, M01-T04).
- `evaluation/sample_metrics.py` (evaluation side): recompute every sample decision-metric item and compare.

## Acceptance criteria
- [x] Hand-calculated fixtures: CPO, net value (with and without incentive), outcome count, per-$100, rates, limit checks, cushion, stress test, Wilson interval.
- [x] Zero denominators, pending inputs (value `null`, `meets_limit` `null`) and measured zeros are handled explicitly.
- [x] Pooled metrics equal Σ/Σ, not the mean of ratios.
- [x] Spend and confirmed outcomes per delivery match independent raw SQL across all cases where the outcome has a single snapshot.
- [x] Every sample decision-metric value is recomputed within ±0.01, with the same status and `meets_limit`, or each difference is explained.
- [x] Every derived metric carries its source IDs. Superseded rows are excluded from them.

## Validation results
| Check | Command / evidence | Result |
|---|---|---|
| Full suite | `cd code && python3 -m pytest -p no:asyncio` and fresh venv | **113 passed** both |
| Hand calculations | `test_formulas_match_hand_calculations`, `test_limit_operators` | CPO 72/8 = 9, net value 19×26−58 = 436 and 10×(30−5)−100 = 150, per-$100, rates, cushion, stress (3+1)/25 = 16%, Wilson 0/10 upper 0.2775 |
| Edge cases | `test_zero_denominators_and_measured_zeros`, `test_pending_inputs_give_null_value_and_null_limit_check`, `test_status_combination` | zero outcomes → CPO `unavailable` with 0 kept; measured 0 rate passes; missing outcome value → `unavailable`; pending → `null` value and `meets_limit`; partial window never decides the limit |
| Weighted pooling | `test_weighted_pooling_not_mean_of_ratios`, `test_pooled_pair_is_weighted` | 2/100 = 2% (mean of ratios 5.56%); case_107 pooled CPO 582.48/168 = 3.47 (mean of ratios 5.28); pooled pair flagged |
| Raw SQL | `test_spend_and_single_snapshot_counts_match_raw_sql` | spend per (ad, scope) equals raw SQL in all 537 cases; >1800 single-snapshot delivery counts equal raw SQL |
| Official samples | `python3 -m evaluation.sample_metrics` + `test_official_samples_recomputed` | **37 cases, 270 items, 0 differences** (spend, outcomes, primary/secondary value ±0.01, both statuses, `meets_limit`). Negative control (outcome count +1): 536 differences |
| Synthetic case | `test_case_metrics_on_synthetic_case` | signed replacement used (8, CPO 6.25), future row absent from used and excluded IDs, pending and missing states, other case's delivery absent |
| Traceability | `test_traceability_and_output_contract_all_cases` | every derived metric has source IDs visible at `as_of`; superseded IDs disjoint from used; every (ad, scope) in 537 cases converts to a valid output `DecisionMetric` |
| Model calls | none | $0 |

**Known limitations:** pooling validity (refills, roster) is not judged here (M02-T05); the engine pools and flags. `projected` values are not produced (forecasting is left to the agent). Conversion share, CTR and segment metrics exist as formulas but are not yet wired into case metrics.
