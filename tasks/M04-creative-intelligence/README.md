# M04 Creative intelligence

**Objective:** Ground creative recommendations and proposed tests in what viewers actually saw: copy lines, image details and video moments aligned to segment metrics.

**Dependencies:** M03 (tools/LLM client); ADR-006 decoder decision.

**Deliverables:** On-demand analysis only, cached by (asset content hash, model ID, prompt version) per ADR-006. Media catalog (multi-path), image inspection, video keyframes at segment bounds, per-asset description cache, creative recommendation + new-creative brief generator, proposed-test designer using `plan_test_feasibility`.

| Task | Title | Priority | Status |
|---|---|---|---|
| M04-T01 | Media catalog and asset metadata | P1 | TODO |
| M04-T02 | Image inspection (vision, cached) | P1 | TODO |
| M04-T03 | Video keyframes aligned to segments + ADR-006 compatibility check (fresh venv) + OQ-4 audio investigation | P1 | TODO |
| M04-T04 | Creative recommendations and new-creative briefs | P1 | TODO |
| M04-T05 | Proposed-test designer with cost/timing feasibility | P0 | TODO |

Individual task files will be written when the milestone starts and the preceding milestones have settled the open questions they depend on.

**Acceptance criteria (milestone):** E8 creative grounding passes on all samples with creative asks. Feasibility fields correct on case_636/case_637. No description of unseen media.
