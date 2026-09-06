from draft_ai.adp.base import ADPRecord
from draft_ai.adp.blend import blend_adp


def test_blend_handles_missing_sources():
    recs = [
        ADPRecord(source="yahoo", name="A", team="X", pos="RB", adp=10, yahoo_id="1"),
        ADPRecord(source="ffc_2qb", name="A", team="X", pos="RB", adp=20, yahoo_id="1"),
        ADPRecord(source="yahoo", name="B", team="X", pos="WR", adp=30, yahoo_id="2"),
        ADPRecord(source="ffc_2qb", name="C", team="X", pos="WR", adp=40),  # unmatched -> ignored
    ]
    out = blend_adp(recs, {"yahoo": 0.5, "ffc_2qb": 0.5})
    assert set(out) == {"1", "2"}
    assert out["1"].blended == 15 and out["1"].n_sources == 2 and out["1"].disagreement == 5
    assert out["2"].blended == 30 and out["2"].n_sources == 1 and out["2"].disagreement is None


def test_blend_weights_renormalise():
    recs = [
        ADPRecord(source="yahoo", name="A", team="X", pos="RB", adp=10, yahoo_id="1"),
        ADPRecord(source="fantasypros", name="A", team="X", pos="RB", adp=40, yahoo_id="1"),
    ]
    out = blend_adp(recs, {"yahoo": 0.75, "fantasypros": 0.25})
    assert abs(out["1"].blended - 17.5) < 1e-9
