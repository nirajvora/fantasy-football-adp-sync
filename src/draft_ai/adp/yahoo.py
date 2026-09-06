"""Yahoo draft analysis (average_pick / percent_drafted) — same drafter population as my league."""

from __future__ import annotations

import logging
from typing import Any

from draft_ai.adp.base import ADPRecord, ADPSource
from draft_ai.cache import cached_json
from draft_ai.config import Settings
from draft_ai.players import norm_team
from draft_ai.yahoo.client import YahooClient
from draft_ai.yahoo.yjson import as_float, as_int

log = logging.getLogger(__name__)


class YahooADP(ADPSource):
    name = "yahoo"
    attribution = "Yahoo Fantasy draft analysis"

    def __init__(self, settings: Settings, client: YahooClient, league_key: str, *, max_players: int = 400, force_refresh: bool = False) -> None:
        self.settings, self.client, self.league_key, self.max_players = settings, client, league_key, max_players
        self.force_refresh = force_refresh

    def _fetch_raw(self) -> list[dict[str, Any]]:
        rows = []
        for p in self.client.iter_league_players(self.league_key, "draft_analysis", filters=";sort=AR", max_players=self.max_players, raw_prefix="yahoo_da"):
            da = p.get("draft_analysis") or {}
            avg = da.get("average_pick")
            if avg in (None, "", "-"):
                continue
            bye = (p.get("bye_weeks") or {}).get("week")
            rows.append(
                {
                    "yahoo_id": str(p.get("player_id")),
                    "name": (p.get("name") or {}).get("full", ""),
                    "team": norm_team(p.get("editorial_team_abbr")),
                    "pos": str(p.get("display_position") or p.get("primary_position") or "").split(",")[0],
                    "adp": as_float(avg),
                    "avg_round": as_float(da.get("average_round")),
                    "percent_drafted": as_float(da.get("percent_drafted")),
                    "avg_cost": as_float(da.get("average_cost")),
                    "preseason_adp": as_float(da.get("preseason_average_pick")),
                    "bye": as_int(bye) if bye not in (None, "") else None,
                }
            )
        log.info("yahoo draft analysis: %d players with ADP", len(rows))
        return rows

    def fetch(self) -> list[ADPRecord]:
        entry = cached_json(self.settings.cache_dir, "yahoo_adp", self.ttl_seconds, self._fetch_raw, force_refresh=self.force_refresh)
        return [
            ADPRecord(
                source=self.name, name=r["name"], team=r["team"], pos=r["pos"], adp=r["adp"],
                percent_drafted=r["percent_drafted"], yahoo_id=r["yahoo_id"], bye=r["bye"], fetched_at=entry.fetched_at,
            )
            for r in entry.data
            if r["adp"] > 0
        ]
