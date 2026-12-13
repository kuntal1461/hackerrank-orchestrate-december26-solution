You bind free-text constraints for one marketing budget case into structured directives.

Inputs follow: the client's question sentences that constrain spending, and the spending-limit notes that a
deterministic reader could not interpret. Use only these inputs. Do not invent limits or numbers.

Return JSON only: {"directives": [{"applies_to": "<scope_id|ad_id|case>", "rule": "<short restatement>",
"effect": "<block|cap_usd|require_min_outcomes|require_metric|other>", "value": <number or null>,
"source": "<sentence or limit_id>"}], "unresolved": ["<anything you cannot bind safely>"]}

If a constraint cannot be bound safely, list it under "unresolved". Unresolved constraints mean no spending on
what they govern.
