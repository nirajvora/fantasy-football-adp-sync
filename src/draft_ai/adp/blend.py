"""Blend per-source ADP into one market price, with a disagreement metric."""

from __future__ import annotations

import statistics
from dataclasses import dataclass, field

from draft_ai.adp.base import ADPRecord

DEFAULT_WEIGHTS = {"yahoo": 0.5, "ffc_2qb": 0.2, "ffc_half_ppr": 0.1, "ffc_ppr": 0.1, "ffc_standard": 0.1, "fantasypros": 0.2}


@dataclass
class BlendedADP:
    yahoo_id: str
    per_source: dict[str, float] = field(default_factory=dict)
    blended: float | None = None
    disagreement: float | None = None  # population stdev across sources (None if < 2 sources)
    n_sources: int = 0
    percent_drafted: float | None = None
    sample_size: int | None = None


def blend_adp(records: list[ADPRecord], weights: dict[str, float] | None = None, *, missing_penalty: float | None = None) -> dict[str, BlendedADP]:
    """Weighted mean of the sources that have the player. Sources missing a player are ignored
    (weights renormalised), unless `missing_penalty` is given, in which case a source that covers
    at least one player but lacks this one contributes that ADP value (e.g. 'undrafted' = 200)."""
    weights = {**DEFAULT_WEIGHTS, **(weights or {})}
    out: dict[str, BlendedADP] = {}
    sources_seen: set[str] = set()
    for r in records:
        if not r.yahoo_id:
            continue
        sources_seen.add(r.source)
        b = out.setdefault(r.yahoo_id, BlendedADP(yahoo_id=r.yahoo_id))
        b.per_source[r.source] = r.adp
        if r.percent_drafted is not None:
            b.percent_drafted = r.percent_drafted
        if r.sample_size:
            b.sample_size = (b.sample_size or 0) + int(r.sample_size)
    for b in out.values():
        vals = dict(b.per_source)
        if missing_penalty is not None:
            for s in sources_seen:
                vals.setdefault(s, missing_penalty)
        wsum = sum(weights.get(s, 0.1) for s in vals)
        b.blended = sum(weights.get(s, 0.1) * v for s, v in vals.items()) / wsum if wsum else None
        b.n_sources = len(b.per_source)
        b.disagreement = statistics.pstdev(b.per_source.values()) if b.n_sources >= 2 else None
    return out
