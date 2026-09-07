from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class PlayerProjection:
    source: str
    name: str
    team: str
    pos: str
    stats: dict[int, float]  # keyed by Yahoo stat_id
    yahoo_id: str | None = None
    bye: int | None = None
    games: float | None = None
    source_points: float | None = None  # the source's own pre-scored total, for sanity checks only
    external_ids: dict[str, str] = field(default_factory=dict)
    eligible: list[str] = field(default_factory=list)
    status: str | None = None
    injury_note: str | None = None


class ProjectionSource(ABC):
    name: str = "base"
    ttl_seconds: float = 3600.0

    @abstractmethod
    def fetch(self) -> list[PlayerProjection]:
        """Return per-stat season projections. Must raise on total failure (caller degrades)."""
