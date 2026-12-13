# M01-T04 Output models, CSV writer and contract validator

**Status:** DONE (2026-12-12)

## Objective
Typed output rows, a writer that produces a byte-correct `output.csv` (single case or batch, resumable), and a **structural** contract validator. Business-decision checks (eligibility, caps, metric correctness, evidence dates) stay in the evaluator (M06-T01).

## Requirement references
R-20–R-26, `problem_statement.md` › Required Output, `dataset/output_json.md`, `SUBMISSION.md` › Output CSV, OUTPUT_CONTRACT.md §1–§6.

## Scope
- `agent/output/models.py`: pydantic `PlanRow` and item models (`Allocation`, `DecisionMetric` with `MetricValue`/`SecondaryMetric`, `CreativeRecommendation`, `Comparison`, `EvidenceRef`, `ScopeRef`). Documented fields are typed. Extra keys stay allowed, because the official guide permits forecasts, uncertainty bounds, feasibility fields and the samples use `numerator`/`denominator`. No field is invented by the models.
  - Structural rules: status enums; null discipline (`pending`/`unavailable` → `value: null`; `meets_limit` is `null` unless the secondary metric is `confirmed`, then boolean); `analyzed` needs a `comparison_id` and `finding`; `proposed` needs a `null` id and a `decision_rule`; positive allocations; no duplicate (ad, scope) allocation; creative `source_id` cited in `evidence_refs_json`.
- `agent/output/writer.py`: exact header; compact single-line JSON (`ensure_ascii=False`); numbers rounded to 2 dp and whole numbers written as integers (as in the official samples); UTF-8 without BOM; LF; RFC-4180 quoting; atomic file write. `serialize_row` (single case), `write_csv` (batch, in request order). `RowStore`: one validated row per case on disk (`paths.work_dir`) so an interrupted run can resume. `assemble_output` builds `output.csv` from the store and refuses an incomplete set. `record_case_row` validates, emits a `validation` trace event and stores the row.
- `agent/validate/contract.py`: `validate_row(cells, request)` and `validate_file(path, scored_requests)` returning issues with case, column, code and message. It checks: encoding/BOM/CR, header, record count, duplicate/missing/extra IDs, array of objects, compact JSON, model rules, `unallocated ≥ 0` and `Σ allocations + unallocated = budget`, and that metric names, operator and limit echo the request. CLI: `python3 -m agent.validate.contract <csv>`.
- `evaluation/sample_contract.py` (evaluation side, the only reader of the label file): checks the official samples against the models and validator, and round-trips them through the writer.

## Out of scope
Producing real predictions (M02/M03). Business checks needing the dataset (M06-T01). Wiring into `main.py` (first end-to-end task).

## Acceptance criteria
- [x] All 37 official sample rows pass the validator and re-serialize to semantically equal JSON. Only `code/evaluation/` reads the label file.
- [x] The validator flags: wrong header, CRLF, BOM, non-UTF-8, missing/duplicate/extra ID, wrong record count, non-array or non-object cell, non-compact JSON, invalid status, null-discipline breaches, budget mismatch, negative unallocated, comparison rules, uncited creative source.
- [x] Writer output (single and batch) passes the validator. Commas, quotes, newlines and non-ASCII text round-trip.
- [x] A resumed run skips stored cases, and `output.csv` is assembled only when every scored ID has a row.
- [x] Validation issues are written to the case trace.
- [x] Full suite passes. No real model calls. No production predictions generated.

## Validation results
| Check | Command / evidence | Result |
|---|---|---|
| Full suite | `cd code && python3 -m pytest -p no:asyncio` (system 3.11.5) | **89 passed** (26 new in `tests/test_output_contract.py`) |
| Fresh venv | scratchpad `venv-m01/bin/python -m pytest` | **89 passed** |
| Official samples | `python3 -m evaluation.sample_contract` + `test_official_samples_pass_and_round_trip` | 37 rows, 0 row issues, 0 round-trip differences, file report OK (header, LF, no BOM, IDs, compact JSON, `meets_limit` consistency, request echoes, budget arithmetic) |
| Validator flags | `test_file_level_format_errors`, `test_id_coverage_errors`, `test_row_shape_errors`, `test_row_schema_errors` (11 cases), `test_budget_and_request_echo_errors` | header, CRLF, BOM, non-UTF-8, missing/duplicate/unknown ID, record count, non-array/non-object, non-compact, invalid JSON/number, bad enum, null discipline, `meets_limit` contradiction, comparison rules, uncited creative source, negative/duplicate allocation, budget mismatch, negative unallocated, primary/secondary echo all flagged |
| Writer | `test_single_row_serialization_is_compact_and_omits_unset_fields`, `test_batch_file_passes_validator_and_round_trips_tricky_text` | single and batch output pass; quotes, commas, newline and `café —` round-trip; 2 dp rounding, integers for whole numbers; unset optional fields omitted, explicit nulls kept |
| Extra fields | `test_documented_extra_fields_are_allowed` | `numerator`/`denominator`, `fits_deadline` accepted |
| Resume | `test_resumable_store_and_assembly` | stored cases skipped; incomplete assembly refused and no file written; request order kept; a hand-altered stored row is not trusted |
| Trace integration | `test_record_case_row_traces_and_stores_only_valid` | `validation` event with issues and row hash; invalid rows not stored |
| CLI | `test_cli_reports_failure_for_incomplete_file` | exit 1, `FAIL`, `missing_id` listed |
| Label isolation | `grep -rln sample_output code/agent code/main.py` + existing leak test | no matches; only `code/evaluation/sample_contract.py` reads the label file |
| Side effects | `ls` | no `output.csv`, `code/.work`, `code/.cache` or `code/traces` created; no production predictions |
| Model calls | none | $0 |

**Implementation notes:** `paths.work_dir` (`code/.work`, git-ignored) added for resumable rows. The `meets_limit` consistency check skips values within 0.005 of the limit (rounding boundary). Item models allow extra keys (official guide permits additional fields); `ScopeRef` and `PlanRow` forbid them.

**Known limitations:** dataset-dependent checks (eligible scope, caps, ad existence, evidence visible at `as_of`, feasibility keys only when the request gives prices/deadline) are M06-T01. Not yet wired into `main.py`.
