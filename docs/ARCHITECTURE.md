# Architecture (proposed, Phase 0)

Status: **proposal awaiting approval**. Nothing here is implemented yet. Decisions and alternatives are recorded in `docs/DECISIONS.md`.

## 1. Design principles

1. **Hybrid.** An LLM interprets each request, chooses tools, weighs conflicting evidence and writes the reasoning. Deterministic code does the arithmetic, temporal filtering, constraint checks and allocation. The LLM never does mental arithmetic that ends up in the output. Every number comes from a tool result.
2. **The `as_of` boundary is enforced in the data layer.** Tools cannot return post-cutoff rows, so leakage cannot happen by accident.
3. **Evidence first.** Every tool result carries `source_id`s, which go into an evidence ledger. The serializer can only cite ledger entries.
4. **Validate, then revise (bounded).** A deterministic validator plus an optional LLM critic. At most 2 revisions, then emit the best valid plan, and record any remaining issues in the trace for the evaluator.
5. **Small and local.** A single Python package inside `code/`. No services, web UI, external DB or agent framework.
6. **Labels quarantined.** `sample_output.csv` is readable only by `code/evaluation/` and the tests, never by `code/agent/`.

## 2. Component view

```mermaid
flowchart LR
  subgraph Inputs
    REQ[marketing_requests.csv]
    BR[campaign_briefs/*.md]
    DB[(8 SQLite DBs read-only)]
    MED[media/]
  end
  subgraph Agent["code/agent"]
    REPO[Repository + AsOfView]
    CTX[CaseContext builder + EvidenceLedger]
    MET[Metric engine]
    CON[Constraint resolver]
    AB[A/B analyzer]
    CRE[Creative intelligence]
    EXP[Experiment planner]
    OPT[Allocator]
    LLM[LLM client: provider abstraction, cache, usage]
    ORC[Orchestrator: interpret → tool loop → compose]
    VAL[Plan validator]
    SER[Serializer]
    TR[Tracer]
  end
  subgraph Eval["code/evaluation"]
    EV[Evaluator: deterministic checks + sample regression + optional judge]
    UR[Usage reporter]
  end
  REQ-->ORC
  BR-->REPO
  DB-->REPO
  MED-->CRE
  REPO-->CTX-->ORC
  ORC<-->MET & CON & AB & CRE & EXP & OPT
  ORC<-->LLM
  ORC-->VAL-->ORC
  VAL-->SER-->OUT[output.csv]
  ORC-->TR-->TRACES[code/traces/*.jsonl]
  TRACES-->EV-->EVMD[evaluation/evaluation.md]
  TRACES-->UR-->USAGE[evaluation/usage_report.md]
```

## 3. Modules and responsibilities

| Module (proposed path under `code/`) | Responsibility | Deterministic? |
|---|---|---|
| `agent/data/repository.py` | Read-only SQLite (`mode=ro`), CSV and brief loading. Typed rows | Yes |
| `agent/data/asof.py` | `AsOfView(case_id, as_of)`: every query filtered by cutoff. Latest-snapshot resolution. Pending/partial flags from `settles_on` and `measurement_definition` | Yes |
| `agent/evidence/ledger.py` | Evidence registry: `source_id → {table, row, visible_at, summary}`. Citation lookup and validation | Yes |
| `agent/metrics/engine.py` | CPO, net value (+ incentive), outcome volume, per-$100, secondary rate, cushion, stress tests, conversion shares, Wilson bounds. Rounding policy | Yes |
| `agent/constraints/resolver.py` | Scope eligibility and caps. Ad-limit version selection (with LLM-supplied interpretation hints). Capacity→spend conversion | Yes (+ hints) |
| `agent/experiments/ab.py` | Load comparisons at cutoff. Arm metrics. Pooling validity (refill/out-of-roster exclusion). Isolated-vs-multi-element flag | Yes (+ LLM reading prose) |
| `agent/experiments/planner.py` | Proposed-test feasibility: cost (arms + fees), available after rollout, timing (delivery days + review days, day-zero rule), sample size per arm | Yes |
| `agent/creative/catalog.py` | Split `media_path`. Asset↔ad map. Asset metadata (duration, size) | Yes |
| `agent/creative/inspect.py` | Image description, video keyframes aligned to segment bounds, copy parsing. Cached per asset | LLM (vision), cached |
| `agent/optimize/allocator.py` | Candidate ranking per objective, greedy fill under scope cap / ad limit / budget. Indivisible blocks, minimum-outcome thresholds, explicit exclusions | Yes |
| `agent/llm/` | `LLMClient` protocol, Anthropic adapter (approval pending), replay/fake adapter for tests, response cache keyed by prompt hash, usage + cost accounting | n/a |
| `agent/orchestrator/` | Per-case lifecycle (see `AGENT_FLOW.md`). Tool registry. Bounded loop and retries | LLM-driven |
| `agent/validate/plan.py` | Contract + business-rule validation (`OUTPUT_CONTRACT.md` §6) | Yes |
| `agent/output/serializer.py` | Pydantic models → compact JSON cells → CSV (UTF-8, LF) | Yes |
| `agent/tracing/` | JSONL per case: tool calls, args, results summary, evidence IDs, LLM usage, validation outcomes. No secrets | Yes |
| `evaluation/` | Evaluator and usage report generator (see `EVALUATION.md`) | Mixed |
| `prompts/` | Versioned system prompts and tool descriptions (shipped in `code.zip`) | n/a |
| `main.py` | `python3 code/main.py`: batch run → `output.csv` + traces | n/a |

## 4. Data flow for one case

1. `CaseContext` (deterministic, no LLM): request, brief text, scopes, ads, deliveries, resolved reports at cutoff, computed metrics per (ad, scope), visible limits, comparisons, segment rows, peer rows, ledger. Usually only a few KB because cases have 1–4 scopes and a handful of deliveries.
2. **Interpret** (LLM, structured output): `RequestDirectives`. This captures what the question asks for (analyses, creative rec, analyzed/proposed comparison, new brief), explicit rules (minimum outcomes, projection formula, indivisible alternatives, reference delivery, per-arm price/fees/result date, account notes), and the interpretation of ambiguous limit `reason` texts.
3. **Investigate** (LLM tool loop, bounded): calls tools for creative inspection, pooled A/B readouts, what-if/stress tests, test feasibility, peer comparability.
4. **Allocate** (deterministic): `allocate(candidates, directives)` → allocations + unallocated + ordered reasons.
5. **Compose** (LLM, structured output): decision metrics selection, creative recs, comparisons, evidence details, rationale. Numbers are copied from tool outputs by reference.
6. **Validate** → revise ≤ 2 → serialize row + trace.

## 5. Technology stack

| Concern | Recommended | Alternatives considered |
|---|---|---|
| Language | Python 3.11 (installed; starter is Python) | TypeScript (no gain, starter mismatch) |
| Data access | stdlib `sqlite3` read-only + `csv` | pandas (available; fine for analysis/eval, unnecessary in agent core), DuckDB (extra dep) |
| Schemas | `pydantic` v2 (installed) | dataclasses + jsonschema |
| LLM | Provider-neutral `ModelProvider` (ADR-004, implemented in M01-T01). Kinds: mock, disabled, anthropic, openai_compatible, ollama. Four configurable roles (ADR-011). **No provider selected; $0 approved spend** | LangChain/LangGraph (heavy, opaque traces), hosted agent runtimes (runtime billing, hard to reproduce) |
| Images | Pillow (installed) for resize/crop before vision calls | none |
| Video frames | `imageio-ffmpeg` (pip wheel bundles ffmpeg) or `opencv-python-headless` | System ffmpeg (not installed; not reproducible for graders) |
| Audio | Deferred (OQ-4) | Whisper local, Gemini audio |
| Tests | `pytest` (installed) | n/a |
| Config | `.env.example` + `config/settings.example.toml`. Keys only via env vars | n/a |

## 6. Cross-cutting concerns

- **Determinism**: deterministic engines are pure functions. LLM nondeterminism is contained by structured outputs, a response cache (re-runs replay cached responses), fixed prompts and a recorded model ID. Disclosed in the solution README.
- **Cost control**: whole brief + case context fit in about 6–12k tokens. A stable system prompt + tool definitions are prompt-cached. Creative descriptions are computed once per asset (88 assets) and cached on disk. Batch API is optional for the final run. Hard caps: max tool turns per case (8), max revisions (2), and a max-cost guard per run.
- **Retries**: SDK built-in retries for transport errors. Schema-invalid LLM output gets 1 repair attempt, then deterministic fallback text and a flagged trace.
- **Security**: keys only from the environment. Traces and logs never record headers or keys. `.env` is excluded from git and from `code.zip`.

## 7. Model cost: unmeasured Phase 0 placeholder

> **Superseded by measurement.** The figures below assumed ~30k input / 5k output tokens per case. That assumption is **not** to be relied on. Before any real call (ADR-004, M03-T07): verify official pricing and model names, check for hackathon credits, measure tokens on representative rendered contexts, and compare models on the held-out subset. Approved external spend is **$0**. Safeguards: ADR-010.

### Phase 0 rough estimate (historical, unverified)

Pricing from the bundled Claude API reference (cached 2026-11-03, per 1M tokens): Opus 5.5 $4 in / $20 out (cache reads $0.20). Sonnet 5.5 $2 / $10 (cache reads $0.10). Haiku 5.5 $0.10 / $0.50. Batch API is 50% off. Verify against the live pricing page before the full run.

Assumed per case: ~3–4 calls (interpret, 1–2 tool turns, compose, sometimes critique) ≈ **30k input / 5k output tokens**, including adaptive thinking. Full run = 500 cases ≈ 15M in / 2.5M out.

| Model for the per-case agent | Standard | With ~50% of input as cache reads | Batch API (≈ −50%) |
|---|---|---|---|
| Opus 5.5 | ≈ $110 | ≈ $85 | ≈ $45–55 |
| Sonnet 5.5 | ≈ $55 | ≈ $43 | ≈ $22–28 |
| Haiku 5.5 | ≈ $3 | ≈ $2.5 | ≈ $1.5 |

One-time creative pre-pass: 60 images + 28 videos × ~8 keyframes ≈ 0.5M input tokens. That's about $2 on Opus 5.5 and it is cached afterward. Each development iteration on the 37 samples costs roughly 7% of a full run. These are estimates. Actual usage will be measured and reported in `usage_report.md`.

**Recommendation**: develop on Sonnet 5.5 (or the Haiku 5.5 fake/replay adapter for plumbing). Compare Sonnet 5.5 vs Opus 5.5 on the 37 samples before choosing the final-run model. The choice and budget cap are the user's decision (OQ-5).
