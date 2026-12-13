# M02-T03 Constraint binding: typed directives, grounding validation, conservative executor

**Status:** DONE (approved 2026-12-13)

## Objective
Turn binding free text (question sentences, `ad_limits.reason`) into **typed constraints** that the LLM proposes and deterministic code validates and enforces. Unknown, ungrounded or unsupported instructions lead to conservative decisions (no spending on what they govern), never to invented rules. The keyword vocabulary of M02-T06 stays a fallback hint and is not extended into an answer engine.

## Requirement references
R-04, R-07, R-08, ADR-001, ADR-008, OQ-3/OQ-6, `.claude/rules/architecture.md` (the LLM binds free-text constraints into cited directives; code enforces them).

## Scope
- `agent/constraints/directives.py`: a pydantic discriminated union. Every directive carries `cite = {source_id, quote}`. The types are:
  - `spend_cap` (scope, optional ad, USD);
  - `unit_capacity` (scope, ad, units);
  - `indivisible_block` (scope, ad, USD: fund exactly this or nothing);
  - `exclude` (scope and/or ad);
  - `min_confirmed_outcomes` (n, scope/ad optional);
  - `max_funded_placements` (n);
  - `reserve_budget` (USD, purpose);
  - `limit_status` (`binding` | `superseded` | `future` | `not_a_cap`, with `superseded_by`);
  - `test_quote` (feeds T05's calculator; never changes today's allocation).

  Sentence classes: `binding` | `analytical` | `explanation` | `descriptive` | `counting` | `test_design`. There is an `unresolved` list.
- `agent/constraints/validate.py`: `validate_binding(raw_json, ledger, view)` returns a `ConstraintSet` with accepted directives, rejected items with reasons, and unresolved items. Checks:
  - the schema parses (unknown types are rejected);
  - the cited source belongs to this case;
  - the quote is verbatim, and its numbers are grounded;
  - scope and ad IDs belong to the case; a superseding limit exists for the same pair;
  - **coverage**: every sentence that the fallback reader or the model marks binding, and every in-force limit the deterministic reader cannot resolve, must be covered by an accepted directive or `limit_status`. Otherwise it becomes unresolved.
- `agent/constraints/binder.py`: the prompt (`prompts/bind_constraints.v1.md`) built from the T04 context, the model call through `ModelGateway`, then validation and trace events. Mock or garbage replies make everything unresolved.
- `agent/optimize/executor.py`: `execute(metrics, caps, catalog, objective, budget, cset)`. It reuses the baseline gates. Directives only tighten or resolve:
  - an unresolved pair can be funded only when every blocking limit on it is resolved by an accepted directive;
  - indivisible blocks fund all or nothing;
  - unit capacity is converted at the confirmed CPO;
  - min outcomes, exclusions, max placements and reserves are applied;
  - unresolved case-level items lead to abstention; scoped ones exclude that scope or ad.

  With an empty constraint set it reproduces the baseline exactly.
- Independent validation (`agent/validate/plan_checks.py`), separate from the allocator:
  - **unit capacity is recomputed from raw counts**;
  - indivisible blocks, exclusions and unresolved pairs funded are checked;
  - for comparisons: the analyzed ID exists and is visible, the arms match the record, a proposed test has a null ID, and **pooling** is flagged when a finding quotes a pooled number that includes excluded deliveries.

## Out of scope
A real model (M03-T07 approval). The agent loop (M03). Creative inspection (M04).

## Acceptance criteria
- [x] The directive schema covers spending caps, shared limits, unit capacity, indivisible blocks, experiment budgets and timing. Unknown types are rejected.
- [x] Validation rejects fabricated quotes, fabricated numbers, foreign IDs and an unsupported `superseded`. Uncovered binding text becomes unresolved.
- [x] The executor with an empty set equals the baseline on all 500 scored cases. With scripted valid directives it funds what is allowed (tests on the synthetic dataset and on real limit texts).
- [x] Independent checks detect: unit capacity exceeded, a partial indivisible block, an excluded pair funded, an unknown comparison ID, wrong arms and invalid pooling.
- [x] The offline benchmark records agreement, budget use, violations, unresolved requirements and evidence correctness, in a form ready to compare with agent runs.
- [x] Full test suite passes. $0 spend.

## Testing strategy
`code/tests/test_constraints_binding.py` uses a scripted MockProvider for model replies. `code/evaluation/benchmark.py` runs on real offline outputs.

## Validation results
Commands executed 2026-12-12 (UTC). $0 spend; model replies in tests are scripted (MockProvider).

| Check | Result |
|---|---|
| Executor with fallback set vs baseline, all 537 cases | **0 differences** |
| Independent checks (unit capacity, directives) on all 500 stored baseline rows | 0 issues |
| case_50 (real limit text ad-limit_10), scripted valid reply | limit resolved → ad_01@scope_287 $47 + ad_05@scope_288 $68 (baseline: $68 only); test $50 vs $51 available, result Jan 31 fits |
| Fabrications | non-verbatim quote, invented number ($25), invisible source, unknown type, foreign scope, unsupported `superseded`, cap citing another placement's limit: all rejected; good items kept |
| Abstention | mock/garbage reply → fallback (unresolved); uncovered binding sentence → case blocked; `builtin` cover unblocks |
| Independent detection | unit capacity exceeded (case_01 ad-limit_01, 12 units), partial indivisible block, unresolved case funded, unknown comparison, wrong arms, invalid pooling ($4.58 quoted for ab-test_219) |
| Benchmark | `python3 -m evaluation.benchmark .work/offline .work/offline`: baseline 500 records, 57.53% budget used, 313 funded, 0 violations, 0 bad evidence, 144 cases / 197 unresolved items, agreement 100% with itself. Frozen reference: `code/.work/benchmarks/baseline-2026-12-12/` |

Not done here: no real model has interpreted any case yet; the binder runs only with scripted replies. Accuracy of model interpretations is unmeasured until M03.

