"""Report snapshot resolution and maturity (M02-T02, DATASET_ANALYSIS §7).

For one delivery and one event/metric, all snapshots visible at ``as_of`` are resolved into a single state:

* ``confirmed``: the latest authoritative snapshot has a count;
* ``pending``: the latest authoritative snapshot has a NULL count (a later result is expected);
* ``unavailable``: no usable report at the cutoff (missing, only provisional rows, or a zero denominator);
* ``partial_window``: a secondary rate whose measurement window has not elapsed by its report date.

Provisional rows (dashboard placeholders/exports, planning attributions, provisional completions) are never an
outcome, even when they are the latest row. Every other later snapshot replaces earlier ones, so earlier rows are
*superseded* and never added on top. Suspicious sequences are kept but flagged for the agent to judge.
"""

from __future__ import annotations

import re
from datetime import date, timedelta
from typing import Literal, Sequence

from pydantic import BaseModel, ConfigDict

from agent.data.models import OutcomeReport, SecondaryReport

DEFINITION_RULES_VERSION = "maturity-v2"

ResolvedStatus = Literal["confirmed", "pending", "unavailable", "partial_window"]

# Semantic vocabulary (ADR-013), not a lookup of known texts. Each flag names a *kind* of reporting semantics:
#   provisional        a display/working count that is not the qualifying outcome (dashboards, placeholders,
#                      planning attributions, counts that may include repeats)
#   pending_review     the qualifying count is still under review / reconciliation
#   signed_replacement a later report that explicitly replaces or corrects an earlier count
#   final              a signed, reconciled or deduplicated final count
#   partial_window     the reporting window is incomplete
#   windowed           the count covers a stated reporting window
# Text with a risk word that no rule explains is ``unrecognized_qualifier``: the value is kept but marked
# ``needs_review``, so no deterministic step may rely on it without the agent's judgement.
_RULES: tuple[tuple[str, re.Pattern[str]], ...] = tuple((flag, re.compile(p, re.I)) for flag, p in (
    ("provisional", r"\bdashboard\b[^.]*\b(placeholder|export|display|preview)\b|\bplaceholder\b|\bprovisional\b"
                    r"|\bplanning\b[^.]*\b(deck|attribution|estimate)\b|appear more than once|includes repeated"
                    r"|\b(not|never) (the )?(qualifying|signed|final)\b|\bold dashboard\b"),
    ("pending_review", r"\b(review|reconciliation|audit|verification)\b[^.]*\b(still open|pending|in progress)\b"),
    ("signed_replacement", r"\breplac(es|ing|ed)\b[^.]*\b(snapshot|count|report)\b|\b(return|signed)\b[^.]*"
                           r"\breconciliation\b[^.]*\bremoved\b|\bcorrect(ed|s|ion)\b[^.]*\b(count|report)\b"),
    ("final", r"\bfinal\b[^.]*\b(qualifying|attributed|count|outcome)|\breconciled\b|\bdeduplicated\b"
              r"|\bsigned\b[^.]*\breconciliation\b|\bowner-signed\b"),
    ("partial_window", r"\b(final|last) day is\b[^.]*\b(partial|incomplete)\b|\bpartial export\b"
                       r"|\bonly the first\b[^.]*\bhours\b|\bincomplete (day|window|export)\b"),
    ("windowed", r"\breporting window\b"),
))
# Words that change how a count may be used. If one appears and no rule matched, the text is flagged.
_RISK_WORDS = re.compile(r"dashboard|placeholder|provisional|pending|incomplete|partial|preview|planning|export"
                         r"|rolling|estimate|forecast|projected|unverified|draft|interim|preliminary|sampled"
                         r"|modelled|modeled|extrapolat", re.I)


def classify_definition(text: str | None) -> frozenset[str]:
    if not text:
        return frozenset({"plain"})
    flags = {flag for flag, pat in _RULES if pat.search(text)}
    if not flags:
        flags = {"unrecognized_qualifier"} if _RISK_WORDS.search(text) else {"descriptive"}
    return frozenset(flags)


class ResolvedReport(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    kind: Literal["outcome", "secondary"]
    delivery_id: str
    key: str  # event (outcome) or metric (secondary)
    status: ResolvedStatus
    count: int | None = None  # outcome count, or secondary numerator
    denominator: int | None = None
    window_days: int | None = None
    source_id: str | None = None  # the snapshot the value comes from
    superseded: tuple[str, ...] = ()  # earlier snapshots replaced by source_id (never counted)
    ignored: tuple[str, ...] = ()  # provisional rows that cannot be outcomes
    reported_on: date | None = None
    settles_on: date | None = None
    settles_by_deadline: bool | None = None  # pending result expected on/before the decision deadline
    last_reported_count: int | None = None  # earlier count when the latest state is pending (information only)
    flags: frozenset[str] = frozenset()
    notes: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    @property
    def needs_review(self) -> bool:
        """Ambiguous or unrecognised evidence: usable as information, never as a deterministic funding basis."""
        return bool(self.warnings) or "unrecognized_qualifier" in self.flags

    @property
    def used_source_ids(self) -> tuple[str, ...]:
        return (self.source_id,) if self.source_id else ()

    @property
    def excluded_source_ids(self) -> tuple[str, ...]:
        return self.superseded + self.ignored


def _visible(rows, as_of: date):
    keep = sorted((r for r in rows if r.reported_on <= as_of), key=lambda r: (r.reported_on, r.report_id))
    return keep, len(rows) - len(keep)


def _pending_fields(latest, deadline: date | None) -> dict:
    return {"settles_on": latest.settles_on,
            "settles_by_deadline": (latest.settles_on <= deadline) if latest.settles_on and deadline else None}


def _sequence_warnings(rows) -> list[str]:
    out = []
    days = [r.reported_on for r in rows]
    if len(days) != len(set(days)):
        out.append("two snapshots share a report date; the later report_id was used")
    return out


def resolve_outcome(rows: Sequence[OutcomeReport], delivery_id: str, event: str, as_of: date,
                    deadline: date | None = None) -> ResolvedReport:
    """Resolve the success-event outcome of one delivery. Funnel rows are never outcomes."""
    cands = [r for r in rows if r.delivery_id == delivery_id and r.event == event and r.stage == "outcome"]
    visible, future = _visible(cands, as_of)
    notes = [f"{future} snapshot(s) after as_of excluded"] if future else []
    base = dict(kind="outcome", delivery_id=delivery_id, key=event)
    classes = {r.report_id: classify_definition(r.measurement_definition) for r in visible}
    ignored = tuple(r.report_id for r in visible if "provisional" in classes[r.report_id])
    usable = [r for r in visible if "provisional" not in classes[r.report_id]]
    if ignored:
        notes.append(f"provisional row(s) ignored, never an outcome: {', '.join(ignored)}")
    if not usable:
        return ResolvedReport(**base, status="unavailable", ignored=ignored,
                              notes=tuple(notes + ["no usable outcome report at the cutoff"]))
    latest = usable[-1]
    warnings = _sequence_warnings(usable)
    flags = classes[latest.report_id]
    if "unrecognized_qualifier" in flags:
        warnings.append(f"unrecognized qualifier in {latest.report_id}: {latest.measurement_definition!r}")
    earlier_counts = [r for r in usable[:-1] if r.count is not None]
    common = dict(**base, source_id=latest.report_id, superseded=tuple(r.report_id for r in usable[:-1]),
                  ignored=ignored, reported_on=latest.reported_on, flags=flags)
    if latest.count is None:
        last = earlier_counts[-1].count if earlier_counts else None
        if last is not None:
            warnings.append(f"earlier count {last} ({earlier_counts[-1].report_id}) is superseded by a pending review")
        return ResolvedReport(**common, status="pending", last_reported_count=last, **_pending_fields(latest, deadline),
                              notes=tuple(notes), warnings=tuple(warnings))
    if earlier_counts and latest.count < earlier_counts[-1].count:
        prev = earlier_counts[-1]
        if flags & {"signed_replacement", "final"}:
            notes.append(f"{latest.report_id} replaces {prev.report_id}: {prev.count} -> {latest.count}")
        else:
            warnings.append(f"count fell {prev.count} -> {latest.count} without replacement wording "
                            f"({prev.report_id} -> {latest.report_id}); latest used")
    return ResolvedReport(**common, status="confirmed", count=latest.count, notes=tuple(notes),
                          warnings=tuple(warnings))


def resolve_secondary(rows: Sequence[SecondaryReport], delivery_id: str, metric: str, as_of: date,
                      delivery_date: date | None = None, deadline: date | None = None) -> ResolvedReport:
    cands = [r for r in rows if r.delivery_id == delivery_id and r.metric == metric]
    visible, future = _visible(cands, as_of)
    notes = [f"{future} snapshot(s) after as_of excluded"] if future else []
    base = dict(kind="secondary", delivery_id=delivery_id, key=metric)
    if not visible:
        return ResolvedReport(**base, status="unavailable", notes=tuple(notes + ["no secondary report at the cutoff"]))
    latest = visible[-1]
    warnings = _sequence_warnings(visible)
    common = dict(**base, source_id=latest.report_id, superseded=tuple(r.report_id for r in visible[:-1]),
                  denominator=latest.denominator, window_days=latest.window_days, reported_on=latest.reported_on)
    if latest.numerator is None:
        earlier = [r for r in visible[:-1] if r.numerator is not None]
        last = earlier[-1].numerator if earlier else None
        if last is not None:
            warnings.append(f"earlier numerator {last} ({earlier[-1].report_id}) is superseded by a pending review")
        return ResolvedReport(**common, status="pending", last_reported_count=last,
                              **_pending_fields(latest, deadline), notes=tuple(notes), warnings=tuple(warnings))
    if latest.denominator == 0:
        return ResolvedReport(**common, status="unavailable", count=latest.numerator,
                              notes=tuple(notes + ["zero denominator: no rate can be computed"]),
                              warnings=tuple(warnings))
    status: ResolvedStatus = "confirmed"
    if delivery_date and latest.reported_on < delivery_date + timedelta(days=latest.window_days):
        status = "partial_window"
        notes.append(f"{latest.window_days}-day window not elapsed by {latest.reported_on}")
    return ResolvedReport(**common, status=status, count=latest.numerator, notes=tuple(notes),
                          warnings=tuple(warnings))
