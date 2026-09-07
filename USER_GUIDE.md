# draft-ai user guide

Everything runs from the repo root (any subdirectory works too):
`cd ~/dev/fantasy_football_adp_sync`.

## 1. Before the draft (about 10 minutes, do it ~1 hour before)

```bash
uv run draft-ai session check          # must print logged_in=True
uv run draft-ai values --refresh       # fresh Yahoo/FantasyPros projections -> data/values.csv
uv run draft-ai adp --refresh          # fresh Yahoo/FFC ADP -> data/adp.csv
uv run draft-ai strategy               # regenerates DRAFT_STRATEGY.md for slot 5
uv run draft-ai sleepers               # every line of sleepers.txt should show a match
uv run draft-ai avoid                  # same for avoid.txt
```

If `session check` reports a login redirect or a non-JSON body, the Yahoo cookies expired:

1. Chrome → open `https://football.fantasysports.yahoo.com/f1/159724` logged in.
2. DevTools → Network → reload → right-click the top document request → Copy → Copy as cURL.
3. `pbpaste > .secrets/yahoo_curl.txt && uv run draft-ai session import .secrets/yahoo_curl.txt`

## 2. During the draft

Start the web view in a terminal and leave it running:

```bash
uv run draft-ai web
```

It opens `http://127.0.0.1:8787/`. The page shows every **remaining** player ranked by
FantasyFootballCalculator 2-QB 10-team ADP. Drafted players vanish automatically (Yahoo is polled
every 7 seconds; the page refreshes every 4).

- **Filter buttons** under the title: All / QB / RB / WR / TE / K / DEF / 💤 (sleepers only). The
  choice is remembered between refreshes.
- **💤 next to a name** = on your sleepers list; **🚫 + greyed/struck** = on your avoid list.
- **Orange badge** (IR-R, PUP-R, Q…) = Yahoo injury status; hover for the note. Players out for
  the season are removed from the board entirely and listed in the "Removed" sidebar card.
- **Sidebar → Top 12 left**: how many of the top 12 QB / RB / WR / TE by that ADP are still on the
  board.
- **Sidebar → Next pick**: your next overall pick and how many picks away.
- **Sidebar → Sleepers**: how many of your sleepers are still available, plus any lines in
  `sleepers.txt` that could not be matched.
- **Status line** under the title: drafted count, pick on the clock, Yahoo draft status, seconds
  since the last successful poll, and any poll error in red. A red error means Yahoo did not answer
  that poll; the page keeps showing the last good state and keeps retrying.

Optional second window with recommendations, best-available by VORP, availability odds and needs:

```bash
uv run draft-ai live
```

Both views log every pick to `data/draft_log.jsonl`.

### Validating it is working as the draft starts

1. Start `uv run draft-ai web` a few minutes before the draft. The status line should read
   `predraft` (or `draftinprogress` once the room opens) with no red error.
2. After the first pick is made in the draft room, within ~10 seconds that player must disappear
   from the table, "drafted" should read 1, and "pick 2 on the clock" should show.
3. After the second pick, same check. If the drafted count stays at 0 after two picks, Yahoo is
   not exposing picks mid-draft through this endpoint. Say so in the chat and the poller can be
   switched to the taken-players list; meanwhile the page is still a correct pre-draft board and the
   Top-12 counters can be tracked by eye.
4. `--simulate` is a safe dry run at any time: `uv run draft-ai web --simulate` fakes picks by ADP.

## 3. Maintaining the sleepers and avoid lists

Two independent files in the repo root, one player per line:

- `sleepers.txt` → 💤 next to the name, name tinted blue, 💤 filter button, "Sleepers" sidebar card.
- `avoid.txt` → 🚫 next to the name, row greyed and struck through, 🚫 filter button, "Avoid" sidebar card.

Rules for both:

- Numbers, blank lines, `____` dividers and `# comments` are ignored.
- Add the position after the name when helpful: `Michael Carter RB`.
- Duplicates are dropped automatically (even with different spellings, once they resolve to the
  same player).
- Spelling is matched fuzzily against Yahoo's player list, so "Braylon allen" → Braelon Allen and
  "Tyler algeir" → Tyler Allgeier. Very mangled names may not match.
- The file is re-read on every page refresh: edit, save, reload the browser tab.
- Trailing rank numbers are ignored too (`Jonathan Taylor 1`).
- To see exactly how each line resolved: `uv run draft-ai sleepers` / `uv run draft-ai avoid`.
  Fix anything shown as UNMATCHED (the web sidebar lists these too).

## 4. After the draft

```bash
uv run draft-ai review        # MOCK_REVIEW.md: recommendations followed, availability misses
```

## 5. Other commands

| Command | Purpose |
|---|---|
| `draft-ai leagues` | list my leagues, choose the target (`--select <league_key>`) |
| `draft-ai rules` | regenerate `LEAGUE_RULES.md` (`--league <key> --no-save-config` for another league) |
| `draft-ai rules-diff a.json b.json` | compare two leagues' scoring/roster settings |
| `draft-ai raw '<api path>'` | print any Yahoo Fantasy API path as JSON |
| `draft-ai web-fetch <url>` | save any league web page to `data/raw/` |
| `--verbose` (before the command) | debug logging |

## 6. If something breaks

- **Login redirect / non-JSON body** → cookies expired, re-import (section 1).
- **`data/league_rules.json missing`** → run `draft-ai rules`.
- **`values.csv` missing** → run `draft-ai values`.
- **Port 8787 in use** → `draft-ai web --port 8790`.
- **FantasyPros warnings** are expected: its pages are JavaScript-rendered; drop CSV exports into
  `data/projections/` or `data/adp/` for full coverage, or ignore.
