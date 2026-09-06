"""Phase 1: fetch league settings and normalize them into `LeagueRules`; render LEAGUE_RULES.md."""

from __future__ import annotations

import logging
import re
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from draft_ai.models import (
    BENCH_SLOTS,
    NON_ROSTER_SLOTS,
    SLOT_ELIGIBILITY,
    Bonus,
    KeeperPick,
    LeagueRules,
    PlayoffRules,
    RosterSlot,
    RosterSummary,
    ScoringSummary,
    StatRule,
    TeamInfo,
    WaiverRules,
)
from draft_ai.yahoo.yjson import as_bool, as_float, as_int

log = logging.getLogger(__name__)

EASTERN = ZoneInfo("America/New_York")


# ---------------------------------------------------------------------------------------
# Building
# ---------------------------------------------------------------------------------------
def _stat_catalog(game_stat_categories: dict[str, Any] | None, league_settings: dict[str, Any]) -> dict[int, dict[str, Any]]:
    """stat_id -> {name, display_name, group, position_type}; league settings win over the game catalog."""
    catalog: dict[int, dict[str, Any]] = {}
    if game_stat_categories:
        game = game_stat_categories.get("fantasy_content", game_stat_categories).get("game", {})
        for entry in (game.get("stat_categories") or {}).get("stats") or []:
            st = entry.get("stat", entry)
            pts = [p.get("position_type") for p in st.get("position_types") or [] if isinstance(p, dict)]
            catalog[as_int(st.get("stat_id"))] = {
                "name": st.get("name"),
                "display_name": st.get("display_name", ""),
                "group": st.get("group"),
                "position_type": pts[0] if len(pts) == 1 else st.get("position_type"),
            }
    for entry in (league_settings.get("stat_categories") or {}).get("stats") or []:
        st = entry.get("stat", entry)
        catalog[as_int(st.get("stat_id"))] = {
            "name": st.get("name"),
            "display_name": st.get("display_name", ""),
            "group": st.get("group"),
            "position_type": st.get("position_type"),
        }
    return catalog


def _parse_scoring(settings: dict[str, Any], catalog: dict[int, dict[str, Any]]) -> list[StatRule]:
    rules: list[StatRule] = []
    for entry in (settings.get("stat_modifiers") or {}).get("stats") or []:
        st = entry.get("stat", entry)
        sid = as_int(st.get("stat_id"))
        meta = catalog.get(sid, {})
        bonuses = [
            Bonus(target=as_float(b.get("bonus", b).get("target")), points=as_float(b.get("bonus", b).get("points")))
            for b in st.get("bonuses") or []
        ]
        rules.append(
            StatRule(
                stat_id=sid,
                name=str(meta.get("name") or f"stat_{sid}"),
                display_name=str(meta.get("display_name") or ""),
                group=meta.get("group"),
                position_type=meta.get("position_type"),
                points_per=as_float(st.get("value")),
                bonuses=bonuses,
            )
        )
    return rules


def _by_name(rules: list[StatRule], pattern: str, position_type: str | None = None) -> StatRule | None:
    rx = re.compile(pattern, re.IGNORECASE)
    for r in rules:
        if rx.fullmatch(r.name) and (position_type is None or r.position_type == position_type):
            return r
    return None


def _per_point(rule: StatRule | None) -> float | None:
    if rule is None or rule.points_per == 0:
        return None
    return round(1.0 / rule.points_per, 3)


def summarize_scoring(rules: list[StatRule]) -> ScoringSummary:
    rec = _by_name(rules, r"Receptions", "O")
    te_rec = _by_name(rules, r"TE Receptions|Tight End Receptions")
    s = ScoringSummary(
        ppr=rec.points_per if rec else 0.0,
        te_premium=te_rec.points_per if te_rec else 0.0,
        pass_td=(_by_name(rules, r"Passing Touchdowns") or StatRule(stat_id=-1, name="", points_per=0)).points_per,
        pass_yds_per_pt=_per_point(_by_name(rules, r"Passing Yards")),
        rush_td=(_by_name(rules, r"Rushing Touchdowns") or StatRule(stat_id=-1, name="", points_per=0)).points_per,
        rush_yds_per_pt=_per_point(_by_name(rules, r"Rushing Yards")),
        rec_td=(_by_name(rules, r"Receiving Touchdowns") or StatRule(stat_id=-1, name="", points_per=0)).points_per,
        rec_yds_per_pt=_per_point(_by_name(rules, r"Receiving Yards")),
        interception=(_by_name(rules, r"Interceptions", "O") or StatRule(stat_id=-1, name="", points_per=0)).points_per,
        fumble_lost=(_by_name(rules, r"Fumbles Lost") or StatRule(stat_id=-1, name="", points_per=0)).points_per,
        two_pt=(_by_name(rules, r"2-Point Conversions") or StatRule(stat_id=-1, name="", points_per=0)).points_per,
    )
    for r in rules:
        for b in r.bonuses:
            s.bonuses.append(f"+{b.points:g} when {r.name.lower()} ≥ {b.target:g} in a game")
    for r in rules:
        if r.position_type == "K":
            s.kicker[r.name] = r.points_per
        elif r.position_type == "DT":
            s.dst[r.name] = r.points_per
        elif r.position_type == "DP":
            s.idp[r.name] = r.points_per
    s.has_idp = bool(s.idp)
    return s


def _parse_roster(settings: dict[str, Any]) -> tuple[list[RosterSlot], RosterSummary]:
    slots: list[RosterSlot] = []
    for entry in settings.get("roster_positions") or []:
        rp = entry.get("roster_position", entry)
        pos = str(rp.get("position"))
        count = as_int(rp.get("count"))
        is_start = as_bool(rp.get("is_starting_position")) if "is_starting_position" in rp else pos not in BENCH_SLOTS | NON_ROSTER_SLOTS
        eligible = SLOT_ELIGIBILITY.get(pos, [pos])
        slots.append(RosterSlot(position=pos, count=count, is_starting=is_start, eligible=eligible))
    starters = {s.position: s.count for s in slots if s.is_starting}
    dedicated = {s.position: s.count for s in slots if s.is_starting and len(s.eligible) == 1}
    flex = {s.position: s.eligible for s in slots if s.is_starting and len(s.eligible) > 1}
    is_superflex = any("QB" in elig for label, elig in flex.items())
    bench = sum(s.count for s in slots if s.position in BENCH_SLOTS)
    ir = sum(s.count for s in slots if s.position in NON_ROSTER_SLOTS)
    total_starters = sum(starters.values())
    summary = RosterSummary(
        starters=starters,
        dedicated=dedicated,
        flex_slots=flex,
        is_superflex=is_superflex,
        total_starters=total_starters,
        bench=bench,
        ir=ir,
        draft_rounds=total_starters + bench,
    )
    return slots, summary


def _parse_teams(league: dict[str, Any]) -> list[TeamInfo]:
    teams: list[TeamInfo] = []
    for entry in league.get("teams") or []:
        t = entry.get("team", entry)
        managers = [m.get("manager", m) for m in t.get("managers") or []]
        is_me = as_bool(t.get("is_owned_by_current_login")) or any(as_bool(m.get("is_current_login")) for m in managers)
        teams.append(
            TeamInfo(
                team_key=str(t.get("team_key")),
                team_id=as_int(t.get("team_id")),
                name=str(t.get("name", "")),
                manager=", ".join(str(m.get("nickname")) for m in managers if m.get("nickname")) or None,
                is_me=is_me,
                draft_position=as_int(t["draft_position"]) if t.get("draft_position") not in (None, "") else None,
                faab_balance=as_float(t["faab_balance"]) if t.get("faab_balance") not in (None, "") else None,
                previous_season_rank=as_int(t["previous_season_team_rank"]) if t.get("previous_season_team_rank") else None,
            )
        )
    teams.sort(key=lambda x: x.team_id)
    return teams


def _parse_keepers(league: dict[str, Any]) -> list[KeeperPick]:
    """Pre-draft `draft_results` entries are keepers (already-assigned picks)."""
    out: list[KeeperPick] = []
    for entry in league.get("draft_results") or []:
        d = entry.get("draft_result", entry)
        if not d.get("player_key"):
            continue
        out.append(
            KeeperPick(
                player_key=str(d["player_key"]),
                player_id=str(d["player_key"]).split(".p.")[-1],
                team_key=str(d.get("team_key")),
                round=as_int(d.get("round")) or None,
                pick=as_int(d.get("pick")) or None,
                cost=as_float(d["cost"]) if d.get("cost") not in (None, "") else None,
            )
        )
    return out


def build_league_rules(
    league_payload: dict[str, Any],
    game_stat_categories: dict[str, Any] | None = None,
    *,
    web_draft_order: list[str] | None = None,
    fetched_at: datetime | None = None,
) -> LeagueRules:
    """`league_payload` is `league/<key>;out=settings,teams,draftresults` (format=json_f)."""
    league = league_payload.get("fantasy_content", league_payload)["league"]
    settings = league.get("settings") or {}
    misc = settings.get("0") or {}  # Yahoo tucks a few flags under a stray "0" key
    catalog = _stat_catalog(game_stat_categories, settings)
    scoring = _parse_scoring(settings, catalog)
    roster, roster_summary = _parse_roster(settings)
    teams = _parse_teams(league)
    me = next((t for t in teams if t.is_me), None)
    my_slot = as_int(league.get("draft_position")) or (me.draft_position if me else None) or None

    # Draft order: explicit team draft_positions if Yahoo publishes them, else the web page order.
    draft_order: list[str] = []
    source = None
    if all(t.draft_position for t in teams) and teams:
        draft_order = [t.team_key for t in sorted(teams, key=lambda t: t.draft_position or 0)]
        source = "api:team.draft_position"
    elif web_draft_order:
        by_name = {t.name.strip().lower(): t.team_key for t in teams}
        mapped = [by_name.get(n.strip().lower()) for n in web_draft_order]
        if all(mapped) and len(mapped) == len(teams):
            draft_order = [m for m in mapped if m]
            source = "web:draftresults page"
            for i, key in enumerate(draft_order, 1):
                for t in teams:
                    if t.team_key == key:
                        t.draft_position = i
    if not draft_order and my_slot and me:
        source = "api:league.draft_position (own slot only)"

    draft_ts = settings.get("draft_time")
    draft_time = datetime.fromtimestamp(int(draft_ts), tz=UTC).astimezone(EASTERN) if draft_ts and str(draft_ts).isdigit() else None
    playoff_start = as_int(settings.get("playoff_start_week")) or None
    end_week = as_int(league.get("end_week")) or None
    start_week = as_int(league.get("start_week")) or 1
    playoffs = PlayoffRules(
        uses_playoff=as_bool(settings.get("uses_playoff", "1")),
        num_playoff_teams=as_int(settings.get("num_playoff_teams")) or None,
        playoff_start_week=playoff_start,
        end_week=end_week,
        playoff_weeks=list(range(playoff_start, end_week + 1)) if playoff_start and end_week else [],
        regular_season_weeks=list(range(start_week, playoff_start)) if playoff_start else [],
        reseeding=as_bool(settings.get("uses_playoff_reseeding")),
        consolation=as_bool(settings.get("has_playoff_consolation_games")),
        multiweek_championship=as_bool(settings.get("has_multiweek_championship")),
    )
    waivers = WaiverRules(
        waiver_type=settings.get("waiver_type"),
        uses_faab=as_bool(settings.get("uses_faab")),
        faab_budget=me.faab_balance if me and me.faab_balance is not None else (teams[0].faab_balance if teams else None),
        waiver_rule=settings.get("waiver_rule"),
        waiver_time_days=as_int(settings.get("waiver_time")) if settings.get("waiver_time") not in (None, "") else None,
        post_draft_players=settings.get("post_draft_players"),
        trade_end_date=settings.get("trade_end_date"),
        can_trade_draft_picks=as_bool(settings.get("can_trade_draft_picks")),
    )
    is_auction = as_bool(settings.get("is_auction_draft"))
    return LeagueRules(
        league_key=str(league["league_key"]),
        league_id=str(league.get("league_id")),
        game_key=str(league["league_key"]).split(".l.")[0],
        name=str(league.get("name", "")),
        season=as_int(league.get("season")),
        num_teams=as_int(league.get("num_teams")),
        draft_status=str(league.get("draft_status", "unknown")),
        draft_type=str(settings.get("draft_type", "unknown")),
        is_auction=is_auction,
        auction_budget=as_float(settings.get("auction_budget")) if is_auction and settings.get("auction_budget") else None,
        pick_clock_seconds=as_int(settings.get("draft_pick_time")) or None,
        draft_time=draft_time,
        my_team_key=me.team_key if me else None,
        my_team_name=me.name if me else None,
        my_draft_slot=my_slot,
        draft_order=draft_order,
        draft_order_source=source,
        scoring=scoring,
        scoring_summary=summarize_scoring(scoring),
        roster=roster,
        roster_summary=roster_summary,
        keepers=_parse_keepers(league),
        waivers=waivers,
        playoffs=playoffs,
        teams=teams,
        fractional_points=as_bool(misc.get("uses_fractional_points", "1")),
        negative_points=as_bool(misc.get("uses_negative_points", "1")),
        player_pool=settings.get("player_pool"),
        fetched_at=fetched_at or datetime.now(tz=UTC),
    )


# ---------------------------------------------------------------------------------------
# Web draft-order scrape (Yahoo only exposes the custom order on the draftresults page pre-draft)
# ---------------------------------------------------------------------------------------
def parse_web_draft_order(html: str) -> list[str]:
    """Return team names in round-1 order from /f1/<league_id>/draftresults, or [] if absent."""
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "lxml")
    for table in soup.select("table"):
        rows = table.select("tr")
        if not rows or not rows[0].get_text(" ", strip=True).startswith("Round 1"):
            continue
        names: list[str] = []
        for r in rows[1:]:
            cells = r.select("td")
            if len(cells) >= 2:
                names.append(cells[-1].get_text(" ", strip=True))
        return names
    return []


# ---------------------------------------------------------------------------------------
# Markdown
# ---------------------------------------------------------------------------------------
YAHOO_DEFAULT_ROSTER = {"QB": 1, "WR": 3, "RB": 2, "TE": 1, "W/R/T": 1, "K": 1, "DEF": 1}


def unusual_flags(r: LeagueRules) -> list[str]:
    """Differences from a default Yahoo half-PPR league that matter for draft strategy."""
    s, rs = r.scoring_summary, r.roster_summary
    flags: list[str] = []
    if rs.is_superflex:
        sf = [k for k, v in rs.flex_slots.items() if "QB" in v]
        flags.append(f"**Superflex**: slot {', '.join(sf)} can start a QB. Treat QB like a premium position (2-QB pricing).")
    nflex = sum(c for k, c in rs.starters.items() if k in rs.flex_slots)
    if nflex != 1:
        flags.append(f"**{nflex} flex slots** ({', '.join(f'{k}×{rs.starters[k]}' for k in rs.flex_slots)}) vs. 1 by default.")
    for pos, default in YAHOO_DEFAULT_ROSTER.items():
        have = rs.starters.get(pos)
        if pos in ("W/R/T",):
            continue
        if have is not None and have != default:
            flags.append(f"**{pos} starters = {have}** (Yahoo default {default}).")
    if s.ppr != 0.5:
        flags.append(f"**Receptions worth {s.ppr:g}** (default 0.5).")
    if s.te_premium:
        flags.append(f"**TE premium**: +{s.te_premium:g} per TE reception.")
    if s.pass_td != 4:
        flags.append(f"**Passing TD = {s.pass_td:g}** (default 4).")
    if s.pass_yds_per_pt != 25:
        flags.append(f"**Passing yards: 1 pt per {s.pass_yds_per_pt}** (default 25).")
    if s.bonuses:
        flags.append("**Per-game yardage bonuses**: " + "; ".join(s.bonuses) + ". Favors high-volume QBs/RBs/WRs with big-game upside.")
    if "Field Goals Total Yards" in s.kicker:
        flags.append(f"**Kicker scoring by total FG yards** ({s.kicker['Field Goals Total Yards']:g}/yd) instead of distance tiers; no explicit FG-made or miss penalties. Volume + long-range kickers gain.")
    if any("Extra Point Returned" in k for k in s.dst):
        flags.append("**DST scores 2-pt/XP returns**.")
    if rs.ir != 2:
        flags.append(f"**{rs.ir} IR slots**.")
    if rs.bench != 6:
        flags.append(f"**{rs.bench} bench slots**.")
    if r.waivers.uses_faab:
        flags.append(f"**FAAB waivers** (budget {r.waivers.faab_budget:g}) — depth is cheap to replace mid-season; lean upside in late rounds.")
    if r.keepers:
        flags.append(f"**{len(r.keepers)} keepers** already assigned.")
    if r.playoffs.playoff_weeks and r.playoffs.playoff_weeks[-1] >= 17:
        flags.append(f"**Playoffs run through week {r.playoffs.playoff_weeks[-1]}** — week-17 rest risk for players on clinched teams.")
    return flags


def render_markdown(r: LeagueRules) -> str:
    s, rs = r.scoring_summary, r.roster_summary
    L: list[str] = []
    L.append(f"# League rules: {r.name}\n")
    L.append(f"_Generated {r.fetched_at.astimezone(EASTERN):%Y-%m-%d %H:%M %Z} from Yahoo league `{r.league_key}` (season {r.season})._\n")
    L.append("## League\n")
    L.append(f"- **Teams:** {r.num_teams}")
    L.append(f"- **My team:** {r.my_team_name} (`{r.my_team_key}`)")
    L.append(f"- **Scoring type:** head-to-head, fractional points {'on' if r.fractional_points else 'off'}, negative points {'on' if r.negative_points else 'off'}")
    L.append(f"- **Player pool:** {r.player_pool}")
    L.append("")
    L.append("## Draft\n")
    L.append(f"- **Status:** {r.draft_status}")
    L.append(f"- **Type:** {'auction' if r.is_auction else 'snake'} ({r.draft_type})" + (f", budget ${r.auction_budget:g}" if r.is_auction else ""))
    if r.draft_time:
        L.append(f"- **Time:** {r.draft_time:%a %b %d, %Y %I:%M %p %Z}")
    L.append(f"- **Pick clock:** {r.pick_clock_seconds}s")
    L.append(f"- **Rounds:** {rs.draft_rounds} ({rs.total_starters} starters + {rs.bench} bench)")
    L.append(f"- **My draft slot:** {r.my_draft_slot if r.my_draft_slot else 'not published yet'}")
    if r.draft_order:
        L.append(f"- **Round-1 order** (source: {r.draft_order_source}):")
        names = {t.team_key: t.name for t in r.teams}
        for i, key in enumerate(r.draft_order, 1):
            mark = " ← me" if key == r.my_team_key else ""
            L.append(f"  {i}. {names.get(key, key)}{mark}")
    if r.my_draft_slot and not r.is_auction:
        picks = my_pick_numbers(r.my_draft_slot, r.num_teams, rs.draft_rounds)
        L.append(f"- **My overall picks (snake):** {', '.join(str(p) for p in picks)}")
    L.append("")
    L.append("## Roster\n")
    L.append("| Slot | Count | Starting | Eligible |")
    L.append("|---|---|---|---|")
    for slot in r.roster:
        L.append(f"| {slot.position} | {slot.count} | {'yes' if slot.is_starting else 'no'} | {', '.join(slot.eligible) or '—'} |")
    L.append("")
    L.append(f"- Dedicated starters: {', '.join(f'{k}×{v}' for k, v in rs.dedicated.items())}")
    flex_desc = ", ".join(f"{k}×{rs.starters[k]} ({'/'.join(v)})" for k, v in rs.flex_slots.items()) or "none"
    L.append(f"- Flex starters: {flex_desc}")
    L.append(f"- Superflex / 2-QB capable: **{'yes' if rs.is_superflex else 'no'}**")
    L.append(f"- Bench {rs.bench}, IR {rs.ir}")
    L.append("")
    L.append("## Scoring\n")
    L.append("| stat_id | Stat | Group | Points | Bonuses |")
    L.append("|---|---|---|---|---|")
    for st in r.scoring:
        bon = "; ".join(f"+{b.points:g} @ {b.target:g}" for b in st.bonuses) or ""
        L.append(f"| {st.stat_id} | {st.name} | {st.position_type or ''}/{st.group or ''} | {st.points_per:g} | {bon} |")
    L.append("")
    L.append("### Derived\n")
    L.append(f"- PPR: **{s.ppr:g}** per reception" + (f", TE premium +{s.te_premium:g}" if s.te_premium else " (no TE premium)"))
    L.append(f"- Passing: {s.pass_td:g}/TD, 1 pt per {s.pass_yds_per_pt} yds, INT {s.interception:g}")
    L.append(f"- Rushing: {s.rush_td:g}/TD, 1 pt per {s.rush_yds_per_pt} yds")
    L.append(f"- Receiving: {s.rec_td:g}/TD, 1 pt per {s.rec_yds_per_pt} yds")
    L.append(f"- Fumbles lost {s.fumble_lost:g}, 2-pt conversions {s.two_pt:g}")
    L.append("- Bonuses: " + ("; ".join(s.bonuses) if s.bonuses else "none"))
    L.append("- Kicker: " + (", ".join(f"{k} {v:g}" for k, v in s.kicker.items()) or "none"))
    L.append("- DST: " + (", ".join(f"{k} {v:g}" for k, v in s.dst.items()) or "none"))
    L.append(f"- IDP: {'yes — ' + ', '.join(f'{k} {v:g}' for k, v in s.idp.items()) if s.has_idp else 'no'}")
    L.append("")
    L.append("## Keepers\n")
    if r.keepers:
        for k in r.keepers:
            L.append(f"- {k.name or k.player_key} → {k.team_key} (round {k.round}, pick {k.pick}{', cost ' + str(k.cost) if k.cost else ''})")
    else:
        L.append("- None assigned (draft_results is empty pre-draft).")
    L.append("")
    L.append("## Waivers and trades\n")
    w = r.waivers
    L.append(f"- Waiver type: {w.waiver_type} ({'FAAB' if w.uses_faab else 'priority'}), budget {w.faab_budget:g}" if w.faab_budget is not None else f"- Waiver type: {w.waiver_type}")
    L.append(f"- Waiver rule: {w.waiver_rule}, waiver period {w.waiver_time_days} day(s), post-draft players: {w.post_draft_players}")
    L.append(f"- Trade deadline: {w.trade_end_date}; draft-pick trades {'allowed' if w.can_trade_draft_picks else 'not allowed'}")
    L.append("")
    L.append("## Playoffs\n")
    p = r.playoffs
    L.append(f"- {p.num_playoff_teams} teams, weeks {', '.join(map(str, p.playoff_weeks)) or '?'} (regular season weeks {p.regular_season_weeks[0] if p.regular_season_weeks else '?'}–{p.regular_season_weeks[-1] if p.regular_season_weeks else '?'})")
    L.append(f"- Reseeding {'on' if p.reseeding else 'off'}, consolation {'on' if p.consolation else 'off'}, multi-week championship {'yes' if p.multiweek_championship else 'no'}")
    L.append("")
    L.append("## Teams\n")
    L.append("| # | Team | Manager | Draft slot | FAAB | Last season |")
    L.append("|---|---|---|---|---|---|")
    for t in r.teams:
        L.append(f"| {t.team_id} | {t.name}{' **(me)**' if t.is_me else ''} | {t.manager or ''} | {t.draft_position or ''} | {t.faab_balance if t.faab_balance is not None else ''} | {t.previous_season_rank or ''} |")
    L.append("")
    L.append("## Unusual vs. a default Yahoo half-PPR league\n")
    flags = unusual_flags(r)
    L.extend(f"- {f}" for f in flags) if flags else L.append("- Nothing unusual.")
    L.append("")
    return "\n".join(L)


def my_pick_numbers(slot: int, num_teams: int, rounds: int) -> list[int]:
    """Overall pick numbers for a snake draft slot (1-based)."""
    picks = []
    for rnd in range(1, rounds + 1):
        pos_in_round = slot if rnd % 2 == 1 else num_teams - slot + 1
        picks.append((rnd - 1) * num_teams + pos_in_round)
    return picks
