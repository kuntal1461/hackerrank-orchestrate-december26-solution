# Campaign budget decision agent: solution README

> Status: **M03-T06 production mode**. `python3 code/main.py --config code/config/ollama.toml --write-submission`
> regenerates `output.csv` with local models only (Ollama, $0). The design is a hybrid: the local LLM interprets the
> request (binds free-text constraints, reviews completed A/B tests, designs the follow-up test, proposes the
> creative change, reads the decision deadline), and deterministic code computes every number, applies `as_of`,
> enforces limits, allocates and independently evaluates every plan (ADR-001, ADR-015, ADR-017).

## Prerequisites
- Python **3.11+** (uses `tomllib`, `StrEnum`). Verified on CPython 3.11.5, macOS.
- No API keys are needed. External model calls are **disabled** and approved spend is $0 (ADR-004).

## Install
```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r code/requirements-dev.txt     # runtime: code/requirements.txt
```

## Run
```bash
python3 code/main.py --dry-run      # validate config, print a redacted report (exit 0)
python3 code/main.py --config code/config/ollama.toml --write-submission   # production run (see below)
python3 code/main.py --mode offline-baseline [--max-cases N] [--no-resume]
```
Exit codes: `0` ok, `1` run finished with failed cases or contract issues, `2` configuration error (for example
no local model configured).

### AI agent with local models (Ollama; $0 external spend)
Inference runs only on a local Ollama server on loopback. Remote hosts and `*-cloud` models are refused, and no campaign data leaves the machine. Graders cannot reach our machine, so recreate the environment:

```bash
# 1. Ollama (verified: 0.40.22, macOS arm64, Apple M4, 16 GB)
brew install ollama   # or the installer from ollama.com
ollama serve &        # http://127.0.0.1:11434
# 2. Models (digests verified 2026-12-12 via /api/tags)
ollama pull llama3.1:8b            # 46e0c10c039e019119339687c3c1757cc81b9da49709a3b3924863ba87ca666e
ollama pull qwen3-vl:4b-instruct   # 84f7ed8042fa7cdbd902f7dcb7d0370e032095047cc3244179f263b77b5bc318
ollama pull mistral:latest         # 6577803aa9a036369e481d648a2baebb381ebc6e897f2bb9a766a2aa7bfbc1cf
ollama pull phi3:3.8b              # 4f222292793889a9a40a020799cfd28d53f3e01af25d48e06c5e708610fc47e9
# 3. Python deps (pydantic, imageio-ffmpeg with bundled ffmpeg)
pip install -r code/requirements.txt
# 4. One case, then everything (resumable: rerun the same command after an interruption)
python3 code/main.py --config code/config/ollama.toml --case case_37
python3 code/main.py --config code/config/ollama.toml --write-submission      # = --phases creative,fast
# 5. Reports for code.zip (from the run artefacts, no model calls)
cd code && python3 -m evaluation.final_report    # evaluation/evaluation.md + evaluation/usage_report.md
```
**Production phases (ADR-017).**
- `creative`: qwen3-vl describes each campaign image and video keyframe once, for cases whose request needs a
  judgement. Descriptions are cached by file hash.
- `fast`: per case, mistral binds constraints (micro-binder: classify sentences, bind each binding sentence, read
  each limit the code reader cannot resolve) when the request has binding text or an unreadable limit. It also
  makes one short schema-constrained judgement call when the request needs interpretation: completed A/B
  comparisons (what varied, whether one element was isolated), the follow-up test design, a creative change
  grounded in what was seen, and the decision deadline. Code executes the allocation and prices the test, then
  composes the narrative from the verified decisions, so the text cannot contradict the numbers. The
  independent evaluator then checks the row.

**How comparison results are used.** Code reads each completed A/B test at `as_of`. It excludes refill or
out-of-roster deliveries from pooling, recomputes each arm's primary metric from counts, and checks the
secondary limit. The model judges what varied and whether a single element can be credited; the finding states the
computed numbers. Proposed tests never change today's allocation; their cost, affordability and (when the
request states a deadline) result date are computed by code.

**How the evaluator reviews decisions.** `agent/validate/independent_eval.py` recomputes each check from the
`as_of` view:
- budget arithmetic;
- eligibility, scope and ad limits, and the applied request rules;
- primary and secondary metrics from counts;
- evidence visibility at `as_of`;
- projected outcomes;
- A/B numbers;
- test affordability and timing;
- rationale/allocation consistency;
- placeholders and missing values.

Model readings of free text and vision findings are marked `uncertain`, never approved silently. One verdict with
its reasons per case goes to `evaluation/evaluation.md`. The broad LLM review (`--phases
creative,decide,evaluate,revise`) remains as an experimental mode: on the pilot it did not discriminate
(`docs/DEMO.md`). Work files go to `code/.work/agent/`, and `--write-submission` copies a complete, contract-valid file to `output.csv`. The model per role is set in `code/config/ollama.toml`. Every `llm_call` trace records real tokens, load, prompt and generation times, and the model digest. Local runs are not bit-for-bit deterministic across Ollama versions or hardware, even at temperature 0 with a fixed seed.

**Watching a run.** Every run writes live progress, one line per case: phase, position, case ID, model, status,
elapsed time, ok/failed/skipped counts. It also keeps a snapshot of where the run is.
```bash
tail -f code/.work/agent/progress.log
cat code/.work/agent/status.json
```
**Reports from a run's artefacts** (no model calls):
- `cd code && python3 -m evaluation.pilot_summary` gives verdicts, the independent re-check, the diff against the baseline, and tokens and time per phase.
- `python3 -m evaluation.demo_report <case ids>` gives the step-by-step walkthrough used in `docs/DEMO.md`.

**Benchmarks:** `python3 -m evaluation.model_bench <models>` and `python3 -m evaluation.evaluator_bench <models>`.

**Measured production run (2026-12-13, Apple M4, 16 GB, Ollama 0.40.22).**
- `creative`: 74 media files; 71 described and 3 failed (the vision model's output looped and was cut off; those
  ads are reported as "not inspected"). 28.6 min.
- `fast`: 500 cases in 205.5 min. 400 cases used mistral: the binder ran for 169, the judgement call for 299.
  The other 100 needed no interpretation.
- Calls: 968 live calls, 719,829 input / 83,151 output tokens, cost $0.
- Contract valid.
- Four rows failed the evaluator's placeholder check (model text such as "[URL]"). The code was fixed to drop such
  items, and all 500 rows were regenerated in 4.7 s by replaying the cached responses (run
  `20261213T100149Z-fast`, no live inference; allocations unchanged).
- Final verdicts: pass 213, pass_with_uncertainty 287, fail 0. See `evaluation/evaluation.md` and
  `evaluation/usage_report.md`.

**Reproducibility and nondeterminism.**
- Rerunning the command on a machine with the same models replays the on-disk response cache when it is present
  (`code/.cache/`, not shipped). Without the cache it runs live inference, about 4 h on the hardware above.
- Local inference is not bit-for-bit deterministic across Ollama versions or hardware, even at temperature 0, so
  the model's readings can differ. All numbers, limits, the cutoff and the checks are deterministic code.
- The runtime traces of the scored run are in `traces/`. They record every model call with its prompt, reply,
  tokens, timings and model digest. The evaluator's per-case JSON is in `traces/evaluations/`.

### Offline baseline (experimental benchmark, not the AI agent)
`--mode offline-baseline` runs the whole pipeline on the 500 scored requests with the mock provider and $0 spend. The stages are:
- loading the request and building its `as_of` view;
- authoritative report resolution and metrics;
- the cap table and question-rule detection;
- a mock binding step (no directives);
- a **conservative** allocator: it funds only eligible placements with confirmed results that meet the limit and have a stated, resolved cap, respecting shared scope caps, ad caps and unit capacity. It abstains on unresolved binding text, and the remaining money stays unallocated;
- evidence references and contract plus constraint validation;
- traces and resumable rows.

Everything goes to `code/.work/offline/` (`rows/`, `traces/`, `cache/`, `manifest.json`, `output.csv`). The repo-root `output.csv` is never written in this mode, and these rows are labelled *never submit*.

Saved rows are reused only while the run fingerprint is unchanged (ADR-014). The fingerprint covers dataset bytes, models, prompts, configuration, `code/agent` source, output columns and mode, so changing any of them recomputes the rows. `--max-cases N` stops after N new cases, and the next run resumes from there.

Evaluation side, from `code/`:
- `python3 -m evaluation.offline_check` checks contract, constraints, evidence visibility and trace completeness, and summarises the run.
- `python3 -m evaluation.benchmark CANDIDATE_DIR [REFERENCE_DIR]` records budget use, violations (allocation, unit capacity, comparisons and pooling, all re-derived from the record), evidence correctness, unresolved requirements and agreement with a reference run. The frozen baseline reference is `code/.work/benchmarks/baseline-2026-12-12/`.
- `python3 -m evaluation.baseline_vs_samples` runs the 37 samples into `code/.work/offline/samples/` and compares allocations with the official plans in `baseline_vs_samples.md`.

## Test
```bash
cd code && python3 -m pytest
```

## Configuration
Precedence: built-in defaults < settings TOML < `ORCH_*` environment variables.

- Settings file: `code/config/settings.toml` if present (git-ignored), or `--config PATH` / `ORCH_CONFIG`. Template: `code/config/settings.example.toml`.
- Environment template: `code/.env.example`. Variables: `ORCH_MODEL_CALLS_ENABLED`, `ORCH_<SECTION>_<FIELD>` (`PATHS`, `LIMITS`, `CACHE`) and `ORCH_<ROLE>_<FIELD>` for the four model roles: `AGENT`, `CREATIVE`, `EVALUATOR`, `REASONING`.
- **Credentials**: a role sets `api_key_env` to the *name* of an environment variable. The key is read only at call time and is never stored, logged or printed. Literal keys in config files are rejected.
- **Model-call gate**: `anthropic`, `openai_compatible` and `ollama` providers are refused unless `model_calls_enabled = true`. Paid providers also need `limits.max_run_usd > 0`. The default provider `mock` is offline and free.
- **Safeguards** (`[limits]`): run and case USD caps, model and tool calls per case, revisions, tokens per call, duplicate-call prevention, behaviour on limit. Enforced by `agent/llm/gateway.py` and `agent/tracing/run.py` (see below); loop bounds are wired into the agent loop in M03.

## Runtime traces, usage and cache
- Every model call goes through `ModelGateway` and every tool call through `CaseContext.run_tool`. Each run writes `code/traces/<run_id>/`: `run.json` (redacted settings), one `<case_id>.jsonl` per case (`case_start`, `context_built`, `llm_call`, `tool_call`, `allocation`, `validation`, `limit`, `error`, `case_end`), `usage.jsonl` (one record per call) and `run_summary.json` (status, stop reason, per-case status, usage totals).
- These are the marketing agent's **runtime** traces. The final run's directory ships in `code.zip` (SUBMISSION.md › Code ZIP). They are separate from the development transcript (`log.txt`, `agent-trace/`); the tracer refuses to write there.
- Cost = provider-reported tokens × `config/pricing.toml` (or role-config prices). A paid model without a verified price is refused. Mock token counts are flagged `tokens_estimated`.
- On a limit: run-level limits (`max_run_usd`, unverified price) stop the run; case-level limits end that case. `on_limit = "skip_case"` continues with the next case, `"stop_gracefully"` refuses further model calls. The reason is in the trace and `run_summary.json`.
- Response cache: `code/.cache/responses/` (not shipped). Key = provider, model, role, messages, output cap, prompt version, case and `as_of`. Change any of these, or bump `CACHE_SCHEMA`, to invalidate. Delete the folder to clear it. Requests with `case_id = None` are declared case-independent and shared.
- Secrets (key-shaped strings, configured key env values, bearer tokens, e-mail addresses) are redacted before anything is written.

## Output and validation
- `agent/output`: typed `PlanRow` models and the writer (exact header, UTF-8 without BOM, LF, compact single-line JSON, numbers rounded to 2 dp). Each validated case row is kept in `code/.work/rows/` so an interrupted run can resume; `output.csv` is assembled only when every scored case has a validated row.
- Structural check of any CSV: `cd code && python3 -m agent.validate.contract ../output.csv`. Decision quality is checked separately by the evaluator (M06).
- `python3 -m evaluation.sample_contract` (from `code/`) checks the official worked samples against the contract. Only `code/evaluation/` reads the label file.

## Layout
```text
code/
  main.py                     entry point (python3 code/main.py)
  agent/config.py             settings, model roles, limits, credential resolution
  agent/llm/                  provider-neutral types, mock/disabled providers, gated factory, gateway (guards, cache)
  agent/data/                 read-only repository and per-case AsOfView (as_of enforced in SQL)
  agent/tracing/              runtime traces, usage/cost ledger, limits, redaction
  agent/output/               output models, CSV writer, resumable row store
  agent/data/maturity.py      authoritative snapshot resolution (ADR-013)
  agent/metrics/              count-based metrics per (ad, scope)
  agent/evidence/             evidence ledger (citations, quote and number grounding)
  agent/context.py            compact prompt context
  agent/constraints/          typed directives, grounding validation, binder (model step)
  agent/experiments/          A/B readouts with pooling validity; proposed-test arithmetic
  agent/optimize/             fallback vocabulary + cap table, baseline allocator, directive executor
  agent/validate/             contract validator (+ CLI), allocation check, independent plan checks
  agent/pipeline.py           offline batch pipeline (fingerprint, resume, traces)
  prompts/                    versioned prompts
  config/pricing.toml         verified prices (USD per 1M tokens) with source and date
  config/settings.example.toml
  .env.example
  requirements.txt, requirements-dev.txt, pytest.ini
  tests/
  evaluation/                 sample/offline checks (evaluation side only); evaluator: M06
```
