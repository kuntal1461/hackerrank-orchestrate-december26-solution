# Output Contract

Sources: `README.md › Output`, `problem_statement.md › Required Output`, `SUBMISSION.md › Output CSV`, `dataset/output_json.md`. This file restates them for implementation. The official files win on any discrepancy.

## 1. File

- Path: `output.csv` at the **repository root** (not `dataset/output.csv`, which is only the blank template).
- Encoding UTF-8, **LF** line endings, RFC-4180 quoting (Python `csv` with `lineterminator="\n"`, `QUOTE_MINIMAL`).
- Header, exact and in order:

```text
case_id,allocations_json,unallocated_budget_usd,decision_metrics_json,creative_recommendations_json,comparisons_json,evidence_refs_json,rationale
```

- **Exactly 500 data records**, one per `case_id` in `dataset/marketing_requests.csv`. No duplicates, no extras, no sample IDs.
- The file must be produced by the solution's run. **No manual edits or post-hoc patching** (SUB). A failing case is fixed in code and the run is repeated.

## 2. Columns

| Column | Type | Rule |
|---|---|---|
| `case_id` | string | From the request |
| `allocations_json` | JSON array | `[{"ad_variant_id": "ad_12", "scope": {"scope_id": "scope_110"}, "allocation_usd": 55}]`. Only eligible scopes of this case. `[]` when nothing is funded |
| `unallocated_budget_usd` | number | `budget_usd − Σ allocation_usd` (rollout only, never minus test costs). ≥ 0 |
| `decision_metrics_json` | JSON array | One object per (ad, scope) that affects the decision (see §3) |
| `creative_recommendations_json` | JSON array | `ad_variant_id` (or `null` for a new idea), `element`, `proposed_change`, optional `reference`, `reason`, `source_id` |
| `comparisons_json` | JSON array | Analyzed or proposed tests (see §4) |
| `evidence_refs_json` | JSON array | `{"source_id": "...", "detail": "..."}` for every record relied on |
| `rationale` | string | Brief (samples: ≤ ~260 chars): how the plan fits goal, budget and secondary limit |

All `_json` cells: compact single-line JSON (`separators=(",", ":")`, `ensure_ascii=False`), always an **array of objects**. `[]` when empty. JSON `null` for pending/undefined values. Numeric `0` for measured zeros.

## 3. `decision_metrics_json` item

```json
{"ad_variant_id":"ad_12","scope":{"scope_id":"scope_110"},
 "spend_usd":72.0,"qualifying_outcomes":8,
 "primary":{"name":"cost_per_outcome","value":9.0,"unit":"USD","status":"confirmed"},
 "secondary":{"name":"seven_day_uninstall_rate","value":4.0,"unit":"percent","status":"confirmed",
              "operator":"<=","limit":10,"meets_limit":true}}
```

- `primary.name` = request `objective` (`cost_per_outcome` | `net_value` | `max_confirmed_outcomes`). `secondary.name` = request `secondary_metric`.
- `status` ∈ {`confirmed`, `pending`, `unavailable`, `partial_window`, `projected`}.
- `meets_limit` ∈ {`true`, `false`, `null`}. It is `null` whenever the secondary status is not `confirmed` (or the evidence can't establish it).
- `spend_usd` and `qualifying_outcomes` are not in the minimal guide but appear in 36/37 samples. Include them so the reader can check the arithmetic.
- Values are rounded to 2 dp. Pending → `value: null`.

## 4. `comparisons_json` item

Analyzed (completed test):
```json
{"status":"analyzed","comparison_id":"ab-test_01","arms":["arm_01","arm_02"],
 "varied":["video attached versus text only"],"held_fixed":["copy","CTA","offer","audience","placement","spend"],
 "finding":"…both arms' primary and secondary results, which met the limit, which are pending…"}
```
Proposed (future test):
```json
{"status":"proposed","comparison_id":null,"arms":["current opening","order ahead shown first"],
 "varied":["opening scene"],"held_fixed":["Seattle audience","copy","CTA","offer","placement"],
 "decision_rule":"Switch if … and … stays at or below 10% after both arms settle.",
 "estimated_cost_usd":50,"available_for_test_usd":60,"fits_budget":true}
```
- `arms`, `varied`, `held_fixed` are lists of strings.
- Analyzed: the recorded `comparison_id` and arm IDs. Spend + outcomes (or rate counts) when needed to check. Pooled deliveries identified when pooling is valid.
- Proposed: `comparison_id: null`. `estimated_cost_usd`, `available_for_test_usd`, `fits_budget` **when the request gives prices**. `fits_deadline` **only** when the request gives a deadline/result date. Sample sizes/timing when they affect feasibility.

## 5. `evidence_refs_json`

`source_id` uses dataset IDs verbatim: `case_*`, `scope_*`, `delivery_*`, `ad_*`, `outcome-report_*`, `secondary-report_*`, `ad-limit_*`, `ab-test_*`, `video-segment_*`. Every `source_id` referenced elsewhere in the row (e.g. creative `source_id`) must also appear here. Every cited record must be visible at `as_of`.

## 6. Validation checklist (implemented in M01-T04 / M06-T01)

M01-T04 implements the structural part (`code/agent/validate/contract.py`, CLI `python3 -m agent.validate.contract output.csv` from `code/`): items 1, 2, 7, the enum/null/`meets_limit` consistency of 4, the per-status keys of 5, and from 3 only amounts > 0, no duplicate (ad, scope) and Σ + unallocated = budget. Items needing the dataset (eligibility, caps, ad existence, evidence dates, feasibility-key conditions) are M06-T01. Numbers are written rounded to 2 dp, whole numbers as integers, matching the samples.

1. Header byte-exact. 500 records parsed by `csv`. ID set equals the scored set.
2. Each `_json` cell parses to `list[dict]`. No newline inside JSON. Compact separators.
3. Allocations: ad exists, scope belongs to the case and is eligible, amount > 0, caps respected, Σ + unallocated = budget.
4. Decision metrics: enums valid. `meets_limit` consistent with value/operator/limit. Null discipline.
5. Comparisons: required keys per status. Feasibility keys only when the request has prices/deadline.
6. Evidence: all IDs exist in the dataset and are dated ≤ `as_of`.
7. File: UTF-8, LF, no BOM.
