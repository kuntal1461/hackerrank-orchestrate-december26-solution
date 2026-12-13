# M01-T03 Tracing, usage accounting and model-call safeguards

**Status:** DONE (2026-12-12)

## Objective
Every model call and tool call made while answering a case goes through one guarded path that enforces the `[limits]` of ADR-010, records real usage and cost, caches and dedupes responses safely, redacts secrets, and writes a per-case JSONL trace. The final run's traces ship in `code.zip` (R-33) and feed the evaluator (R-30) and `usage_report.md` (R-32).

## Requirement references
R-30, R-32, R-33, N-05, ADR-004, ADR-010, AGENT_FLOW §8, SUBMISSION.md › Code ZIP, `.claude/rules/security-and-cost.md`.

## Scope
- `agent/tracing/redact.py`: a redactor for key-shaped strings, bearer tokens, `key=value` credentials, e-mail addresses, the values of configured `api_key_env` variables, and sensitive dict keys. Applied to everything written to disk.
- `agent/tracing/tracer.py`: pydantic `TraceEvent` (`run_id`, `case_id`, monotonic `step`, `ts`, `type`, `data`). Event types are `case_start`, `context_built`, `llm_call`, `tool_call`, `allocation`, `validation`, `limit`, `error`, `case_end`. Append-only `traces/<run_id>/<case_id>.jsonl`.
- `agent/tracing/usage.py`: `config/pricing.toml` (per provider/model, USD per 1M tokens for input, output, cache read and cache write, plus source and date). A cost estimator. `UsageRecord` per call (provider, model, role, purpose, tokens, latency, source `live|cache|dedupe`, cost). `UsageLedger` with totals per run, case and model.
- `agent/tracing/run.py`: `RunContext` (run id, settings, ledger, run spend, stop reason, `run.json` / `run_summary.json`) and `CaseContext` (per-case counters, tracer, guarded tool execution, revision counter). `LimitReached` carries the limit name.
- `agent/llm/gateway.py`: `ModelGateway`, the only way the agent calls a model. It handles the in-run dedupe and an on-disk response cache, then pre-call checks: run stopped, per-case call cap, token caps, worst-case cost against the run and case USD caps, and unknown price for a paid provider (refused). It then makes the call and accounts for it.
- `ModelRequest` gains `prompt_version` and `as_of`. The cache/dedupe key covers provider, model, role, messages, output cap, prompt version, case ID and `as_of`. A request with `case_id = None` is case-independent by declaration (e.g. a media description) and is keyed on content only.
- Cache invalidation: the key includes `CACHE_SCHEMA` + prompt version + model. Stored entries are rechecked (key, case, as_of) on read; mismatched or corrupt entries count as a miss.
- Separation: runtime traces never go to `log.txt`, `agent-trace/` or `dataset/` (a guard refuses those destinations).

## Out of scope
The tool loop and prompts (M03). Real provider adapters (M03-T01). Rendering `usage_report.md` (M06-T04). Packaging (M07).

## Acceptance criteria
- [x] Events validate against the schema. Steps are strictly increasing per case, and the file is valid JSONL.
- [x] The cost estimator matches a hand calculation, including cache tokens. An unknown price for a paid provider gives `None` and the call is refused. Mock calls cost $0.
- [x] A fake `sk-…` key placed in the env, the prompt, the response and the tool args never reaches disk (traces, usage, summary, cache).
- [x] An identical request is served once (dedupe); the repeat is recorded as `dedupe` with cost 0. The disk cache serves a second run and is invalidated by a changed prompt version, model, case or `as_of`. A tampered or corrupt entry is a miss.
- [x] Each limit refuses gracefully with a named reason in the trace and run summary: model calls per case, tool calls per case, revisions, input tokens, output tokens, case USD, run USD. With `skip_case` the next case still runs; with `stop_gracefully` later calls are refused.
- [x] Traces cannot be written to `log.txt`, `agent-trace/` or `dataset/`.
- [x] Usage totals equal the sum of the records. No token or cost figure is invented (mock token counts are labelled estimates).
- [x] Full suite passes. No real model calls.

## Validation results
| Check | Command / evidence | Result |
|---|---|---|
| Full suite | `cd code && python3 -m pytest -p no:asyncio` (system 3.11.5) | **63 passed** (17 new in `tests/test_tracing.py`) |
| Fresh venv | scratchpad `venv-m01/bin/python -m pytest` | **63 passed** |
| Schema / order | `test_trace_schema_steps_and_files` | steps 0..n, every line validates as `TraceEvent`, run dir holds `run.json`, `<case>.jsonl`, `usage.jsonl`, `run_summary.json` |
| Cost | `test_cost_matches_hand_calculation`, `test_paid_cost_accounted_and_usd_caps` | 0.011475 (with cache tokens) and 0.006 USD match hand calculation; mock $0 |
| Unverified price | `test_unverified_price_refused_before_any_call` | refused before the provider is called; `stop_reason = unverified_price` |
| Redaction | `test_fake_key_never_reaches_disk`, `test_redactor_leaves_ordinary_text_alone` | fake key, env token, bearer token, `api_key` arg and e-mail absent from every file written (traces, usage, summary, cache); IDs and numbers untouched |
| Dedupe / cache | `test_identical_request_served_once`, `test_disk_cache_reuse_and_invalidation`, `test_tampered_or_corrupt_cache_entry_is_a_miss` | repeat served once (`dedupe`, $0); second run served from cache; prompt version, model, case and as_of each force a live call; tampered and corrupt entries miss |
| Contamination | `test_contamination_guard` | request for another case or cutoff, or wrong role, raises |
| Limits | `test_model_call_cap_with_skip_case`, `test_stop_gracefully_refuses_later_calls`, `test_token_caps`, `test_tool_and_revision_caps`, `test_paid_cost_accounted_and_usd_caps` | each of the 7 limits raises `LimitReached` with its name. All go through one `CaseContext.hit` path that writes the `limit` event and summary entry; that is asserted for the model-call cap (trace + summary) and the run caps (`stop_reason`). `skip_case` continues, `stop_gracefully` stops |
| Separation | `test_trace_dir_guard_keeps_dev_transcripts_separate` | `log.txt`, `agent-trace/`, `dataset/` and `../` run IDs refused |
| Totals | `test_usage_totals_equal_records` | summary totals = sum of records; `usage.jsonl` lines = records; mock tokens flagged estimated |
| Manual check | demo run in the scratchpad | trace and summary readable; repo `code/traces` and `code/.cache` untouched by tests |
| Model calls | none | $0 |

**Implementation notes:** `on_limit` semantics were undefined; defined and recorded in ADR-010. `ModelRequest` gained `prompt_version` and `as_of`, and the fingerprint now includes `case_id`/`as_of` (purpose stays metadata). `TokenUsage.estimated` marks mock counts.

**Known limitations:** the pre-call budget check uses a ~4 chars/token input estimate plus the full output cap; real usage is accounted after the call, and an overshoot stops the run before the next call. Redaction is pattern-based (last line of defence). Replays log the full prompt again, which makes traces larger. Nothing is wired into `main.py` yet (the orchestrator is M02/M03).
