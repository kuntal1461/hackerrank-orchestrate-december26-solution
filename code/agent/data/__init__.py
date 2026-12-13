"""Read-only data access. Agent code must obtain evidence through ``AsOfView`` only (ADR-005)."""

from agent.data.asof import AsOfView, PeerEvidence
from agent.data.repository import DataAccessError, Repository

__all__ = ["AsOfView", "DataAccessError", "PeerEvidence", "Repository"]
