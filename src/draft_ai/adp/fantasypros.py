"""FantasyPros consensus ADP: CSV drop-in (data/adp/*.csv) or best-effort scrape.

The ADP table on fantasypros.com is rendered client-side, so the scrape usually yields nothing;
export the page's CSV (logged in) to data/adp/fantasypros_adp.csv instead. Columns handled:
Rank, Player Team (Bye), POS, <site columns...>, AVG.
"""

from __future__ import annotations

import csv
import logging
import re
from pathlib import Path

import httpx
from bs4 import BeautifulSoup

from draft_ai.adp.base import ADPRecord, ADPSource
from draft_ai.cache import cached_json
from draft_ai.config import Settings
from draft_ai.models import LeagueRules
from draft_ai.players import norm_pos, norm_team

log = logging.getLogger(__name__)

UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0 Safari/537.36"}


def fp_adp_page_for(rules: LeagueRules) -> str:
    ppr = rules.scoring_summary.ppr
    fmt = "ppr" if ppr >= 0.75 else "half-point-ppr" if ppr >= 0.25 else ""
    sf = "superflex" if rules.roster_summary.is_superflex else "overall"
    slug = f"{fmt}-{sf}" if fmt else sf
    return f"https://www.fantasypros.com/nfl/adp/{slug}.php"


_PLAYER_RX = re.compile(r"^(?P<name>.+?)\s+(?P<team>[A-Z]{2,3})?\s*(?:\((?P<bye>\d+)\))?$")


def _parse_player_cell(text: str) -> tuple[str, str, int | None]:
    m = _PLAYER_RX.match(text.strip())
    if not m:
        return text.strip(), "", None
    return m.group("name").strip(), m.group("team") or "", int(m.group("bye")) if m.group("bye") else None


def parse_adp_csv(path: Path, source: str = "fantasypros") -> list[ADPRecord]:
    out: list[ADPRecord] = []
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cols = {k.strip().upper(): (v or "").strip() for k, v in row.items() if k}
            player_col = next((k for k in cols if k.startswith("PLAYER")), None)
            avg_col = next((k for k in cols if k in ("AVG", "ADP", "AVERAGE")), None)
            if not player_col or not avg_col or not cols[avg_col]:
                continue
            name, team, bye = _parse_player_cell(cols[player_col])
            pos = norm_pos(cols.get("POS", ""))
            try:
                adp = float(cols[avg_col].replace(",", ""))
            except ValueError:
                continue
            out.append(ADPRecord(source=source, name=name, team=norm_team(team), pos=pos, adp=adp, bye=bye))
    return out


def parse_adp_html(html: str, source: str = "fantasypros") -> list[ADPRecord]:
    soup = BeautifulSoup(html, "lxml")
    table = soup.select_one("table#data")
    if table is None:
        return []
    cols = [c.get_text(" ", strip=True).upper() for c in table.select("thead tr")[-1].select("th,td")]
    out: list[ADPRecord] = []
    for tr in table.select("tbody tr"):
        cells = [c.get_text(" ", strip=True) for c in tr.select("td")]
        if len(cells) < 3:
            continue
        row = dict(zip(cols, cells, strict=False))
        pcell = next((v for k, v in row.items() if k.startswith("PLAYER")), cells[1])
        name, team, bye = _parse_player_cell(pcell)
        avg = row.get("AVG") or row.get("ADP")
        try:
            adp = float((avg or "").replace(",", ""))
        except ValueError:
            continue
        out.append(ADPRecord(source=source, name=name, team=norm_team(team), pos=norm_pos(row.get("POS", "")), adp=adp, bye=bye))
    return out


class FantasyProsADP(ADPSource):
    name = "fantasypros"
    attribution = "FantasyPros consensus ADP"

    def __init__(self, settings: Settings, url: str, *, force_refresh: bool = False) -> None:
        self.settings, self.url, self.force_refresh = settings, url, force_refresh

    def _fetch_raw(self) -> str:
        r = httpx.get(self.url, headers=UA, timeout=30, follow_redirects=True)
        r.raise_for_status()
        return r.text

    def fetch(self) -> list[ADPRecord]:
        csv_dir = self.settings.data_dir / "adp"
        out: list[ADPRecord] = []
        for path in sorted(csv_dir.glob("*.csv")) if csv_dir.exists() else []:
            rows = parse_adp_csv(path)
            log.info("fantasypros adp csv %s -> %d rows", path.name, len(rows))
            out.extend(rows)
        if out:
            return out
        entry = cached_json(self.settings.cache_dir, "fantasypros_adp_page", self.ttl_seconds, self._fetch_raw, force_refresh=self.force_refresh)
        out = parse_adp_html(entry.data)
        if not out:
            raise RuntimeError(f"FantasyPros ADP table not present in HTML (JS-rendered); export CSV to {csv_dir}/")
        return out
