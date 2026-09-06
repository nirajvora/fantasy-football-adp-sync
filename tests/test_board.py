from draft_ai.adp.blend import BlendedADP
from draft_ai.board import BoardPlayer
from draft_ai.valuation import ValuedPlayer


def _bp(adp, dis=None):
    b = BlendedADP(yahoo_id="1", blended=adp, disagreement=dis, n_sources=2)
    return BoardPlayer(ValuedPlayer(yahoo_id="1", name="x", team="X", pos="RB", bye=1, proj_pts=200, vorp=50), b)


def test_availability_decreases_with_pick_and_conditions_on_survival():
    p = _bp(20.0)
    assert p.p_available_at(5) > 0.95
    assert 0.3 < p.p_available_at(20) < 0.7
    assert p.p_available_at(40) < 0.05
    # Survived to pick 25 already -> more likely to still be there at 27 than the unconditional number
    assert p.p_available_at(27, picks_made=25) > p.p_available_at(27)


def test_disagreement_widens_spread():
    assert _bp(30.0, dis=15.0).adp_sigma > _bp(30.0).adp_sigma
    assert _bp(30.0, dis=15.0).p_available_at(45) > _bp(30.0).p_available_at(45)
