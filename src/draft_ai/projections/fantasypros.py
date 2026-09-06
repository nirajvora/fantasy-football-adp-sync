"""FantasyPros consensus projections: CSV drop-in (data/projections/*.csv) or best-effort scrape.

CSV: the export from https://www.fantasypros.com/nfl/projections/<pos>.php?week=draft (one file
per position, or any file whose header contains Player + stat columns). Column names are mapped
onto Yahoo stat ids by position context.
"""

from __future__ import annotations

import csv
import logging
import re
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from draft_ai.cache import cached_json
from draft_ai.config import Settings
from draft_ai.players import norm_pos, norm_team
from draft_ai.projections.base import PlayerProjection, ProjectionSource

log = logging.getLogger(__name__)

UA = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml",
}

# (group, column) -> yahoo stat_id
COLUMN_MAP = {
    ("PASSING", "YDS"): 4, ("PASSING", "TDS"): 5, ("PASSING", "INTS"): 6, ("PASSING", "ATT"): None, ("PASSING", "CMP"): None,
    ("RUSHING", "ATT"): 8, ("RUSHING", "YDS"): 9, ("RUSHING", "TDS"): 10,
    ("RECEIVING", "REC"): 11, ("RECEIVING", "YDS"): 12, ("RECEIVING", "TDS"): 13,
    ("MISC", "FL"): 18, ("MISC", "FPTS"): None,
    ("", "FG"): None, ("", "FGA"): None, ("", "XPT"): 29,
    ("", "SACK"): 32, ("", "INT"): 33, ("", "FR"): 34, ("", "FF"): None, ("", "TD"): 35, ("", "SAFETY"): 36, ("", "PA"): 31, ("", "YDS AGN"): None,
}


def _num(s: str) -> float:
    s = (s or "").replace(",", "").strip()
    try:
        return float(s)
    except ValueError:
        return 0.0


def _split_player_cell(text: str) -> tuple[str, str]:
    """'Josh Allen BUF' -> ('Josh Allen', 'BUF'); handles missing team."""
    m = re.match(r"^(.*?)\s+([A-Z]{2,3})$", text.strip())
    if m:
        return m.group(1).strip(), m.group(2)
    return text.strip(), ""


def parse_projection_table(html: str, pos: str, source: str = "fantasypros") -> list[PlayerProjection]:
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table#data")
    if table is None:
        return []
    head_rows = table.select("thead tr")
    groups: list[str] = []
    if len(head_rows) >= 2:
        for th in head_rows[0].select("th,td"):
            span = int(th.get("colspan", 1))
            groups.extend([th.get_text(" ", strip=True).upper()] * span)
    cols = [c.get_text(" ", strip=True).upper() for c in head_rows[-1].select("th,td")]
    groups = groups + [""] * (len(cols) - len(groups))
    out: list[PlayerProjection] = []
    for tr in table.select("tbody tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.select("td")]
        if len(cells) < 2:
            continue
        name, team = _split_player_cell(cells[0])
        stats: dict[int, float] = {}
        fpts = None
        for i, (g, c) in enumerate(zip(groups, cols, strict=False)):
            if i == 0 or i >= len(cells):
                continue
            if c == "FPTS":
                fpts = _num(cells[i])
                continue
            sid = COLUMN_MAP.get((g, c), COLUMN_MAP.get(("", c)))
            if sid:
                stats[sid] = stats.get(sid, 0.0) + _num(cells[i])
        m = re.search(r"mpb-player-(\d+)", " ".join(tr.get("class", [])))
        ext = {"fantasypros": m.group(1)} if m else {}
        out.append(PlayerProjection(source=source, name=name, team=norm_team(team), pos=norm_pos(pos), stats=stats, source_points=fpts, external_ids=ext))
    return out


def parse_projection_csv(path: Path, pos_hint: str | None = None, source: str = "fantasypros_csv") -> list[PlayerProjection]:
    out: list[PlayerProjection] = []
    with path.open(newline="", encoding="utf-8-sig") as f:
        rows = list(csv.reader(f))
    if not rows:
        return out
    # FantasyPros CSV exports have a two-row header (group row then column row) or a single row.
    header_idx = 0
    for i, r in enumerate(rows[:3]):
        if any(c.strip().lower() == "player" for c in r):
            header_idx = i
            break
    groups = [g.strip().upper() for g in rows[header_idx - 1]] if header_idx > 0 else [""] * len(rows[header_idx])
    cols = [c.strip().upper() for c in rows[header_idx]]
    # forward-fill group labels (CSV leaves blanks under a spanning group)
    last = ""
    for i, g in enumerate(groups):
        if g:
            last = g
        groups[i] = last
    pos = norm_pos(pos_hint or re.sub(r"[^A-Za-z]", "", path.stem.split("_")[-1]))
    for r in rows[header_idx + 1 :]:
        if not r or not r[0].strip():
            continue
        name, team = r[0].strip(), (r[1].strip() if len(r) > 1 and len(r[1].strip()) <= 3 else "")
        stats: dict[int, float] = {}
        fpts = None
        for i, c in enumerate(cols):
            if i >= len(r) or c in ("PLAYER", "TEAM", ""):
                continue
            if c == "FPTS":
                fpts = _num(r[i])
                continue
            sid = COLUMN_MAP.get((groups[i], c), COLUMN_MAP.get(("", c)))
            if sid:
                stats[sid] = stats.get(sid, 0.0) + _num(r[i])
        out.append(PlayerProjection(source=source, name=name, team=norm_team(team), pos=pos, stats=stats, source_points=fpts))
    return out


class FantasyProsProjections(ProjectionSource):
    name = "fantasypros"
    URL = "https://www.fantasypros.com/nfl/projections/{pos}.php?week=draft&scoring=HALF"

    def __init__(self, settings: Settings, *, positions: tuple[str, ...] = ("qb", "rb", "wr", "te", "k", "dst"), force_refresh: bool = False) -> None:
        self.settings, self.positions, self.force_refresh = settings, positions, force_refresh

    def _fetch_raw(self) -> dict[str, str]:
        pages: dict[str, str] = {}
        with httpx.Client(headers=UA, timeout=30, follow_redirects=True) as http:
            for pos in self.positions:
                r = http.get(self.URL.format(pos=pos))
                r.raise_for_status()
                pages[pos] = r.text
        return pages

    def fetch(self) -> list[PlayerProjection]:
        out: list[PlayerProjection] = []
        csv_dir = self.settings.data_dir / "projections"
        for path in sorted(csv_dir.glob("*.csv")) if csv_dir.exists() else []:
            rows = parse_projection_csv(path)
            log.info("fantasypros csv %s -> %d players", path.name, len(rows))
            out.extend(rows)
        if out:
            return out
        entry = cached_json(self.settings.cache_dir, "fantasypros_projection_pages", self.ttl_seconds, self._fetch_raw, force_refresh=self.force_refresh)
        for pos, html in entry.data.items():
            rows = parse_projection_table(html, pos)
            log.info("fantasypros scrape %s -> %d players", pos, len(rows))
            out.extend(rows)
        if len(out) < 100:
            log.warning("fantasypros projections look truncated (%d rows); drop CSV exports into %s for full coverage", len(out), csv_dir)
        return out
