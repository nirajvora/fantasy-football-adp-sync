"""Phase 4: DRAFT_STRATEGY.md — scarcity, round plan, value gaps, traps, bye clustering."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime
from itertools import pairwise

from draft_ai.board import BoardPlayer, DraftBoard
from draft_ai.draftstate import DraftState, Pick, dynamic_replacement, remaining_demand
from draft_ai.models import LeagueRules
from draft_ai.rules import EASTERN

SKILL = ("QB", "RB", "WR", "TE")
KICK_DEF_ROUNDS_FROM_END = 2  # plan K/DEF in the last two rounds


@dataclass
class Needs:
    """Starting-slot demand still unfilled on my roster, in positions."""
    remaining: dict[str, int]
    flex_open: dict[str, int]
    bench_open: int

    def multiplier(self, pos: str, rules: LeagueRules) -> float:
        if self.remaining.get(pos, 0) > 0:
            return 1.0
        for slot, n in self.flex_open.items():
            if n > 0 and pos in {*rules.roster_summary.flex_slots.get(slot, [])}:
                return 0.9
        return 0.55 if self.bench_open > 0 else 0.1


def compute_needs(roster: list[BoardPlayer], rules: LeagueRules) -> Needs:
    rs = rules.roster_summary
    remaining = dict(rs.dedicated)
    flex_open = {slot: rs.starters[slot] for slot in rs.flex_slots}
    bench = rs.bench
    for p in sorted(roster, key=lambda x: x.v.proj_pts, reverse=True):
        pos = p.v.pos
        if remaining.get(pos, 0) > 0:
            remaining[pos] -= 1
            continue
        placed = False
        for slot in sorted(flex_open, key=lambda s: len(rs.flex_slots[s])):
            if flex_open[slot] > 0 and pos in rs.flex_slots[slot]:
                flex_open[slot] -= 1
                placed = True
                break
        if not placed:
            bench -= 1
    return Needs(remaining=remaining, flex_open=flex_open, bench_open=bench)


def lineup_points(roster: list[tuple[str, float]], rules: LeagueRules, open_value: dict[str, float] | None = None) -> float:
    """Points my starting lineup produces from `roster` [(pos, pts)], filling players greedily by
    points into dedicated slots first, then the most restrictive eligible flex slot. Slots left open
    are worth `open_value[pos]` (dedamed slots) / max over eligible positions (flex) — i.e. the
    replacement-level player I can still expect to get later."""
    rs = rules.roster_summary
    ded = dict(rs.dedicated)
    flex = {slot: rs.starters[slot] for slot in rs.flex_slots}
    total = 0.0
    for pos, pts in sorted(roster, key=lambda x: x[1], reverse=True):
        if ded.get(pos, 0) > 0:
            ded[pos] -= 1
            total += pts
            continue
        for slot in sorted(flex, key=lambda s: len(rs.flex_slots[s])):
            if flex[slot] > 0 and pos in rs.flex_slots[slot]:
                flex[slot] -= 1
                total += pts
                break
    ov = open_value or {}
    for pos, n in ded.items():
        total += n * ov.get(pos, 0.0)
    for slot, n in flex.items():
        total += n * max((ov.get(e, 0.0) for e in rs.flex_slots[slot]), default=0.0)
    return total


def marginal_value(p: BoardPlayer, my_roster: list[BoardPlayer], rules: LeagueRules, replacement: dict[str, float]) -> float:
    """How many lineup points `p` adds to my roster, with open slots valued at replacement level.
    Zero means p would sit on my bench given what I already have."""
    base = [(x.v.pos, x.v.proj_pts) for x in my_roster]
    return lineup_points([*base, (p.v.pos, p.v.proj_pts)], rules, replacement) - lineup_points(base, rules, replacement)


DEPTH_CAP = {"QB": 3, "TE": 2, "K": 1, "DEF": 1}
FLEX_FAMILY = {"QB": {"QB"}, "RB": {"RB", "WR", "TE"}, "WR": {"RB", "WR", "TE"}, "TE": {"RB", "WR", "TE"}, "K": {"K"}, "DEF": {"DEF"}}


def my_starters(my_roster: list[BoardPlayer], rules: LeagueRules) -> list[BoardPlayer]:
    """Which of my players currently occupy starting slots (greedy by points, dedicated first)."""
    rs = rules.roster_summary
    ded = dict(rs.dedicated)
    flex = {slot: rs.starters[slot] for slot in rs.flex_slots}
    starters: list[BoardPlayer] = []
    for p in sorted(my_roster, key=lambda x: x.v.proj_pts, reverse=True):
        pos = p.v.pos
        if ded.get(pos, 0) > 0:
            ded[pos] -= 1
            starters.append(p)
            continue
        for slot in sorted(flex, key=lambda s: len(rs.flex_slots[s])):
            if flex[slot] > 0 and pos in rs.flex_slots[slot]:
                flex[slot] -= 1
                starters.append(p)
                break
    return starters


def open_starting_slots(my_roster: list[BoardPlayer], rules: LeagueRules) -> int:
    return rules.roster_summary.total_starters - len(my_starters(my_roster, rules))


def pick_score(p: BoardPlayer, my_roster: list[BoardPlayer], rules: LeagueRules, replacement: dict[str, float], dyn_vorp: float, rounds_left: int, *, bench_weight: float = 0.25) -> float:
    """Marginal lineup value when the player would start for me (plus a scarcity kicker, and a
    large must-fill bonus once open starting slots >= rounds left). Otherwise bench value: how
    close the player is to my worst starter in the same flex family, capped by depth limits.
    K/DEF are ignored until the last two rounds."""
    pos = p.v.pos
    if pos in ("K", "DEF") and rounds_left > KICK_DEF_ROUNDS_FROM_END:
        return 0.05 * max(dyn_vorp, 0.0)
    mv = marginal_value(p, my_roster, rules, replacement)
    if mv > 0.5:
        score = mv + 0.15 * max(dyn_vorp, 0.0)
        if open_starting_slots(my_roster, rules) >= rounds_left:
            score += 100.0
        return score
    depth = sum(1 for x in my_roster if x.v.pos == pos)
    if depth >= DEPTH_CAP.get(pos, 99):
        return 0.0
    family = FLEX_FAMILY.get(pos, {pos})
    fam_starters = [x.v.proj_pts for x in my_starters(my_roster, rules) if x.v.pos in family]
    worst = min(fam_starters) if fam_starters else replacement.get(pos, 0.0)
    return bench_weight * max(0.0, p.v.proj_pts - 0.75 * worst) + 0.05 * max(dyn_vorp, 0.0)


def qb_cliff_watch(board: DraftBoard, taken: set[str], rosters: dict[str, list[str]]) -> tuple[int, int, float]:
    """(startable QBs remaining, QB starting slots still open league-wide, cliff points).
    Cliff = the projected points below which a QB is a clear downgrade (largest gap in the top 30)."""
    rules = board.rules
    qbs = sorted((p for p in board.players.values() if p.v.pos == "QB"), key=lambda p: p.v.proj_pts, reverse=True)[:32]
    cliff = 0.0
    best_gap = 0.0
    for a, b in pairwise(qbs[8:]):
        gap = a.v.proj_pts - b.v.proj_pts
        if gap > best_gap:
            best_gap, cliff = gap, a.v.proj_pts
    remaining = sum(1 for p in qbs if p.yahoo_id not in taken and p.v.proj_pts >= cliff)
    ded, flex = remaining_demand(rosters, rules)
    demand = ded.get("QB", 0) + sum(n for slot, n in flex.items() if "QB" in rules.roster_summary.flex_slots.get(slot, []))
    return remaining, demand, cliff


@dataclass
class PickPlan:
    round: int
    overall: int
    primary: BoardPlayer | None
    targets: list[tuple[BoardPlayer, float, float]] = field(default_factory=list)  # (player, p_avail, dyn_vorp)
    fallbacks: list[tuple[BoardPlayer, float, float]] = field(default_factory=list)
    may_fall: list[tuple[BoardPlayer, float, float]] = field(default_factory=list)
    replacement: dict[str, float] = field(default_factory=dict)
    note: str = ""


def dynamic_vorp(board: DraftBoard, state: DraftState) -> tuple[dict[str, float], dict[str, float]]:
    """VORP of every remaining player against replacement levels computed from the remaining pool
    and the league's remaining starting-slot demand (so scarcity re-prices as picks happen)."""
    rosters = {tk: [board.players[p.player_id].v.pos for p in picks if p.player_id in board.players] for tk, picks in state.rosters().items()}
    ded, flex = remaining_demand(rosters, board.rules)
    remaining = [bp.v for yid, bp in board.players.items() if yid not in state.taken]
    rep = dynamic_replacement(remaining, board.rules, ded, flex)
    return {v.yahoo_id: v.proj_pts - rep.get(v.pos, 0.0) for v in remaining}, rep


def _simulate_others(board: DraftBoard, state: DraftState, upto_overall: int) -> None:
    """Fill picks up to (not including) `upto_overall` with the most likely players by ADP,
    respecting light roster sanity (no 3rd QB in superflex, no K/DEF before the last rounds)."""
    rules = board.rules
    rounds = rules.roster_summary.draft_rounds
    while state.picks_made + 1 < upto_overall:
        n, team = state.on_the_clock()
        rnd = (n - 1) // rules.num_teams + 1
        have = [board.players[p.player_id].v.pos for p in state.roster(team) if p.player_id in board.players]
        for cand in board.ranked_by_adp(exclude=state.taken):
            pos = cand.v.pos
            if pos == "QB" and have.count("QB") >= (2 if rules.roster_summary.is_superflex else 1) and rnd < rounds - 4:
                continue
            if pos in ("K", "DEF") and (rounds - rnd + 1 > KICK_DEF_ROUNDS_FROM_END + 1 or pos in have):
                continue
            if pos == "TE" and have.count("TE") >= 2 and rnd < rounds - 3:
                continue
            state.add(Pick(overall=n, round=rnd, team_key=team, player_id=cand.yahoo_id))
            break
        else:
            return


def plan_rounds(board: DraftBoard, *, state: DraftState | None = None, top_n: int = 6, p_min: float = 0.5) -> list[PickPlan]:
    """Simulate the draft from the current state: at each of my picks, recommend the best
    likely-available player by dynamic VORP × roster need; between my picks, the other teams
    take the most likely players by ADP."""
    rules = board.rules
    me = rules.my_team_key or ""
    state = state or DraftState(rules)
    base_picks_made = state.picks_made  # availability is judged from the real board, not the simulated one
    plans: list[PickPlan] = []
    for rnd, overall in enumerate(board.my_picks, 1):
        if overall <= state.picks_made:
            continue
        _simulate_others(board, state, overall)
        picks_made = base_picks_made
        my_roster = [board.players[p.player_id] for p in state.roster(me) if p.player_id in board.players]
        dyn, rep = dynamic_vorp(board, state)
        rounds_left = rules.roster_summary.draft_rounds - rnd + 1
        cands: list[tuple[BoardPlayer, float, float]] = []
        for p in board.ranked_by_vorp(exclude=state.taken)[:260]:
            pa = p.p_available_at(overall, picks_made)
            if pa < 0.12:
                continue
            score = pick_score(p, my_roster, rules, rep, dyn.get(p.yahoo_id, p.v.vorp), rounds_left)
            cands.append((p, pa, score))
        likely = sorted((c for c in cands if c[1] >= p_min), key=lambda t: t[2], reverse=True)
        targets = likely[:top_n]
        primary = targets[0][0] if targets else None
        prim_score = targets[0][2] if targets else 0.0
        may_fall = sorted((c for c in cands if c[1] < p_min and c[2] > prim_score), key=lambda t: t[2], reverse=True)[:4]
        fallbacks = [c for c in likely if c[1] >= 0.8 and c not in targets][:4]
        if primary is not None:
            state.add(Pick(overall=overall, round=rnd, team_key=me, player_id=primary.yahoo_id))
        plans.append(PickPlan(round=rnd, overall=overall, primary=primary, targets=[(p, pa, dyn.get(p.yahoo_id, p.v.vorp)) for p, pa, _ in targets], fallbacks=[(p, pa, dyn.get(p.yahoo_id, p.v.vorp)) for p, pa, _ in fallbacks], may_fall=[(p, pa, dyn.get(p.yahoo_id, p.v.vorp)) for p, pa, _ in may_fall], replacement=rep))
    return plans


def tier_cliffs(board: DraftBoard) -> dict[str, list[tuple[int, int, float, float, float]]]:
    """Per position: (tier, size, top pts, bottom pts, ADP of the last player in the tier)."""
    out: dict[str, list[tuple[int, int, float, float, float]]] = {}
    for pos in SKILL:
        ps = sorted((p for p in board.players.values() if p.v.pos == pos), key=lambda p: p.v.pos_rank)
        tiers: dict[int, list[BoardPlayer]] = {}
        for p in ps:
            tiers.setdefault(p.v.tier, []).append(p)
        rows = []
        for t, group in sorted(tiers.items()):
            if t > 8:
                break
            last_adp = max(g.adp_value for g in group)
            rows.append((t, len(group), group[0].v.proj_pts, group[-1].v.proj_pts, last_adp))
        out[pos] = rows
    return out


def value_gaps(board: DraftBoard, n: int = 25, market_limit: int = 150) -> tuple[list[tuple[BoardPlayer, int, int]], list[tuple[BoardPlayer, int, int]]]:
    """Values: drafted inside the top `market_limit` by ADP (or valuable enough to be) and ranked
    much higher by VORP. Traps: drafted inside the top `market_limit` but ranked much lower by VORP.
    Players the projections have at near-zero (injured/suspended) are the biggest traps and are kept."""
    mr, vr = board.market_rank(), board.value_rank()
    rows = []
    for yid, m in mr.items():
        p = board.players[yid]
        if p.v.pos in ("K", "DEF"):
            continue
        rows.append((p, m, vr.get(yid, 999)))
    values = sorted((r for r in rows if r[1] <= market_limit + 40 and r[2] <= market_limit and r[0].v.vorp > 0), key=lambda r: r[1] - r[2], reverse=True)[:n]
    traps = sorted((r for r in rows if r[1] <= market_limit), key=lambda r: r[2] - r[1], reverse=True)[:n]
    return values, traps


def render_strategy(board: DraftBoard, plans: list[PickPlan]) -> str:
    r = board.rules
    rs = r.roster_summary
    L: list[str] = []
    L.append(f"# Draft strategy: {r.name} — slot {r.my_draft_slot} of {r.num_teams}\n")
    L.append(f"_Generated {datetime.now(tz=EASTERN):%Y-%m-%d %H:%M %Z}. Draft {r.draft_time:%a %b %d %I:%M %p %Z} · {rs.draft_rounds} rounds · {r.pick_clock_seconds}s clock._\n" if r.draft_time else "")
    L.append(f"My picks (overall): {', '.join(map(str, board.my_picks))}\n")
    L.append("ADP data courtesy of FantasyFootballCalculator.com; Yahoo draft analysis; league-specific values from Yahoo and FantasyPros per-stat projections scored under this league's rules.\n")

    # ---- headline
    L.append("## Headlines\n")
    qbs = sorted((p for p in board.players.values() if p.v.pos == "QB"), key=lambda p: p.v.pos_rank)
    qb_starters = 2 * r.num_teams if rs.is_superflex else r.num_teams
    q20 = qbs[qb_starters - 1].v.proj_pts if len(qbs) >= qb_starters else 0
    cliff = next((p for p in qbs if p.v.proj_pts < q20 - 15), None)
    rb_flex = board.rules.roster_summary.flex_slots
    flex_alt = max(rep for pos, rep in ((p.v.pos, p.v.replacement_pts) for p in board.players.values()) if pos in ("RB", "WR"))
    if rs.is_superflex:
        L.append(f"- **Superflex math:** {qb_starters} QBs start league-wide. QB1 {qbs[0].v.name} projects {qbs[0].v.proj_pts:.0f}; QB{qb_starters} projects {q20:.0f}; the cliff is QB{cliff.v.pos_rank if cliff else '?'} at {cliff.v.proj_pts:.0f}. A top-{qb_starters} QB in the superflex slot beats the best RB/WR flex alternative (~{flex_alt:.0f} pts) by ~{q20 - flex_alt:.0f}, so two startable QBs are mandatory — but QB2 through QB{qb_starters} are within {qbs[1].v.proj_pts - q20:.0f} pts of each other, so *which* two matters far less than the market's 2-QB boards imply.")
    else:
        L.append("- Single-QB league: wait on QB.")
    L.append(f"- **Flex slots:** {', '.join(f'{k}×{rs.starters[k]}' for k in rb_flex)}. With 3 W/R/T plus 2 RB + 2 WR, RB/WR depth is where points live; TE only matters at the top tiers.")
    L.append("- **Yardage bonuses** add ~3–8 pts to high-volume QBs and ~1 pt to elite RB/WR; they nudge, they do not reorder tiers.")
    L.append("- **Market note:** Yahoo ADP is a 1-QB board, so QBs will go earlier in this room than Yahoo ADP says (the 2-QB board is the other bound). The availability model widens the spread for QBs accordingly.")
    L.append("")

    # ---- scarcity
    L.append("## Positional scarcity vs. my picks\n")
    L.append("Tier boundaries by league-specific points, with the ADP where each tier is usually gone. Compare with my picks: " + ", ".join(map(str, board.my_picks[:8])) + ".\n")
    for pos, rows in tier_cliffs(board).items():
        L.append(f"**{pos}**\n")
        L.append("| Tier | Players | Pts range | Last one gone by ADP | Latest of my picks where tier is still likely |")
        L.append("|---|---|---|---|---|")
        for t, n, hi, lo, last_adp in rows:
            mine = [pk for pk in board.my_picks if pk <= last_adp]
            L.append(f"| {t} | {n} | {hi:.0f}–{lo:.0f} | {last_adp:.0f} | {('pick ' + str(max(mine))) if mine else 'none (gone before pick ' + str(board.my_picks[0]) + ')'} |")
        L.append("")

    # ---- plan
    L.append("## Round-by-round plan\n")
    L.append("Each pick: the other teams are simulated taking the most likely players by blended ADP; the targets are the best players *likely* (≥50%) to be on the board, ranked by dynamic VORP (replacement level recomputed over the remaining pool and the league's remaining starting slots) × roster need. P(avail) is a normal-around-blended-ADP model whose spread grows with ADP and source disagreement. Fallbacks are ≥80% likely to be there.\n")
    for pl in plans:
        L.append(f"### Round {pl.round} — pick {pl.overall}\n")
        if pl.primary:
            L.append(f"**Primary: {pl.primary.v.name} ({pl.primary.v.pos}, {pl.primary.v.team}, bye {pl.primary.v.bye})** — {pl.primary.v.proj_pts:.0f} pts, VORP {pl.primary.v.vorp:.0f}, ADP {pl.primary.adp_value:.0f}, tier {pl.primary.v.tier}\n")
        L.append("| Target | Pos | Pts | VORP now | Tier | ADP | P(avail) |")
        L.append("|---|---|---|---|---|---|---|")
        for p, pa, dv in pl.targets:
            L.append(f"| {p.v.name} | {p.v.pos} | {p.v.proj_pts:.0f} | {dv:.0f} | {p.v.tier} | {p.adp_value:.0f} | {pa:.0%} |")
        if pl.may_fall:
            L.append("")
            L.append("If they fall (take instead): " + ", ".join(f"{p.v.name} ({p.v.pos}, VORP {dv:.0f}, {pa:.0%})" for p, pa, dv in pl.may_fall))
        if pl.fallbacks:
            L.append("")
            L.append("Fallbacks: " + ", ".join(f"{p.v.name} ({p.v.pos}, {pa:.0%})" for p, pa, _ in pl.fallbacks))
        L.append("")
        L.append("Replacement level now: " + ", ".join(f"{k} {v:.0f}" for k, v in sorted(pl.replacement.items()) if k in SKILL))
        L.append("")

    # ---- gaps
    values, traps = value_gaps(board)
    L.append("## Top 25 values (my scoring likes them more than the market)\n")
    L.append("| Player | Pos | Pts | VORP | Value rank | Market rank (ADP) | Edge |")
    L.append("|---|---|---|---|---|---|---|")
    for p, m, v in values:
        L.append(f"| {p.v.name} | {p.v.pos} | {p.v.proj_pts:.0f} | {p.v.vorp:.0f} | {v} | {m} ({p.adp_value:.0f}) | +{m - v} |")
    L.append("")
    L.append("## Top 25 traps (market likes them more than my scoring)\n")
    L.append("| Player | Pos | Pts | VORP | Value rank | Market rank (ADP) | Gap |")
    L.append("|---|---|---|---|---|---|---|")
    for p, m, v in traps:
        L.append(f"| {p.v.name} | {p.v.pos} | {p.v.proj_pts:.0f} | {p.v.vorp:.0f} | {v} | {m} ({p.adp_value:.0f}) | -{v - m} |")
    L.append("")

    # ---- byes
    L.append("## Bye weeks\n")
    pw = r.playoffs.playoff_weeks
    L.append(f"Playoffs are weeks {', '.join(map(str, pw))}; NFL byes end before then, so byes only matter for the regular season. Avoid stacking more than 3 starters on one bye. Byes among the top-60 by VORP:\n")
    top60 = board.ranked_by_vorp()[:60]
    cnt = Counter(p.v.bye for p in top60 if p.v.bye)
    L.append("| Bye | Count | Players |")
    L.append("|---|---|---|")
    for bye, n in sorted(cnt.items()):
        L.append(f"| {bye} | {n} | {', '.join(p.v.name for p in top60 if p.v.bye == bye)} |")
    plan_byes = Counter(pl.primary.v.bye for pl in plans if pl.primary and pl.primary.v.bye)
    heavy = [f"week {b} ×{n}" for b, n in plan_byes.items() if n >= 3]
    L.append("")
    L.append("Planned roster bye clusters: " + (", ".join(heavy) if heavy else "none above 2") + ".\n")

    # ---- keepers / auction
    L.append("## Keepers and auction\n")
    L.append(f"- Keepers: {len(r.keepers)} assigned." if r.keepers else "- No keepers.")
    L.append("- Snake draft; no auction budget sheet needed." if not r.is_auction else "- Auction: see max-bid sheet (not generated — league is snake).")
    L.append("")
    L.append("## Draft-day rules of thumb\n")
    L.append("1. Rounds 1–3: take the best RB/WR by VORP unless a tier-1/2 QB falls below ADP 25.")
    L.append("2. Have two top-20 QBs by the end of round 7; if the room starts a QB run (3+ of the last 6 picks), move a round early.")
    L.append("3. TE: only tier 1–2 (McBride, Bowers) are worth a premium; otherwise wait for tier 4–5 in rounds 8–11.")
    L.append("4. K and DEF in the last two rounds. Kicker scoring is total FG yards, so favour high-volume, long-range kickers.")
    L.append("5. Late rounds: upside over floor. FAAB waivers make replacement-level depth free in-season.")
    L.append("")
    return "\n".join(L)
