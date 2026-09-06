from draft_ai.scoring import expected_bonus, score_stats


def test_score_stats_base_points(rules):
    # 3000 pass yds * 0.04 + 20 TD * 4 + 50 rec * 0.5 + 500 FG yds * 0.1
    sb = score_stats({4: 3000, 5: 20, 11: 50, 84: 500}, rules, include_bonuses=False)
    assert round(sb.base, 2) == 120 + 80 + 25 + 50
    assert sb.bonus == 0


def test_bonus_expectation_monotone(rules):
    rule = rules.stat_rule(4)
    low = expected_bonus(rule, 3000, 17, 0.45)  # ~176/game, rarely >= 300
    high = expected_bonus(rule, 5100, 17, 0.45)  # 300/game, ~50% of games
    assert 0 < low < high
    assert abs(high - 0.5 * 17) < 1.0
    assert score_stats({4: 5100}, rules).bonus > 0
