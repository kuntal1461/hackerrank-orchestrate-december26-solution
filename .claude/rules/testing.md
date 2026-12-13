# Testing rules

- `pytest` under `code/tests/`. Every engine (as_of filter, snapshots, metrics, constraints, allocator, feasibility, serializer, validator) gets unit tests with hand-built fixtures.
- LLM-dependent code is tested with the replay/fake adapter. No paid calls in tests.
- Sample regression (37 cases) lives in `code/evaluation/` and is the only consumer of `sample_output.csv`.
- A label-leak test greps `code/agent` and `code/prompts` for sample-only IDs and `sample_output`.
- Contract test on every generated `output.csv` (header, 500 IDs, JSON arrays, LF, UTF-8).
- Record the exact command and the real result in the task's "Validation results". Never claim an unexecuted pass.
