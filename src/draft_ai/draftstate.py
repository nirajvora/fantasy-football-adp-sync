"""Draft state: picks, rosters, snake math, snapshot diffing, and remaining league demand.
Used by the strategy simulation (Phase 4) and the live companion (Phase 5)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from draft_ai.models import LeagueRules
from draft_ai.valuation import ValuedPlayer, replacement_levels
from draft_ai.yahoo.yjson import as_float, as_int


@dataclass(frozen=True)
class Pick:
    overall: int
    round: int
    team_key: str
    player_id: str
    cost: float | None = None

    @property
    def player_key_id(self) -> str:
        return self.player_id


def team_for_pick(overall: int, draft_order: list[str], num_teams: int) -> str:
    """Snake: round r (1-based) goes forward when odd, backward when even."""
    rnd = (overall - 1) // num_teams + 1
    idx = (overall - 1) % num_teams
    if rnd % 2 == 0:
        idx = num_teams - 1 - idx
    return draft_order[idx] if idx < len(draft_order) else f"slot{idx + 1}"


def parse_draft_results(payload: dict[str, Any]) -> list[Pick]:
    """`league/<key>/draftresults` (json_f). Entries without a player are skipped."""
    fc = payload.get("fantasy_content", payload)
    league = fc.get("league") or {}
    if isinstance(league, list):  # classic json shape: list of partial dicts
        merged: dict[str, Any] = {}
        for part in league:
            if isinstance(part, dict):
                merged.update(part)
        league = merged
    out: list[Pick] = []
    for entry in league.get("draft_results") or []:
        d = entry.get("draft_result", entry) if isinstance(entry, dict) else {}
        pk = d.get("player_key")
        if not pk:
            continue
        cost = d.get("cost")
        out.append(
            Pick(
                overall=as_int(d.get("pick")),
                round=as_int(d.get("round")),
                team_key=str(d.get("team_key")),
                player_id=str(pk).split(".p.")[-1],
                cost=as_float(cost) if cost not in (None, "") else None,
            )
        )
    out.sort(key=lambda p: p.overall)
    return out


@dataclass
class DraftState:
    rules: LeagueRules
    picks: list[Pick] = field(default_factory=list)
    _by_overall: dict[int, Pick] = field(default_factory=dict)

    @property
    def taken(self) -> set[str]:
        return {p.player_id for p in self.picks}

    @property
    def picks_made(self) -> int:
        return max((p.overall for p in self.picks), default=0)

    def roster(self, team_key: str) -> list[Pick]:
        return [p for p in self.picks if p.team_key == team_key]

    def rosters(self) -> dict[str, list[Pick]]:
        out: dict[str, list[Pick]] = {t.team_key: [] for t in self.rules.teams}
        for p in self.picks:
            out.setdefault(p.team_key, []).append(p)
        return out

    def apply(self, picks: list[Pick]) -> list[Pick]:
        """Merge a fresh snapshot; return the new picks (events) in overall order."""
        new = []
        for p in picks:
            if p.overall not in self._by_overall:
                self._by_overall[p.overall] = p
                new.append(p)
        if new:
            self.picks = sorted(self._by_overall.values(), key=lambda p: p.overall)
        return sorted(new, key=lambda p: p.overall)

    def add(self, pick: Pick) -> None:
        self.apply([pick])

    def on_the_clock(self) -> tuple[int, str]:
        """(next overall pick number, team_key) assuming picks are sequential."""
        nxt = self.picks_made + 1
        return nxt, team_for_pick(nxt, self.rules.draft_order, self.rules.num_teams)

    def picks_until(self, team_key: str) -> tuple[int | None, list[str]]:
        """(overall number of team's next pick, team_keys picking before it)."""
        nxt, _ = self.on_the_clock()
        total = self.rules.num_teams * self.rules.roster_summary.draft_rounds
        between: list[str] = []
        for n in range(nxt, total + 1):
            t = team_for_pick(n, self.rules.draft_order, self.rules.num_teams)
            if t == team_key:
                return n, between
            between.append(t)
        return None, between

    def run_detection(self, positions: dict[str, str], last_m: int = 6, threshold: int = 3) -> dict[str, int]:
        """Positions taken >= threshold times in the last `last_m` picks."""
        recent = [positions.get(p.player_id, "?") for p in self.picks[-last_m:]]
        counts: dict[str, int] = {}
        for pos in recent:
            counts[pos] = counts.get(pos, 0) + 1
        return {pos: n for pos, n in counts.items() if n >= threshold and pos != "?"}


# ---------------------------------------------------------------------------------------
# Remaining demand + dynamic replacement level
# ---------------------------------------------------------------------------------------
def team_open_slots(positions: list[str], rules: LeagueRules) -> tuple[dict[str, int], dict[str, int], int]:
    """Given the positions a team has rostered, return (open dedicated slots by pos, open flex
    slots by slot label, open bench). Players fill dedicated slots first, then the most
    restrictive eligible flex, then bench."""
    rs = rules.roster_summary
    ded = dict(rs.dedicated)
    flex = {slot: rs.starters[slot] for slot in rs.flex_slots}
    bench = rs.bench
    for pos in positions:
        if ded.get(pos, 0) > 0:
            ded[pos] -= 1
            continue
        placed = False
        for slot in sorted(flex, key=lambda s: len(rs.flex_slots[s])):
            if flex[slot] > 0 and pos in rs.flex_slots[slot]:
                flex[slot] -= 1
                placed = True
                break
        if not placed:
            bench -= 1
    return ded, flex, bench


def remaining_demand(rosters: dict[str, list[str]], rules: LeagueRules) -> tuple[dict[str, int], dict[str, int]]:
    """League-wide unfilled starting slots: (dedicated by position, flex by slot label)."""
    ded_total: dict[str, int] = {}
    flex_total: dict[str, int] = {}
    for team in rules.teams:
        ded, flex, _ = team_open_slots(rosters.get(team.team_key, []), rules)
        for k, v in ded.items():
            ded_total[k] = ded_total.get(k, 0) + v
        for k, v in flex.items():
            flex_total[k] = flex_total.get(k, 0) + v
    return ded_total, flex_total


def dynamic_replacement(remaining: list[ValuedPlayer], rules: LeagueRules, ded_demand: dict[str, int], flex_demand: dict[str, int]) -> dict[str, float]:
    """Replacement level over the *remaining* pool given the *remaining* league demand."""
    # Build a temporary rules view with scaled slot counts by fabricating a per-team demand:
    # replacement_levels multiplies slot counts by num_teams, so express demand per team as floats
    # via a shallow copy with count = ceil(demand / teams) is lossy; instead run the greedy here.
    pools: dict[str, list[ValuedPlayer]] = {}
    for p in remaining:
        pools.setdefault(p.pos, []).append(p)
    for pool in pools.values():
        pool.sort(key=lambda x: x.proj_pts, reverse=True)
    cursor = dict.fromkeys(pools, 0)
    for pos, n in ded_demand.items():
        cursor[pos] = min(cursor.get(pos, 0) + n, len(pools.get(pos, [])))
    rs = rules.roster_summary
    for slot in sorted(flex_demand, key=lambda s: len(rs.flex_slots.get(s, []))):
        for _ in range(flex_demand[slot]):
            best_pos, best_pts = None, -1e9
            for pos in rs.flex_slots.get(slot, []):
                i = cursor.get(pos, 0)
                if pos in pools and i < len(pools[pos]) and pools[pos][i].proj_pts > best_pts:
                    best_pos, best_pts = pos, pools[pos][i].proj_pts
            if best_pos is None:
                break
            cursor[best_pos] += 1
    out: dict[str, float] = {}
    for pos, pool in pools.items():
        i = min(cursor.get(pos, 0), len(pool) - 1)
        out[pos] = pool[i].proj_pts if pool else 0.0
    return out


__all__ = ["DraftState", "Pick", "dynamic_replacement", "parse_draft_results", "remaining_demand", "replacement_levels", "team_for_pick", "team_open_slots"]
