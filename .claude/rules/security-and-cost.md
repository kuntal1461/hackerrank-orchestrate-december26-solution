# Security and cost rules

- API keys only via environment variables (`.env` is local and excluded from git and `code.zip`). Ship `.env.example` with placeholders only.
- Never print, log or trace keys, auth headers or personal data. Traces store prompts/results, not credentials.
- **Approved external spend is $0.** Keep `model_calls_enabled = false` and `limits.max_run_usd = 0`. Develop with `MockProvider` and synthetic fixtures. No real model call (paid or local), provider sign-up or batch job without explicit approval of provider, model and spend cap (ADR-004).
- Credentials are referenced only through `api_key_env` (an env-var *name*). Config files with literal keys are rejected by design. Never weaken that.
- Safeguards live in `[limits]` (ADR-010): run/case USD caps, call/tool/revision caps, token caps, dedupe, graceful stop.
- Cache LLM responses and creative descriptions on disk. Prefer prompt caching and the Batch API for the final run when approved.
- Usage (calls, tokens, cache tokens, cost) is recorded per call. `usage_report.md` must come from the real final run.
- Before packaging, scan staged files and traces for secrets (SUBMISSION.md, agent_trace_instructions.md).
- No uploads or submissions without explicit approval.
