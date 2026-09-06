from draft_ai.valuation import ValuedPlayer, assign_tiers, replacement_levels, value_players


def _mk(pos, n, start, step):
    return [ValuedPlayer(yahoo_id=f"{pos}{i}", name=f"{pos}{i}", team="X", pos=pos, bye=5, proj_pts=start - i * step) for i in range(n)]


def test_superflex_pulls_qbs_into_flex(rules):
    # 2 teams in fixture? No: num_teams=10. QBs score far more than flex RB/WR/TE.
    players = _mk("QB", 40, 330, 5) + _mk("RB", 60, 250, 3) + _mk("WR", 60, 240, 3) + _mk("TE", 30, 150, 4) + _mk("K", 20, 140, 2) + _mk("DEF", 20, 120, 2)
    lv = replacement_levels(players, rules)
    # 10 dedicated QB + 10 superflex slots -> 20 QBs start; replacement is QB #21 (index 20)
    assert lv.starters_by_pos["QB"] == 20
    assert lv.flex_allocation["Q/W/R/T"] == {"QB": 10}
    assert lv.by_pos["QB"] == 330 - 20 * 5
    # W/R/T x3 x10 = 30 flex spots split among RB/WR/TE by points
    assert sum(lv.flex_allocation["W/R/T"].values()) == 30
    assert lv.starters_by_pos["RB"] + lv.starters_by_pos["WR"] + lv.starters_by_pos["TE"] == 20 + 20 + 10 + 30


def test_value_players_sorts_by_vorp_and_tiers(rules):
    players = _mk("QB", 30, 330, 5) + _mk("RB", 50, 250, 3) + _mk("WR", 50, 240, 3) + _mk("TE", 20, 150, 4) + _mk("K", 15, 140, 2) + _mk("DEF", 15, 120, 2)
    players[0].proj_pts = 400  # create a clear tier gap
    value_players(players, rules)
    assert players[0].overall_rank == 1 and players[0].vorp > players[1].vorp
    qbs = [p for p in players if p.pos == "QB"]
    assert qbs[0].tier == 1 and qbs[1].tier == 2


def test_assign_tiers_gap_detection():
    ps = [ValuedPlayer(yahoo_id=str(i), name=str(i), team="X", pos="RB", bye=1, proj_pts=v) for i, v in enumerate([300, 298, 296, 250, 248, 246, 200])]
    assign_tiers(ps)
    assert [p.tier for p in ps] == [1, 1, 1, 2, 2, 2, 3]


def test_assign_tiers_caps_span():
    # steady 5-pt drops never trigger the gap rule, but the span rule caps tiers at ~9% of the top
    ps = [ValuedPlayer(yahoo_id=str(i), name=str(i), team="X", pos="QB", bye=1, proj_pts=330 - 5 * i) for i in range(20)]
    assign_tiers(ps)
    assert ps[0].tier == 1 and ps[19].tier >= 3 and max(p.tier for p in ps) <= 5
