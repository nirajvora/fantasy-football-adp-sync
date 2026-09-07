from draft_ai.sleepers import parse_sleepers_file


def test_parse_sleepers_ignores_numbers_dividers_and_reads_pos():
    text = """Fantasy sleepers\n\n10. Jalen nailor WR\n9. Braylon allen RB\n____\nJonathon Brooks\n  2. Tyler algeir\n# comment\n1. Kyler Murray (QB)\n"""
    rows = parse_sleepers_file(text)
    assert rows[0][:2] == ("Jalen nailor", "WR")
    assert rows[1][:2] == ("Braylon allen", "RB")
    assert rows[2][:2] == ("Jonathon Brooks", None)
    assert rows[3][:2] == ("Tyler algeir", None)
    assert rows[4][:2] == ("Kyler Murray", "QB")
    assert len(rows) == 5


def test_parse_strips_trailing_rank_numbers():
    rows = parse_sleepers_file("Jonathan Taylor 1\nGreece hall 3\nDavid Montgomery, 5\n")
    assert [r[0] for r in rows] == ["Jonathan Taylor", "Greece hall", "David Montgomery"]
