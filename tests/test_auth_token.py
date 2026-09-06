import time

from draft_ai.yahoo.auth import Token


def test_token_expiry_and_refresh_token_carryover():
    t = Token.from_response({"access_token": "a", "refresh_token": "r", "expires_in": 3600})
    assert not t.is_expired()
    t2 = Token.from_response({"access_token": "b", "expires_in": 10}, previous_refresh=t.refresh_token)
    assert t2.refresh_token == "r"
    assert t2.is_expired(skew_seconds=60)  # 10s left < 60s skew
    old = Token(access_token="x", refresh_token="y", expires_at=time.time() - 1)
    assert old.is_expired()
