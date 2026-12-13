"""Builds a tiny synthetic dataset with the *real* table schemas (copied read-only from dataset/), so boundary
conditions can be pinned exactly. All IDs and values are invented and unrelated to sample answers."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from agent.data.repository import DATABASES

REQ_HEADER = ["case_id", "campaign_id", "question", "as_of", "decision_deadline", "budget_usd", "objective",
              "success_event", "outcome_value_usd", "incentive_cost_usd", "secondary_metric",
              "secondary_operator", "secondary_limit_pct"]
AS_OF = "2030-03-10"


def _schema(real_dir: Path, db: str) -> list[str]:
    con = sqlite3.connect(f"file:{real_dir / db}?mode=ro", uri=True)
    try:
        return [r[0] for r in con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND sql IS NOT NULL")]
    finally:
        con.close()


def build(real_dir: Path, out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    rows: dict[str, list[tuple[str, tuple]]] = {
        "case_scopes.sqlite": [
            ("case_scopes", ("sc_a", "c_main", "US", "Alpha", "aud", "Facebook", "facebook_feed", "mobile", "iOS", None, "18+", 1, 100.0)),
            ("case_scopes", ("sc_b", "c_main", "US", "Beta", "aud", "Facebook", "facebook_feed", "mobile", "iOS", None, "18+", 0, None)),
            ("case_scopes", ("sc_other", "c_other", "US", "Alpha", "aud", "Facebook", "facebook_feed", "mobile", "iOS", None, "18+", 1, 50.0)),
            ("case_scopes", ("sc_peer", None, "US", "Alpha", "aud", "Instagram", "ig_feed", None, None, "en", None, None, None)),
        ],
        "ads.sqlite": [
            ("ads", ("ad_x", "camp_1", "Copy X", "Shop", "media/x.mp4\nmedia/x2.jpg", "campaign", "Brand")),
            ("ads", ("ad_y", "camp_1", "Copy Y", "Shop", "", "campaign", "Brand")),
            ("ads", ("ad_foreign", "camp_2", "Other", "Go", "", "campaign", "Else")),
            ("ads", ("ad_peer", "camp_1", "Peer copy", None, "", "peer", "PeerCo")),
        ],
        "delivery_report.sqlite": [
            ("delivery_report", ("dl_1", "sc_a", "2030-03-01", 1000, 20, 25, None, 50.0, "ad_x")),
            ("delivery_report", ("dl_2", "sc_a", AS_OF, 900, 10, 12, None, 40.0, "ad_y")),          # on the cutoff day
            ("delivery_report", ("dl_future", "sc_a", "2030-03-11", 800, 9, 9, None, 30.0, "ad_x")),  # day after
            ("delivery_report", ("dl_inel", "sc_b", "2030-03-02", 700, 30, 30, None, 35.0, "ad_x")),
            ("delivery_report", ("dl_bad", "sc_a", "2030-03-03", 100, 1, 1, None, 5.0, "ad_foreign")),
            ("delivery_report", ("dl_other", "sc_other", "2030-03-01", 600, 6, 6, None, 20.0, "ad_x")),
            ("delivery_report", ("dl_peer", "sc_peer", "2030-03-01", 5000, 50, 50, None, 300.0, "ad_peer")),
        ],
        "outcome_reports.sqlite": [
            ("outcome_reports", ("or_1", "dl_1", "good_event", "outcome", 10, "2030-03-05", None, None)),
            ("outcome_reports", ("or_1b", "dl_1", "good_event", "outcome", 8, AS_OF, None, "Signed review replacing the cumulative snapshot")),
            ("outcome_reports", ("or_1c", "dl_1", "good_event", "outcome", 7, "2030-03-12", None, None)),  # future
            ("outcome_reports", ("or_2", "dl_2", "good_event", "outcome", None, "2030-03-09", "2030-03-14", "Qualification review still open for this cohort.")),
            ("outcome_reports", ("or_2z", "dl_2", "start", "funnel", 0, "2030-03-09", None, None)),
            ("outcome_reports", ("or_fut", "dl_future", "good_event", "outcome", 3, "2030-03-12", None, None)),
            ("outcome_reports", ("or_other", "dl_other", "good_event", "outcome", 99, "2030-03-02", None, None)),
            ("outcome_reports", ("or_peer", "dl_peer", "next_step", "funnel", 400, "2030-03-04", None, None)),
        ],
        "secondary_reports.sqlite": [
            ("secondary_reports", ("sr_1", "dl_1", "bad_rate", 1, 20, 7, "2030-03-08", None)),
            ("secondary_reports", ("sr_2p", "dl_2", "bad_rate", None, 15, 7, AS_OF, "2030-03-13")),
            ("secondary_reports", ("sr_2f", "dl_2", "bad_rate", 0, 15, 7, "2030-03-13", None)),  # settles after cutoff
        ],
        "ad_limits.sqlite": [
            ("ad_limits", ("al_now", "sc_a", "ad_x", 30.0, None, "2030-03-01", "2030-03-01", "Signed clearance.")),
            ("ad_limits", ("al_sched", "sc_a", "ad_x", 60.0, None, "2030-03-20", "2030-03-09", "Next allocation window.")),
            ("ad_limits", ("al_late", "sc_a", "ad_y", 10.0, 3, "2030-03-11", "2030-03-11", "Reported after cutoff.")),
            ("ad_limits", ("al_other", "sc_other", "ad_x", 5.0, None, "2030-03-01", "2030-03-01", "Other case.")),
        ],
        "ab_tests.sqlite": [
            ("ab_tests", ("ab_1", "arm_01", "dl_1", "random", "control", "audience", "2030-03-09")),
            ("ab_tests", ("ab_1", "arm_02", "dl_2", "random", "treatment", "audience", "2030-03-09")),
            ("ab_tests", ("ab_late", "arm_01", "dl_1", "random", "x", "y", "2030-03-15")),
        ],
        "video_segment_metrics.sqlite": [
            ("video_segment_metrics", ("vs_1", "dl_1", 0, 3000, 100, 60, 4, "2030-03-02")),
            ("video_segment_metrics", ("vs_late", "dl_1", 3000, 6000, 60, 40, None, "2030-03-11")),
        ],
    }
    for db in DATABASES.values():
        con = sqlite3.connect(out / db)
        for stmt in _schema(real_dir, db):
            con.execute(stmt)
        for table, values in rows.get(db, []):
            con.execute(f"INSERT INTO {table} VALUES ({','.join('?' * len(values))})", values)
        con.commit()
        con.close()

    def write_requests(name: str, reqs: list[dict]) -> None:
        with (out / name).open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, REQ_HEADER, lineterminator="\n")
            w.writeheader()
            w.writerows(reqs)

    base = dict(question="q", as_of=AS_OF, decision_deadline="2030-03-12", budget_usd="100", objective="cost_per_outcome",
                success_event="good_event", outcome_value_usd="", incentive_cost_usd="", secondary_metric="bad_rate",
                secondary_operator="<=", secondary_limit_pct="10")
    write_requests("marketing_requests.csv", [
        {**base, "case_id": "c_main", "campaign_id": "camp_1"},
        {**base, "case_id": "c_other", "campaign_id": "camp_1", "as_of": "2030-03-01"},
        {**base, "case_id": "c_empty", "campaign_id": "camp_missing"},
    ])
    write_requests("sample_marketing_requests.csv", [])
    (out / "campaign_briefs").mkdir(exist_ok=True)
    (out / "campaign_briefs" / "brand.md").write_text("# Brand · Test\n\n- **Campaign ID** `camp_1`\n", encoding="utf-8")
    (out / "media").mkdir(exist_ok=True)
    (out / "sample_output.csv").write_text("case_id\nSECRET_LABEL\n", encoding="utf-8")  # must stay unreachable
    return out
