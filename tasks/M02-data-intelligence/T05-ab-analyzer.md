# M02-T05 A/B comparison analyzer and proposed-test calculator

**Status:** DONE (approved 2026-12-13)

## Objective
Deterministic per-arm readouts of completed tests at `as_of`, with explicit pooling validity. Also deterministic cost and timing arithmetic for proposed tests. The prose judgement stays with the LLM: which element a test isolates, whether a pooling note is acceptable, and the finding text.

## Requirement references
R-09, R-10, R-11, DATASET_ANALYSIS §9, data-integrity rule "don't pool refill / out-of-roster deliveries; credit a single element only if isolated", `output_json.md` › comparisons_json.

## Dataset facts (executed queries 2026-12-12)
- 98 comparisons, 210 arm rows, all two-arm. 14 arms span two deliveries.
- Delivery-level wording marks the extra delivery: "Refill delivery under the treatment label. Scope recorded separately from the main panel." Arm-level notes explain why: an unlinked roster, audience expansion, overlapping households, repeat shoppers.
- Valid multi-delivery arms say "one eligible assignment per subject … disjoint subjects" or "roster passed deduplication".
- Open checks: "still open".
- Test quotes in limit reasons give per-arm or total media cost, one-off setup fees, the required sample per arm, availability, the daily assignment rate, review days and a start date ("start date is day zero").

## Scope
- `agent/experiments/ab.py`: `analyze_comparisons(view, metrics)` returns a readout per comparison and arm.
  - Each delivery gets a pooling verdict: `include`, `exclude` (refill, supplemental, retry or out-of-roster) or `review` (unrecognised or open notes on a multi-delivery arm).
  - Each arm reports spend, confirmed outcomes, primary and secondary metrics, `meets_limit` and pending status. Excluded and review deliveries never enter the arm totals.
  - Other fields: `randomized`, a `multi_element` hint (None = needs judgement), arms whose deliveries are outside the case, and `source_ids`.
- `agent/experiments/test_plan.py`: `TestQuote` and `estimate_test(...)` give `estimated_cost_usd`, `available_for_test_usd`, `fits_budget`, affordable spend per arm and the shortfall. When a sample size and rate are given they also give delivery days and the result date; `fits_deadline` is set only when a result deadline is given.

## Out of scope
Finding text and decision rules (M03 composer). Choosing which test to propose (LLM).

## Acceptance criteria
- [x] ab-test_01 readout: video $6/order with 12% uninstalls (fails 10%); text $9/order with 4% (passes).
- [x] ab-test_32: $2 vs $3 per outcome, and a multi-element hint.
- [x] ab-test_219 refill delivery is excluded with its reason. ab-test_107 two disjoint deliveries are included. ab-test_58 open check → review.
- [x] Test calculator: the ad-limit_10 quote gives $50 cost and a result date of start + 1 delivery day + 2 review days; affordability and shortfall are unit-tested.

## Testing strategy
`code/tests/test_ab.py` covers the real dataset (read-only), synthetic cases and pure calculator tests.

## Validation results
Commands executed 2026-12-12 (UTC). $0 spend; model replies in tests are scripted (MockProvider).

| Check | Result |
|---|---|
| ab-test_01 | arm_01 $6.00, 12% (fails ≤10%); arm_02 $9.00, 4% (passes) |
| ab-test_32 | $2 vs $3 at $36 per arm; `multi_element = True` |
| ab-test_219 | delivery_541 excluded (refill); valid arm_02 CPO $11.00 vs $4.58 if pooled invalidly |
| ab-test_107 / ab-test_58 | two disjoint deliveries pooled (168 outcomes) / open check → review, nothing pooled |
| All 537 cases | 204 include, 4 exclude (219, 52, 541, 596 refills), 2 review (58); 97 of 98 comparisons analyzable |
| Calculator | ad-limit_10 quote: $50 cost, 1 delivery day + 2 review days from Jan 28 = Jan 31; affordability/shortfall and infeasible supply tested |

