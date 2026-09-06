"""Fantasy Football Calculator ADP (free API). Attribution: "ADP data courtesy of
FantasyFootballCalculator.com" — shown wherever this source is displayed."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from draft_ai.adp.base import ADPRecord, ADPSource
from draft_ai.cache import cached_json
from draft_ai.config import Settings
from draft_ai.models import LeagueRules
from draft_ai.players import norm_pos, norm_team

log = logging.getLogger(__name__)

API = "https://fantasyfootballcalculator.com/api/v1/adp/{fmt}"


def ffc_formats_for(rules: LeagueRules) -> list[str]:
    """Closest FFC buckets for the league. Superflex leagues also pull the 2-QB board because
    Yahoo/half-PPR boards underprice QBs when a second QB can start."""
    ppr = rules.scoring_summary.ppr
    base = "ppr" if ppr >= 0.75 else "half-ppr" if ppr >= 0.25 else "standard"
    return ["2qb", base] if rules.roster_summary.is_superflex else [base]


class FFCADP(ADPSource):
    attribution = "ADP data courtesy of FantasyFootballCalculator.com"

    def __init__(self, settings: Settings, fmt: str, teams: int, year: int, *, force_refresh: bool = False) -> None:
        self.settings, self.fmt, self.teams, self.year = settings, fmt, teams, year
        self.name = f"ffc_{fmt.replace('-', '_')}"
        self.force_refresh = force_refresh

    def _fetch_raw(self) -> dict[str, Any]:
        r = httpx.get(API.format(fmt=self.fmt), params={"teams": self.teams, "year": self.year}, timeout=30, headers={"User-Agent": "draft-ai/0.1 (personal draft tool)"})
        r.raise_for_status()
        data = r.json()
        if data.get("status") != "Success":
            raise RuntimeError(f"FFC returned status {data.get('status')}")
        return data

    def fetch(self) -> list[ADPRecord]:
        entry = cached_json(self.settings.cache_dir, f"ffc_{self.fmt}_{self.teams}_{self.year}", self.ttl_seconds, self._fetch_raw, force_refresh=self.force_refresh)
        data = entry.data
        meta = data.get("meta", {})
        log.info("FFC %s: %d players, %s drafts %s..%s", self.fmt, len(data.get("players", [])), meta.get("total_drafts"), meta.get("start_date"), meta.get("end_date"))
        out: list[ADPRecord] = []
        for p in data.get("players", []):
            ext = {"ffc": str(p.get("player_id"))}
            for k in ("sleeperId", "sleeper_id", "mflId", "mfl_id"):
                if p.get(k):
                    ext[k.lower().replace("id", "").rstrip("_")] = str(p[k])
            out.append(
                ADPRecord(
                    source=self.name, name=p.get("name", ""), team=norm_team(p.get("team")), pos=norm_pos(p.get("position")),
                    adp=float(p.get("adp", 0)), sample_size=p.get("times_drafted"), stdev=p.get("stdev"), high=p.get("high"), low=p.get("low"),
                    external_ids=ext, bye=p.get("bye"), fetched_at=entry.fetched_at,
                )
            )
        return out
