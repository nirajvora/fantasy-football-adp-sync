from draft_ai.players import Player, PlayerIndex, dst_team_from_name, norm_name


def _index():
    return PlayerIndex(
        [
            Player("1", "Amon-Ra St. Brown", "DET", "WR"),
            Player("2", "Kenneth Walker III", "SEA", "RB"),
            Player("3", "Michael Carter", "ARI", "RB"),
            Player("4", "Michael Carter", "NYJ", "DB"),
            Player("5", "Texans", "HOU", "DEF"),
            Player("6", "Marvin Harrison Jr.", "ARI", "WR"),
        ]
    )


def test_norm_name_strips_suffix_and_punct():
    assert norm_name("Kenneth Walker III") == "kenneth walker"
    assert norm_name("Amon-Ra St. Brown") == "amon ra st brown"


def test_exact_and_suffix_matching():
    ix = _index()
    assert ix.match("Kenneth Walker", "RB", "SEA").player.yahoo_id == "2"
    assert ix.match("Marvin Harrison", "WR").player.yahoo_id == "6"


def test_ambiguity_resolved_by_team_and_logged_otherwise():
    ix = _index()
    assert ix.match("Michael Carter", None, "ARI").player.yahoo_id == "3"
    r = ix.match("Michael Carter", None, None)
    assert r.player is None and ix.unresolved


def test_fuzzy_and_dst():
    ix = _index()
    m = ix.match("AmonRa StBrown", "WR", "DET")
    assert m.player and m.player.yahoo_id == "1" and m.method == "fuzzy"
    assert dst_team_from_name("Houston Texans") == "HOU"
    assert ix.match("Houston Defense", "DST").player.yahoo_id == "5"
    assert ix.match("Texans", "DEF", "HOU").player.yahoo_id == "5"
