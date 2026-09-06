import pytest

from draft_ai.yahoo.web import WebSessionError, parse_curl

CURL = """curl 'https://football.fantasysports.yahoo.com/f1/12345' \\
  -H 'accept: text/html' \\
  -H 'accept-encoding: gzip, deflate, br' \\
  -H 'cookie: A1=abc; A3=def; B=xyz' \\
  -H 'user-agent: Mozilla/5.0 test' \\
  --compressed"""


def test_parse_curl_extracts_cookies_headers_url():
    s = parse_curl(CURL)
    assert s.cookies == {"A1": "abc", "A3": "def", "B": "xyz"}
    assert s.source_url == "https://football.fantasysports.yahoo.com/f1/12345"
    assert s.headers["user-agent"] == "Mozilla/5.0 test"
    assert "accept-encoding" not in s.headers
    assert "cookie" not in {k.lower() for k in s.headers}


def test_parse_curl_requires_cookie():
    with pytest.raises(WebSessionError):
        parse_curl("curl 'https://example.com' -H 'accept: */*'")


def test_parse_curl_handles_dash_b():
    s = parse_curl("curl -b 'A1=1; B=2' 'https://football.fantasysports.yahoo.com/f1'")
    assert s.cookies == {"A1": "1", "B": "2"}
