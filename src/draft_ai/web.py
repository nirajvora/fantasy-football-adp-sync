"""Clean web view of the remaining players, ranked by FFC 2-QB ADP, with top-12-left counters.

Runs a tiny local HTTP server (stdlib) and a background poller of Yahoo draft results.
"""

from __future__ import annotations

import json
import logging
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from draft_ai.board import DraftBoard
from draft_ai.draftstate import DraftState, Pick, parse_draft_results
from draft_ai.live import DraftLogger
from draft_ai.sleepers import Sleepers, load_sleepers
from draft_ai.yahoo.client import YahooApiError, YahooClient

log = logging.getLogger(__name__)

RANK_SOURCE = "ffc_2qb"
TOP_N = 12
POSITIONS = ("QB", "RB", "WR", "TE", "K", "DEF")


class RemainingView:
    def __init__(self, board: DraftBoard, client: YahooClient | None, *, poll_seconds: float, log_path: Path, simulate: bool = False, sleepers_path: Path | None = None, avoid_path: Path | None = None) -> None:
        self.board, self.client, self.poll = board, client, max(5.0, poll_seconds)
        self.sleepers_path, self.avoid_path = sleepers_path, avoid_path
        self.sleepers: Sleepers | None = None
        self.avoid: Sleepers | None = None
        self.state = DraftState(board.rules)
        self.logger = DraftLogger(log_path)
        self.simulate = simulate
        self.status = "starting"
        self.updated_at = 0.0
        self.error: str | None = None
        self.lock = threading.Lock()
        # Ranking: FFC 2QB ADP first, then everyone else by blended ADP, then unranked by VORP.
        ranked = []
        for p in board.players.values():
            if p.v.out:
                continue
            src = p.adp.per_source.get(RANK_SOURCE) if p.adp else None
            ranked.append((0 if src is not None else 1, src if src is not None else p.adp_value, -p.v.vorp, p))
        ranked.sort(key=lambda t: t[:3])
        self.order = [t[3] for t in ranked]
        self.rank_adp = {t[3].yahoo_id: (t[1] if t[0] == 0 else None) for t in ranked}
        self.top_sets = {pos: [p.yahoo_id for p in self.order if p.v.pos == pos and self.rank_adp[p.yahoo_id] is not None][:TOP_N] for pos in POSITIONS}

    # ----- polling ---------------------------------------------------------------------
    def _poll_once(self) -> None:
        if self.simulate:
            from draft_ai.strategy import _simulate_others

            total = self.board.rules.num_teams * self.board.rules.roster_summary.draft_rounds
            n, _team = self.state.on_the_clock()
            if n > total:
                self.status = "postdraft"
                return
            _simulate_others(self.board, self.state, n + 1)
            self.status = "simulated"
            new = self.state.picks[-1:]
        else:
            assert self.client is not None
            fc = self.client.content(f"league/{self.board.rules.league_key}/draftresults")
            league = fc.get("league") or {}
            if isinstance(league, dict) and league.get("draft_status"):
                self.status = str(league["draft_status"])
            new = self.state.apply(parse_draft_results({"fantasy_content": fc}))
        for pk in new:
            bp = self.board.players.get(pk.player_id)
            self.logger.write("pick", {"overall": pk.overall, "round": pk.round, "team_key": pk.team_key, "player_id": pk.player_id, "name": bp.v.name if bp else None, "pos": bp.v.pos if bp else None, "adp": bp.adp_value if bp else None})

    def poll_forever(self) -> None:
        while True:
            try:
                with self.lock:
                    self._poll_once()
                self.error = None
                self.updated_at = time.time()
            except (YahooApiError, ValueError, KeyError, OSError) as exc:
                self.error = f"poll failed: {str(exc)[:160]}"
                log.warning(self.error)
            time.sleep(1.0 if self.simulate else self.poll)

    def refresh_now(self) -> None:
        """Manual refresh from the page: poll Yahoo immediately (at most once per 2s)."""
        if time.time() - self.updated_at < 2.0:
            return
        try:
            with self.lock:
                self._poll_once()
            self.error = None
            self.updated_at = time.time()
        except (YahooApiError, ValueError, KeyError, OSError) as exc:
            self.error = f"poll failed: {str(exc)[:160]}"
            log.warning(self.error)

    # ----- state for the page ----------------------------------------------------------
    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            taken = self.state.taken
            pick_now, _ = self.state.on_the_clock()
            my_next = self.board.next_pick_after(self.state.picks_made)
        if self.sleepers_path is not None:
            self.sleepers = load_sleepers(self.sleepers_path, self.board, self.sleepers)
        sleeper_ids = self.sleepers.ids if self.sleepers else set()
        if self.avoid_path is not None:
            self.avoid = load_sleepers(self.avoid_path, self.board, self.avoid)
        avoid_ids = self.avoid.ids if self.avoid else set()
        players = []
        for p in self.order:
            if p.yahoo_id in taken:
                continue
            adp = self.rank_adp[p.yahoo_id]
            players.append({"id": p.yahoo_id, "name": p.v.name, "pos": p.v.pos, "team": p.v.team, "bye": p.v.bye, "adp": adp, "adp_blend": round(p.adp_value, 1) if p.has_adp else None, "pts": round(p.v.proj_pts), "vorp": round(p.v.vorp), "tier": p.v.tier, "sleeper": p.yahoo_id in sleeper_ids, "avoid": p.yahoo_id in avoid_ids, "status": p.v.status or "", "note": p.v.injury_note or ""})
        top = {pos: {"left": sum(1 for yid in ids if yid not in taken), "total": len(ids), "names": [self.board.players[yid].v.name for yid in ids if yid not in taken]} for pos, ids in self.top_sets.items()}
        sleepers = {"total": len(sleeper_ids), "left": sum(1 for yid in sleeper_ids if yid not in taken), "unmatched": [e.raw for e in (self.sleepers.unresolved if self.sleepers else [])], "file": str(self.sleepers_path) if self.sleepers_path else None}
        avoid = {"total": len(avoid_ids), "left": sum(1 for yid in avoid_ids if yid not in taken), "unmatched": [e.raw for e in (self.avoid.unresolved if self.avoid else [])], "file": str(self.avoid_path) if self.avoid_path else None}
        removed = sorted(({"name": p.v.name, "pos": p.v.pos, "status": p.v.status or "", "note": p.v.injury_note or ""} for p in self.board.out_players if p.has_adp), key=lambda r: r["name"])
        return {"status": self.status, "updated_at": self.updated_at, "error": self.error, "pick_now": pick_now, "my_next_pick": my_next, "picks_made": len(taken), "rank_source": "FantasyFootballCalculator 2-QB, 10-team", "players": players, "top": top, "sleepers": sleepers, "avoid": avoid, "removed": removed}


PAGE = """<!doctype html>
<html><head><meta charset="utf-8"><title>Remaining players</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{--bg:#fafafa;--fg:#1a1a1a;--muted:#6b6b6b;--line:#e6e6e6;--acc:#1f6feb;--qb:#7c3aed;--rb:#059669;--wr:#d97706;--te:#2563eb;--k:#6b7280;--def:#6b7280}
@media(prefers-color-scheme:dark){:root{--bg:#111;--fg:#eee;--muted:#999;--line:#2a2a2a;--acc:#58a6ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--fg);font:15px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Helvetica,Arial,sans-serif}
.wrap{display:grid;grid-template-columns:1fr 240px;gap:24px;max-width:1100px;margin:0 auto;padding:20px}
h1{font-size:18px;margin:0 0 4px;font-weight:600}.sub{color:var(--muted);font-size:13px;margin-bottom:14px}
table{width:100%;border-collapse:collapse}th{position:sticky;top:0;background:var(--bg);text-align:left;font-weight:500;color:var(--muted);font-size:12px;letter-spacing:.03em;text-transform:uppercase;padding:8px 6px;border-bottom:1px solid var(--line)}
td{padding:7px 6px;border-bottom:1px solid var(--line);white-space:nowrap}td.n,th.n{text-align:right;font-variant-numeric:tabular-nums}
td.name{font-weight:500}td.meta,span.meta{color:var(--muted);font-size:13px}
.pos{display:inline-block;min-width:34px;text-align:center;font-size:12px;font-weight:600;border-radius:4px;padding:1px 5px;color:#fff}
.QB{background:var(--qb)}.RB{background:var(--rb)}.WR{background:var(--wr)}.TE{background:var(--te)}.K{background:var(--k)}.DEF{background:var(--def)}
.side{position:sticky;top:20px;align-self:start}.card{border:1px solid var(--line);border-radius:8px;padding:12px 14px;margin-bottom:12px}
.card h2{font-size:12px;letter-spacing:.03em;text-transform:uppercase;color:var(--muted);margin:0 0 8px;font-weight:500}
.row{display:flex;justify-content:space-between;align-items:baseline;padding:3px 0}.big{font-size:22px;font-weight:600;font-variant-numeric:tabular-nums}
.bar{height:4px;background:var(--line);border-radius:2px;margin:2px 0 6px}.bar i{display:block;height:100%;border-radius:2px;background:var(--acc)}
.filters{display:flex;gap:6px;flex-wrap:wrap;margin-bottom:12px}.filters button{border:1px solid var(--line);background:transparent;color:var(--fg);border-radius:6px;padding:4px 10px;cursor:pointer;font-size:13px}
.filters button.on{background:var(--fg);color:var(--bg);border-color:var(--fg)}
#refresh{margin-left:auto;background:var(--acc);color:#fff;border-color:var(--acc);font-weight:600;padding:6px 14px}#refresh:active{opacity:.7}#refresh.busy{opacity:.5}
.err{color:#b91c1c;font-size:13px}.dim{opacity:.55}.zz{margin-left:6px;font-size:13px}tr.sl td.name{color:var(--acc)}.small{font-size:12px;color:var(--muted)}.st{margin-left:6px;font-size:11px;font-weight:600;color:#b45309;border:1px solid #b45309;border-radius:3px;padding:0 4px;vertical-align:middle}
</style></head><body><div class="wrap">
<main>
<h1>Remaining players</h1>
<div class="sub" id="sub">loading…</div>
<div class="filters" id="filters"></div>
<table><thead><tr><th class="n">ADP</th><th>Player</th><th>Pos</th><th>Team</th><th class="n">Bye</th><th class="n">Pts</th><th class="n">VORP</th></tr></thead><tbody id="rows"></tbody></table>
</main>
<aside class="side"><div class="card"><h2>Top 12 left</h2><div id="top"></div></div>
<div class="card"><h2>Next pick</h2><div id="next" class="big">–</div><div class="meta" id="nextmeta"></div></div>
<div class="card"><h2>Sleepers 💤</h2><div id="sleepers"></div></div>
<div class="card"><h2>Avoid 🚫</h2><div id="avoid"></div></div>
<div class="card"><h2>Removed (out for season)</h2><div id="removed" class="small"></div></div></aside>
</div>
<script>
const POS=["ALL","QB","RB","WR","TE","K","DEF","💤","🚫"];let filter=localStorage.getItem("posFilter")||"ALL";let data=null;
function fmt(x){return x==null?"":x}
function render(){if(!data)return;
 const s=data;const ago=s.updated_at?Math.max(0,Math.round(Date.now()/1000-s.updated_at)):null;
 document.getElementById("sub").innerHTML=`Ranked by ${s.rank_source} · ${s.picks_made} drafted · pick ${s.pick_now} on the clock · ${s.status}`+(ago!=null?` · updated ${ago}s ago`:"")+(s.error?` <span class="err">${s.error}</span>`:"");
 document.getElementById("filters").innerHTML=POS.map(p=>`<button class="${p===filter?'on':''}" onclick="setF('${p}')">${p}</button>`).join("")+`<button id="refresh" onclick="refreshNow()" title="Poll Yahoo now (R)">⟳ Refresh now</button>`;
 const rows=s.players.filter(p=>filter==="ALL"||(filter==="💤"?p.sleeper:filter==="🚫"?p.avoid:p.pos===filter)).map(p=>`<tr class="${p.adp==null?'dim':''} ${p.sleeper?'sl':''} ${p.avoid?'av':''}"><td class="n">${p.adp==null?(p.adp_blend==null?'':'~'+p.adp_blend):p.adp.toFixed(1)}</td><td class="name">${p.name}${p.sleeper?'<span class="zz" title="on your sleepers list">💤</span>':''}${p.avoid?'<span class="zz" title="on your avoid list">🚫</span>':''}${p.status&&p.status!=='NA'?`<span class="st" title="${p.note}">${p.status}</span>`:''}</td><td><span class="pos ${p.pos}">${p.pos}</span></td><td class="meta">${p.team}</td><td class="n meta">${fmt(p.bye)}</td><td class="n meta">${p.pts}</td><td class="n meta">${p.vorp}</td></tr>`);
 document.getElementById("rows").innerHTML=rows.join("");
 document.getElementById("top").innerHTML=["QB","RB","WR","TE"].map(pos=>{const t=s.top[pos];return `<div class="row"><span><span class="pos ${pos}">${pos}</span></span><span class="big">${t.left}<span class="meta"> / ${t.total}</span></span></div><div class="bar"><i style="width:${100*t.left/t.total}%"></i></div>`}).join("");
 const sl=s.sleepers||{total:0,left:0,unmatched:[]};
 document.getElementById("sleepers").innerHTML=`<div class="row"><span class="meta">still available</span><span class="big">${sl.left}<span class="meta"> / ${sl.total}</span></span></div>`+(sl.unmatched.length?`<div class="small">Unmatched in ${sl.file||'sleepers.txt'}: ${sl.unmatched.join(", ")}</div>`:`<div class="small">edit ${sl.file||'sleepers.txt'} and refresh</div>`);
 const av=s.avoid||{total:0,left:0,unmatched:[]};
 document.getElementById("avoid").innerHTML=`<div class="row"><span class="meta">still on board</span><span class="big">${av.left}<span class="meta"> / ${av.total}</span></span></div>`+(av.unmatched.length?`<div class="small">Unmatched in ${av.file||'avoid.txt'}: ${av.unmatched.join(", ")}</div>`:`<div class="small">edit ${av.file||'avoid.txt'} and refresh</div>`);
 document.getElementById("removed").innerHTML=(s.removed||[]).map(r=>`${r.name} <span class="meta">${r.pos} · ${r.status}${r.note?' · '+r.note:''}</span>`).join("<br>")||"none";
 document.getElementById("next").textContent=s.my_next_pick?("#"+s.my_next_pick):"done";
 document.getElementById("nextmeta").textContent=s.my_next_pick?`${s.my_next_pick-s.pick_now} picks away`:"";
}
function setF(p){filter=p;localStorage.setItem("posFilter",p);render()}
async function tick(url){try{const r=await fetch(url||"/api/state",{cache:"no-store"});data=await r.json();render()}catch(e){console.log(e)}}
let busy=false;async function refreshNow(){if(busy)return;busy=true;const b=document.getElementById("refresh");if(b)b.classList.add("busy");await tick("/api/refresh");busy=false}
document.addEventListener("keydown",e=>{if(e.key==="r"||e.key==="R")refreshNow()});
tick();setInterval(tick,4000);setInterval(render,1000);
</script></body></html>"""


def serve(view: RemainingView, port: int, open_browser: bool = True) -> None:
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_a: Any) -> None:
            pass

        def do_GET(self) -> None:
            if self.path.startswith("/api/refresh"):
                view.refresh_now()
            if self.path.startswith("/api/"):
                body = json.dumps(view.snapshot()).encode()
                ctype = "application/json"
            else:
                body = PAGE.encode()
                ctype = "text/html; charset=utf-8"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

    threading.Thread(target=view.poll_forever, daemon=True).start()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    log.info("serving %s", url)
    print(f"Remaining-players view: {url}  (Ctrl-C to stop)")
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


__all__ = ["Pick", "RemainingView", "serve"]
