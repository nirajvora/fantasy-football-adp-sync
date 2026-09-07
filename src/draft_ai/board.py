"""DraftBoard: values + ADP + rules, with the availability model. Shared by the strategy doc
(Phase 4) and the live companion (Phase 5)."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path

from draft_ai.adp.blend import BlendedADP
from draft_ai.config import Settings
from draft_ai.models import LeagueRules
from draft_ai.pipeline import load_rules, read_adp_csv, read_values_csv
from draft_ai.rules import my_pick_numbers
from draft_ai.valuation import ValuedPlayer

UNDRAFTED_ADP = 200.0


@dataclass
class BoardPlayer:
    v: ValuedPlayer
    adp: BlendedADP | None

    @property
    def yahoo_id(self) -> str:
        return self.v.yahoo_id

    @property
    def adp_value(self) -> float:
        return self.adp.blended if self.adp and self.adp.blended is not None else UNDRAFTED_ADP

    @property
    def has_adp(self) -> bool:
        return bool(self.adp and self.adp.blended is not None)

    @property
    def adp_sigma(self) -> float:
        """Spread of the pick at which this player goes. Base spread grows with ADP (late picks are
        noisier), widened by cross-source disagreement."""
        adp = self.adp_value
        base = 2.5 + 0.14 * adp
        dis = self.adp.disagreement if self.adp and self.adp.disagreement is not None else 0.0
        return math.sqrt(base * base + dis * dis)

    def p_available_at(self, pick: int, picks_made: int = 0) -> float:
        """P(player still on the board when overall pick `pick` comes up), given `picks_made`
        picks have already happened without taking them. Normal-around-ADP model, conditioned on
        survival so far."""
        if not self.has_adp:
            return 0.98 if pick < UNDRAFTED_ADP else 0.9
        mu, sd = self.adp_value, self.adp_sigma

        def surv(n: float) -> float:  # P(drafted after pick n) = P(X > n)
            return 0.5 * math.erfc((n - mu) / (sd * math.sqrt(2)))

        p_now = surv(picks_made) if picks_made > 0 else 1.0
        p_then = surv(pick - 0.5)
        if p_now <= 1e-9:
            return 0.0 if p_then < 0.5 else 1.0
        return max(0.0, min(1.0, p_then / p_now))


@dataclass
class DraftBoard:
    rules: LeagueRules
    players: dict[str, BoardPlayer]
    my_picks: list[int] = field(default_factory=list)

    @classmethod
    def load(cls, settings: Settings, rules: LeagueRules | None = None, *, draft_slot: int | None = None) -> DraftBoard:
        rules = rules or load_rules(settings)
        vals = read_values_csv(settings.data_dir / "values.csv")
        adp_path = settings.data_dir / "adp.csv"
        adp = read_adp_csv(adp_path) if adp_path.exists() else {}
        players = {v.yahoo_id: BoardPlayer(v, adp.get(v.yahoo_id)) for v in vals}
        slot = draft_slot or rules.my_draft_slot or 1
        picks = my_pick_numbers(slot, rules.num_teams, rules.roster_summary.draft_rounds)
        return cls(rules=rules, players=players, my_picks=picks)

    @property
    def out_players(self) -> list[BoardPlayer]:
        """Players excluded from the board (out for the season)."""
        return [p for p in self.players.values() if p.v.out]

    def ranked_by_vorp(self, exclude: set[str] | None = None) -> list[BoardPlayer]:
        ex = exclude or set()
        return sorted((p for p in self.players.values() if p.yahoo_id not in ex and not p.v.out), key=lambda p: p.v.vorp, reverse=True)

    def ranked_by_adp(self, exclude: set[str] | None = None) -> list[BoardPlayer]:
        ex = exclude or set()
        return sorted((p for p in self.players.values() if p.yahoo_id not in ex and not p.v.out and p.has_adp), key=lambda p: p.adp_value)

    def market_rank(self) -> dict[str, int]:
        return {p.yahoo_id: i for i, p in enumerate(self.ranked_by_adp(), 1)}

    def value_rank(self) -> dict[str, int]:
        return {p.yahoo_id: i for i, p in enumerate(self.ranked_by_vorp(), 1)}

    def next_pick_after(self, overall_pick_done: int) -> int | None:
        return next((p for p in self.my_picks if p > overall_pick_done), None)

    @staticmethod
    def values_path(settings: Settings) -> Path:
        return settings.data_dir / "values.csv"
