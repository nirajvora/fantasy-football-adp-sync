"""Sleepers list: a plain text file of player names, resolved to Yahoo players (fuzzy), deduped."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from draft_ai.board import DraftBoard
from draft_ai.players import POSITIONS, Player, PlayerIndex, norm_name

_LINE_RX = re.compile(r"^\s*(?:\d+[.)]?\s*)?(?P<name>[^#]+?)\s*(?:\((?P<pos_paren>[A-Za-z/]+)\))?\s*$")


@dataclass
class SleeperEntry:
    raw: str
    name: str
    pos: str | None
    yahoo_id: str | None = None
    resolved_name: str | None = None
    method: str = "unresolved"
    score: float = 0.0


@dataclass
class Sleepers:
    path: Path
    entries: list[SleeperEntry] = field(default_factory=list)
    mtime: float = 0.0

    @property
    def ids(self) -> set[str]:
        return {e.yahoo_id for e in self.entries if e.yahoo_id}

    @property
    def unresolved(self) -> list[SleeperEntry]:
        return [e for e in self.entries if not e.yahoo_id]


def parse_sleepers_file(text: str) -> list[tuple[str, str | None, str]]:
    """Return (name, pos, raw_line) per meaningful line; numbering, dividers, comments ignored."""
    out: list[tuple[str, str | None, str]] = []
    for raw in text.splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or re.fullmatch(r"[-_=*~ ]+", line) or line.lower().startswith("fantasy sleepers"):
            continue
        m = _LINE_RX.match(line)
        if not m:
            continue
        name = re.sub(r"[\s,-]*\d+\s*$", "", m.group("name")).strip()  # trailing rank numbers
        pos = m.group("pos_paren")
        parts = name.split()
        if not pos and len(parts) > 1 and parts[-1].upper() in POSITIONS + ("DST", "D/ST"):
            pos = parts[-1].upper()
            name = " ".join(parts[:-1])
        if name:
            out.append((name, pos, raw.strip()))
    return out


def load_sleepers(path: Path, board: DraftBoard, previous: Sleepers | None = None) -> Sleepers:
    """(Re)load the file if it changed; resolve names against the board; dedupe by resolved id
    (or by normalized name when unresolved)."""
    if not path.exists():
        return Sleepers(path=path)
    mtime = path.stat().st_mtime
    if previous is not None and previous.mtime == mtime:
        return previous
    index = PlayerIndex([Player(yahoo_id=p.yahoo_id, name=p.v.name, team=p.v.team, pos=p.v.pos, bye=p.v.bye) for p in board.players.values()])
    entries: list[SleeperEntry] = []
    seen_ids: set[str] = set()
    seen_names: set[str] = set()
    for name, pos, raw in parse_sleepers_file(path.read_text(encoding="utf-8")):
        e = SleeperEntry(raw=raw, name=name, pos=pos)
        m = index.match(name, pos, None, source="sleepers", min_score=80.0)
        if m.player:
            e.yahoo_id, e.resolved_name, e.method, e.score = m.player.yahoo_id, f"{m.player.name} ({m.player.pos}, {m.player.team})", m.method, m.score
            if e.yahoo_id in seen_ids:
                continue
            seen_ids.add(e.yahoo_id)
        else:
            key = norm_name(name)
            if key in seen_names:
                continue
            seen_names.add(key)
        entries.append(e)
    return Sleepers(path=path, entries=entries, mtime=mtime)
