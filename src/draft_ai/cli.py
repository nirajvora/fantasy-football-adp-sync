"""`draft-ai` command-line interface."""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import typer
from rich.console import Console
from rich.table import Table

from draft_ai.config import AppConfig, load_settings, set_env_file
from draft_ai.logging_setup import setup_logging
from draft_ai.yahoo.client import YahooApiError

app = typer.Typer(help="Yahoo Fantasy Football draft intelligence.", no_args_is_help=True)
console = Console()
log = logging.getLogger("draft_ai")


@app.callback()
def _main(
    verbose: bool = typer.Option(False, "--verbose", "-v", help="Debug logging."),
    env_file: str | None = typer.Option(None, "--env-file", help="Dotenv file to load instead of .env"),
) -> None:
    setup_logging(verbose)
    set_env_file(env_file)


def _explain_api_error(exc: YahooApiError) -> None:
    console.print(f"[red]Yahoo API HTTP {exc.status}[/] for [bold]{exc.path}[/]")
    console.print(exc.body[:1500] or "(empty body)")
    if exc.status == 401 and "additional_authorization_required" in exc.body:
        console.print(
            "\n[yellow]The token is valid but was not granted the Fantasy Sports scope.[/] "
            "Re-run `draft-ai auth --force` with YAHOO_SCOPE=fspt-r (the default) using an app that "
            "has Fantasy Sports permission; if Yahoo answers 'invalid_scope', that app cannot access "
            "the Fantasy API."
        )
    if exc.status == 403:
        console.print(
            "\n[yellow]403 means the token is valid but this app is not authorized for the Fantasy "
            "Sports API.[/] Check the app at https://developer.yahoo.com/apps/ has Fantasy Sports "
            "(read) permission; if that option is missing, Yahoo's app review has not granted it."
        )


# ---------------------------------------------------------------------------------------
# Phase 0
# ---------------------------------------------------------------------------------------
@app.command()
def auth(
    force: bool = typer.Option(False, "--force", help="Re-run the browser flow even if a token exists."),
    no_browser: bool = typer.Option(False, "--no-browser", help="Print the URL instead of opening a browser."),
) -> None:
    """Authorize with Yahoo (OAuth 2.0) and persist the token for silent refresh."""
    from draft_ai.yahoo.auth import YahooAuth

    settings = load_settings()
    ya = YahooAuth(settings)
    existing = ya.load_token()
    if existing and not force:
        if existing.is_expired():
            existing = ya.refresh(existing)
        console.print(
            f"[green]Already authenticated.[/] Token valid for {existing.seconds_remaining:.0f}s "
            f"(refresh token saved at {settings.token_path}). Use --force to re-authorize."
        )
        return
    ya.interactive_login(open_browser=not no_browser)
    console.print(f"[green]Saved token to {settings.token_path}[/]")


@app.command()
def leagues(
    select: str | None = typer.Option(None, help="league_key to store as the target league (skips the prompt)."),
    no_prompt: bool = typer.Option(False, "--no-prompt", help="List only; do not ask which league to use."),
) -> None:
    """List my NFL leagues for the current season and pick the target league."""
    from draft_ai.yahoo.auth import NotAuthenticated
    from draft_ai.yahoo.client import YahooClient
    from draft_ai.yahoo.leagues import fetch_leagues

    settings = load_settings()
    client = YahooClient(settings)
    try:
        found = fetch_leagues(client)
    except NotAuthenticated as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(2)
    except YahooApiError as exc:
        _explain_api_error(exc)
        raise typer.Exit(1)
    if not found:
        console.print("[yellow]No NFL leagues returned for the current season.[/]")
        raise typer.Exit(1)

    table = Table(title="My Yahoo NFL leagues (current season)")
    for col in ("#", "league_key", "name", "num_teams", "draft_status", "draft_type", "is_auction_draft", "scoring"):
        table.add_column(col)
    for i, lg in enumerate(found, 1):
        table.add_row(
            str(i), lg.league_key, lg.name, str(lg.num_teams), lg.draft_status,
            str(lg.draft_type), "-" if lg.is_auction_draft is None else str(lg.is_auction_draft),
            str(lg.scoring_type),
        )
    console.print(table)

    cfg = AppConfig.load(settings.config_path)
    chosen = None
    if select:
        chosen = next((lg for lg in found if lg.league_key == select), None)
        if chosen is None:
            console.print(f"[red]--select {select} does not match any league above.[/]")
            raise typer.Exit(1)
    elif not no_prompt and sys.stdin.isatty():
        if cfg.league_key:
            console.print(f"Current target league: [bold]{cfg.league_key}[/] ({cfg.league_name})")
        idx = typer.prompt("Which league # should be the target? (0 = keep current)", default=0, type=int)
        if 1 <= idx <= len(found):
            chosen = found[idx - 1]
    if chosen:
        cfg.league_key, cfg.league_name, cfg.season = chosen.league_key, chosen.name, chosen.season
        cfg.save(settings.config_path)
        console.print(f"[green]Stored league_key={chosen.league_key} in {settings.config_path}[/]")
    elif cfg.league_key:
        console.print(f"Target league unchanged: {cfg.league_key}")


# ---------------------------------------------------------------------------------------
# Phase 1
# ---------------------------------------------------------------------------------------
@app.command()
def rules(
    league: str | None = typer.Option(None, "--league", help="league_key (defaults to config.json)."),
    out: str = typer.Option("LEAGUE_RULES.md", "--out", help="Markdown output path."),
    json_out: str | None = typer.Option(None, "--json", help="Where to write the LeagueRules JSON (default data/league_rules.json)."),
    save_config: bool = typer.Option(True, "--save-config/--no-save-config", help="Store my team_key/draft slot in config.json."),
) -> None:
    """Fetch league settings, normalize to LeagueRules (data/league_rules.json) and write LEAGUE_RULES.md."""
    from draft_ai.rules import build_league_rules, parse_web_draft_order, render_markdown
    from draft_ai.yahoo.client import YahooClient
    from draft_ai.yahoo.web import FANTASY_WEB, WebSessionError

    settings = load_settings()
    cfg = AppConfig.load(settings.config_path)
    league_key = league or cfg.league_key
    if not league_key:
        console.print("[red]No league selected. Run `draft-ai leagues` first or pass --league.[/]")
        raise typer.Exit(1)
    client = YahooClient(settings)
    try:
        league_payload = client.get(f"league/{league_key};out=settings,teams,draftresults", raw_name="league_settings_teams_draftresults")
        client.get(f"league/{league_key}/settings", raw_name="league_settings")
        stat_cats = client.get("game/nfl/stat_categories", raw_name="game_stat_categories")
    except YahooApiError as exc:
        _explain_api_error(exc)
        raise typer.Exit(1)
    web_order: list[str] = []
    if client.transport == "cookie":
        try:
            league_id = league_key.split(".l.")[-1]
            html = client.web.get(f"{FANTASY_WEB}/f1/{league_id}/draftresults", raw_name="web_draftresults").text
            web_order = parse_web_draft_order(html)
        except WebSessionError as exc:
            log.warning("Could not read draft order from the web page: %s", exc)
    rules_obj = build_league_rules(league_payload, stat_cats, web_draft_order=web_order)
    json_path = Path(json_out) if json_out else settings.data_dir / "league_rules.json"
    json_path.parent.mkdir(parents=True, exist_ok=True)
    json_path.write_text(rules_obj.model_dump_json(indent=2))
    Path(out).write_text(render_markdown(rules_obj))
    if save_config:
        cfg.team_key, cfg.draft_slot = rules_obj.my_team_key, rules_obj.my_draft_slot
        cfg.save(settings.config_path)
    console.print(f"[green]Wrote {out} and {json_path}[/] — my team {rules_obj.my_team_name}, slot {rules_obj.my_draft_slot}")


@app.command("rules-diff")
def rules_diff(
    a: str = typer.Argument("data/league_rules.json"),
    b: str = typer.Argument(..., help="Second LeagueRules JSON (e.g. the mirrored mock league)."),
) -> None:
    """Compare two LeagueRules files on every scoring and roster field (mock-league acceptance check)."""
    from draft_ai.models import LeagueRules

    ra, rb = LeagueRules.model_validate_json(Path(a).read_text()), LeagueRules.model_validate_json(Path(b).read_text())
    diffs: list[str] = []
    sa = {s.stat_id: (s.points_per, tuple((x.target, x.points) for x in s.bonuses)) for s in ra.scoring}
    sb = {s.stat_id: (s.points_per, tuple((x.target, x.points) for x in s.bonuses)) for s in rb.scoring}
    names = {s.stat_id: s.name for s in ra.scoring + rb.scoring}
    for sid in sorted(set(sa) | set(sb)):
        if sa.get(sid) != sb.get(sid):
            diffs.append(f"scoring {sid} {names.get(sid)}: {sa.get(sid)} vs {sb.get(sid)}")
    rosa = [(s.position, s.count, s.is_starting) for s in ra.roster]
    rosb = [(s.position, s.count, s.is_starting) for s in rb.roster]
    if rosa != rosb:
        diffs.append(f"roster: {rosa} vs {rosb}")
    for field_name in ("num_teams", "draft_type", "is_auction", "pick_clock_seconds", "fractional_points", "negative_points", "player_pool"):
        if getattr(ra, field_name) != getattr(rb, field_name):
            diffs.append(f"{field_name}: {getattr(ra, field_name)} vs {getattr(rb, field_name)}")
    for field_name in ("uses_faab", "waiver_type"):
        if getattr(ra.waivers, field_name) != getattr(rb.waivers, field_name):
            diffs.append(f"waivers.{field_name}: {getattr(ra.waivers, field_name)} vs {getattr(rb.waivers, field_name)}")
    for field_name in ("num_playoff_teams", "playoff_start_week", "end_week"):
        if getattr(ra.playoffs, field_name) != getattr(rb.playoffs, field_name):
            diffs.append(f"playoffs.{field_name}: {getattr(ra.playoffs, field_name)} vs {getattr(rb.playoffs, field_name)}")
    if diffs:
        console.print(f"[red]{len(diffs)} difference(s):[/]")
        for d in diffs:
            console.print("  - " + d)
        raise typer.Exit(1)
    console.print("[green]Scoring, roster, draft, waiver and playoff settings match.[/]")


# ---------------------------------------------------------------------------------------
# Phase 2 / 3
# ---------------------------------------------------------------------------------------
@app.command()
def values(
    refresh: bool = typer.Option(False, "--refresh", help="Ignore the hourly cache and refetch sources."),
    bench_share: float = typer.Option(0.0, "--bench-share", help="Push replacement level deeper by this fraction of starters (0 = pure starters)."),
    top: int = typer.Option(8, "--top", help="Rows per position to print for the spot-check."),
) -> None:
    """Compute league-specific projected points, VORP and tiers -> data/values.csv."""
    from draft_ai.pipeline import build_values, load_rules, write_values_csv

    settings = load_settings()
    rules_obj = load_rules(settings)
    try:
        res = build_values(settings, rules_obj, force_refresh=refresh, bench_share=bench_share)
    except YahooApiError as exc:
        _explain_api_error(exc)
        raise typer.Exit(1)
    out = settings.data_dir / "values.csv"
    write_values_csv(out, res.players)
    for wmsg in res.warnings:
        console.print(f"[yellow]warning:[/] {wmsg}")
    console.print(f"[green]Wrote {out}[/] ({len(res.players)} players; sources: {res.source_counts})")
    outs = [p for p in res.players if p.out]
    if outs:
        console.print(f"[yellow]Excluded as out for the season ({len(outs)}):[/] " + ", ".join(f"{p.name} ({p.pos}, {p.status})" for p in outs))
    console.print("Replacement level (pts): " + ", ".join(f"{k} {v:.1f}" for k, v in sorted(res.levels.by_pos.items())))
    console.print("League starters by position after flex fill: " + ", ".join(f"{k} {v}" for k, v in sorted(res.levels.starters_by_pos.items())))
    console.print("Flex allocation: " + "; ".join(f"{slot}: {alloc}" for slot, alloc in res.levels.flex_allocation.items()))
    for pos in ("QB", "RB", "WR", "TE", "K", "DEF"):
        table = Table(title=f"Top {top} {pos}")
        for col in ("rk", "name", "team", "bye", "pts", "base", "bonus", "vorp", "tier", "yahoo_pts", "src"):
            table.add_column(col)
        for p in [x for x in res.players if x.pos == pos and not x.out][:top]:
            table.add_row(str(p.pos_rank), p.name, p.team, str(p.bye or ""), f"{p.proj_pts:.1f}", f"{p.base_pts:.1f}", f"{p.bonus_pts:.1f}", f"{p.vorp:.1f}", str(p.tier), f"{p.yahoo_pts:.1f}" if p.yahoo_pts else "", ",".join(s[:2] for s in p.sources))
        console.print(table)


@app.command()
def adp(
    refresh: bool = typer.Option(False, "--refresh", help="Ignore the hourly cache and refetch sources."),
    top: int = typer.Option(15, "--top", help="Rows to print."),
) -> None:
    """Fetch and blend ADP from Yahoo, FantasyFootballCalculator and FantasyPros -> data/adp.csv."""
    from draft_ai.pipeline import (
        build_adp,
        build_index,
        coverage_stats,
        load_rules,
        read_values_csv,
        write_adp_csv,
    )
    from draft_ai.projections.yahoo import YahooProjections
    from draft_ai.yahoo.client import YahooClient

    settings = load_settings()
    rules_obj = load_rules(settings)
    client = YahooClient(settings)
    index = build_index(YahooProjections(settings, client, rules_obj.league_key).fetch())
    values_path = settings.data_dir / "values.csv"
    vals = read_values_csv(values_path) if values_path.exists() else []
    try:
        res = build_adp(settings, rules_obj, index, client=client, force_refresh=refresh)
    except RuntimeError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    out = settings.data_dir / "adp.csv"
    sources = write_adp_csv(out, res, index, vals)
    for name, err in res.sources_failed.items():
        console.print(f"[yellow]warning:[/] ADP source {name} unavailable: {err[:160]}")
    console.print(f"[green]Wrote {out}[/] sources ok: {res.sources_ok}")
    for a in res.attributions:
        console.print(f"  {a}")
    if vals:
        cov = coverage_stats(vals, res.blended)
        console.print(f"Coverage of my top-{cov['top_n']} by VORP: {cov['with_any_adp']} have any ADP, {cov['with_2plus_sources']} have >= 2 sources")
    table = Table(title=f"Top {top} by blended ADP")
    for col in ("adp", "name", "pos", "team", "disagree", "n", *sources):
        table.add_column(col)
    rows = sorted((b for b in res.blended.values() if b.blended is not None), key=lambda b: b.blended or 999)[:top]
    for b in rows:
        p = index.by_id.get(b.yahoo_id)
        if not p:
            continue
        table.add_row(f"{b.blended:.1f}", p.name, p.pos, p.team, f"{b.disagreement:.1f}" if b.disagreement is not None else "", str(b.n_sources), *[f"{b.per_source[s]:.1f}" if s in b.per_source else "" for s in sources])
    console.print(table)


# ---------------------------------------------------------------------------------------
# Phase 4
# ---------------------------------------------------------------------------------------
@app.command()
def strategy(
    slot: int | None = typer.Option(None, "--slot", help="Override my draft slot."),
    out: str = typer.Option("DRAFT_STRATEGY.md", "--out"),
) -> None:
    """Generate DRAFT_STRATEGY.md from values.csv + adp.csv for my draft slot."""
    from draft_ai.board import DraftBoard
    from draft_ai.strategy import plan_rounds, render_strategy

    settings = load_settings()
    board = DraftBoard.load(settings, draft_slot=slot)
    if not board.rules.my_draft_slot and not slot:
        console.print("[yellow]Draft slot unknown — pass --slot N.[/]")
        raise typer.Exit(1)
    plans = plan_rounds(board)
    Path(out).write_text(render_strategy(board, plans))
    console.print(f"[green]Wrote {out}[/] for slot {slot or board.rules.my_draft_slot}; picks {board.my_picks}")
    for pl in plans[:8]:
        console.print(f"  R{pl.round} (#{pl.overall}): {pl.primary.v.name if pl.primary else '-'}  | " + ", ".join(f"{p.v.name} {pa:.0%}" for p, pa, _ in pl.targets[:4]))


# ---------------------------------------------------------------------------------------
# Phase 5
# ---------------------------------------------------------------------------------------
@app.command()
def live(
    poll: float = typer.Option(7.0, "--poll", help="Seconds between polls (min 5)."),
    simulate: bool = typer.Option(False, "--simulate", help="Dry run: fabricate picks by ADP instead of polling Yahoo."),
    league: str | None = typer.Option(None, "--league", help="league_key override (e.g. a mirrored mock league)."),
    log_file: str = typer.Option("data/draft_log.jsonl", "--log"),
    iterations: int | None = typer.Option(None, "--iterations", help="Stop after N polls (testing)."),
) -> None:
    """Live draft companion: polls draft results and shows best available, availability odds, needs."""
    from draft_ai.board import DraftBoard
    from draft_ai.live import LiveDraft
    from draft_ai.yahoo.client import YahooClient

    settings = load_settings()
    board = DraftBoard.load(settings)
    if league:
        board.rules.league_key = league
    client = None if simulate else YahooClient(settings)
    LiveDraft(board, client, poll_seconds=poll, log_path=Path(log_file), simulate=simulate, console=console).run(max_iterations=iterations)
    console.print(f"Draft log: {log_file}")


@app.command()
def web(
    port: int = typer.Option(8787, "--port"),
    poll: float = typer.Option(7.0, "--poll", help="Seconds between Yahoo polls (min 5)."),
    simulate: bool = typer.Option(False, "--simulate", help="Dry run with fabricated picks."),
    league: str | None = typer.Option(None, "--league", help="league_key override."),
    log_file: str = typer.Option("data/draft_log.jsonl", "--log"),
    no_browser: bool = typer.Option(False, "--no-browser"),
    sleepers_file: str = typer.Option("sleepers.txt", "--sleepers", help="Text file of sleeper names (re-read on every refresh)."),
    avoid_file: str = typer.Option("avoid.txt", "--avoid", help="Text file of players to avoid (re-read on every refresh)."),
) -> None:
    """Clean web view: remaining players ranked by FFC 2-QB ADP, with top-12-left counters and sleeper markers."""
    from draft_ai.board import DraftBoard
    from draft_ai.web import RemainingView, serve
    from draft_ai.yahoo.client import YahooClient

    settings = load_settings()
    board = DraftBoard.load(settings)
    if league:
        board.rules.league_key = league
    client = None if simulate else YahooClient(settings)
    sleepers_path = Path(sleepers_file) if Path(sleepers_file).is_absolute() else settings.home / sleepers_file
    avoid_path = Path(avoid_file) if Path(avoid_file).is_absolute() else settings.home / avoid_file
    serve(RemainingView(board, client, poll_seconds=poll, log_path=Path(log_file), simulate=simulate, sleepers_path=sleepers_path, avoid_path=avoid_path), port, open_browser=not no_browser)


def _show_list(sleepers_file: str) -> None:
    from draft_ai.board import DraftBoard
    from draft_ai.sleepers import load_sleepers

    settings = load_settings()
    path = Path(sleepers_file) if Path(sleepers_file).is_absolute() else settings.home / sleepers_file
    sl = load_sleepers(path, DraftBoard.load(settings))
    table = Table(title=f"{path.name}: {len(sl.entries)} unique entries")
    for col in ("line", "resolved to", "how"):
        table.add_column(col)
    for e in sl.entries:
        table.add_row(e.raw, e.resolved_name or "[red]UNMATCHED[/]", f"{e.method} {e.score:.0f}" if e.yahoo_id else "")
    console.print(table)
    if sl.unresolved:
        console.print(f"[yellow]{len(sl.unresolved)} unmatched — fix the spelling or add the position (e.g. 'Name WR').[/]")


@app.command()
def sleepers(sleepers_file: str = typer.Option("sleepers.txt", "--file")) -> None:
    """Show how each line of sleepers.txt resolved to a Yahoo player (fix unmatched spellings)."""
    _show_list(sleepers_file)


@app.command()
def avoid(avoid_file: str = typer.Option("avoid.txt", "--file")) -> None:
    """Show how each line of avoid.txt resolved to a Yahoo player."""
    _show_list(avoid_file)


@app.command()
def review(
    log_file: str = typer.Option("data/draft_log.jsonl", "--log"),
    out: str = typer.Option("MOCK_REVIEW.md", "--out"),
) -> None:
    """Write a post-draft review (recommendations followed, availability-model misses) from the draft log."""
    from draft_ai.board import DraftBoard
    from draft_ai.review import load_log, render_review

    settings = load_settings()
    events = load_log(Path(log_file))
    if not events:
        console.print(f"[yellow]No events in {log_file}[/]")
        raise typer.Exit(1)
    Path(out).write_text(render_review(DraftBoard.load(settings), events))
    console.print(f"[green]Wrote {out}[/] from {len(events)} events")


# ---------------------------------------------------------------------------------------
# Fallback: Yahoo website via browser session cookies
# ---------------------------------------------------------------------------------------
session_app = typer.Typer(help="Yahoo *website* session (fallback when the API refuses the app).")
app.add_typer(session_app, name="session")


@session_app.command("import")
def session_import(
    curl_file: str = typer.Argument(..., help="File containing a browser 'Copy as cURL' of a logged-in Yahoo Fantasy page."),
) -> None:
    """Store cookies from a copied cURL command in .secrets/ (never printed or committed)."""
    from draft_ai.yahoo.web import WebSessionError, YahooWebSession, parse_curl

    settings = load_settings()
    text = Path(curl_file).read_text(encoding="utf-8")
    try:
        stored = parse_curl(text)
    except WebSessionError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    stored.save(YahooWebSession(settings).path)
    console.print(
        f"[green]Imported {len(stored.cookies)} cookies and {len(stored.headers)} headers[/] "
        f"from {stored.source_url or '(unknown url)'}"
    )


@session_app.command("check")
def session_check() -> None:
    """Fetch the Yahoo Fantasy Football home page with the stored session and report login state."""
    from draft_ai.yahoo.web import FANTASY_WEB, NotLoggedIn, WebSessionError, YahooWebSession

    settings = load_settings()
    try:
        resp = YahooWebSession(settings).get(f"{FANTASY_WEB}/f1", raw_name="web_f1_home")
    except NotLoggedIn as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(2)
    except WebSessionError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    html = resp.text
    logged_in = "Sign in" not in html[:20000] and ("/f1/" in html)
    console.print(f"HTTP {resp.status_code}, {len(html)} bytes, logged_in={logged_in}; saved to data/raw/web_f1_home.html")


@app.command("web-fetch")
def web_fetch(
    url: str = typer.Argument(..., help="Absolute URL or path under football.fantasysports.yahoo.com"),
    name: str = typer.Option("web_fetch", help="Name for the data/raw/ dump."),
) -> None:
    """Debug: fetch any Yahoo Fantasy web page with the stored session and save it to data/raw/."""
    from draft_ai.yahoo.web import WebSessionError, YahooWebSession

    settings = load_settings()
    try:
        resp = YahooWebSession(settings).get(url, raw_name=name)
    except WebSessionError as exc:
        console.print(f"[red]{exc}[/]")
        raise typer.Exit(1)
    console.print(f"HTTP {resp.status_code}, {len(resp.content)} bytes, content-type={resp.headers.get('content-type')}")


@app.command()
def raw(path: str = typer.Argument(..., help="API path relative to /fantasy/v2/, e.g. 'league/461.l.12345/settings'")) -> None:
    """Debug: GET any Fantasy API path and print the raw JSON."""
    from draft_ai.yahoo.client import YahooClient

    settings = load_settings()
    try:
        data = YahooClient(settings).get(path)
    except YahooApiError as exc:
        console.print(f"[red]HTTP {exc.status}[/] for {exc.path}\n{exc.body}")
        raise typer.Exit(1)
    console.print_json(json.dumps(data))


if __name__ == "__main__":  # pragma: no cover
    app()
