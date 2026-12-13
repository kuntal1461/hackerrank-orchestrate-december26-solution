# M02-T04 Evidence ledger and case context

**Status:** DONE (approved 2026-12-13)

## Objective
One registry of every record visible at `as_of` for a case. Every citation, quote check and prompt context is built from it, so nothing outside the case or after the cutoff can be cited.

## Requirement references
R-01, R-03, ADR-001 (the LLM selects evidence; code validates), data-integrity rules, `output_json.md` › evidence_refs_json.

## Scope
- `agent/evidence/ledger.py`: `EvidenceLedger.from_view(view)`. Each entry has `source_id`, kind and full text (question, limit reasons, definitions, A/B prose). It also holds a one-line summary.
  - `cite(source_id, detail)` returns an `EvidenceRef` or raises `UnknownEvidence`.
  - `quote_ok(source_id, quote)` checks that the quote is verbatim, ignoring case and whitespace.
  - `numbers_grounded(quote, values)` checks that every number a directive uses appears in its quote.
- `agent/context.py`: deterministic, sorted, compact text rendering of the case for prompts: request, scopes, ads, metrics, limits, A/B readouts and numbered question sentences.

## Out of scope
The LLM prompts themselves (T03 binder, M03 agent).

## Acceptance criteria
- [x] The ledger and context build for all 537 cases without error, and context size is reported (p50/p95 estimated tokens).
- [x] The ledger rejects an unknown ID, an ID from another case and a post-cutoff ID.
- [x] Quote and number grounding are unit-tested, including a fabricated quote and a fabricated number.

## Testing strategy
Unit tests on the synthetic dataset, plus a full-dataset build in `code/tests/test_ledger_context.py`.

## Validation results
Commands executed 2026-12-12 (UTC). $0 spend; model replies in tests are scripted (MockProvider).

| Check | Result |
|---|---|
| `cd code && python3 -m pytest -p no:asyncio -o addopts=""` | 185 passed (fresh venv: 185 passed) |
| `tests/test_ledger_context.py` | ledger rejects unknown, other-case and post-cutoff IDs (`dl_other`, `dl_future`, `or_1c`, `al_late`, the label string); fabricated quote/number rejected; context deterministic and leak-free |
| Full build, all 537 cases | ledger ⊇ `view.source_ids()` for every case; context size p50 **762**, p95 **1,304**, max 1,481 estimated tokens |

