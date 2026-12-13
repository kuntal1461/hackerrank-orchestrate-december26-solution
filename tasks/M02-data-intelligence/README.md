# M02 Data intelligence

**Objective:** deterministic engines that turn the as_of view into trustworthy metrics, constraints, A/B readouts and a cited context, plus an early measurement of how far rules alone get.

**Dependencies:** M01.

**Deliverables:** metric engine, maturity resolver, constraint resolver, evidence ledger + CaseContext, A/B analyzer, baseline allocator + sample reconciliation report.

| Task | Title | Priority | Status |
|---|---|---|---|
| [M02-T01](T01-metric-engine.md) | Metric engine | P0 | DONE |
| [M02-T02](T02-snapshot-maturity.md) | Snapshot and maturity resolver | P0 | DONE |
| [M02-T03](T03-constraint-resolver.md) | Constraint binding (typed directives, validation, executor) | P0 | DONE |
| [M02-T04](T04-evidence-ledger-context.md) | Evidence ledger and case context | P0 | DONE |
| [M02-T05](T05-ab-analyzer.md) | A/B analyzer + proposed-test calculator | P0 | DONE |
| [M02-T06](T06-baseline-allocator-reconciliation.md) | Baseline allocator + sample reconciliation (thin offline pipeline) | P0 | DONE |

**Acceptance criteria (milestone):** all sample metric values recomputed exactly. Context builds for all 537 cases. Reconciliation report quantifies the gap list for M03/M05.
