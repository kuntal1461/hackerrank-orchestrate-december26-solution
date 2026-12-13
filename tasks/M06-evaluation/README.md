# M06 Evaluation

**Objective:** An independent evaluator over the full scored run, producing one verdict per case and the usage report.

**Dependencies:** M01-T03/T04 (traces, contract); M02–M05 for full coverage.

**Deliverables:** Checks E1–E10 (+ optional E11 judge with approval), sample regression dashboard, `evaluation/evaluation.md` writer (500 verdicts with reasons and trace steps), `evaluation/usage_report.md` generator.

| Task | Title | Priority | Status |
|---|---|---|---|
| M06-T01 | Deterministic check suite E1–E10 | P0 | TODO |
| M06-T02 | Sample regression harness and report | P0 | TODO |
| M06-T03 | Per-case verdict writer (evaluation.md) | P0 | TODO |
| M06-T04 | Usage report generator | P0 | TODO |
| M06-T05 | Optional LLM judge (E11) | P2 | TODO |

Individual task files will be written when the milestone starts and the preceding milestones have settled the open questions they depend on.

**Acceptance criteria (milestone):** `evaluation.md` has exactly 500 verdicts. `usage_report.md` numbers match the trace totals of the final run.
