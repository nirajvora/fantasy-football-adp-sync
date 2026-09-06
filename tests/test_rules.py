from draft_ai.rules import build_league_rules, my_pick_numbers, parse_web_draft_order, unusual_flags


def _payload():
    return {
        "fantasy_content": {
            "league": {
                "league_key": "470.l.1",
                "league_id": "1",
                "name": "Test",
                "season": "2026",
                "num_teams": 10,
                "draft_status": "predraft",
                "draft_position": 5,
                "start_week": "1",
                "end_week": "17",
                "settings": {
                    "draft_type": "live",
                    "is_auction_draft": "0",
                    "draft_time": "1788796800",
                    "draft_pick_time": "90",
                    "uses_playoff": "1",
                    "num_playoff_teams": "6",
                    "playoff_start_week": "15",
                    "uses_faab": "1",
                    "waiver_type": "FR",
                    "roster_positions": [
                        {"roster_position": {"position": "QB", "count": 1, "is_starting_position": 1}},
                        {"roster_position": {"position": "RB", "count": 2, "is_starting_position": 1}},
                        {"roster_position": {"position": "WR", "count": 2, "is_starting_position": 1}},
                        {"roster_position": {"position": "TE", "count": 1, "is_starting_position": 1}},
                        {"roster_position": {"position": "W/R/T", "count": 3, "is_starting_position": 1}},
                        {"roster_position": {"position": "Q/W/R/T", "count": 1, "is_starting_position": 1}},
                        {"roster_position": {"position": "K", "count": 1, "is_starting_position": 1}},
                        {"roster_position": {"position": "DEF", "count": 1, "is_starting_position": 1}},
                        {"roster_position": {"position": "BN", "count": 6, "is_starting_position": 0}},
                        {"roster_position": {"position": "IR", "count": 2, "is_starting_position": 0}},
                    ],
                    "stat_categories": {
                        "stats": [
                            {"stat": {"stat_id": 4, "name": "Passing Yards", "position_type": "O"}},
                            {"stat": {"stat_id": 5, "name": "Passing Touchdowns", "position_type": "O"}},
                            {"stat": {"stat_id": 11, "name": "Receptions", "position_type": "O"}},
                            {"stat": {"stat_id": 84, "name": "Field Goals Total Yards", "position_type": "K"}},
                        ]
                    },
                    "stat_modifiers": {
                        "stats": [
                            {"stat": {"stat_id": 4, "value": "0.04", "bonuses": [{"bonus": {"target": 300, "points": "1"}}]}},
                            {"stat": {"stat_id": 5, "value": "4"}},
                            {"stat": {"stat_id": 11, "value": ".5"}},
                            {"stat": {"stat_id": 84, "value": "0.1"}},
                        ]
                    },
                    "0": {"uses_fractional_points": "1", "uses_negative_points": "1"},
                },
                "teams": [
                    {"team": {"team_key": "470.l.1.t.1", "team_id": "1", "name": "A", "faab_balance": "100"}},
                    {"team": {"team_key": "470.l.1.t.2", "team_id": "2", "name": "Me", "is_owned_by_current_login": 1, "faab_balance": "100"}},
                ],
                "draft_results": [],
            }
        }
    }


def test_build_rules_derives_superflex_scoring_and_slot():
    r = build_league_rules(_payload(), web_draft_order=["A", "Me"])
    assert r.roster_summary.is_superflex
    assert r.roster_summary.flex_slots["Q/W/R/T"] == ["QB", "WR", "RB", "TE"]
    assert r.roster_summary.draft_rounds == 18
    assert r.scoring_summary.ppr == 0.5
    assert r.scoring_summary.pass_yds_per_pt == 25
    assert r.scoring_summary.bonuses == ["+1 when passing yards ≥ 300 in a game"]
    assert r.scoring_summary.kicker == {"Field Goals Total Yards": 0.1}
    assert r.my_team_key == "470.l.1.t.2" and r.my_draft_slot == 5
    assert r.draft_order == ["470.l.1.t.1", "470.l.1.t.2"] and r.draft_order_source == "web:draftresults page"
    assert r.playoffs.playoff_weeks == [15, 16, 17]
    assert r.draft_time is not None and r.draft_time.hour == 12  # noon Eastern
    flags = " ".join(unusual_flags(r))
    assert "Superflex" in flags and "total FG yards" in flags


def test_my_pick_numbers_snake():
    assert my_pick_numbers(5, 10, 3) == [5, 16, 25]
    assert my_pick_numbers(1, 10, 2) == [1, 20]
    assert my_pick_numbers(10, 10, 2) == [10, 11]


def test_parse_web_draft_order():
    html = """<table><tr><th>Round 1</th></tr>
    <tr><td>1.</td><td class="player"></td><td>Alpha</td></tr>
    <tr><td>2.</td><td class="player"></td><td>Beta</td></tr></table>
    <table><tr><th>Round 2</th></tr><tr><td>1.</td><td></td><td>Beta</td></tr></table>"""
    assert parse_web_draft_order(html) == ["Alpha", "Beta"]
