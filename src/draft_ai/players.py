"""Canonical player records and the cross-source identity map (Yahoo player_id is the primary key)."""

from __future__ import annotations

import logging
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from rapidfuzz import fuzz, process

log = logging.getLogger(__name__)

POSITIONS = ("QB", "RB", "WR", "TE", "K", "DEF")

TEAM_ALIASES = {
    "JAC": "JAX", "WSH": "WAS", "LA": "LAR", "OAK": "LV", "SD": "LAC", "STL": "LAR", "HST": "HOU", "BLT": "BAL",
    "CLV": "CLE", "ARZ": "ARI", "NOS": "NO", "NOR": "NO", "GNB": "GB", "KAN": "KC", "SFO": "SF", "TAM": "TB",
    "NWE": "NE", "LVR": "LV", "FA": "", "NONE": "",
}
# NFL city/nickname -> abbreviation, for DST matching across sources.
TEAM_NAMES = {
    "arizona": "ARI", "cardinals": "ARI", "atlanta": "ATL", "falcons": "ATL", "baltimore": "BAL", "ravens": "BAL",
    "buffalo": "BUF", "bills": "BUF", "carolina": "CAR", "panthers": "CAR", "chicago": "CHI", "bears": "CHI",
    "cincinnati": "CIN", "bengals": "CIN", "cleveland": "CLE", "browns": "CLE", "dallas": "DAL", "cowboys": "DAL",
    "denver": "DEN", "broncos": "DEN", "detroit": "DET", "lions": "DET", "green bay": "GB", "packers": "GB",
    "houston": "HOU", "texans": "HOU", "indianapolis": "IND", "colts": "IND", "jacksonville": "JAX", "jaguars": "JAX",
    "kansas city": "KC", "chiefs": "KC", "las vegas": "LV", "raiders": "LV", "los angeles chargers": "LAC",
    "chargers": "LAC", "los angeles rams": "LAR", "rams": "LAR", "miami": "MIA", "dolphins": "MIA",
    "minnesota": "MIN", "vikings": "MIN", "new england": "NE", "patriots": "NE", "new orleans": "NO", "saints": "NO",
    "new york giants": "NYG", "giants": "NYG", "new york jets": "NYJ", "jets": "NYJ", "philadelphia": "PHI",
    "eagles": "PHI", "pittsburgh": "PIT", "steelers": "PIT", "san francisco": "SF", "49ers": "SF", "seattle": "SEA",
    "seahawks": "SEA", "tampa bay": "TB", "buccaneers": "TB", "tennessee": "TEN", "titans": "TEN",
    "washington": "WAS", "commanders": "WAS",
}
_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v"}


def norm_team(team: str | None) -> str:
    t = (team or "").strip().upper()
    return TEAM_ALIASES.get(t, t)


def norm_pos(pos: str | None) -> str:
    p = (pos or "").strip().upper()
    if p in ("DST", "D/ST", "D", "DEF", "DE"):
        return "DEF"
    if p in ("PK",):
        return "K"
    return re.sub(r"\d+$", "", p)  # "RB1" -> "RB"


def norm_name(name: str) -> str:
    s = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
    s = s.lower().replace("'", "").replace(".", "").replace("-", " ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    parts = [p for p in s.split() if p not in _SUFFIXES]
    return " ".join(parts)


def dst_team_from_name(name: str) -> str | None:
    n = norm_name(name).replace(" defense", "").replace(" dst", "").replace(" d st", "").strip()
    for key in sorted(TEAM_NAMES, key=len, reverse=True):
        if n == key or n.endswith(" " + key) or n.startswith(key + " "):
            return TEAM_NAMES[key]
    return None


@dataclass
class Player:
    yahoo_id: str
    name: str
    team: str
    pos: str
    bye: int | None = None
    eligible: list[str] = field(default_factory=list)
    external_ids: dict[str, str] = field(default_factory=dict)  # e.g. {"sleeper": "...", "mfl": "...", "ffc": "..."}

    @property
    def key(self) -> str:
        return self.yahoo_id


@dataclass
class MatchResult:
    player: Player | None
    method: str  # exact | name | fuzzy | dst-team | external-id | unresolved
    score: float = 100.0


class PlayerIndex:
    """Resolves (name, team, pos) or external ids from any source to a Yahoo player."""

    def __init__(self, players: list[Player]) -> None:
        self.players = players
        self.by_id = {p.yahoo_id: p for p in players}
        self._by_name_pos: dict[tuple[str, str], list[Player]] = {}
        self._by_name: dict[str, list[Player]] = {}
        self._by_dst_team: dict[str, Player] = {}
        self._ext: dict[tuple[str, str], Player] = {}
        for p in players:
            n = norm_name(p.name)
            self._by_name_pos.setdefault((n, p.pos), []).append(p)
            self._by_name.setdefault(n, []).append(p)
            if p.pos == "DEF" and p.team:
                self._by_dst_team[norm_team(p.team)] = p
            for src, ext_id in p.external_ids.items():
                self._ext[(src, str(ext_id))] = p
        self._fuzzy_choices: dict[str, dict[str, Player]] = {}
        for p in players:
            self._fuzzy_choices.setdefault(p.pos, {})[f"{norm_name(p.name)}|{p.yahoo_id}"] = p
        self.unresolved: list[dict[str, str]] = []

    def register_external(self, src: str, ext_id: str, player: Player) -> None:
        self._ext[(src, str(ext_id))] = player
        player.external_ids[src] = str(ext_id)

    def match(
        self,
        name: str,
        pos: str | None = None,
        team: str | None = None,
        *,
        external: dict[str, str] | None = None,
        source: str = "?",
        min_score: float = 88.0,
    ) -> MatchResult:
        for src, ext_id in (external or {}).items():
            p = self._ext.get((src, str(ext_id)))
            if p:
                return MatchResult(p, "external-id")
        pos_n = norm_pos(pos) if pos else None
        team_n = norm_team(team) if team else None
        if pos_n == "DEF":
            t = team_n or dst_team_from_name(name)
            if t and t in self._by_dst_team:
                return MatchResult(self._by_dst_team[t], "dst-team")
        n = norm_name(name)
        cands = self._by_name_pos.get((n, pos_n), []) if pos_n else self._by_name.get(n, [])
        if not cands and pos_n:
            cands = self._by_name.get(n, [])
        if len(cands) == 1:
            return MatchResult(cands[0], "exact" if pos_n else "name")
        if len(cands) > 1:
            if team_n:
                by_team = [c for c in cands if norm_team(c.team) == team_n]
                if len(by_team) == 1:
                    return MatchResult(by_team[0], "exact")
            self._log_unresolved(source, name, pos, team, f"ambiguous: {[c.yahoo_id for c in cands]}")
            return MatchResult(None, "unresolved", 0.0)
        # fuzzy within position (or all positions)
        pools = [self._fuzzy_choices.get(pos_n, {})] if pos_n else list(self._fuzzy_choices.values())
        best: tuple[float, Player] | None = None
        for pool in pools:
            if not pool:
                continue
            hit = process.extractOne(n, {k: k.split("|")[0] for k in pool}, scorer=fuzz.WRatio)
            if hit and hit[1] >= min_score:
                cand = pool[hit[2]]
                score = hit[1] + (3 if team_n and norm_team(cand.team) == team_n else 0)
                if best is None or score > best[0]:
                    best = (score, cand)
        if best:
            log.debug("fuzzy match %s %s -> %s (%.0f)", source, name, best[1].name, best[0])
            return MatchResult(best[1], "fuzzy", best[0])
        self._log_unresolved(source, name, pos, team, "no candidate")
        return MatchResult(None, "unresolved", 0.0)

    def _log_unresolved(self, source: str, name: str, pos: str | None, team: str | None, why: str) -> None:
        self.unresolved.append({"source": source, "name": name, "pos": pos or "", "team": team or "", "why": why})
        log.debug("unresolved %s: %s (%s, %s): %s", source, name, pos, team, why)

    def write_unresolved(self, path: Path) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [f"{u['source']}\t{u['name']}\t{u['pos']}\t{u['team']}\t{u['why']}" for u in self.unresolved]
        path.write_text("source\tname\tpos\tteam\twhy\n" + "\n".join(lines) + ("\n" if lines else ""))
        return len(lines)


SEASON_OUT_STATUSES = {"IR", "NFI-R", "NFI", "DNR", "SUSP-S"}
LONG_TERM_STATUSES = {"IR-R", "PUP-R", "PUP", "CEL", "SUSP", "NA"}
OUT_POINTS_THRESHOLD = 60.0


def is_out_for_season(status: str | None, proj_points: float | None) -> bool:
    """True when the player should be dropped from the draft board: a season-length designation,
    or a long-term / not-active designation with a projection so low that Yahoo expects them to
    miss most of the year."""
    st = (status or "").upper()
    if st in SEASON_OUT_STATUSES:
        return True
    if st in LONG_TERM_STATUSES:
        return (proj_points or 0.0) < OUT_POINTS_THRESHOLD
    return False
