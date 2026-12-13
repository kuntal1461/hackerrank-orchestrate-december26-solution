# Roadmap

Milestones live in `tasks/`. Each has a README with objective, dependencies, deliverables, tasks and acceptance criteria. Priorities: **P0** = needed for a valid submission, **P1** = score quality, **P2** = polish.

```mermaid
flowchart LR
  M01[M01 Foundation] --> M02[M02 Data intelligence]
  M02 --> M05[M05 Budget optimization]
  M01 --> M03[M03 Agent core]
  M02 --> M03
  M03 --> M04[M04 Creative intelligence]
  M05 --> M03b[M03 compose/validate]
  M02 --> M06[M06 Evaluation]
  M03 & M04 & M05 --> M06
  M06 --> M07[M07 Submission]
```

| Milestone | Priority | Key deliverables | Exit criteria | Depends on |
|---|---|---|---|---|
| M00 Phase 0 (**DONE** 2026-12-12) | P0 | Requirements, dataset analysis, architecture, knowledge base | Approved by the user. See `tasks/M00-phase0/README.md` | — |
| M01 Foundation | P0 | `code/` package skeleton, deps manifest, config template, `.gitignore`, read-only repository + `AsOfView`, tracer/usage tracker, output models + CSV writer + contract validator | Unit tests green. Contract validator rejects malformed rows. Post-cutoff rows provably invisible | — |
| M02 Data intelligence | P0 | Metric engine, snapshot/maturity resolver, constraint resolver, evidence ledger + CaseContext, A/B analyzer, **deterministic baseline allocator + sample reconciliation report** | Baseline reproduces sample allocations at a measured rate. All metric values in samples recomputed exactly | M01 |
| M03 Agent core | P0 | Adapters behind the M01 provider interface (+ replay), tool registry, request interpreter, investigate loop, composer, bounded revision, model selection (T07) | Mock end-to-end run on samples with valid contract output and complete traces. Real-model runs only after spend approval | M01, M02; ADR-004 approval for T07 |
| M04 Creative intelligence | P1 | Media catalog, image inspection, video keyframes at segment bounds, description cache, creative recs + proposed-test designer with feasibility | Creative claims grounded (E8) on samples with creative asks (case_01, 30, 32–34, 636, 637) | M03 |
| M05 Budget optimization | P0 | Directive-aware allocator (min outcomes, indivisible blocks, net value + incentives, capacity), what-if/stress tools, reconciliation | E5/E6 100% on samples. Allocation exact-match ≥ 90% | M02 |
| M06 Evaluation | P0 | Deterministic checks E1–E10, sample regression report, per-case verdict writer, usage report generator, optional judge | `evaluation.md` with 500 verdicts. `usage_report.md` from the real run | M02–M05 |
| M07 Submission | P0 | Full run, solution README, `code.zip`, `chat_transcript.zip` (`log.txt` + `agent-trace.zip`) | SUB checklists pass. **User approval before any upload** | M06 |

Recommended order of execution: M01 → M02 (with baseline allocator early, as a measurement of assumption A-4) → M05 → M03 → M04 → M06 → M07. Evaluation checks (M06-T01) can start in parallel once M01-T04 exists.
