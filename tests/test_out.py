from draft_ai.players import is_out_for_season


def test_out_rule():
    assert is_out_for_season("IR", 150)  # season IR regardless of projection
    assert is_out_for_season("IR-R", 34)  # designated to return but projection says mostly out
    assert not is_out_for_season("IR-R", 90)  # expected back for a real chunk of games
    assert not is_out_for_season("PUP-R", 99)
    assert is_out_for_season("CEL", 54)
    assert is_out_for_season("NA", 22)
    assert not is_out_for_season("Q", 10)
    assert not is_out_for_season(None, 5)
