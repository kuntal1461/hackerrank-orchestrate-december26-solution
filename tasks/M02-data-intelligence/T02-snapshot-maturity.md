# M02-T02 Report snapshot resolution and maturity

**Status:** DONE (2026-12-12, together with M02-T01)

## Objective
For each delivery, resolve the outcome report (stage `outcome`, `event = success_event`) and the secondary report (`metric = secondary_metric`) visible at `as_of` into one state, `confirmed`, `pending`, `unavailable` or `partial_window`, with the selected source ID, the superseded and ignored rows, and notes. Replaced reports are never double-counted.

## Requirement references
R-02, R-25, DATASET_ANALYSIS §7, `.claude/rules/data-integrity.md`, `dataset/output_json.md` (status meanings).

## Dataset facts this design rests on (executed queries, 2026-12-12)
- 167 multi-snapshot outcome groups:
  - 60 pending review → final reconciliation;
  - 60 cumulative → owner-signed pilot final (lower, deduplicated A/B settlement);
  - 42 cumulative → signed replacement (lower);
  - 2 migration pending → reconciled;
  - 1 cumulative → signed return reconciliation;
  - 2 with an **operational dashboard export** (a rolling count that includes repeated submissions) dated after or between signed rows. In case_323 the export is the latest visible row (27) and would override the signed 13 under "latest wins"; in case_164 it would override the signed 7-day count (23).
- Secondary reports have no definition text. They follow pending → settled and pending between two counts. Every settled secondary row is mature (`reported_on ≥ delivery_date + window_days`).
- 42 visible deliveries have no success-outcome report and 52 no secondary report.

## Scope
- `agent/data/maturity.py`: versioned phrase table (`DEFINITION_RULES_VERSION`) classifying `measurement_definition` into flags: `pending_review`, `signed_replacement`, `final`, `provisional`, `partial_window`, `windowed`, `descriptive`, `plain`, or `unrecognized_qualifier` (a risk word with no rule, surfaced as a warning for the LLM).
- Resolution: drop rows after `as_of` defensively; ignore `provisional` rows (never an outcome); pick the latest remaining row. A NULL count gives `pending` (with `settles_on`, a "settles before decision deadline" flag, and the earlier count kept as information only); otherwise `confirmed`. No row gives `unavailable`. A secondary denominator of 0 gives `unavailable`, and a window not yet elapsed gives `partial_window`.
- Ambiguity: a later count *lower* than an earlier one without replacement wording, or two rows on the same day, produces a warning. The latest row is still used, but it is flagged for the LLM.

## Acceptance criteria
- [x] Each visible pending outcome row in the scored cases is either the resolved state (`pending`) or superseded by a later authoritative count. It is never zero.
- [x] No resolved outcome is a provisional/dashboard row, and funnel rows are never outcomes.
- [x] Every distinct `measurement_definition` gets a classification; none is `unrecognized_qualifier`, or the exceptions are listed.
- [x] Signed lower replacements, pending-then-settled, pending-between-counts, provisional-after-signed, future rows and missing reports resolve correctly on synthetic fixtures.
- [x] Superseded and ignored rows are recorded and never counted.

## Validation results
| Check | Command / evidence | Result |
|---|---|---|
| Full suite | `cd code && python3 -m pytest -p no:asyncio` (system 3.11.5) and fresh venv | **113 passed** both (24 new across `test_maturity.py` and `test_metrics.py`) |
| Pending rows | `test_full_dataset_resolution_invariants` | 62 visible pending outcome rows in scored cases: each is either the resolved `pending` state or superseded by a later authoritative count; none is treated as zero |
| Provisional / funnel | same test + `test_provisional_rows_never_become_outcomes`, `test_missing_funnel_only_and_future_only` | no resolved outcome in any of the 537 cases is a provisional or funnel row; a placeholder-only delivery is `unavailable` |
| Dashboard exports | `test_dashboard_export_cases_resolve_to_signed_counts` | delivery_1061 → outcome-report_2200 (13), delivery_923 → outcome-report_1879 (23); exports ignored |
| Definitions | `test_every_real_definition_is_classified` | 166 texts + NULL classified; 0 `unrecognized_qualifier` |
| Sequences | `test_signed_correction_with_lower_count_replaces_not_adds`, `test_lower_count_without_replacement_wording_is_flagged`, `test_pending_then_settled_and_cutoff_between`, `test_pending_after_a_count_does_not_fall_back_to_the_old_count`, `test_same_day_snapshots_flagged`, `test_measured_zero_is_confirmed_zero`, `test_secondary_states` | signed lower replacement used and earlier row superseded; ambiguous drops and same-day ties flagged; settle-before-deadline flag; zero denominator `unavailable`; unelapsed window `partial_window` |
| Model calls | none | $0 |

**Known limitations:** classification is a phrase table over the 166 observed texts; new wording without a risk word would be treated as descriptive. A lower count without replacement wording is used and flagged, not rejected (the agent judges it). Pending rows' `settles_on` is reported but not projected.
