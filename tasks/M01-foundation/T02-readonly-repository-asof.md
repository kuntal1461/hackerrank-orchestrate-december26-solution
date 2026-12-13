# M01-T02 Read-only data repository and AsOfView

**Status:** DONE (2026-12-12)

## Objective
Typed, read-only access to every input, plus a case-bound `AsOfView` that is the **only** way the agent sees evidence. Records dated after `as_of` cannot enter it.

## Requirement references
R-02 (as_of cutoff), R-03 (traceable sources), R-04 (case scopes), R-40 (dataset intact), ADR-005, ADR-007, DATASET_ANALYSIS §3–§7.

## Scope
- `agent/data/models.py`: frozen row models for requests, briefs and the 8 tables. Each has a `source_id`. Reports carry `status` (`pending` when the count/numerator is NULL, otherwise `reported`).
- `agent/data/repository.py`: SQLite opened `mode=ro` + `PRAGMA query_only`. Whitelisted input files only (`sample_output.csv` is not readable through it). Request CSV parsing (empty → `None`). Briefs indexed by their `Campaign ID` line.
- `agent/data/asof.py`: `AsOfView.for_case(repo, case_id)`, bound to that case's `as_of` and `campaign_id`:
  - scopes of the case. Deliveries on them with `delivery_date ≤ as_of`.
  - **all** outcome/secondary snapshots with `reported_on ≤ as_of` (no resolution; that is M02-T02).
  - ad limits in force (`reported_on ≤ as_of` and `effective_on ≤ as_of`). Limits reported but effective later go in a separate `scheduled_ad_limits`.
  - A/B rows, video segments, campaign ads + peer ads/scopes/deliveries/reports for the campaign, all with the same cutoff.
  - `hidden` counts per table and `warnings` for missing/ambiguous data (missing brief, no scopes, ad from another campaign).

## Out of scope
Snapshot resolution, maturity rules, metrics, limit interpretation (M02). Evidence ledger (M02-T04). Tracing (M01-T03).

## Acceptance criteria
- [x] Writes are impossible (an `INSERT` raises). The dataset's sha256 is unchanged after the test run.
- [x] Sample case_01: `secondary-report_05` (2026-06-08) hidden, `secondary-report_04` visible as `pending`. `ad-limit_01` in force.
- [x] Across all 537 cases: no visible row is dated after `as_of`, and no visible row belongs to another case or campaign.
- [x] Every visible record has a non-empty `source_id` that exists in the dataset.
- [x] Multiple snapshots per (delivery, event) are all returned when visible.
- [x] Missing brief / unknown case / no data are handled without invention (warnings, `None`, or a clear error).
- [x] `sample_output.csv` cannot be opened through the repository.
- [x] Full test suite passes.

## Validation results
| Check | Command / evidence | Result |
|---|---|---|
| Full suite | `cd code && python3 -m pytest -p no:asyncio` (system 3.11.5) | **46 passed** |
| Fresh venv | scratchpad `venv-m01/bin/python -m pytest` (pydantic 2.14.4, pytest 8.4.2) | **46 passed** |
| Read-only | `test_writes_impossible` (INSERT/DELETE on attached DBs → `OperationalError`); session fixture hashes `dataset/` before/after | passed, digest unchanged |
| case_01 anchors | `test_case_01_anchors` | secondary-report_05 hidden, _04 pending (settles 2026-06-08), ad-limit_01 ($55) in force |
| All 537 cases | `test_invariants_all_cases`: dates ≤ as_of, case/campaign isolation, no warnings, row counts equal an independent raw-SQL recount | passed |
| Phase 0 cross-check | hidden over scored cases: outcome 54, secondary 11, limits reported late 116; all cases: limits in force 608 / scheduled 68 / reported late 116; 62 visible pending outcome rows | match DATASET_ANALYSIS |
| Source IDs | `test_source_ids_exist_in_dataset` + `test_source_ids_cover_view` | passed |
| Snapshots / pending / boundaries | synthetic dataset built from the real schemas (`tests/synthetic_dataset.py`): cutoff day inclusive, next day hidden, signed lower replacement kept alongside earlier snapshot, NULL vs measured 0, scheduled vs late limits | passed |
| Missing data | synthetic `c_empty` (no brief, no scopes) → warnings, `None`; unknown case → `DataAccessError`; NULL `max_spend_usd` stays `None` | passed |
| Label isolation | `path()` refuses `sample_output.csv`, `output.csv`, `..` traversal; label-leak grep over `code/agent` | passed (the grep caught a docstring mention, which was reworded) |
| Official files | `git status` / `git diff` | only `code/main.py` modified (from M01-T01) |
| Model calls | none | $0 |

**Known limitations:** snapshots are deliberately unresolved (M02-T02); `reported` status means "a count exists", not "matured/usable"; `warnings` are free text (structured codes can come with the evidence ledger, M02-T04); peer evidence is limited to the request's campaign (all 10 peer campaigns follow this pattern) and peer comparability is not judged here.
