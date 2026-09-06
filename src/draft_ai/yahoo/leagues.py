"""Phase 0: list the logged-in user's NFL leagues for the current season."""

from __future__ import annotations

import logging
from typing import Any

from pydantic import BaseModel

from draft_ai.yahoo.client import YahooClient
from draft_ai.yahoo.yjson import as_bool, as_int

log = logging.getLogger(__name__)


class LeagueSummary(BaseModel):
    league_key: str
    league_id: str
    name: str
    season: int
    num_teams: int
    draft_status: str
    draft_type: str | None = None
    is_auction_draft: bool | None = None
    scoring_type: str | None = None
    url: str | None = None
    game_key: str | None = None


def parse_leagues(payload: dict[str, Any]) -> list[LeagueSummary]:
    """Parse `/users;use_login=1/games;game_keys=nfl/leagues;out=settings` (format=json_f)."""
    out: list[LeagueSummary] = []
    fc = payload.get("fantasy_content", payload)
    for user_entry in fc.get("users") or []:
        user = user_entry.get("user", user_entry)
        for game_entry in user.get("games") or []:
            game = game_entry.get("game", game_entry)
            for league_entry in game.get("leagues") or []:
                league = league_entry.get("league", league_entry)
                settings = league.get("settings") or {}
                out.append(
                    LeagueSummary(
                        league_key=str(league.get("league_key")),
                        league_id=str(league.get("league_id")),
                        name=str(league.get("name", "")),
                        season=as_int(league.get("season")),
                        num_teams=as_int(league.get("num_teams")),
                        draft_status=str(league.get("draft_status", "unknown")),
                        draft_type=settings.get("draft_type"),
                        is_auction_draft=as_bool(settings["is_auction_draft"]) if "is_auction_draft" in settings else None,
                        scoring_type=league.get("scoring_type"),
                        url=league.get("url"),
                        game_key=str(game.get("game_key")) if game.get("game_key") is not None else None,
                    )
                )
    return out


def fetch_leagues(client: YahooClient) -> list[LeagueSummary]:
    payload = client.get("users;use_login=1/games;game_keys=nfl/leagues;out=settings", raw_name="user_leagues")
    leagues = parse_leagues(payload)
    if not leagues:
        log.warning("No leagues parsed; raw payload saved to data/raw/user_leagues.json")
    return leagues
