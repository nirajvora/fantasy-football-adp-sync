"""Translate raw per-stat projections into league-specific fantasy points.

Stats are keyed by Yahoo `stat_id` (the league's own vocabulary), e.g.
  4 pass yds, 5 pass TD, 6 INT, 8 rush att, 9 rush yds, 10 rush TD, 11 rec, 12 rec yds, 13 rec TD,
  15 ret TD, 16 2-pt, 18 fum lost, 29 PAT made, 84 FG yards, 31 pts allowed, 32 sacks, 33 def INT ...
Non-Yahoo sources map their columns onto these ids (see projections/fantasypros.py).

Per-game bonuses (e.g. +1 at 300 passing yards) are evaluated in expectation: the season total is
spread over `games`, per-game outcomes are modelled as Normal(mean, cv*mean), and the bonus is
P(game >= target) * points * games. `cv` (coefficient of variation) defaults to 0.45, a typical
game-to-game spread for yardage stats.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from draft_ai.models import LeagueRules, StatRule

DEFAULT_GAMES = 17.0
DEFAULT_CV = 0.45


@dataclass
class ScoreBreakdown:
    base: float = 0.0
    bonus: float = 0.0
    by_stat: dict[int, float] = field(default_factory=dict)
    bonus_by_stat: dict[int, float] = field(default_factory=dict)

    @property
    def total(self) -> float:
        return self.base + self.bonus


def _p_at_least(mean: float, target: float, cv: float) -> float:
    if mean <= 0:
        return 0.0
    sd = max(cv * mean, 1e-6)
    z = (target - mean) / sd
    return 0.5 * math.erfc(z / math.sqrt(2))


def expected_bonus(rule: StatRule, season_total: float, games: float, cv: float) -> float:
    if not rule.bonuses or season_total <= 0 or games <= 0:
        return 0.0
    per_game = season_total / games
    return sum(b.points * _p_at_least(per_game, b.target, cv) * games for b in rule.bonuses)


def score_stats(
    stats: dict[int, float],
    rules: LeagueRules,
    *,
    games: float = DEFAULT_GAMES,
    cv: float = DEFAULT_CV,
    include_bonuses: bool = True,
) -> ScoreBreakdown:
    out = ScoreBreakdown()
    for rule in rules.scoring:
        val = float(stats.get(rule.stat_id, 0.0) or 0.0)
        if val == 0.0:
            continue
        pts = rule.points_per * val
        out.by_stat[rule.stat_id] = pts
        out.base += pts
        if include_bonuses and rule.bonuses:
            b = expected_bonus(rule, val, games, cv)
            if b:
                out.bonus_by_stat[rule.stat_id] = b
                out.bonus += b
    return out
