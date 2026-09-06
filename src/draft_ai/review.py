"""Post-draft review from data/draft_log.jsonl -> MOCK_REVIEW.md."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from draft_ai.board import DraftBoard


def load_log(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def render_review(board: DraftBoard, events: list[dict[str, Any]]) -> str:
    rules = board.rules
    me = rules.my_team_key
    names = {t.team_key: t.name for t in rules.teams}
    picks = [e for e in events if e["kind"] == "pick"]
    recs = [e for e in events if e["kind"] == "recommendation"]
    rec_before: dict[int, dict[str, Any]] = {}
    for r in recs:
        rec_before[r["pick_now"]] = r  # last recommendation computed while this pick was on the clock
    L: list[str] = [f"# Draft review: {rules.name}\n"]
    L.append(f"{len(picks)} picks logged, {len(recs)} recommendation snapshots.\n")
    L.append("## My picks vs. recommendations\n")
    L.append("| # | R | I took | Pos | Top rec at the time | Rec VORP | Taken VORP | Followed |")
    L.append("|---|---|---|---|---|---|---|---|")
    followed = 0
    mine = [p for p in picks if p["team_key"] == me]
    for p in mine:
        r = rec_before.get(p["overall"])
        top = r["top"][0] if r and r.get("top") else None
        taken = next((c for c in (r["top"] if r else []) if c["id"] == p["player_id"]), None)
        ok = bool(top and top["id"] == p["player_id"])
        followed += ok
        L.append(f"| {p['overall']} | {p['round']} | {p.get('name')} | {p.get('pos')} | {top['name'] if top else '-'} | {top['dyn_vorp'] if top else '-'} | {taken['dyn_vorp'] if taken else '-'} | {'yes' if ok else ('top-5' if taken else 'no')} |")
    L.append("")
    L.append(f"Followed the top recommendation on {followed}/{len(mine)} picks.\n")

    # Availability model audit: for each of my picks, players predicted >= 60% available that were gone, and <= 40% that were there.
    L.append("## Availability model audit\n")
    L.append("At each of my picks, players the model called likely (≥60%) that were already taken, and long shots (≤40%) that were still there.\n")
    taken_by_pick: dict[int, set[str]] = {}
    seen: set[str] = set()
    for p in sorted(picks, key=lambda x: x["overall"]):
        seen.add(p["player_id"])
        taken_by_pick[p["overall"]] = set(seen)
    for p in mine:
        # recommendation made at my previous pick predicted availability for this pick
        prev = [r for r in recs if r.get("my_next_pick") == p["overall"]]
        if not prev:
            continue
        r = prev[0]
        gone_before = taken_by_pick.get(p["overall"] - 1, set())
        wrong_taken = [c for c in r["top"] if c["p_avail_next"] >= 0.6 and c["id"] in gone_before]
        wrong_there = [c for c in r["top"] if c["p_avail_next"] <= 0.4 and c["id"] not in gone_before]
        def fmt(cs: list[dict[str, Any]]) -> str:
            return ", ".join(f"{c['name']} ({c['p_avail_next']:.0%})" for c in cs) or "none"

        L.append(f"- Pick {p['overall']}: predicted-available but taken: {fmt(wrong_taken)}; predicted-gone but available: {fmt(wrong_there)}")
    L.append("")
    L.append("## All picks\n")
    L.append("| # | Team | Player | Pos | ADP | Δ vs ADP |")
    L.append("|---|---|---|---|---|---|")
    for p in picks:
        adp = p.get("adp")
        L.append(f"| {p['overall']} | {names.get(p['team_key'], p['team_key'])} | {p.get('name')} | {p.get('pos')} | {adp:.0f} | {p['overall'] - adp:+.0f} |" if adp else f"| {p['overall']} | {names.get(p['team_key'], p['team_key'])} | {p.get('name')} | {p.get('pos')} | | |")
    L.append("")
    return "\n".join(L)
