"""League-specific valuation: projected points -> VORP (flex/superflex aware) -> tiers."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

from draft_ai.models import LeagueRules

log = logging.getLogger(__name__)


@dataclass
class ValuedPlayer:
    yahoo_id: str
    name: str
    team: str
    pos: str
    bye: int | None
    proj_pts: float
    base_pts: float = 0.0
    bonus_pts: float = 0.0
    vorp: float = 0.0
    tier: int = 0
    pos_rank: int = 0
    overall_rank: int = 0
    replacement_pts: float = 0.0
    sources: list[str] = field(default_factory=list)
    yahoo_pts: float | None = None
    stats: dict[int, float] = field(default_factory=dict)
    status: str | None = None
    injury_note: str | None = None
    out: bool = False


@dataclass
class ReplacementLevels:
    by_pos: dict[str, float]
    starters_by_pos: dict[str, int]  # how many of each position the league starts (after flex allocation)
    flex_allocation: dict[str, dict[str, int]]  # slot -> {pos: count}


def replacement_levels(players: list[ValuedPlayer], rules: LeagueRules, *, bench_share: float = 0.0) -> ReplacementLevels:
    """Simulate the league filling every starting slot with the best available players.

    Dedicated slots (QB, RB, WR, TE, K, DEF) take the top N at that position. Multi-position slots
    (W/R/T, Q/W/R/T ...) are then filled league-wide, greedily by projected points, from whatever
    is left at the eligible positions, so a superflex slot pulls QBs when QBs score more than the
    next flex RB/WR/TE. Replacement level = points of the first player NOT starting at each
    position, optionally pushed `bench_share` starters deeper to reflect bench demand.
    """
    teams = rules.num_teams
    pools: dict[str, list[ValuedPlayer]] = {}
    for p in players:
        pools.setdefault(p.pos, []).append(p)
    for pool in pools.values():
        pool.sort(key=lambda x: x.proj_pts, reverse=True)
    cursor = {pos: 0 for pos in pools}
    started: dict[str, int] = {pos: 0 for pos in pools}

    def take(pos: str) -> ValuedPlayer | None:
        i = cursor.get(pos, 0)
        if pos not in pools or i >= len(pools[pos]):
            return None
        cursor[pos] = i + 1
        started[pos] = started.get(pos, 0) + 1
        return pools[pos][i]

    for slot in rules.starting_slots():
        if len(slot.eligible) == 1:
            for _ in range(slot.count * teams):
                take(slot.eligible[0])
    flex_alloc: dict[str, dict[str, int]] = {}
    # Fill flex slots in order of restrictiveness (fewest eligible positions first).
    for slot in sorted((s for s in rules.starting_slots() if len(s.eligible) > 1), key=lambda s: len(s.eligible)):
        alloc: dict[str, int] = {}
        for _ in range(slot.count * teams):
            best_pos, best_pts = None, -1e9
            for pos in slot.eligible:
                i = cursor.get(pos, 0)
                if pos in pools and i < len(pools[pos]) and pools[pos][i].proj_pts > best_pts:
                    best_pos, best_pts = pos, pools[pos][i].proj_pts
            if best_pos is None:
                break
            take(best_pos)
            alloc[best_pos] = alloc.get(best_pos, 0) + 1
        flex_alloc[slot.position] = alloc
    by_pos: dict[str, float] = {}
    for pos, pool in pools.items():
        idx = cursor.get(pos, 0) + round(bench_share * started.get(pos, 0))
        idx = min(idx, len(pool) - 1)
        by_pos[pos] = pool[idx].proj_pts if pool else 0.0
    return ReplacementLevels(by_pos=by_pos, starters_by_pos=started, flex_allocation=flex_alloc)


def assign_tiers(players: list[ValuedPlayer], *, gap_frac: float = 0.045, span_frac: float = 0.09, min_gap: float = 3.0, max_tiers: int = 12, depth: int = 60) -> None:
    """Gap-based tiers per position. A new tier starts when the drop to the next player is at
    least `gap_frac` × the position's top score (min `min_gap`), or when the tier already spans
    more than `span_frac` × top score. Players beyond `depth` share the last tier."""
    by_pos: dict[str, list[ValuedPlayer]] = {}
    for p in players:
        by_pos.setdefault(p.pos, []).append(p)
    for group in by_pos.values():
        group.sort(key=lambda x: x.proj_pts, reverse=True)
        top_pts = group[0].proj_pts if group else 0.0
        thr = max(min_gap, gap_frac * top_pts)
        span = max(2 * min_gap, span_frac * top_pts)
        tier, tier_top = 1, top_pts
        for i, p in enumerate(group):
            p.pos_rank = i + 1
            p.tier = tier
            if i + 1 < len(group) and tier < max_tiers and i < depth:
                nxt = group[i + 1].proj_pts
                if (p.proj_pts - nxt) >= thr or (tier_top - nxt) > span:
                    tier += 1
                    tier_top = nxt


def value_players(players: list[ValuedPlayer], rules: LeagueRules, *, bench_share: float = 0.0) -> ReplacementLevels:
    levels = replacement_levels(players, rules, bench_share=bench_share)
    for p in players:
        p.replacement_pts = levels.by_pos.get(p.pos, 0.0)
        p.vorp = p.proj_pts - p.replacement_pts
    assign_tiers(players)
    players.sort(key=lambda x: x.vorp, reverse=True)
    for i, p in enumerate(players, 1):
        p.overall_rank = i
    return levels
