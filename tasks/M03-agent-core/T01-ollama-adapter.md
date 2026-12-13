# M03-T01 Local Ollama provider adapter (+ TD-01..TD-04)

**Status:** REVIEW (approved 2026-12-12)

## Objective
Genuine local inference behind the existing `ModelProvider` interface, through the same gateway, cache, usage ledger and traces. Ollama is the only real provider (ADR-004 revised: $0 external spend, local only).

## Scope
- `agent/llm/ollama.py`: `OllamaProvider` calling `POST {base_url}/api/chat` (stdlib `urllib`; no new dependency). It supports:
  - chat messages;
  - structured JSON via `format` = a pydantic JSON schema;
  - native `tools` (tool calls are returned);
  - images (base64, from file paths);
  - the options `num_ctx`, `num_predict`, `temperature` and `seed`, plus `think` when the model supports thinking;
  - `keep_alive`, a request timeout and bounded retries.
- Startup check against `/api/tags` and `/api/show`: the model must exist locally; its digest and capabilities are recorded; a missing model raises `ModelUnavailableError`. There is never a mock fallback.
- Usage comes from `prompt_eval_count` and `eval_count`; the timing data are `load_duration`, `prompt_eval_duration`, `eval_duration` and tokens per second.
- **Local only (TD-04):** the base URL must be loopback; `*-cloud` / `:cloud` models and remote hosts are refused. The price is $0 (hardware and electricity excluded).
- **TD-01:** the gateway calibrates its token estimate per model from real usage (actual/estimated ratio).
- **TD-02:** a regression test where a real post-call overshoot stops the run.
- **TD-03:** trace and summary assertions for every limit branch.
- Config fields: `num_ctx`, `temperature`, `think`, `keep_alive`, `max_retries`, `seed`.

## Acceptance criteria
- [ ] Unit tests with a fake local HTTP server: chat, schema, images, tools, usage/timing, retries, malformed JSON, missing model, refusal of non-loopback and cloud models.
- [ ] A live smoke call on each installed candidate model through the gateway, traced with real tokens and timings.
- [ ] TD-01..TD-04 tests pass. The full suite passes.

## Validation results
- `cd code && python3 -m pytest -q -o addopts=""` → `208 passed` (2026-12-13). `tests/test_ollama.py` runs against a fake loopback server and covers:
  - chat, usage, timing and options; images and tools;
  - refusal of images for a non-vision model; retries;
  - malformed JSON; HTTP 404 / missing model; unreachable server;
  - TD-04 loopback and cloud-model refusal; gateway usage and meta;
  - TD-02 post-call overshoot → `stop_reason = max_run_usd`; TD-03 every limit branch traced; TD-01 calibration.
- Real local inference through the adapter: benches `code/.work/bench/20261212T214135Z`, `20261212T225312Z`, `evaluator-20261212T225446Z`; pilot `code/.work/agent/traces/20261212T2*`. Every live `llm_call` carries real `prompt_eval_count`/`eval_count`, load/prompt/eval ms, tok/s and the model digest.
- phi3:3.8b native tools → HTTP 400 "does not support tools", surfaced as `ModelReplyError` (no silent fallback).
