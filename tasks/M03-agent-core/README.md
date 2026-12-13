# M03 Agent core

**Objective:** LLM-driven orchestration: interpret each request, investigate with bound tools, compose the plan, validate and revise within bounds.

**Dependencies:** M01, M02; **ADR-004 approval (provider, model, spend cap)** before any paid call.

**Deliverables:** adapters for the approved provider(s) behind the existing `ModelProvider` interface (M01-T01), replay adapter, response cache; tool registry (TOOL_SPECIFICATION); interpreter (`RequestDirectives`); investigate loop; composer; validator-driven revision; prompts in `code/prompts/`.

| Task | Title | Priority | Status |
|---|---|---|---|
| [M03-T01](T01-ollama-adapter.md) | Local Ollama adapter (+TD-01..04) | P0 | REVIEW |
| M03-T02 | Tool registry and case/as_of binding | P0 | TODO |
| M03-T03 | Request interpreter (structured directives) | P0 | TODO |
| [M03-T04](T04-local-agent-pipeline.md) | Minimal local agent pipeline, model benchmark, pilot | P0 | REVIEW |
| [M03-T05](T05-e2e-demo.md) | End-to-end demo, qwen3:4b check, live progress | P0 | REVIEW |
| M03-T06 | Fast production mode, pilot fixes, independent evaluator, full run ([T06-fast-production.md](T06-fast-production.md)) | P0 | REVIEW |
| M03-T07 | ~~Paid model selection~~ superseded by ADR-004 (revised 2026-12-12: local Ollama only, $0); local model selection done in M03-T04/T05 | – | SUPERSEDED |

**Technical debt carried in (see docs/PROGRESS.md):** TD-01, TD-02, TD-04 → M03-T01; TD-03 → M03-T04.

Individual task files will be written when the milestone starts and the preceding milestones have settled the open questions they depend on.

**Acceptance criteria (milestone):** end-to-end run on the 37 samples (replay or approved model) yields contract-valid rows and complete traces. No label leakage (grep test).
