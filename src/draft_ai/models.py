"""Pydantic models shared across phases. `LeagueRules` is the normalized league configuration."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, Field

# Yahoo roster-slot label -> positions that can fill it.
SLOT_ELIGIBILITY: dict[str, list[str]] = {
    "QB": ["QB"],
    "RB": ["RB"],
    "WR": ["WR"],
    "TE": ["TE"],
    "K": ["K"],
    "DEF": ["DEF"],
    "W/R": ["WR", "RB"],
    "W/T": ["WR", "TE"],
    "R/T": ["RB", "TE"],
    "W/R/T": ["WR", "RB", "TE"],
    "Q/W/R/T": ["QB", "WR", "RB", "TE"],
    "OP": ["QB", "WR", "RB", "TE"],
    "FLEX": ["WR", "RB", "TE"],
    "D": ["DB", "DL", "LB"],
    "DB": ["DB"],
    "DL": ["DL"],
    "LB": ["LB"],
    "BN": [],
    "IR": [],
    "IR+": [],
    "NA": [],
}
NON_ROSTER_SLOTS = {"IR", "IR+", "NA"}
BENCH_SLOTS = {"BN"}


class Bonus(BaseModel):
    target: float
    points: float


class StatRule(BaseModel):
    stat_id: int
    name: str
    display_name: str = ""
    group: str | None = None
    position_type: str | None = None  # O = offense, K, DT = team defense, DP = IDP
    points_per: float
    bonuses: list[Bonus] = Field(default_factory=list)


class RosterSlot(BaseModel):
    position: str
    count: int
    is_starting: bool
    eligible: list[str]


class TeamInfo(BaseModel):
    team_key: str
    team_id: int
    name: str
    manager: str | None = None
    is_me: bool = False
    draft_position: int | None = None
    faab_balance: float | None = None
    previous_season_rank: int | None = None


class KeeperPick(BaseModel):
    player_key: str
    player_id: str
    name: str | None = None
    team_key: str
    round: int | None = None
    pick: int | None = None
    cost: float | None = None


class ScoringSummary(BaseModel):
    ppr: float = 0.0
    te_premium: float = 0.0  # extra points per TE reception beyond `ppr`
    pass_td: float = 4.0
    pass_yds_per_pt: float | None = 25.0
    rush_td: float = 6.0
    rush_yds_per_pt: float | None = 10.0
    rec_td: float = 6.0
    rec_yds_per_pt: float | None = 10.0
    interception: float = -1.0
    fumble_lost: float = -2.0
    two_pt: float = 2.0
    bonuses: list[str] = Field(default_factory=list)
    kicker: dict[str, float] = Field(default_factory=dict)
    dst: dict[str, float] = Field(default_factory=dict)
    idp: dict[str, float] = Field(default_factory=dict)
    has_idp: bool = False


class RosterSummary(BaseModel):
    starters: dict[str, int]  # slot label -> count (starting slots only)
    dedicated: dict[str, int]  # position -> count of single-position starting slots
    flex_slots: dict[str, list[str]]  # slot label -> eligible positions (multi-position starting slots)
    is_superflex: bool
    total_starters: int
    bench: int
    ir: int
    draft_rounds: int


class WaiverRules(BaseModel):
    waiver_type: str | None = None  # FR = FAAB w/ rolling, R = rolling, C = continual...
    uses_faab: bool = False
    faab_budget: float | None = None
    waiver_rule: str | None = None
    waiver_time_days: int | None = None
    post_draft_players: str | None = None
    trade_end_date: str | None = None
    can_trade_draft_picks: bool = False


class PlayoffRules(BaseModel):
    uses_playoff: bool = True
    num_playoff_teams: int | None = None
    playoff_start_week: int | None = None
    end_week: int | None = None
    playoff_weeks: list[int] = Field(default_factory=list)
    regular_season_weeks: list[int] = Field(default_factory=list)
    reseeding: bool = False
    consolation: bool = False
    multiweek_championship: bool = False


class LeagueRules(BaseModel):
    league_key: str
    league_id: str
    game_key: str
    name: str
    season: int
    num_teams: int
    draft_status: str
    draft_type: str
    is_auction: bool
    auction_budget: float | None = None
    pick_clock_seconds: int | None = None
    draft_time: datetime | None = None
    my_team_key: str | None = None
    my_team_name: str | None = None
    my_draft_slot: int | None = None
    draft_order: list[str] = Field(default_factory=list)  # team_keys in round-1 order
    draft_order_source: str | None = None
    scoring: list[StatRule]
    scoring_summary: ScoringSummary
    roster: list[RosterSlot]
    roster_summary: RosterSummary
    keepers: list[KeeperPick] = Field(default_factory=list)
    waivers: WaiverRules
    playoffs: PlayoffRules
    teams: list[TeamInfo]
    fractional_points: bool = True
    negative_points: bool = True
    player_pool: str | None = None
    fetched_at: datetime

    # ----- convenience -----------------------------------------------------------------
    def stat_rule(self, stat_id: int) -> StatRule | None:
        return next((s for s in self.scoring if s.stat_id == stat_id), None)

    def starting_slots(self) -> list[RosterSlot]:
        return [s for s in self.roster if s.is_starting]
