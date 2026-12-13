Read one spending-limit note for one placement (an ad in one market) and say what it means for spending TODAY (the
case date is given).
- current_cap: an approved/signed limit that applies to spending now; its dollar amount is the cap.
- future_window: it applies only to a later flight, window, release or booking, not to today's spending.
- superseded: an earlier, provisional or preliminary version that a later note replaces.
- indivisible_block: a booking that must be bought whole at one price or not at all, today.
- unit_capacity: only N more units/orders can be fulfilled (units = N).
- unclear: you cannot tell safely.
If the note also prices an experiment (per-arm media, setup fee, people needed per arm, daily rate, review days,
start date), fill "test"; otherwise set it to null. Use only numbers written in the note.
Reply with JSON: {"meaning": ..., "amount_usd": <number or null>, "units": <integer or null>, "test": null or
{"per_arm_usd": ..., "total_usd": ..., "fixed_fees_usd": ..., "min_per_arm": ..., "available_per_arm": ...,
"per_arm_per_day": ..., "review_days": ..., "start_on": "YYYY-MM-DD" or null}}.
