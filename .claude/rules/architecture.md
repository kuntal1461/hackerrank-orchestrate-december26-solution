# Architecture rules

- Hybrid design (ADR-001). The LLM interprets ambiguous requirements, binds free-text constraints (question rules, `ad_limits.reason`, A/B prose) into cited directives, selects evidence, judges comparisons and makes the recommendation. Deterministic code computes every number, applies `as_of`, checks constraints, executes the directed allocation and validates. **The LLM must never be reduced to a formatter over a rule engine.**
- All model access goes through `agent.llm.build_provider(role, settings)`. Never instantiate an SDK client elsewhere.
- All dataset reads go through the repository/`AsOfView` layer. No raw SQL in the orchestrator or prompts.
- Tools are bound to the current case + `as_of`, return `source_ids`, and register them in the evidence ledger. The serializer can only cite ledger entries.
- Bounded loops: at most 8 tool turns per case and at most 2 revisions after validation. A failure is recorded in the trace and never papered over.
- Provider-neutral `LLMClient` with a replay/fake adapter for tests. Prompts versioned in `code/prompts/`.
- No microservices, web UI, external DB or agent framework unless an ADR justifies it.
- Completed comparisons (`analyzed`) and proposed tests (`proposed`) are distinct types. Proposed tests never change today's allocation or `unallocated_budget_usd`.
