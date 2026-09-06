from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field


@dataclass
class ADPRecord:
    source: str
    name: str
    team: str
    pos: str
    adp: float
    sample_size: int | None = None
    stdev: float | None = None
    high: float | None = None
    low: float | None = None
    percent_drafted: float | None = None
    yahoo_id: str | None = None
    external_ids: dict[str, str] = field(default_factory=dict)
    bye: int | None = None
    fetched_at: float | None = None


class ADPSource(ABC):
    name: str = "base"
    ttl_seconds: float = 3600.0
    attribution: str = ""

    @abstractmethod
    def fetch(self) -> list[ADPRecord]:
        """Return ADP records; raise on total failure (caller degrades)."""
