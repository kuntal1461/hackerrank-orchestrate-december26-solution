"""Evaluation-side check: recompute every decision-metric item of the official worked samples.

For each sample (ad, scope) item, the agent's metric engine is run on that case's ``AsOfView`` and compared with
the sample's spend, outcomes, primary/secondary value (±0.01), statuses and ``meets_limit``. Only this module
(evaluation side) reads the label file; the agent never sees it.
"""

from __future__ import annotations

import csv
import json

from agent.config import REPO_ROOT
from agent.data import AsOfView, Repository
from agent.metrics import compute_case_metrics

SAMPLE_LABELS = REPO_ROOT / "dataset" / "sample_output.csv"
TOL = 0.01


def _close(a, b) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(float(a) - float(b)) <= TOL


def compare_samples() -> dict:
    repo = Repository(REPO_ROOT / "dataset")
    with SAMPLE_LABELS.open(encoding="utf-8", newline="") as fh:
        labels = list(csv.DictReader(fh))
    items = 0
    diffs: list[dict] = []
    try:
        for row in labels:
            mine = {(m.ad_id, m.scope_id): m for m in compute_case_metrics(AsOfView.for_case(repo, row["case_id"]))}
            for exp in json.loads(row["decision_metrics_json"]):
                items += 1
                key = (exp["ad_variant_id"], exp["scope"]["scope_id"])
                m = mine.get(key)
                if m is None:
                    diffs.append({"case": row["case_id"], "item": key, "field": "missing"})
                    continue
                checks = {
                    "spend_usd": (_close(m.spend_usd, exp["spend_usd"]) if "spend_usd" in exp else True),
                    "qualifying_outcomes": (m.qualifying_outcomes == exp["qualifying_outcomes"]
                                            if "qualifying_outcomes" in exp else True),
                    "primary.value": _close(m.primary.value, exp["primary"]["value"]),
                    "primary.status": m.primary.status == exp["primary"]["status"],
                    "secondary.value": _close(m.secondary.value, exp["secondary"]["value"]),
                    "secondary.status": m.secondary.status == exp["secondary"]["status"],
                    "meets_limit": m.meets_limit == exp["secondary"]["meets_limit"],
                }
                for field, ok in checks.items():
                    if not ok:
                        diffs.append({"case": row["case_id"], "item": key, "field": field, "expected": exp,
                                      "got": {"spend": m.spend_usd, "outcomes": m.qualifying_outcomes,
                                              "primary": m.primary.model_dump(include={"value", "status"}),
                                              "secondary": m.secondary.model_dump(include={"value", "status"}),
                                              "meets_limit": m.meets_limit, "pooled": m.pooled}})
    finally:
        repo.close()
    return {"cases": len(labels), "items": items, "diffs": diffs}


if __name__ == "__main__":
    r = compare_samples()
    print(f"{r['cases']} cases, {r['items']} items, {len(r['diffs'])} field difference(s)")
    for d in r["diffs"][:40]:
        print(d["case"], d["item"], d["field"], "| got", d.get("got"), "| expected", d.get("expected"))
