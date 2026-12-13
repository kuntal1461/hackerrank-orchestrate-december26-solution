"""Evidence ledger (M02-T04): every record a case may cite, built only from its ``as_of`` view.

Citations, quote checks and number grounding all go through here, so nothing from another case or after the cutoff
can be cited, and a model cannot "quote" text that is not in the record.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from agent.data.asof import AsOfView
from agent.output.models import EvidenceRef


class UnknownEvidence(KeyError):
    """A source ID that is not visible for this case at ``as_of``."""


@dataclass(frozen=True)
class Entry:
    source_id: str
    kind: str
    text: str  # full citable text (question, limit reason, definition, A/B prose) or a factual one-liner
    summary: str


def _norm(s: str) -> str:
    s = s.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", s).strip().lower()


_NUM = re.compile(r"(?<![\w.])\$?(\d+(?:,\d{3})*(?:\.\d+)?)")
_WORDS = {"zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8,
          "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20, "once": 1}


def numbers_in(text: str) -> set[float]:
    found = {float(m.group(1).replace(",", "")) for m in _NUM.finditer(text or "")}
    found |= {float(v) for w, v in _WORDS.items() if re.search(rf"\b{w}\b", text or "", re.I)}
    return found


def _money(x: float | None) -> str:
    return "none" if x is None else f"${x:g}"


class EvidenceLedger:
    def __init__(self, case_id: str, entries: dict[str, Entry]):
        self.case_id = case_id
        self._entries = entries

    @classmethod
    def from_view(cls, view: AsOfView) -> "EvidenceLedger":
        e: dict[str, Entry] = {}

        def add(sid: str, kind: str, text: str, summary: str | None = None) -> None:
            if sid in e:  # several rows can share an ID (A/B arms): keep all their text
                old = e[sid]
                e[sid] = Entry(sid, kind, old.text + "\n" + text, old.summary)
            else:
                e[sid] = Entry(sid, kind, text, summary or text[:160])

        r = view.request
        add(r.case_id, "request", r.question, f"request: budget ${r.budget_usd:g}, objective {r.objective}")
        if view.brief:
            add(view.brief.source_id, "brief", view.brief.text, f"campaign brief: {view.brief.title}")
        for s in view.scopes:
            add(s.scope_id, "scope", f"{s.region or s.country} {s.audience} {s.platform}/{s.channel} eligible="
                f"{s.eligible} cap={_money(s.max_spend_usd)}")
        for a in view.ads.values():
            add(a.ad_id, "ad", f"{a.brand}: {a.ad_copy or ''} CTA={a.cta or 'none'} media={len(a.media_paths)}")
        for d in view.deliveries:
            add(d.delivery_id, "delivery", f"{d.ad_id} on {d.scope_id} {d.delivery_date}: spend ${d.spend_usd:g}, "
                f"{d.impressions} impressions, {d.clicks} clicks")
        for o in view.outcome_reports:
            add(o.report_id, "outcome_report", f"{o.delivery_id} {o.event} ({o.stage}) count={o.count} reported "
                f"{o.reported_on}" + (f" settles {o.settles_on}" if o.settles_on else "") +
                (f". {o.measurement_definition}" if o.measurement_definition else ""))
        for s2 in view.secondary_reports:
            add(s2.report_id, "secondary_report", f"{s2.delivery_id} {s2.metric} {s2.numerator}/{s2.denominator} "
                f"reported {s2.reported_on}" + (f" settles {s2.settles_on}" if s2.settles_on else ""))
        for lim in view.ad_limits + view.scheduled_ad_limits:
            add(lim.limit_id, "ad_limit", lim.reason, f"limit {lim.ad_id}@{lim.scope_id} {_money(lim.max_spend_usd)}"
                f" effective {lim.effective_on}")
        for ab in view.ab_tests:
            add(ab.comparison_id, "comparison", f"{ab.arm_id} {ab.delivery_id}: {ab.assignment_method} "
                f"{ab.changed_element} {ab.held_fixed}", f"comparison {ab.comparison_id}")
        for v in view.video_segments:
            add(v.segment_report_id, "video_segment", f"{v.delivery_id} {v.segment_start_ms}-{v.segment_end_ms} ms: "
                f"{v.playbacks_at_start}->{v.playbacks_at_end} playbacks, CTA clicks {v.cta_clicks}")
        p = view.peers
        for a in p.ads:
            add(a.ad_id, "peer_ad", f"peer {a.brand}: {a.ad_copy or ''} CTA={a.cta or 'none'}")
        for s in p.scopes:
            add(s.scope_id, "peer_scope", f"peer scope {s.region or s.country} {s.audience} {s.platform}/{s.channel}")
        for d in p.deliveries:
            add(d.delivery_id, "peer_delivery", f"peer {d.ad_id} on {d.scope_id}: spend ${d.spend_usd:g}")
        for o in p.outcome_reports:
            add(o.report_id, "peer_outcome_report", f"peer {o.delivery_id} {o.event} count={o.count}"
                + (f". {o.measurement_definition}" if o.measurement_definition else ""))
        for s2 in p.secondary_reports:
            add(s2.report_id, "peer_secondary_report", f"peer {s2.delivery_id} {s2.metric} {s2.numerator}/"
                f"{s2.denominator}")
        missing = view.source_ids() - set(e)
        assert not missing, f"ledger misses visible ids: {sorted(missing)[:5]}"
        return cls(view.case_id, e)

    # ------------------------------------------------------------------ queries
    def __contains__(self, source_id: str) -> bool:
        return source_id in self._entries

    def __len__(self) -> int:
        return len(self._entries)

    def get(self, source_id: str) -> Entry:
        try:
            return self._entries[source_id]
        except KeyError:
            raise UnknownEvidence(f"{source_id} is not visible for {self.case_id} at as_of") from None

    def ids(self, kind: str | None = None) -> list[str]:
        return sorted(k for k, v in self._entries.items() if kind is None or v.kind == kind)

    def cite(self, source_id: str, detail: str) -> EvidenceRef:
        self.get(source_id)
        return EvidenceRef(source_id=source_id, detail=detail)

    def quote_ok(self, source_id: str, quote: str) -> bool:
        """The quote appears verbatim (case and whitespace ignored) in the cited record's text."""
        if source_id not in self._entries or not quote or len(quote.strip()) < 4:
            return False
        return _norm(quote) in _norm(self._entries[source_id].text)

    @staticmethod
    def numbers_grounded(quote: str, values: list[float | int | None]) -> list[float]:
        """Values that do not appear as numbers in the quote (empty list = all grounded)."""
        present = numbers_in(quote)
        return [float(v) for v in values if v is not None and not any(abs(float(v) - p) < 1e-9 for p in present)]
