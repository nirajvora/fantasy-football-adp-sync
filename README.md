# draft-ai — Yahoo Fantasy Football draft intelligence

Personal, read-only draft assistant for one Yahoo Fantasy Football league. It never makes a
pick; it surfaces recommendations, you click.

| Phase | Command | Output |
|---|---|---|
| 0 | `draft-ai session import`, `draft-ai leagues` | `config.json` (league_key, team_key, slot) |
| 1 | `draft-ai rules` | `LEAGUE_RULES.md`, `data/league_rules.json` |
| 2 | `draft-ai values` | `data/values.csv` (league-specific points, VORP, tiers) |
| 3 | `draft-ai adp` | `data/adp.csv` (per-source + blended ADP, disagreement) |
| 4 | `draft-ai strategy` | `DRAFT_STRATEGY.md` |
| 5 | `draft-ai live`, `draft-ai review` | terminal dashboard, `data/draft_log.jsonl`, `MOCK_REVIEW.md` |

## Setup

Requires Python 3.11+ and [uv](https://docs.astral.sh/uv/).

```bash
uv sync --all-groups
cp .env.example .env          # Yahoo app credentials (only needed for the OAuth path, see below)
uv run pytest                 # 31 tests: scoring, VORP/flex/superflex, ADP blending, draft diffing, snake math
uv run draft-ai --help
```

## Yahoo access: what works and what does not

**The OAuth path is dead for our apps (verified 2026-09-06).** Yahoo no longer grants the Fantasy
Sports scope: the 2026 app answers `invalid_scope` for `fspt-r`, and the older app that still has
the permission registered returns `403 This application is not authorized to perform this action`
on every Fantasy endpoint even with a fresh consent. `draft-ai auth` is kept in case Yahoo's app
review ever approves an app, but do not spend time debugging it.

**What works:** Yahoo's own web frontend calls the same Fantasy v2 API on
`https://pub-api-ro.fantasysports.yahoo.com/fantasy/v2/` authenticated with the browser session
cookies. Every endpoint this project needs (leagues, settings, teams, draft results, per-stat
projections, draft analysis ADP, stat categories) returns 200 with those cookies. `YahooClient`
uses this transport automatically whenever a session is stored and `format=json_f` everywhere.

### Importing the browser session (about two minutes)

1. In Chrome, open any page of your league while logged in, e.g.
   `https://football.fantasysports.yahoo.com/f1/<league_id>`.
2. DevTools → Network → reload → right-click the top document request → Copy → Copy as cURL.
3. Save it to a git-ignored file and import it (never paste cookies into a chat or a commit):

```bash
pbpaste > .secrets/yahoo_curl.txt
uv run draft-ai session import .secrets/yahoo_curl.txt
uv run draft-ai session check        # must say logged_in=True
```

Sessions expire; if any command reports a login redirect or non-JSON body, re-import.

## Running the phases

```bash
uv run draft-ai leagues --select 470.l.159724   # or interactive prompt
uv run draft-ai rules                            # LEAGUE_RULES.md — review it against the league page
uv run draft-ai values                           # league-scored projections, VORP, tiers
uv run draft-ai adp                              # Yahoo + FFC (+ FantasyPros CSV) blended ADP
uv run draft-ai strategy                         # DRAFT_STRATEGY.md for my slot
uv run draft-ai live                             # during the draft (poll every 7s)
uv run draft-ai review                           # afterwards: MOCK_REVIEW.md from data/draft_log.jsonl
```

Global options: `--verbose` for debug logging, `--env-file <path>` to use another dotenv file.
Debug helpers: `draft-ai raw '<api path>'` prints any Fantasy API path as JSON;
`draft-ai web-fetch <url>` saves any league web page to `data/raw/`.

### Data sources

- **Projections:** Yahoo per-stat season projections (all QB/RB/WR/TE/K/DEF, keyed by Yahoo
  player id) are the primary source and the identity spine. FantasyPros consensus is added when
  available: drop CSV exports of `fantasypros.com/nfl/projections/<pos>.php?week=draft` into
  `data/projections/` (the public page only renders the top 10 rows server-side, so the scrape is
  partial). Points are computed from stats under the league's stat modifiers; per-game yardage
  bonuses are valued in expectation (normal per-game model, CV 0.45). Sources are averaged with
  equal weight when both exist.
- **ADP:** Yahoo draft analysis (weight 0.5, same drafter population), FantasyFootballCalculator
  (`2qb` and `half-ppr` for a superflex half-PPR league; weights 0.2 / 0.1), FantasyPros consensus
  (weight 0.2) via CSV drop-in at `data/adp/*.csv` — its ADP page is JavaScript-rendered, so the
  scrape degrades with a warning. Any source outage degrades to the rest.
  *ADP data courtesy of FantasyFootballCalculator.com.*
- Third-party fetches are cached in `data/cache/` and refreshed at most hourly; `--refresh`
  forces a refetch. The Yahoo client never sends more than one request per second and the live
  poller never polls faster than every 5 seconds.
- Unresolved cross-source player matches are logged to `data/unresolved_matches.tsv`.

### Valuation notes

- Replacement level fills every starting slot league-wide: dedicated slots first, then flex
  slots greedily by points (so the superflex slot takes QBs when QBs outscore the next RB/WR/TE).
  VORP = projected points − replacement points at the position.
- The live tool and the strategy simulation recompute replacement levels over the *remaining*
  pool against the league's *remaining* open starting slots, and score each candidate by the
  lineup points it adds to **my** roster (open slots valued at replacement), with bench picks
  valued relative to my worst starter in the same flex family.
- Availability: P(available at pick n) from a normal-around-blended-ADP model whose spread grows
  with ADP and with cross-source disagreement, conditioned on the picks already made, and shifted
  by how many of the teams picking before me have an open slot for that position.

## Draft day checklist

1. `uv run draft-ai session check` (re-import cookies if needed).
2. `uv run draft-ai values --refresh && uv run draft-ai adp --refresh && uv run draft-ai strategy`
   about an hour before the draft.
3. `uv run draft-ai live` on the second monitor. It polls `league/<key>/draftresults`, logs every
   pick and recommendation to `data/draft_log.jsonl`, flags position runs, and keeps working if a
   poll fails (warning in the header) — it never calls third-party sources during the draft.
4. Afterwards, `uv run draft-ai review` → `MOCK_REVIEW.md`.

`uv run draft-ai live --simulate` dry-runs the dashboard against fabricated picks (other teams
draft by ADP, I auto-take the top recommendation) without touching Yahoo.

## Mock-draft acceptance (mirrored league)

1. Create a throwaway private league mirroring the real settings, schedule a live draft, let the
   others autodraft.
2. `uv run draft-ai rules --league <mock_league_key> --out LEAGUE_RULES_MOCK.md --json data/league_rules_mock.json --no-save-config`
3. `uv run draft-ai rules-diff data/league_rules.json data/league_rules_mock.json` must report
   that scoring, roster, draft, waiver and playoff settings match.
4. `uv run draft-ai live --league <mock_league_key> --log data/mock_draft_log.jsonl` during the draft.
5. `uv run draft-ai review --log data/mock_draft_log.jsonl --out MOCK_REVIEW.md`.

## Layout

```
src/draft_ai/
  cli.py              typer entry point
  config.py           Settings (.env) and AppConfig (config.json)
  models.py           LeagueRules and friends (Pydantic)
  rules.py            Phase 1 builder + LEAGUE_RULES.md renderer
  scoring.py          stats -> league points (incl. expected per-game bonuses)
  players.py          canonical players + cross-source identity map (rapidfuzz)
  projections/        ProjectionSource: yahoo.py, fantasypros.py (CSV + scrape)
  adp/                ADPSource: yahoo.py, ffc.py, fantasypros.py, blend.py
  valuation.py        replacement levels (flex/superflex), VORP, tiers
  pipeline.py         values.csv / adp.csv orchestration
  board.py            DraftBoard + availability model
  draftstate.py       picks, snake math, snapshot diffing, remaining demand
  strategy.py         Phase 4 plan simulation + DRAFT_STRATEGY.md
  live.py             Phase 5 poller + rich dashboard + JSONL log
  review.py           MOCK_REVIEW.md
  yahoo/              auth.py (OAuth, dormant), web.py (cookie session), client.py (API), yjson.py
tests/
```
