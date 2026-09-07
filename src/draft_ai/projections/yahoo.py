"""Yahoo's own season projections, per stat_id, via the league players collection."""

from __future__ import annotations

import logging
from typing import Any

from draft_ai.cache import cached_json
from draft_ai.config import Settings
from draft_ai.players import POSITIONS, norm_team
from draft_ai.projections.base import PlayerProjection, ProjectionSource
from draft_ai.yahoo.client import YahooClient
from draft_ai.yahoo.yjson import as_float, as_int

log = logging.getLogger(__name__)


def player_from_entry(p: dict[str, Any]) -> dict[str, Any]:
    """Flatten a json_f player dict into the fields we keep."""
    stats: dict[int, float] = {}
    proj = p.get("player_projected_stats") or {}
    for s in proj.get("stats") or []:
        st = s.get("stat", s)
        stats[as_int(st.get("stat_id"))] = as_float(st.get("value"))
    bye = (p.get("bye_weeks") or {}).get("week")
    return {
        "yahoo_id": str(p.get("player_id")),
        "player_key": p.get("player_key"),
        "name": (p.get("name") or {}).get("full", ""),
        "team": norm_team(p.get("editorial_team_abbr")),
        "pos": str(p.get("display_position") or p.get("primary_position") or ""),
        "primary_position": p.get("primary_position"),
        "eligible": [e.get("position") for e in p.get("eligible_positions") or [] if isinstance(e, dict)],
        "bye": as_int(bye) if bye not in (None, "") else None,
        "stats": {str(k): v for k, v in stats.items()},
        "proj_points": as_float((p.get("player_projected_points") or {}).get("total")),
        "status": p.get("status"),
        "injury_note": p.get("injury_note"),
        "is_undroppable": p.get("is_undroppable"),
    }


class YahooProjections(ProjectionSource):
    name = "yahoo"

    def __init__(self, settings: Settings, client: YahooClient, league_key: str, *, max_per_position: int = 400, force_refresh: bool = False) -> None:
        self.settings, self.client, self.league_key = settings, client, league_key
        self.max_per_position = max_per_position
        self.force_refresh = force_refresh

    def _fetch_raw(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for pos in POSITIONS:
            n = 0
            for p in self.client.iter_league_players(
                self.league_key,
                "stats;type=season;show_projected_stats=1",
                position=pos,
                filters=";sort=AR;sort_type=season",
                max_players=self.max_per_position,
                raw_prefix="yahoo_proj",
            ):
                row = player_from_entry(p)
                if row["pos"] and row["proj_points"] > 0 or pos in ("K", "DEF"):
                    rows.append(row)
                n += 1
            log.info("yahoo projections: %s -> %d players", pos, n)
        return rows

    def fetch(self) -> list[PlayerProjection]:
        entry = cached_json(self.settings.cache_dir, "yahoo_projections", self.ttl_seconds, self._fetch_raw, force_refresh=self.force_refresh)
        out: list[PlayerProjection] = []
        for r in entry.data:
            pos = r["pos"].split(",")[0] if r["pos"] else ""
            if pos not in POSITIONS:
                continue
            out.append(
                PlayerProjection(
                    source=self.name,
                    name=r["name"],
                    team=r["team"],
                    pos=pos,
                    stats={int(k): float(v) for k, v in r["stats"].items()},
                    yahoo_id=r["yahoo_id"],
                    bye=r["bye"],
                    source_points=r["proj_points"],
                    eligible=r.get("eligible") or [],
                    status=r.get("status"),
                    injury_note=r.get("injury_note"),
                )
            )
        return out
