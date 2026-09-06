from draft_ai.draftstate import (
    DraftState,
    Pick,
    dynamic_replacement,
    parse_draft_results,
    remaining_demand,
    team_for_pick,
    team_open_slots,
)
from draft_ai.valuation import ValuedPlayer


def test_team_for_pick_snake():
    order = ["a", "b", "c"]
    assert [team_for_pick(n, order, 3) for n in range(1, 8)] == ["a", "b", "c", "c", "b", "a", "a"]


def test_parse_and_diff_draft_results(rules):
    payload = {"fantasy_content": {"league": {"draft_results": [
        {"draft_result": {"pick": 1, "round": 1, "team_key": "470.l.1.t.1", "player_key": "470.p.100"}},
        {"draft_result": {"pick": 2, "round": 1, "team_key": "470.l.1.t.2", "player_key": "470.p.200", "cost": "12"}},
        {"draft_result": {"pick": 3, "round": 1, "team_key": "470.l.1.t.1"}},  # no player yet
    ]}}}
    picks = parse_draft_results(payload)
    assert [p.player_id for p in picks] == ["100", "200"] and picks[1].cost == 12
    st = DraftState(rules)
    assert [p.overall for p in st.apply(picks)] == [1, 2]
    assert st.apply(picks) == []  # idempotent
    more = picks + [Pick(overall=3, round=1, team_key="470.l.1.t.1", player_id="300")]
    assert [p.overall for p in st.apply(more)] == [3]
    assert st.picks_made == 3 and st.taken == {"100", "200", "300"}
    assert st.on_the_clock()[0] == 4


def test_picks_until_and_run_detection(rules):
    st = DraftState(rules)
    rules.draft_order = ["470.l.1.t.1", "470.l.1.t.2"] + [f"x{i}" for i in range(8)]
    st.apply([Pick(overall=n, round=1, team_key=team_for_pick(n, rules.draft_order, 10), player_id=str(n)) for n in range(1, 8)])
    nxt, between = st.picks_until("470.l.1.t.2")
    assert nxt == 19 and len(between) == 11  # picks 8..18 happen first
    runs = st.run_detection({str(n): "RB" if n >= 5 else "WR" for n in range(1, 8)}, last_m=6, threshold=3)
    assert runs == {"RB": 3, "WR": 3}


def test_open_slots_and_dynamic_replacement(rules):
    ded, flex, bench = team_open_slots(["QB", "QB", "RB", "WR", "TE", "TE"], rules)
    assert ded["QB"] == 0 and ded["RB"] == 1 and ded["WR"] == 1 and ded["TE"] == 0
    assert flex["Q/W/R/T"] == 0 and flex["W/R/T"] == 2  # 2nd QB -> superflex, 2nd TE -> W/R/T
    assert bench == 6
    rosters = {t.team_key: ["QB", "QB"] for t in rules.teams}
    ded_d, flex_d = remaining_demand(rosters, rules)
    assert ded_d["QB"] == 0 and flex_d["Q/W/R/T"] == 0
    pool = [ValuedPlayer(yahoo_id=f"q{i}", name="", team="", pos="QB", bye=1, proj_pts=300 - i) for i in range(5)] + [ValuedPlayer(yahoo_id=f"r{i}", name="", team="", pos="RB", bye=1, proj_pts=200 - i) for i in range(50)]
    rep = dynamic_replacement(pool, rules, ded_d, flex_d)
    assert rep["QB"] == 300  # nobody needs a QB any more -> the best remaining QB is replacement level
    assert rep["RB"] < 200
