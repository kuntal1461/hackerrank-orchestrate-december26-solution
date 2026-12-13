One sentence from a client's question restricts spending. Choose the rule it states:
- min_confirmed_outcomes: a placement needs at least N confirmed outcomes before it gets money (number = N).
- max_funded_placements: at most N placements or bookings may be funded (number = N).
- spend_cap: at most $N may be spent (number = N; scope_id/ad_id if it names one).
- reserve_budget: keep a stated dollar amount $N aside, not spent now (number = N). Only when a dollar amount is written.
- exclude: do not fund the named scope or ad.
- secondary_limit_met: spend only where safety/quality limits are met. Also any sentence that states, defines or clarifies such a limit (a minimum or maximum rate, a zero-incident requirement, how the rate is computed, or that several limits each apply).
- confirmed_outcomes_only: spend only on confirmed (not pending) results.
- eligible_scopes_only: spend only on eligible audiences.
- stated_caps_only: spend only within the approved caps.
- supported_first: fund the placements the evidence already supports first (before any test or new rollout), without a dollar amount.
- other: none of these fits exactly.
Use only numbers written in the sentence. Reply with JSON: {"rule": ..., "number": <number or null>, "scope_id": <id or null>, "ad_id": <id or null>}.
