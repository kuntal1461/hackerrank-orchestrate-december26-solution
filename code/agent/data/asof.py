"""Case-bound evidence view: the only way the agent sees dataset evidence (ADR-005).

``AsOfView.for_case`` binds one request's ``case_id``, ``campaign_id`` and ``as_of``. Every collection is
restricted to that case (its own scopes and their deliveries) or that campaign (its ads and peer benchmarks),
and to rows dated on or before ``as_of``. Snapshots are kept unresolved for M02-T02. Gaps become ``warnings``
and are never filled.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from types import MappingProxyType
from typing import Mapping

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
from agent.data.repository import Repository


@dataclass(frozen=True)
class PeerEvidence:
    ads: tuple[Ad, ...] = ()
    scopes: tuple[Scope, ...] = ()
    deliveries: tuple[Delivery, ...] = ()
    outcome_reports: tuple[OutcomeReport, ...] = ()
    secondary_reports: tuple[SecondaryReport, ...] = ()


@dataclass(frozen=True)
class AsOfView:
    request: Request
    brief: Brief | None
    scopes: tuple[Scope, ...]
    ads: Mapping[str, Ad]  # read-only; campaign catalog + any ad delivered on the case's scopes
    deliveries: tuple[Delivery, ...]
    outcome_reports: tuple[OutcomeReport, ...]
    secondary_reports: tuple[SecondaryReport, ...]
    ad_limits: tuple[AdLimit, ...]  # in force at as_of
    scheduled_ad_limits: tuple[AdLimit, ...]  # reported by as_of, effective later: known but not binding today
    ab_tests: tuple[AbTestRow, ...]
    video_segments: tuple[VideoSegment, ...]
    peers: PeerEvidence
    hidden: Mapping[str, int] = field(default_factory=dict)  # rows withheld because they post-date as_of
    warnings: tuple[str, ...] = ()

    @property
    def case_id(self) -> str:
        return self.request.case_id

    @property
    def as_of(self) -> date:
        return self.request.as_of

    @classmethod
    def for_case(cls, repo: Repository, case_id: str) -> "AsOfView":
        req = repo.request(case_id)
        as_of = req.as_of
        warnings: list[str] = []

        brief = repo.brief(req.campaign_id)
        if brief is None:
            warnings.append(f"No brief declares campaign {req.campaign_id}")

        scopes = repo.scopes_for_case(case_id)
        if not scopes:
            warnings.append("Case has no scopes; nothing is bookable")
        scope_ids = [s.scope_id for s in scopes]

        deliveries = repo.deliveries(scope_ids, as_of)
        delivery_ids = [d.delivery_id for d in deliveries]

        catalog = repo.ads_for_campaign(req.campaign_id)
        ads = {a.ad_id: a for a in catalog if a.ad_source == "campaign"}
        delivered = repo.ads_by_id(sorted({d.ad_id for d in deliveries}))
        for d in deliveries:
            ad = delivered.get(d.ad_id)
            if ad is None:
                warnings.append(f"{d.delivery_id} references unknown ad {d.ad_id}")
            elif ad.campaign_id != req.campaign_id:
                warnings.append(f"{d.delivery_id} ran {ad.ad_id} from {ad.campaign_id}, not {req.campaign_id}")
            else:
                ads[ad.ad_id] = ad

        in_force, scheduled = repo.ad_limits(scope_ids, as_of)

        peer_ads = tuple(a for a in catalog if a.ad_source == "peer")
        peer_ids = [a.ad_id for a in peer_ads]
        peer_deliveries = repo.peer_deliveries(peer_ids, as_of)
        peer_delivery_ids = [d.delivery_id for d in peer_deliveries]
        peers = PeerEvidence(
            ads=peer_ads,
            scopes=tuple(repo.peer_scopes(peer_ids, as_of)),
            deliveries=tuple(peer_deliveries),
            outcome_reports=tuple(repo.outcome_reports(peer_delivery_ids, as_of)),
            secondary_reports=tuple(repo.secondary_reports(peer_delivery_ids, as_of)),
        )

        hidden = repo.count_after_cutoff(scope_ids, repo.all_delivery_ids_for_scopes(scope_ids), as_of)

        return cls(
            request=req,
            brief=brief,
            scopes=tuple(scopes),
            ads=MappingProxyType(ads),
            deliveries=tuple(deliveries),
            outcome_reports=tuple(repo.outcome_reports(delivery_ids, as_of)),
            secondary_reports=tuple(repo.secondary_reports(delivery_ids, as_of)),
            ad_limits=tuple(in_force),
            scheduled_ad_limits=tuple(scheduled),
            ab_tests=tuple(repo.ab_tests(delivery_ids, as_of)),
            video_segments=tuple(repo.video_segments(delivery_ids, as_of)),
            peers=peers,
            hidden=MappingProxyType(hidden),
            warnings=tuple(warnings),
        )

    def source_ids(self) -> set[str]:
        """Every citable identifier visible in this view."""
        ids = {self.request.source_id}
        if self.brief:
            ids.add(self.brief.source_id)
        groups = (self.scopes, self.ads.values(), self.deliveries, self.outcome_reports, self.secondary_reports,
                  self.ad_limits, self.scheduled_ad_limits, self.ab_tests, self.video_segments, self.peers.ads,
                  self.peers.scopes, self.peers.deliveries, self.peers.outcome_reports, self.peers.secondary_reports)
        for group in groups:
            ids.update(row.source_id for row in group)
        return ids
