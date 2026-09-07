"""Phase 2/3 orchestration: projections -> values.csv, ADP sources -> adp.csv."""

from __future__ import annotations

import csv
import logging
import time
from dataclasses import dataclass, field
from pathlib import Path

from draft_ai.adp.base import ADPRecord, ADPSource
from draft_ai.adp.blend import BlendedADP, blend_adp
from draft_ai.adp.fantasypros import FantasyProsADP, fp_adp_page_for
from draft_ai.adp.ffc import FFCADP, ffc_formats_for
from draft_ai.adp.yahoo import YahooADP
from draft_ai.config import Settings
from draft_ai.models import LeagueRules
from draft_ai.players import POSITIONS, Player, PlayerIndex, is_out_for_season
from draft_ai.projections.base import PlayerProjection, ProjectionSource
from draft_ai.projections.fantasypros import FantasyProsProjections
from draft_ai.projections.yahoo import YahooProjections
from draft_ai.scoring import score_stats
from draft_ai.valuation import ReplacementLevels, ValuedPlayer, value_players
from draft_ai.yahoo.client import YahooClient

log = logging.getLogger(__name__)

VALUES_COLUMNS = [
    "name", "team", "pos", "yahoo_player_id", "proj_pts_league", "vorp", "tier",
    "pos_rank", "overall_rank", "bye", "base_pts", "bonus_pts", "replacement_pts", "yahoo_proj_pts", "sources", "eligible",
    "status", "injury_note", "out",
]
PROJECTION_WEIGHTS = {"yahoo": 0.5, "fantasypros": 0.5, "fantasypros_csv": 0.5}


def load_rules(settings: Settings) -> LeagueRules:
    path = settings.data_dir / "league_rules.json"
    if not path.exists():
        raise FileNotFoundError("data/league_rules.json missing — run `draft-ai rules` first")
    return LeagueRules.model_validate_json(path.read_text())


def build_index(projections: list[PlayerProjection]) -> PlayerIndex:
    players = [
        Player(yahoo_id=p.yahoo_id, name=p.name, team=p.team, pos=p.pos, bye=p.bye, eligible=p.eligible)
        for p in projections
        if p.source == "yahoo" and p.yahoo_id
    ]
    return PlayerIndex(players)


@dataclass
class ValuesResult:
    players: list[ValuedPlayer]
    levels: ReplacementLevels
    index: PlayerIndex
    source_counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)


def build_values(settings: Settings, rules: LeagueRules, *, client: YahooClient | None = None, force_refresh: bool = False, extra_sources: list[ProjectionSource] | None = None, bench_share: float = 0.0) -> ValuesResult:
    client = client or YahooClient(settings)
    warnings: list[str] = []
    yahoo_src = YahooProjections(settings, client, rules.league_key, force_refresh=force_refresh)
    yahoo_rows = yahoo_src.fetch()
    index = build_index(yahoo_rows)
    log.info("player index: %d Yahoo players", len(index.players))

    per_player: dict[str, dict[str, PlayerProjection]] = {}
    for p in yahoo_rows:
        per_player.setdefault(p.yahoo_id or "", {})["yahoo"] = p
    sources: list[ProjectionSource] = [FantasyProsProjections(settings, force_refresh=force_refresh), *(extra_sources or [])]
    counts = {"yahoo": len(yahoo_rows)}
    for src in sources:
        try:
            rows = src.fetch()
        except Exception as exc:  # noqa: BLE001 - any source failure must degrade, not crash
            warnings.append(f"projection source {src.name} unavailable: {exc}")
            log.warning(warnings[-1])
            continue
        matched = 0
        for r in rows:
            m = index.match(r.name, r.pos, r.team, external=r.external_ids, source=r.source)
            if m.player:
                r.yahoo_id = m.player.yahoo_id
                per_player.setdefault(r.yahoo_id, {})[r.source] = r
                matched += 1
        counts[src.name] = matched
        log.info("%s: %d rows, %d matched", src.name, len(rows), matched)

    valued: list[ValuedPlayer] = []
    for yid, by_src in per_player.items():
        base_p = by_src.get("yahoo") or next(iter(by_src.values()))
        if not yid or base_p.pos not in POSITIONS:
            continue
        pts_by_src: dict[str, float] = {}
        base_sum = bonus_sum = wsum = 0.0
        for sname, proj in by_src.items():
            sb = score_stats(proj.stats, rules)
            w = PROJECTION_WEIGHTS.get(sname, 0.3)
            pts_by_src[sname] = sb.total
            base_sum += w * sb.base
            bonus_sum += w * sb.bonus
            wsum += w
        if wsum == 0:
            continue
        v = ValuedPlayer(
            yahoo_id=yid, name=base_p.name, team=base_p.team, pos=base_p.pos, bye=base_p.bye,
            proj_pts=round((base_sum + bonus_sum) / wsum, 2), base_pts=round(base_sum / wsum, 2), bonus_pts=round(bonus_sum / wsum, 2),
            sources=sorted(by_src), yahoo_pts=(by_src["yahoo"].source_points if "yahoo" in by_src else None), stats=dict(base_p.stats),
            status=base_p.status, injury_note=base_p.injury_note,
        )
        v.out = is_out_for_season(v.status, v.yahoo_pts if v.yahoo_pts is not None else v.proj_pts)
        valued.append(v)
    # Players out for the season are valued but excluded from replacement-level math and rankings.
    active = [v for v in valued if not v.out]
    levels = value_players(active, rules, bench_share=bench_share)
    for v in valued:
        if v.out:
            v.replacement_pts = levels.by_pos.get(v.pos, 0.0)
            v.vorp = v.proj_pts - v.replacement_pts
            v.tier, v.pos_rank, v.overall_rank = 99, 999, 999
    valued.sort(key=lambda x: (x.out, -x.vorp))
    n = index.write_unresolved(settings.data_dir / "unresolved_matches.tsv")
    if n:
        log.warning("%d unresolved cross-source player matches logged to data/unresolved_matches.tsv", n)
    return ValuesResult(players=valued, levels=levels, index=index, source_counts=counts, warnings=warnings)


def write_values_csv(path: Path, players: list[ValuedPlayer]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=VALUES_COLUMNS)
        w.writeheader()
        for p in players:
            w.writerow(
                {
                    "name": p.name, "team": p.team, "pos": p.pos, "yahoo_player_id": p.yahoo_id, "proj_pts_league": f"{p.proj_pts:.2f}",
                    "vorp": f"{p.vorp:.2f}", "tier": p.tier, "pos_rank": p.pos_rank, "overall_rank": p.overall_rank, "bye": p.bye or "",
                    "base_pts": f"{p.base_pts:.2f}", "bonus_pts": f"{p.bonus_pts:.2f}", "replacement_pts": f"{p.replacement_pts:.2f}",
                    "yahoo_proj_pts": f"{p.yahoo_pts:.2f}" if p.yahoo_pts is not None else "", "sources": "|".join(p.sources), "eligible": "",
                    "status": p.status or "", "injury_note": p.injury_note or "", "out": "1" if p.out else "",
                }
            )


def read_values_csv(path: Path) -> list[ValuedPlayer]:
    out: list[ValuedPlayer] = []
    with path.open(newline="") as f:
        for r in csv.DictReader(f):
            out.append(
                ValuedPlayer(
                    yahoo_id=r["yahoo_player_id"], name=r["name"], team=r["team"], pos=r["pos"], bye=int(r["bye"]) if r["bye"] else None,
                    proj_pts=float(r["proj_pts_league"]), base_pts=float(r["base_pts"] or 0), bonus_pts=float(r["bonus_pts"] or 0),
                    vorp=float(r["vorp"]), tier=int(r["tier"]), pos_rank=int(r["pos_rank"]), overall_rank=int(r["overall_rank"]),
                    replacement_pts=float(r["replacement_pts"] or 0), sources=r["sources"].split("|") if r["sources"] else [],
                    yahoo_pts=float(r["yahoo_proj_pts"]) if r["yahoo_proj_pts"] else None,
                    status=r.get("status") or None, injury_note=r.get("injury_note") or None, out=r.get("out") == "1",
                )
            )
    return out


# ---------------------------------------------------------------------------------------
# ADP
# ---------------------------------------------------------------------------------------
@dataclass
class ADPResult:
    blended: dict[str, BlendedADP]
    records: list[ADPRecord]
    sources_ok: list[str]
    sources_failed: dict[str, str]
    attributions: list[str]
    fetched_at: float


def adp_sources_for(settings: Settings, rules: LeagueRules, client: YahooClient, *, force_refresh: bool = False) -> list[ADPSource]:
    srcs: list[ADPSource] = [YahooADP(settings, client, rules.league_key, force_refresh=force_refresh)]
    for fmt in ffc_formats_for(rules):
        srcs.append(FFCADP(settings, fmt, rules.num_teams, rules.season, force_refresh=force_refresh))
    srcs.append(FantasyProsADP(settings, fp_adp_page_for(rules), force_refresh=force_refresh))
    return srcs


def build_adp(settings: Settings, rules: LeagueRules, index: PlayerIndex, *, client: YahooClient | None = None, force_refresh: bool = False, weights: dict[str, float] | None = None, offline: bool = False) -> ADPResult:
    client = client or YahooClient(settings)
    records: list[ADPRecord] = []
    ok: list[str] = []
    failed: dict[str, str] = {}
    attributions: list[str] = []
    for src in adp_sources_for(settings, rules, client, force_refresh=force_refresh):
        try:
            rows = src.fetch()
        except Exception as exc:  # noqa: BLE001 - any source failure must degrade, not crash
            failed[src.name] = str(exc)
            log.warning("ADP source %s unavailable: %s", src.name, exc)
            continue
        matched = 0
        for r in rows:
            if r.yahoo_id:
                matched += 1
            else:
                m = index.match(r.name, r.pos, r.team, external=r.external_ids, source=r.source)
                if m.player:
                    r.yahoo_id = m.player.yahoo_id
                    matched += 1
                    for k, v in r.external_ids.items():
                        index.register_external(k, v, m.player)
        log.info("ADP %s: %d rows, %d matched to Yahoo ids", src.name, len(rows), matched)
        records.extend(rows)
        ok.append(src.name)
        if src.attribution:
            attributions.append(src.attribution)
    if not records:
        raise RuntimeError("every ADP source failed: " + "; ".join(f"{k}: {v}" for k, v in failed.items()))
    blended = blend_adp(records, weights)
    index.write_unresolved(settings.data_dir / "unresolved_matches.tsv")
    return ADPResult(blended=blended, records=records, sources_ok=ok, sources_failed=failed, attributions=sorted(set(attributions)), fetched_at=time.time())


def write_adp_csv(path: Path, result: ADPResult, index: PlayerIndex, values: list[ValuedPlayer] | None = None) -> list[str]:
    sources = sorted({r.source for r in result.records})
    cols = ["yahoo_player_id", "name", "team", "pos", "adp_blended", "adp_disagreement", "n_sources", *[f"adp_{s}" for s in sources], "percent_drafted", "sample_size", "vorp", "proj_pts_league", "fetched_at"]
    vals = {v.yahoo_id: v for v in values} if values else {}
    rows = []
    for yid, b in result.blended.items():
        p = index.by_id.get(yid)
        if not p:
            continue
        v = vals.get(yid)
        rows.append(
            {
                "yahoo_player_id": yid, "name": p.name, "team": p.team, "pos": p.pos,
                "adp_blended": f"{b.blended:.1f}" if b.blended is not None else "", "adp_disagreement": f"{b.disagreement:.1f}" if b.disagreement is not None else "",
                "n_sources": b.n_sources, **{f"adp_{s}": (f"{b.per_source[s]:.1f}" if s in b.per_source else "") for s in sources},
                "percent_drafted": f"{b.percent_drafted:.2f}" if b.percent_drafted is not None else "", "sample_size": b.sample_size or "",
                "vorp": f"{v.vorp:.1f}" if v else "", "proj_pts_league": f"{v.proj_pts:.1f}" if v else "", "fetched_at": int(result.fetched_at),
            }
        )
    rows.sort(key=lambda r: float(r["adp_blended"] or 999))
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)
    return sources


def read_adp_csv(path: Path) -> dict[str, BlendedADP]:
    out: dict[str, BlendedADP] = {}
    with path.open(newline="") as f:
        for r in csv.DictReader(f):
            b = BlendedADP(yahoo_id=r["yahoo_player_id"])
            b.blended = float(r["adp_blended"]) if r["adp_blended"] else None
            b.disagreement = float(r["adp_disagreement"]) if r["adp_disagreement"] else None
            b.n_sources = int(r["n_sources"] or 0)
            b.percent_drafted = float(r["percent_drafted"]) if r["percent_drafted"] else None
            b.per_source = {k[4:]: float(v) for k, v in r.items() if k.startswith("adp_") and k not in ("adp_blended", "adp_disagreement") and v}
            out[b.yahoo_id] = b
    return out


def coverage_stats(values: list[ValuedPlayer], blended: dict[str, BlendedADP], top_n: int = 200) -> dict[str, int]:
    top = sorted(values, key=lambda v: v.vorp, reverse=True)[:top_n]
    with_any = sum(1 for v in top if v.yahoo_id in blended)
    with_two = sum(1 for v in top if blended.get(v.yahoo_id) and blended[v.yahoo_id].n_sources >= 2)
    return {"top_n": len(top), "with_any_adp": with_any, "with_2plus_sources": with_two}
