from draft_ai.adp.blend import BlendedADP
from draft_ai.board import BoardPlayer, DraftBoard
from draft_ai.draftstate import DraftState, Pick
from draft_ai.live import recommend
from draft_ai.valuation import ValuedPlayer


def _board(rules):
    rules.draft_order = [t.team_key for t in rules.teams] + [f"x{i}" for i in range(8)]
    rules.my_team_key = "470.l.1.t.2"
    players = {}
    i = 0
    for pos, n, start, step in (("QB", 30, 330, 5), ("RB", 60, 250, 3), ("WR", 60, 240, 3), ("TE", 20, 150, 4), ("K", 12, 140, 2), ("DEF", 12, 120, 2)):
        for k in range(n):
            i += 1
            v = ValuedPlayer(yahoo_id=str(i), name=f"{pos}{k + 1}", team="X", pos=pos, bye=5 + k % 5, proj_pts=start - k * step, vorp=start - k * step - 100, tier=1 + k // 5, pos_rank=k + 1)
            players[str(i)] = BoardPlayer(v, BlendedADP(yahoo_id=str(i), blended=float(i), n_sources=2))
    return DraftBoard(rules=rules, players=players, my_picks=[2, 19, 22, 39])


def test_recommend_tracks_clock_and_needs(rules):
    board = _board(rules)
    st = DraftState(rules)
    st.add(Pick(overall=1, round=1, team_key="470.l.1.t.1", player_id="1"))  # QB1 gone
    rec = recommend(board, st)
    assert rec.pick_now == 2 and rec.team_on_clock == "470.l.1.t.2" and rec.my_next_pick == 2
    assert all(c.p.yahoo_id != "1" for c in rec.top_overall)
    assert rec.needs.remaining["QB"] == 1 and rec.rounds_left == 18
    # K/DEF never recommended early
    assert all(c.p.v.pos not in ("K", "DEF") for c in rec.top_overall)
    st.add(Pick(overall=2, round=1, team_key="470.l.1.t.2", player_id=rec.top_overall[0].p.yahoo_id))
    rec2 = recommend(board, st)
    assert rec2.my_next_pick == 19 and rec2.picks_until_mine == 16 and len(rec2.teams_between) == 16
    assert 0 <= rec2.top_overall[0].p_avail_next <= 1


def test_marginal_value_prefers_second_qb_over_bench_te(rules):
    from draft_ai.strategy import lineup_points, marginal_value

    rep = {"QB": 267.0, "RB": 140.0, "WR": 139.0, "TE": 138.0, "K": 140.0, "DEF": 110.0}
    mk = lambda pos, pts: BoardPlayer(ValuedPlayer(yahoo_id=pos + str(pts), name="", team="", pos=pos, bye=1, proj_pts=pts), None)
    roster = [mk("QB", 318), mk("RB", 281), mk("RB", 242), mk("RB", 221), mk("TE", 197), mk("RB", 190), mk("RB", 180), mk("RB", 179), mk("WR", 163), mk("WR", 150)]
    # starters: QB, RB×2, WR×2, TE, W/R/T×3, Q/W/R/T -> all filled except superflex (valued at max rep = 267)
    assert lineup_points([(p.v.pos, p.v.proj_pts) for p in roster], rules, rep) > 0
    assert marginal_value(mk("QB", 276), roster, rules, rep) > 5  # 276 - 267
    assert marginal_value(mk("TE", 150), roster, rules, rep) == 0  # would sit behind the 3 W/R/T starters
