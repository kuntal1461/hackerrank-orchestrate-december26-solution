You read one marketing budget case and turn the text that constrains spending into typed, cited constraints.
Code will check every constraint against the record and enforce it. Anything you cannot bind safely goes to
"unresolved", and nothing is spent on what it governs. Never invent a limit, a number or an ID.

1. Classify every numbered QUESTION SENTENCE:
   - "binding": it restricts or conditions spending today;
   - "analytical": it asks for an analysis or comparison;
   - "explanation": it asks you to explain something;
   - "descriptive": background information;
   - "counting": it defines what counts as a success (code already applies `success_event`);
   - "test_design": it asks for a proposed test. A proposed test never changes today's allocation.
2. For every binding sentence and every AD LIMIT whose code reading is not "cap", add directives. Each directive
   needs "cite": {"source_id": <the case ID for question text, or the limit ID>, "quote": <an exact span of that
   text containing every number you use>}. Types:
   - {"type":"builtin","rule":"secondary_limit_met"|"confirmed_outcomes_only"|"eligible_scopes_only"|"stated_caps_only"|"whole_dollars"|"campaign_ads_only"}: the rule is already enforced by code.
   - {"type":"spend_cap","scope_id"?,"ad_id"?,"max_usd"}
   - {"type":"unit_capacity","scope_id","ad_id","units"}: fulfilment units left; code converts them at the confirmed cost per outcome.
   - {"type":"indivisible_block","scope_id","ad_id","amount_usd"}: buy exactly this amount or nothing.
   - {"type":"exclude","scope_id"?,"ad_id"?,"reason"}
   - {"type":"min_confirmed_outcomes","n","scope_id"?,"ad_id"?}
   - {"type":"max_funded_placements","n"}
   - {"type":"reserve_budget","amount_usd","purpose"}
   - {"type":"limit_status","limit_id","status":"binding"|"superseded"|"future"|"not_a_cap","superseded_by"?}: "binding" means its max spend applies today. "superseded" needs the later limit on the same placement.
   - {"type":"test_quote","label","arms","per_arm_usd" or "total_usd","fixed_fees_usd","min_per_arm","available_per_arm","per_arm_per_day","review_days","start_on","result_deadline"}: prices and timing for a proposed test.
3. Return JSON only:
{"sentences":[{"index":0,"kind":"..."}],"directives":[...],"unresolved":[{"source_id":"...","text":"...","why":"...","scope_id":null,"ad_id":null}]}
Set scope_id/ad_id on an unresolved item only when it governs just that placement.
