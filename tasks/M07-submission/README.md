# M07 Submission

**Objective:** Produce and package the official deliverables exactly as SUBMISSION.md requires.

**Dependencies:** M06. **Explicit user approval** for the paid full run and for any upload.

**Deliverables:** Final full run → `output.csv`; solution README; staged `code.zip` (no dataset/venv/caches/secrets/nested zips); `agent-trace.zip` + `chat_transcript.zip`; verification listings.

| Task | Title | Priority | Status |
|---|---|---|---|
| M07-T01 | Final full run and reproducibility check | P0 | TODO |
| M07-T02 | Solution README (setup, one command, comparisons, evaluator, costs, nondeterminism) | P0 | TODO |
| M07-T03 | Stage and build code.zip | P0 | TODO |
| M07-T04 | Export traces, build chat_transcript.zip | P0 | TODO |
| M07-T05 | Pre-upload checklist (manual or MCP, user decides) | P0 | TODO |

**Technical debt carried in (see docs/PROGRESS.md):** TD-05 → M07-T01. Packaging must copy the final run's `code/traces/<run_id>/` into `code.zip` (it is git-ignored) and exclude `code/.cache/` and `code/.work/`.

Individual task files will be written when the milestone starts and the preceding milestones have settled the open questions they depend on.

**Acceptance criteria (milestone):** All SUB checklists pass on extracted archives. The user has approved before upload.
