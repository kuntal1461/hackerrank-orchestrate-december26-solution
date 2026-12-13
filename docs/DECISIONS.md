# Architecture Decision Records

Each ADR records context → decision → alternatives → consequences → status. Statuses: `Proposed`, `Accepted` (with date and who approved), `Provisional`, `Superseded by ADR-x`. Accepted ADRs are never rewritten silently. A change gets a new ADR that supersedes the old one.

| ADR | Title | Status |
|---|---|---|
| 001 | Hybrid LLM agent with deterministic numeric core | Accepted 2026-12-12 (user) |
| 002 | Python 3.11, stdlib sqlite3, Pydantic v2, pytest | Accepted 2026-12-12 (user) |
| 003 | Own tool-calling loop, no agent framework | Accepted 2026-12-12 (user) |
| 004 | Provider-neutral model interface; **local Ollama only**, $0 external spend | Accepted 2026-12-12 (user), revised 2026-12-12 (user: Ollama) |
| 005 | `as_of` enforced in the data layer | Accepted 2026-12-12 (user) |
| 006 | Video decoding with imageio-ffmpeg | Accepted 2026-12-12 (0.8.2 verified, M04) |
| 007 | Evaluation labels quarantined | Accepted 2026-12-12 (user) |
| 008 | Default allocation policy | Proposed (measured in M02-T06; acceptance with the M03 agent) |
| 009 | Caching and reproducibility | Proposed |
| 010 | Configurable cost and loop safeguards | Accepted 2026-12-12 (user) |
| 011 | Separately configurable model roles | Accepted 2026-12-12 (user) |
| 012 | Repository `.gitignore` | Accepted 2026-12-12 (M01-T01) |
| 013 | Snapshot resolution: latest *authoritative* snapshot | Accepted 2026-12-12 (user), incl. maturity-v2 follow-up |
| 014 | Run fingerprint and offline-mode isolation (TD-06) | Accepted 2026-12-12 (user) |
| 015 | Typed constraint binding: model proposes, code grounds and enforces | Proposed (M02-T03, pending review) |
| 016 | A/B pooling validity and proposed-test arithmetic | Proposed (M02-T05, pending review) |
| 017 | Fast production mode and independent evaluator | Accepted 2026-12-13 (user: Option 2, deadline strategy) |

## ADR-001 Hybrid LLM agent with deterministic numeric core
- **Context**: 500 cases need exact budget/cap arithmetic and strict cutoffs. Each question also carries free-text rules, prose A/B designs and limit reasons (DATASET §8–9). A purely deterministic or regex solution is not acceptable.
- **Decision**: the LLM interprets ambiguous requirements, binds free-text constraints (limit `reason`, question rules) into structured directives, selects evidence, evaluates comparisons and makes the recommendation. Deterministic engines compute every number, apply the cutoff, check constraints, run the allocation the directives specify, and validate.
- **Guard against drift into a rule engine**: directives and comparison judgements are LLM outputs with cited sources. The baseline allocator (M02-T06) exists to *measure* what rules alone miss, not to replace the agent.
- **Alternatives**: all-LLM (arithmetic errors, leakage). All-deterministic (cannot read the prose; rejected by the brief).

## ADR-002 Python 3.11, stdlib sqlite3, Pydantic v2, pytest
- Python starter. 3.11.5 installed. `tomllib`/`StrEnum` need 3.11 (guarded in `code/main.py`). pandas only in analysis/evaluation if needed.

## ADR-003 Own tool-calling loop, no agent framework
- **Decision**: a manual tool loop behind the `ModelProvider` interface. LangChain/LangGraph or other heavy frameworks are not used unless a demonstrated requirement justifies them in a new ADR.
- **Alternatives rejected**: LangChain/LangGraph (heavy, opaque traces), hosted agent runtimes (runtime billing, harder for graders to reproduce), coding-agent SDKs (more than needed).

## ADR-004 Provider-neutral model interface; no provider selected; $0 approved spend
- **Context**: Phase 0 proposed Anthropic first. The user deferred provider selection and approved **zero** external spend.
- **Decision**:
  - A `ModelProvider` protocol (`code/agent/llm/`) with provider kinds `mock`, `disabled`, `anthropic`, `openai_compatible`, `ollama`. Others can be added. Model, endpoint, credential env-var name and limits are configurable per role (ADR-011) via TOML or `ORCH_*` env vars.
  - Real providers are refused unless `model_calls_enabled = true`. Paid providers additionally need `limits.max_run_usd > 0`. Defaults are `false` and `0`. Development uses `MockProvider` and synthetic fixtures.
- **Before any real call is approved**: verify model names and official pricing. Check whether the hackathon provides credits or supported model access. Measure tokens on representative requests (no fixed per-request assumption). Compare low-cost and higher-capability models on a controlled held-out subset. Select on measured quality, latency and cost. Record this as a new ADR.
- **Consequences**: adapters are implemented in M03-T01. The Phase 0 cost table in ARCHITECTURE §7 is an unmeasured placeholder only.
- **Revision 2026-12-12 (user decision)**:
  - Ollama is the only real provider, and approved external API spend stays **$0**.
  - The adapter (`agent/llm/ollama.py`, stdlib HTTP) is local only: loopback base URLs only, with `*-cloud` / `:cloud` models refused (TD-04).
  - The pricing entry is $0; electricity and hardware are not counted.
  - Paid adapters are not implemented. The provider-neutral interface is kept so they can be added later without touching business logic.
  - Model choice per role is decided by measurement (`evaluation/model_bench.py` and the pilot) and recorded in `code/config/ollama.toml`. Every trace records the model digests.

## ADR-005 `as_of` enforced in the data layer
- All reads go through `AsOfView`. Tools cannot bypass it. Which snapshot wins follows the evidence rules (DATASET §7). Tests assert that post-cutoff rows are invisible.

## ADR-006 Video decoding with imageio-ffmpeg (accepted 2026-12-12)
- **Verified**: `imageio-ffmpeg` 0.8.2 with its bundled ffmpeg 9.0 (macOS arm64) runs in the system Python 3.11.5 and in a fresh venv. Duration, audio-stream detection and keyframe extraction work on dataset MP4s (H.264 + AAC). Media descriptions are cached per file (content hash + model + digest + prompt + options), analysed once and reused by every case.
- **Audio**: there is no local speech model, so audio is detected but not analysed, and descriptions say so explicitly.
- **Context**: no system ffmpeg. 28 MP4s (6–54 s), all with audio tracks.
- **Decision (provisional)**: `imageio-ffmpeg` (pip wheel with bundled ffmpeg) for keyframes and, if needed, audio extraction. **Finalize only after** an install and compatibility check in a fresh venv on the target environment (M04-T03).
- **Creative-analysis design requirements**: copy analysis. Image inspection. Keyframes at segment bounds. Audio extraction where necessary. Several assets per ad. Variant comparison. Evidence references to the asset and timestamps. Cache key = (asset content hash, model ID, analysis prompt version). **On demand only**, never an upfront pass over all media.
- **Audio**: transcription becomes mandatory only if M04 shows that audio carries claims, offer conditions or CTAs that affect a decision (OQ-4).
- **Alternatives**: `opencv-python-headless` (no audio), system ffmpeg (not reproducible for graders).

## ADR-007 Evaluation labels quarantined
- `sample_output.csv` is read only under `code/evaluation/` and `code/tests/`. A test asserts that `code/agent/` and `code/main.py` never reference it (`test_no_credentials_or_label_access_in_code`). Few-shot examples, if any, are synthetic.

## ADR-008 Default allocation policy (Proposed)
- Greedy by objective efficiency under nested scope/ad caps, as the deterministic executor of LLM directives. M02-T06 measures the sample match rate before acceptance. Abstention (leaving money unallocated) is the default whenever a constraint can't be established from evidence (OQ-3, OQ-6).
- **M02-T06 measurement** (deterministic baseline only, no directives): every constraint check passes on 500 scored cases. 313 cases are funded and $40,346 of $70,136 is allocated. 85 cases abstain on binding request text. On the 37 samples, allocations match in 36 cases, and the one miss under-spends (abstains). The policy is never seen over-spending. It stays *Proposed* until the agent supplies directives (M03).
- **Unit capacity** (`ad_limits.remaining_capacity`): a separate constraint. 0 units means closed. N units cap spend at N × the confirmed cost per outcome. Without a confirmed CPO the pair is not funded.

## ADR-009 Caching and reproducibility (Proposed)
- Disk cache keyed by `request_fingerprint` (provider, model, request content) for LLM responses. Creative cache per ADR-006. A re-run replays the cache. The README discloses that a fresh-cache run may differ in narrative fields.

## ADR-010 Configurable cost and loop safeguards
- **Decision**: `[limits]` configuration: `max_run_usd`, `max_case_usd`, `max_model_calls_per_case`, `max_tool_calls_per_case`, `max_revisions`, `max_input_tokens_per_call`, `max_output_tokens_per_call`, `dedupe_identical_calls`, `on_limit` (`stop_gracefully` | `skip_case`). Plus `[cache]`.
- **Status of enforcement**: config and validation done (M01-T01). Usage/cost tracking and enforcement done in M01-T03 (`agent/llm/gateway.py`, `agent/tracing/run.py`). Loop bounds wired into the tool loop in M03-T04.
- **Limit semantics (M01-T03)**: run-level limits (`max_run_usd`, a paid model without a verified price) always stop the run. Case-level limits (model/tool calls, revisions, token caps, `max_case_usd`) end that case's loop; `on_limit = skip_case` continues with the next case, `stop_gracefully` refuses all later model calls. The orchestrator still writes a row for every case and records the reason. Budget checks use a worst-case estimate (≈4 chars/token input + the full output cap) before the call and real provider usage after it.
- **Cache key**: provider, model, role, messages, output cap, prompt version, case ID, `as_of`, `CACHE_SCHEMA`. Entries are rechecked on read. `case_id = None` marks a request as case-independent (e.g. a media description) and makes it shareable.

## ADR-011 Separately configurable model roles
- Roles `agent` (primary marketing agent), `creative` (multimodal), `evaluator` (independent evaluation), `reasoning` (complex-case reasoning/correction). Each has its own provider, model, endpoint, key env var, token limits and price. An evaluator model independent of the agent model is possible by configuration.

## ADR-012 Repository `.gitignore`
- The organizers removed their `.gitignore` in `20b20e6` (it listed log, transcripts, traces, zips, `output.csv`, `submission-stage/`, `__pycache__/`). AGENTS.md still requires those to stay out of version control, so ours is a superset. It adds `.env`, local `settings.toml`, `code/traces/`, `code/.cache/`, venvs and pytest caches. Generated traces stay on disk and are packaged into `code.zip` from the filesystem.

## ADR-013 Snapshot resolution: latest *authoritative* snapshot
- **Context**: the rule "latest snapshot ≤ as_of" (DATASET §7, data-integrity rule) fails on real data. In case_323 an operational dashboard export (27, "includes repeated household submissions") is the latest visible row after a signed replacement (13). In case_164 the export would override the signed seven-day count (23).
- **Decision**: rows whose `measurement_definition` marks them provisional are never outcomes. That covers dashboard placeholders and exports, planning attributions, provisional completions, and rows that may count the same thing twice. Among the remaining rows, the latest ≤ `as_of` is selected and earlier rows are *superseded*, never added. A NULL latest row is `pending`, even if an earlier count exists. That count is kept as information only. A lower count without replacement wording, or two rows on the same day, is used but flagged for the agent. The classification phrase table is versioned (`maturity-v1`).
- **Alternatives**: plain "latest wins" (selects the dashboard export); "max count" (double-counts replaced reports); dropping ambiguous deliveries (loses evidence).
- **Consequences**: `agent/data/maturity.py` is the single resolver. The data-integrity rule reads "latest authoritative snapshot".
- **Follow-up (M02-T06, `maturity-v2`)**: the phrase table becomes semantic categories (provisional, pending review, signed replacement, final, partial window, windowed) built from generic wording, not from strings of specific cases. Wording that matches no category but contains a risk word (interim, preliminary, sampled, modelled, extrapolated, estimate, …) gets `unrecognized_qualifier`. `ResolvedReport.needs_review` is then true, the baseline never funds it, and the agent must judge it. Plain descriptive wording stays `descriptive`. Authority comes from measurement semantics, provenance, maturity and replacement wording, never from case IDs. Tests with unseen phrasings are in `tests/test_baseline.py`.

## ADR-014 Run fingerprint and offline-mode isolation (TD-06)
- **Context**: resumable rows (`RowStore`) must not survive a change that could change a prediction. Deterministic baseline rows must never pass as AI predictions.
- **Decision**: a run fingerprint (sha256) covers:
  - the agent-visible dataset bytes (`ALLOWED_INPUTS` only, labels excluded);
  - provider/model per role;
  - all `code/prompts` files;
  - the decision-relevant configuration (`model_calls_enabled`, `[limits]`, models);
  - every `code/agent/**/*.py` file;
  - the output columns;
  - the execution mode;
  - rule versions.

  Each stored row keeps `mode`, `fingerprint` and `row_hash`. `RowStore.get` returns nothing on any mismatch, so the case is recomputed. Offline mode (`--mode offline-baseline`):
  - writes only under `code/.work/offline/` and refuses the repo root or the submission folder;
  - runs only with the mock provider;
  - labels every trace and the manifest "EXPERIMENTAL DETERMINISTIC BASELINE - not AI-generated predictions; never submit".
- **Alternatives**: a manual "clear cache" (error-prone); hashing only the config (misses code and data changes).
- **Consequences**: any code edit invalidates every stored row. That is safe but recomputes everything, which is cheap offline and would be expensive with paid calls. The final paid run should freeze the code first (M07). `main.py` is not part of the fingerprint because it holds no decision logic.

## ADR-015 Typed constraint binding: model proposes, code grounds and enforces
- **Context**: binding rules live in prose (question sentences, `ad_limits.reason`). A keyword reader cannot interpret them safely, and growing it would turn it into a dataset-specific answer engine.
- **Decision**:
  - The model returns typed directives (`agent/constraints/directives.py`). Each carries a verbatim quote from a visible source, plus a class for each question sentence.
  - Code accepts a directive only if all of these hold: the quote is verbatim; every number it uses appears in the quote; its IDs belong to the case and to the cited limit; a `superseded` status names a later limit on the same placement; and it cannot turn a plain current cap into a non-cap.
  - Binding sentences and unreadable limits that no accepted directive covers become `unresolved`, and nothing is spent on what they govern.
  - Directives only tighten spending, or resolve a limit code could not read; they never create eligibility or raise a stated cap.
  - The executor reuses the baseline gates. With no model, it equals the baseline (verified on all 537 cases).
  - When the fallback reader calls a sentence binding but the model classifies it otherwise, the model's class wins and the disagreement stays in the trace, where the evaluator reviews it.
- **Consequences**: interpretation quality depends on the model (measured in M03). The keyword vocabulary is frozen (`constraints-v2`) and is only a fallback hint.
- **Amendment (2026-12-13, M03)**: local 4–8B models fail the single-call binder (0–3/8 probe checks). Binding now runs as small focused calls (`micro_binder.py`):
  - classify each sentence;
  - choose one rule per binding sentence;
  - read each unresolved limit.

  Code attaches the citations and runs the same validation. With the micro-binder, llama3.1:8b and mistral:latest pass 8/8 and qwen3-vl:4b passes 5/8. Bench `code/.work/bench/20261212T214135Z`; these are the 4 probe cases used to tune the prompts, so the result does not show the binder generalizes to other cases.

  Builtin `supported_first` added. It means "fund evidence-supported placements before any test or rollout", with no amount. It is enforced by construction, because proposed tests never change today's allocation (architecture rule). `bind_sentence.v2` also widens `secondary_limit_met` to sentences that define or clarify a safety/quality limit.

## ADR-016 A/B pooling validity and proposed-test arithmetic
- **Decision**:
  - Pooling verdicts are read per delivery from assignment wording: refill, supplemental, retry or out-of-roster → `exclude`; an open check, or an unidentified assignment problem → `review`; a documented single roster with disjoint subjects or randomized delivery → `include`.
  - Excluded and review deliveries never enter arm totals. The would-be pooled value is kept only so evaluators can detect invalid pooling.
  - `multi_element = True` blocks single-element credit; `None` means the model must judge isolation.
  - For proposed tests, code computes cost (per arm × arms + fixed fees, or a total price), the available balance, affordability and shortfall, sample feasibility, and the result date (start is day 0, plus full delivery days, plus review days). `fits_deadline` is set only when a result deadline is given. Proposed tests never change allocations.

## ADR-017 Fast production mode and independent evaluator (accepted 2026-12-13, M03-T06)
**Context.** The pilot measured about 276 s per case with every phase (18–38 h for 500 cases), against a same-day
deadline. Most of that time was the full-plan composition and revision calls (about 105 s each at about 9 tok/s).
The broad LLM evaluator did not discriminate (bench `evaluator-20261212T225446Z`: llama rejected 10/10 drafts,
with factually wrong objections; qwen3:4b approved 10/10; mistral rejected 8/10). Concurrent requests gave no
throughput gain on this machine (8.4–9.1 tok/s total for 1–3 parallel calls).
**Decision.** Production uses phases `creative,fast`:
- mistral binds constraints (micro-binder, ADR-015) only where the request has binding text or a limit the
  deterministic reader cannot resolve;
- mistral makes one short, schema-constrained judgement call where the request needs interpretation (completed
  comparisons, follow-up test design, creative change, decision deadline);
- qwen3-vl describes media only for the cases that need a judgement;
- code composes the narrative from the executed plan and the validated judgements, so the text cannot contradict
  the allocation and contains no placeholders;
- an independent Python evaluator gives one verdict with reasons per case and reports semantic and visual claims
  as `uncertain`.

The LLM evaluator and revise loop remain as an optional experimental mode (`--phases creative,decide,evaluate,revise`).
The executor also chooses among indivisible blocks and under placement-count limits by projected qualifying outcomes
(net value for `net_value`), comparing the greedy plan with plans that skip contested placements.
**Consequences.** Cases with no interpretable text are decided by code with no model call (shown as `C` in
`evaluation/evaluation.md`). The model no longer writes free prose: its judgement is limited to typed fields.
