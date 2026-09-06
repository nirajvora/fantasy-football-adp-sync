"""Phase 5: live draft companion. Polls Yahoo draft results, diffs, recomputes recommendations,
renders a terminal dashboard, and logs every event/recommendation to data/draft_log.jsonl."""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from rich.console import Console, Group
from rich.layout import Layout
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from draft_ai.board import BoardPlayer, DraftBoard
from draft_ai.draftstate import DraftState, Pick, parse_draft_results, team_open_slots
from draft_ai.strategy import (
    Needs,
    compute_needs,
    dynamic_vorp,
    marginal_value,
    pick_score,
    qb_cliff_watch,
)
from draft_ai.yahoo.client import YahooApiError, YahooClient

log = logging.getLogger(__name__)

POS_ORDER = ("QB", "RB", "WR", "TE", "K", "DEF")


@dataclass
class Candidate:
    p: BoardPlayer
    dyn_vorp: float
    p_avail_next: float
    fallen_by: float  # current pick - ADP (positive = has fallen past ADP)
    marginal: float  # lineup points this player adds to MY roster (0 = bench)
    score: float


@dataclass
class Recommendation:
    pick_now: int
    team_on_clock: str
    my_next_pick: int | None
    picks_until_mine: int
    teams_between: list[str]
    best_by_pos: dict[str, list[Candidate]]
    top_overall: list[Candidate]
    fallen: list[Candidate]
    needs: Needs
    rounds_left: int
    runs: dict[str, int]
    replacement: dict[str, float]
    my_roster: list[BoardPlayer] = field(default_factory=list)
    qb_cliff: tuple[int, int, float] = (0, 0, 0.0)


def between_need_factor(pos: str, teams_between: list[str], state: DraftState, board: DraftBoard) -> float:
    """How many of the teams picking before me plausibly want `pos`: full weight if they have an
    open dedicated slot, 0.6 if only a flex slot, 0.25 otherwise (bench)."""
    total = 0.0
    rs = board.rules.roster_summary
    for tk in teams_between:
        have = [board.players[p.player_id].v.pos for p in state.roster(tk) if p.player_id in board.players]
        ded, flex, _ = team_open_slots(have, board.rules)
        if ded.get(pos, 0) > 0:
            total += 1.0
        elif any(n > 0 and pos in rs.flex_slots[slot] for slot, n in flex.items()):
            total += 0.6
        else:
            total += 0.25
    return total


def recommend(board: DraftBoard, state: DraftState, *, top_n: int = 8) -> Recommendation:
    rules = board.rules
    me = rules.my_team_key or ""
    pick_now, team_now = state.on_the_clock()
    my_next, between = state.picks_until(me)
    rounds_done = (pick_now - 1) // rules.num_teams
    rounds_left = rules.roster_summary.draft_rounds - rounds_done
    my_roster = [board.players[p.player_id] for p in state.roster(me) if p.player_id in board.players]
    needs = compute_needs(my_roster, rules)
    dyn, rep = dynamic_vorp(board, state)
    rosters = {tk: [board.players[p.player_id].v.pos for p in picks if p.player_id in board.players] for tk, picks in state.rosters().items()}
    cliff = qb_cliff_watch(board, state.taken, rosters)
    positions = {yid: bp.v.pos for yid, bp in board.players.items()}
    runs = state.run_detection(positions)
    cands: list[Candidate] = []
    for p in board.ranked_by_vorp(exclude=state.taken)[:300]:
        pos = p.v.pos
        if my_next:
            eff_between = between_need_factor(pos, between, state, board) if between else 0.0
            pa = p.p_available_at(pick_now + eff_between, state.picks_made)
        else:
            pa = 0.0
        dv = dyn.get(p.yahoo_id, p.v.vorp)
        cands.append(Candidate(p=p, dyn_vorp=dv, p_avail_next=pa, fallen_by=pick_now - p.adp_value, marginal=marginal_value(p, my_roster, rules, rep), score=pick_score(p, my_roster, rules, rep, dv, rounds_left)))
    by_pos: dict[str, list[Candidate]] = {}
    for c in sorted(cands, key=lambda c: c.dyn_vorp, reverse=True):
        by_pos.setdefault(c.p.v.pos, [])
        if len(by_pos[c.p.v.pos]) < top_n:
            by_pos[c.p.v.pos].append(c)
    top_overall = sorted(cands, key=lambda c: c.score, reverse=True)[:12]
    fallen = sorted((c for c in cands if c.p.has_adp and c.fallen_by >= 6 and c.dyn_vorp > 0), key=lambda c: c.fallen_by * max(c.dyn_vorp, 1), reverse=True)[:8]
    return Recommendation(pick_now=pick_now, team_on_clock=team_now, my_next_pick=my_next, picks_until_mine=(my_next - pick_now) if my_next else 0, teams_between=between, best_by_pos=by_pos, top_overall=top_overall, fallen=fallen, needs=needs, rounds_left=rounds_left, runs=runs, replacement=rep, my_roster=my_roster, qb_cliff=cliff)


# ---------------------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------------------
def render(board: DraftBoard, state: DraftState, rec: Recommendation, status: str, last_events: list[Pick], warnings: list[str]) -> Layout:
    rules = board.rules
    names = {t.team_key: t.name for t in rules.teams}
    me = rules.my_team_key
    on_clock = names.get(rec.team_on_clock, rec.team_on_clock)
    mine_now = rec.team_on_clock == me
    hdr = Text()
    hdr.append(f" {rules.name} · pick {rec.pick_now} (R{(rec.pick_now - 1) // rules.num_teams + 1}) · on the clock: {on_clock}", style="bold green" if mine_now else "bold")
    hdr.append("  ← YOU" if mine_now else "", style="bold red blink")
    hdr.append(f"   my next: #{rec.my_next_pick} in {rec.picks_until_mine} picks" if rec.my_next_pick else "   no picks left", style="cyan")
    hdr.append(f"   status: {status}", style="dim")
    if rec.runs:
        hdr.append("   RUN: " + ", ".join(f"{k}×{v}" for k, v in rec.runs.items()), style="bold yellow")
    for w in warnings[-2:]:
        hdr.append(f"\n ⚠ {w}", style="yellow")

    # Top overall
    t = Table(title="Best available (dynamic VORP × need)", expand=True, show_lines=False, padding=(0, 1))
    for col, just in (("#", "right"), ("Player", "left"), ("Pos", "left"), ("Tm", "left"), ("Bye", "right"), ("Pts", "right"), ("VORP", "right"), ("+Me", "right"), ("Tier", "right"), ("ADP", "right"), ("Fell", "right"), ("P@next", "right")):
        t.add_column(col, justify=just)
    for i, c in enumerate(rec.top_overall, 1):
        style = "bold green" if i == 1 else ("yellow" if c.fallen_by >= 8 else "")
        t.add_row(str(i), c.p.v.name, c.p.v.pos, c.p.v.team, str(c.p.v.bye or ""), f"{c.p.v.proj_pts:.0f}", f"{c.dyn_vorp:.0f}", f"{c.marginal:.0f}", str(c.p.v.tier), f"{c.p.adp_value:.0f}", f"{c.fallen_by:+.0f}" if c.p.has_adp else "", f"{c.p_avail_next:.0%}", style=style)

    # By position
    pos_tables = []
    for pos in POS_ORDER:
        pt = Table(title=pos, expand=True, padding=(0, 1), title_style="bold")
        pt.add_column("Player"); pt.add_column("T", justify="right"); pt.add_column("Pts", justify="right"); pt.add_column("VORP", justify="right"); pt.add_column("ADP", justify="right"); pt.add_column("P@nx", justify="right")
        for c in rec.best_by_pos.get(pos, [])[:6]:
            pt.add_row(c.p.v.name, str(c.p.v.tier), f"{c.p.v.proj_pts:.0f}", f"{c.dyn_vorp:.0f}", f"{c.p.adp_value:.0f}", f"{c.p_avail_next:.0%}")
        pos_tables.append(pt)

    # Fallen
    ft = Table(title="Fallen past ADP", expand=True, padding=(0, 1))
    ft.add_column("Player"); ft.add_column("Pos"); ft.add_column("ADP", justify="right"); ft.add_column("Fell", justify="right"); ft.add_column("VORP", justify="right")
    for c in rec.fallen:
        ft.add_row(c.p.v.name, c.p.v.pos, f"{c.p.adp_value:.0f}", f"+{c.fallen_by:.0f}", f"{c.dyn_vorp:.0f}")

    # Roster / needs
    n = rec.needs
    need_lines = [f"Rounds left: {rec.rounds_left}", "Open starters: " + ", ".join(f"{k}×{v}" for k, v in n.remaining.items() if v) + " | flex: " + ", ".join(f"{k}×{v}" for k, v in n.flex_open.items() if v) + f" | bench {n.bench_open}"]
    need_lines.append("Replacement now: " + ", ".join(f"{k} {v:.0f}" for k, v in sorted(rec.replacement.items()) if k in POS_ORDER))
    supply, demand, cliff_pts = rec.qb_cliff
    need_lines.append(f"QB cliff watch: {supply} startable QBs (≥{cliff_pts:.0f} pts) left for {demand} open QB-capable slots" + ("  ⚠ TAKE A QB" if rec.needs.flex_open.get("Q/W/R/T", 0) + rec.needs.remaining.get("QB", 0) > 0 and supply - demand <= 2 else ""))
    rt = Table(title=f"My roster ({names.get(me, me)})", expand=True, padding=(0, 1))
    rt.add_column("R", justify="right"); rt.add_column("Player"); rt.add_column("Pos"); rt.add_column("Pts", justify="right"); rt.add_column("Bye", justify="right")
    for pk in state.roster(me or ""):
        bp = board.players.get(pk.player_id)
        rt.add_row(str(pk.round), bp.v.name if bp else pk.player_id, bp.v.pos if bp else "?", f"{bp.v.proj_pts:.0f}" if bp else "", str(bp.v.bye) if bp and bp.v.bye else "")
    ev = Table(title="Recent picks", expand=True, padding=(0, 1))
    ev.add_column("#", justify="right"); ev.add_column("Team"); ev.add_column("Player"); ev.add_column("Pos"); ev.add_column("ADP", justify="right")
    for pk in state.picks[-10:][::-1]:
        bp = board.players.get(pk.player_id)
        ev.add_row(str(pk.overall), names.get(pk.team_key, pk.team_key)[:16], bp.v.name if bp else pk.player_id, bp.v.pos if bp else "?", f"{bp.adp_value:.0f}" if bp and bp.has_adp else "")
    between = ", ".join(names.get(tk, tk)[:12] for tk in rec.teams_between[:10]) + (" …" if len(rec.teams_between) > 10 else "")

    layout = Layout()
    layout.split_column(Layout(Panel(hdr), name="header", size=4 + min(len(warnings), 2)), Layout(name="body"))
    layout["body"].split_row(Layout(name="left", ratio=5), Layout(name="mid", ratio=6), Layout(name="right", ratio=4))
    layout["left"].split_column(Layout(t, ratio=3), Layout(ft, ratio=2))
    pos_grid = Table.grid(expand=True)
    pos_grid.add_column(); pos_grid.add_column()
    for i in range(0, len(pos_tables), 2):
        pos_grid.add_row(*pos_tables[i : i + 2])
    layout["mid"].update(pos_grid)
    layout["right"].split_column(Layout(Panel(Group(*[Text(x) for x in need_lines], Text(f"Picking before me: {between}", style="dim")), title="Needs"), size=8), Layout(rt, ratio=2), Layout(ev, ratio=3))
    return layout


# ---------------------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------------------
class DraftLogger:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def write(self, kind: str, payload: dict[str, Any]) -> None:
        with self.path.open("a") as f:
            f.write(json.dumps({"ts": time.time(), "kind": kind, **payload}) + "\n")


def rec_summary(rec: Recommendation) -> dict[str, Any]:
    return {
        "pick_now": rec.pick_now, "team_on_clock": rec.team_on_clock, "my_next_pick": rec.my_next_pick, "picks_until_mine": rec.picks_until_mine,
        "top": [{"id": c.p.yahoo_id, "name": c.p.v.name, "pos": c.p.v.pos, "dyn_vorp": round(c.dyn_vorp, 1), "marginal": round(c.marginal, 1), "p_avail_next": round(c.p_avail_next, 3), "adp": round(c.p.adp_value, 1), "score": round(c.score, 1)} for c in rec.top_overall],
        "runs": rec.runs, "replacement": {k: round(v, 1) for k, v in rec.replacement.items()}, "qb_cliff": list(rec.qb_cliff),
    }


class LiveDraft:
    def __init__(self, board: DraftBoard, client: YahooClient | None, *, poll_seconds: float = 7.0, log_path: Path, simulate: bool = False, console: Console | None = None) -> None:
        self.board, self.client, self.poll = board, client, max(5.0, poll_seconds)
        self.state = DraftState(board.rules)
        self.logger = DraftLogger(log_path)
        self.simulate = simulate
        self.console = console or Console()
        self.warnings: list[str] = []
        self.status = "unknown"
        self.last_events: list[Pick] = []

    def fetch_picks(self) -> list[Pick]:
        assert self.client is not None
        fc = self.client.content(f"league/{self.board.rules.league_key}/draftresults")
        league = fc.get("league") or {}
        if isinstance(league, dict) and league.get("draft_status"):
            self.status = str(league["draft_status"])
        return parse_draft_results({"fantasy_content": fc})

    def _simulate_step(self) -> list[Pick]:
        """Dry-run: the other teams pick by ADP; I auto-pick the top recommendation."""
        from draft_ai.strategy import _simulate_others

        total = self.board.rules.num_teams * self.board.rules.roster_summary.draft_rounds
        n, team = self.state.on_the_clock()
        if n > total:
            self.status = "postdraft"
            return []
        if team == self.board.rules.my_team_key:
            rec = recommend(self.board, self.state)
            if rec.top_overall:
                self.state.add(Pick(overall=n, round=(n - 1) // self.board.rules.num_teams + 1, team_key=team, player_id=rec.top_overall[0].p.yahoo_id))
        else:
            _simulate_others(self.board, self.state, n + 1)
        self.status = "draft (simulated)"
        return self.state.picks[-1:]

    def step(self) -> tuple[list[Pick], Recommendation]:
        if self.simulate:
            new = self._simulate_step()
        else:
            try:
                snapshot = self.fetch_picks()
                new = self.state.apply(snapshot)
                if self.warnings and self.warnings[-1].startswith("poll failed"):
                    self.warnings.append("poll recovered")
            except (YahooApiError, ValueError, KeyError, OSError) as exc:  # malformed/empty responses must not crash
                msg = f"poll failed: {str(exc)[:120]}"
                log.warning(msg)
                self.warnings.append(msg)
                new = []
        for pk in new:
            bp = self.board.players.get(pk.player_id)
            self.logger.write("pick", {"overall": pk.overall, "round": pk.round, "team_key": pk.team_key, "player_id": pk.player_id, "name": bp.v.name if bp else None, "pos": bp.v.pos if bp else None, "adp": bp.adp_value if bp else None, "cost": pk.cost})
        rec = recommend(self.board, self.state)
        if new or not self.last_events:
            self.logger.write("recommendation", rec_summary(rec))
        self.last_events = new
        return new, rec

    def run(self, max_iterations: int | None = None) -> None:
        it = 0
        with Live(console=self.console, screen=True, auto_refresh=False) as live:
            while True:
                it += 1
                new, rec = self.step()
                live.update(render(self.board, self.state, rec, self.status, new, self.warnings), refresh=True)
                total = self.board.rules.num_teams * self.board.rules.roster_summary.draft_rounds
                if self.state.picks_made >= total or self.status == "postdraft" or (max_iterations and it >= max_iterations):
                    time.sleep(2 if self.simulate else 10)
                    break
                time.sleep(0.6 if self.simulate else self.poll)
