# Data integrity rules

- Open SQLite with `file:<db>?mode=ro` URIs. Never write to `dataset/`.
- Cutoff: exclude any row with `reported_on`, `effective_on` or `delivery_date` later than `as_of`. Per (delivery, event/metric), use the **latest authoritative snapshot ≤ as_of** (provisional/dashboard rows are never outcomes, ADR-013). Signed replacements override earlier, larger counts.
- `count`/`numerator` NULL with `settles_on` → **pending** (`value: null`, `meets_limit: null`). A measured zero is `0`.
- Primary outcome = `outcome_reports` stage `outcome` with `event == success_event`. Funnel events, dashboard counts and display counts are never outcomes.
- Metrics are recomputed from counts (spend/outcomes, numerator/denominator). Stored or quoted rates are not trusted.
- Never allocate to `eligible = 0` scopes or to scopes of another case. Respect scope caps and ad limits. A 0 cap means closed.
- Don't pool A/B deliveries flagged as refill or outside the assignment roster. Credit a single element only if the comparison isolates it.
- Peer ads are benchmarks only when goal, audience and window are comparable.
- `ads.media_path` may contain several newline-separated paths.
- `sample_output.csv` is never read by `code/agent/` or `code/prompts/`.
