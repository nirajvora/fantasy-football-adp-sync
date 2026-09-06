import pytest

from draft_ai.rules import build_league_rules
from tests.test_rules import _payload


@pytest.fixture
def rules():
    return build_league_rules(_payload(), web_draft_order=["A", "Me"])
