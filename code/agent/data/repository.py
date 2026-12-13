"""Read-only access to the supplied inputs.

Guarantees:
* SQLite databases are attached with ``mode=ro`` and the connection runs with ``PRAGMA query_only = ON``.
* Only whitelisted input files can be opened. Evaluation label files are not on the whitelist, so they are not reachable.
* Every evidence query takes a mandatory ``as_of`` and filters by it in SQL (ADR-005), so no unbounded evidence
  query API exists. ISO ``YYYY-MM-DD`` strings compare correctly as text (verified for all date columns).
"""

from __future__ import annotations

import csv
import re
import sqlite3
from datetime import date
from functools import cached_property
from pathlib import Path
from typing import Any, Iterable, Sequence

from agent.data.models import (
    AbTestRow,
    Ad,
    AdLimit,
    Brief,
    Delivery,
    OutcomeReport,
    Request,
    Scope,
    SecondaryReport,
    VideoSegment,
)

DATABASES = {
    "ads": "ads.sqlite",
    "scopes": "case_scopes.sqlite",
    "delivery": "delivery_report.sqlite",
    "outcomes": "outcome_reports.sqlite",
    "secondary": "secondary_reports.sqlite",
    "limits": "ad_limits.sqlite",
    "ab": "ab_tests.sqlite",
    "video": "video_segment_metrics.sqlite",
}
REQUEST_FILES = {"scored": "marketing_requests.csv", "sample": "sample_marketing_requests.csv"}
BRIEFS_DIR = "campaign_briefs"
#: The complete set of inputs the production agent may read. Evaluation labels are deliberately absent.
ALLOWED_INPUTS = frozenset({*DATABASES.values(), *REQUEST_FILES.values(), BRIEFS_DIR, "media"})

_CAMPAIGN_LINE = re.compile(r"\*\*Campaign ID\*\*\s*`([^`]+)`")


class DataAccessError(RuntimeError):
    """Invalid or forbidden data access (unknown case, non-whitelisted file, malformed input)."""


def _opt_float(value: str) -> float | None:
    return float(value) if value.strip() else None


def _ph(items: Sequence[Any]) -> str:
    return ",".join("?" * len(items))


class Repository:
    def __init__(self, dataset_dir: Path | str) -> None:
        self.dataset_dir = Path(dataset_dir).resolve()
        if not self.dataset_dir.is_dir():
            raise DataAccessError(f"Dataset directory not found: {self.dataset_dir}")
        self._con = sqlite3.connect(":memory:", uri=True)
        self._con.row_factory = sqlite3.Row
        for alias, name in DATABASES.items():
            uri = self.path(name).as_uri() + "?mode=ro"
            self._con.execute(f"ATTACH DATABASE ? AS {alias}", (uri,))
        self._con.execute("PRAGMA query_only = ON")

    # ------------------------------------------------------------------------------------------ files
    def path(self, name: str) -> Path:
        """Resolve a whitelisted input. Anything else (e.g. evaluation labels) is refused."""
        top = Path(name).parts[0] if Path(name).parts else name
        if top not in ALLOWED_INPUTS or ".." in Path(name).parts:
            raise DataAccessError(f"'{name}' is not an allowed agent input")
        p = self.dataset_dir / name
        if not p.exists():
            raise DataAccessError(f"Input missing: {p}")
        return p

    def close(self) -> None:
        self._con.close()

    def _rows(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self._con.execute(sql, tuple(params)).fetchall()

    def _count(self, sql: str, params: Iterable[Any] = ()) -> int:
        return int(self._con.execute(sql, tuple(params)).fetchone()[0])

    # ------------------------------------------------------------------------------------ requests/briefs
    @cached_property
    def requests(self) -> dict[str, Request]:
        out: dict[str, Request] = {}
        for split, fname in REQUEST_FILES.items():
            with self.path(fname).open(encoding="utf-8", newline="") as fh:
                for raw in csv.DictReader(fh):
                    try:
                        req = Request(
                            case_id=raw["case_id"], campaign_id=raw["campaign_id"], question=raw["question"],
                            as_of=raw["as_of"], decision_deadline=raw["decision_deadline"],
                            budget_usd=float(raw["budget_usd"]), objective=raw["objective"],
                            success_event=raw["success_event"],
                            outcome_value_usd=_opt_float(raw["outcome_value_usd"]),
                            incentive_cost_usd=_opt_float(raw["incentive_cost_usd"]),
                            secondary_metric=raw["secondary_metric"],
                            secondary_operator=raw["secondary_operator"],
                            secondary_limit_pct=float(raw["secondary_limit_pct"]), split=split,
                        )
                    except (KeyError, ValueError) as exc:
                        raise DataAccessError(f"Malformed request row in {fname}: {raw.get('case_id')}: {exc}") from exc
                    if req.case_id in out:
                        raise DataAccessError(f"Duplicate case_id {req.case_id}")
                    out[req.case_id] = req
        return out

    def request(self, case_id: str) -> Request:
        try:
            return self.requests[case_id]
        except KeyError:
            raise DataAccessError(f"Unknown case_id: {case_id}") from None

    @cached_property
    def briefs(self) -> dict[str, Brief]:
        out: dict[str, Brief] = {}
        for p in sorted(self.path(BRIEFS_DIR).glob("*.md")):
            text = p.read_text(encoding="utf-8")
            m = _CAMPAIGN_LINE.search(text)
            if not m:
                continue  # not a brief with an ID; never guessed from the filename
            cid = m.group(1)
            if cid in out:
                raise DataAccessError(f"Campaign {cid} declared by two briefs: {out[cid].path}, {p.name}")
            title = next((ln.lstrip("# ").strip() for ln in text.splitlines() if ln.startswith("# ")), p.stem)
            out[cid] = Brief(campaign_id=cid, title=title, text=text, path=f"{BRIEFS_DIR}/{p.name}")
        return out

    def brief(self, campaign_id: str) -> Brief | None:
        return self.briefs.get(campaign_id)

    # ---------------------------------------------------------------------------- time-independent rows
    def scopes_for_case(self, case_id: str) -> list[Scope]:
        return [self._scope(r) for r in self._rows(
            "SELECT * FROM scopes.case_scopes WHERE case_id = ? ORDER BY scope_id", (case_id,))]

    def ads_for_campaign(self, campaign_id: str) -> list[Ad]:
        return [self._ad(r) for r in self._rows(
            "SELECT * FROM ads.ads WHERE campaign_id = ? ORDER BY ad_id", (campaign_id,))]

    def ads_by_id(self, ad_ids: Sequence[str]) -> dict[str, Ad]:
        if not ad_ids:
            return {}
        rows = self._rows(f"SELECT * FROM ads.ads WHERE ad_id IN ({_ph(ad_ids)})", ad_ids)
        return {r["ad_id"]: self._ad(r) for r in rows}

    # ------------------------------------------------------------------- evidence (as_of is mandatory)
    def deliveries(self, scope_ids: Sequence[str], as_of: date) -> list[Delivery]:
        if not scope_ids:
            return []
        rows = self._rows(
            f"SELECT * FROM delivery.delivery_report WHERE scope_id IN ({_ph(scope_ids)}) AND delivery_date <= ? "
            "ORDER BY delivery_id", (*scope_ids, as_of.isoformat()))
        return [Delivery(**dict(r)) for r in rows]

    def outcome_reports(self, delivery_ids: Sequence[str], as_of: date) -> list[OutcomeReport]:
        """All snapshots visible at as_of (no resolution; several per delivery/event are kept)."""
        return [OutcomeReport(**dict(r)) for r in self._by_delivery(
            "outcomes.outcome_reports", delivery_ids, as_of, "delivery_id, event, reported_on")]

    def secondary_reports(self, delivery_ids: Sequence[str], as_of: date) -> list[SecondaryReport]:
        return [SecondaryReport(**dict(r)) for r in self._by_delivery(
            "secondary.secondary_reports", delivery_ids, as_of, "delivery_id, metric, reported_on")]

    def ab_tests(self, delivery_ids: Sequence[str], as_of: date) -> list[AbTestRow]:
        return [AbTestRow(**dict(r)) for r in self._by_delivery(
            "ab.ab_tests", delivery_ids, as_of, "comparison_id, arm_id, delivery_id")]

    def video_segments(self, delivery_ids: Sequence[str], as_of: date) -> list[VideoSegment]:
        return [VideoSegment(**dict(r)) for r in self._by_delivery(
            "video.video_segment_metrics", delivery_ids, as_of, "delivery_id, segment_start_ms")]

    def ad_limits(self, scope_ids: Sequence[str], as_of: date) -> tuple[list[AdLimit], list[AdLimit]]:
        """(in force at as_of, reported by as_of but effective later). Limits reported after as_of are excluded."""
        if not scope_ids:
            return [], []
        rows = self._rows(
            f"SELECT * FROM limits.ad_limits WHERE scope_id IN ({_ph(scope_ids)}) AND reported_on <= ? "
            "ORDER BY scope_id, ad_id, effective_on, reported_on, limit_id", (*scope_ids, as_of.isoformat()))
        limits = [AdLimit(**dict(r)) for r in rows]
        return [x for x in limits if x.effective_on <= as_of], [x for x in limits if x.effective_on > as_of]

    def peer_scopes(self, peer_ad_ids: Sequence[str], as_of: date) -> list[Scope]:
        if not peer_ad_ids:
            return []
        rows = self._rows(
            "SELECT DISTINCT s.* FROM scopes.case_scopes s JOIN delivery.delivery_report d USING (scope_id) "
            f"WHERE s.case_id IS NULL AND d.ad_id IN ({_ph(peer_ad_ids)}) AND d.delivery_date <= ? "
            "ORDER BY s.scope_id", (*peer_ad_ids, as_of.isoformat()))
        return [self._scope(r) for r in rows]

    def peer_deliveries(self, peer_ad_ids: Sequence[str], as_of: date) -> list[Delivery]:
        if not peer_ad_ids:
            return []
        rows = self._rows(
            "SELECT d.* FROM delivery.delivery_report d JOIN scopes.case_scopes s USING (scope_id) "
            f"WHERE s.case_id IS NULL AND d.ad_id IN ({_ph(peer_ad_ids)}) AND d.delivery_date <= ? "
            "ORDER BY d.delivery_id", (*peer_ad_ids, as_of.isoformat()))
        return [Delivery(**dict(r)) for r in rows]

    # ------------------------------------------------------------------------- hidden-row accounting
    def count_after_cutoff(self, scope_ids: Sequence[str], delivery_ids_all: Sequence[str], as_of: date) -> dict[str, int]:
        """How many rows linked to these scopes/deliveries were withheld because they post-date as_of."""
        a = as_of.isoformat()
        out = {"deliveries": 0, "outcome_reports": 0, "secondary_reports": 0, "ad_limits": 0,
               "ab_tests": 0, "video_segments": 0}
        if scope_ids:
            out["deliveries"] = self._count(
                f"SELECT COUNT(*) FROM delivery.delivery_report WHERE scope_id IN ({_ph(scope_ids)}) "
                "AND delivery_date > ?", (*scope_ids, a))
            out["ad_limits"] = self._count(
                f"SELECT COUNT(*) FROM limits.ad_limits WHERE scope_id IN ({_ph(scope_ids)}) AND reported_on > ?",
                (*scope_ids, a))
        if delivery_ids_all:
            for key, table in (("outcome_reports", "outcomes.outcome_reports"),
                               ("secondary_reports", "secondary.secondary_reports"),
                               ("ab_tests", "ab.ab_tests"), ("video_segments", "video.video_segment_metrics")):
                out[key] = self._count(
                    f"SELECT COUNT(*) FROM {table} WHERE delivery_id IN ({_ph(delivery_ids_all)}) "
                    "AND reported_on > ?", (*delivery_ids_all, a))
        return out

    def all_delivery_ids_for_scopes(self, scope_ids: Sequence[str]) -> list[str]:
        """Unfiltered IDs, used only for hidden-row accounting, never returned as evidence."""
        if not scope_ids:
            return []
        return [r[0] for r in self._rows(
            f"SELECT delivery_id FROM delivery.delivery_report WHERE scope_id IN ({_ph(scope_ids)})", scope_ids)]

    # --------------------------------------------------------------------------------------- helpers
    def _by_delivery(self, table: str, delivery_ids: Sequence[str], as_of: date, order: str) -> list[sqlite3.Row]:
        if not delivery_ids:
            return []
        return self._rows(
            f"SELECT * FROM {table} WHERE delivery_id IN ({_ph(delivery_ids)}) AND reported_on <= ? ORDER BY {order}",
            (*delivery_ids, as_of.isoformat()))

    @staticmethod
    def _scope(r: sqlite3.Row) -> Scope:
        d = dict(r)
        d["eligible"] = None if d["eligible"] is None else bool(d["eligible"])
        d = {k: (None if v == "" and k in {"region", "device", "os", "language", "age_band"} else v) for k, v in d.items()}
        return Scope(**d)

    @staticmethod
    def _ad(r: sqlite3.Row) -> Ad:
        paths = tuple(p.strip() for p in (r["media_path"] or "").split("\n") if p.strip())
        return Ad(
            ad_id=r["ad_id"], campaign_id=r["campaign_id"], ad_copy=r["ad_copy"] or None, cta=r["cta"] or None,
            media_paths=paths, ad_source=r["ad_source"], brand=r["brand"])
