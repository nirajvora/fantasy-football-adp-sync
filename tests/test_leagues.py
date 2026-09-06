from draft_ai.yahoo.leagues import parse_leagues


def test_parse_leagues_json_f_shape():
    payload = {
        "fantasy_content": {
            "users": [
                {
                    "user": {
                        "guid": "abc",
                        "games": [
                            {
                                "game": {
                                    "game_key": "470",
                                    "code": "nfl",
                                    "season": "2026",
                                    "leagues": [
                                        {
                                            "league": {
                                                "league_key": "470.l.111",
                                                "league_id": "111",
                                                "name": "Friends",
                                                "num_teams": 12,
                                                "draft_status": "predraft",
                                                "season": "2026",
                                                "scoring_type": "head",
                                                "settings": {"draft_type": "live", "is_auction_draft": "0"},
                                            }
                                        }
                                    ],
                                }
                            }
                        ],
                    }
                }
            ]
        }
    }
    leagues = parse_leagues(payload)
    assert len(leagues) == 1
    lg = leagues[0]
    assert lg.league_key == "470.l.111"
    assert lg.num_teams == 12
    assert lg.draft_type == "live"
    assert lg.is_auction_draft is False
    assert lg.game_key == "470"
