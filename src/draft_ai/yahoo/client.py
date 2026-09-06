"""Rate-limited, retrying client for the Yahoo Fantasy Sports v2 REST API.

Two transports, same API:
  * cookie  — the host Yahoo's own web frontend uses (pub-api-ro.fantasysports.yahoo.com),
              authenticated with the browser session imported by `draft-ai session import`.
              This is the default whenever a session is stored, because Yahoo refuses to grant
              the Fantasy OAuth scope to our developer apps.
  * oauth   — fantasysports.yahooapis.com with a Bearer token from `draft-ai auth`.

`format=json_f` is used everywhere: it returns real objects instead of the list-of-partial-dicts
shape of the classic `format=json`.
"""

from __future__ import annotations

import json
import logging
import re
import threading
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from draft_ai.config import Settings
from draft_ai.yahoo.auth import YahooAuth
from draft_ai.yahoo.web import YahooWebSession

log = logging.getLogger(__name__)

OAUTH_BASE_URL = "https://fantasysports.yahooapis.com/fantasy/v2/"
COOKIE_BASE_URL = "https://pub-api-ro.fantasysports.yahoo.com/fantasy/v2/"
COOKIE_HEADERS = {
    "Referer": "https://football.fantasysports.yahoo.com/",
    "Origin": "https://football.fantasysports.yahoo.com",
    "Accept": "application/json, text/plain, */*",
}

Transport = Literal["auto", "cookie", "oauth"]


class YahooApiError(RuntimeError):
    def __init__(self, status: int, path: str, body: str) -> None:
        self.status, self.path, self.body = status, path, body
        super().__init__(f"Yahoo API HTTP {status} for {path}: {body[:800]}")


class YahooTransientError(YahooApiError):
    """5xx / 429 / network errors: retried with backoff."""


class YahooClient:
    def __init__(self, settings: Settings, transport: Transport = "auto") -> None:
        self.settings = settings
        self.web = YahooWebSession(settings)
        if transport == "auto":
            transport = "cookie" if self.web.stored else "oauth"
        self.transport: Transport = transport
        if transport == "cookie":
            self.web.require()
            self.auth = None
            self.http = self.web.http
            self.base_url = COOKIE_BASE_URL
        else:
            self.auth = YahooAuth(settings)
            self.http = httpx.Client(timeout=httpx.Timeout(20.0, connect=10.0))
            self.base_url = OAUTH_BASE_URL
        self._lock = threading.Lock()
        self._last_request_at = 0.0
        log.debug("Yahoo client transport=%s base=%s", transport, self.base_url)

    # ----- low level -------------------------------------------------------------------
    def _throttle(self) -> None:
        with self._lock:
            wait = self.settings.yahoo_min_interval - (time.monotonic() - self._last_request_at)
            if wait > 0:
                time.sleep(wait)
            self._last_request_at = time.monotonic()

    def _headers(self) -> dict[str, str]:
        if self.transport == "cookie":
            return dict(COOKIE_HEADERS)
        assert self.auth is not None
        token = self.auth.get_valid_token()
        return {"Authorization": f"Bearer {token.access_token}"}

    @retry(
        retry=retry_if_exception_type((YahooTransientError, httpx.TransportError)),
        wait=wait_exponential_jitter(initial=2, max=30),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    def _get_once(self, path: str, params: dict[str, Any]) -> httpx.Response:
        headers = self._headers()
        self._throttle()
        started = time.monotonic()
        resp = self.http.get(self.base_url + path, params=params, headers=headers)
        log.debug("GET %s -> %s (%dB) in %.2fs", path, resp.status_code, len(resp.content), time.monotonic() - started)
        if resp.status_code == 401:
            body = resp.text
            if self.transport == "oauth" and ("token_expired" in body or "token_rejected" in body):
                assert self.auth is not None
                log.warning("401 (expired/rejected token) from Yahoo; forcing token refresh")
                self.auth.refresh(self.auth.get_valid_token())
                raise YahooTransientError(401, path, body)
            raise YahooApiError(401, path, body)
        if resp.status_code == 429 or resp.status_code >= 500:
            raise YahooTransientError(resp.status_code, path, resp.text)
        if resp.status_code >= 400:
            raise YahooApiError(resp.status_code, path, resp.text)
        return resp

    def get(self, path: str, params: dict[str, Any] | None = None, *, raw_name: str | None = None, fmt: str = "json_f") -> dict[str, Any]:
        """GET a Fantasy API path (relative to /fantasy/v2/) and return parsed JSON.
        If `raw_name` is given, the raw response is also written to data/raw/<raw_name>.json."""
        params = {**(params or {}), "format": fmt}
        path = path.lstrip("/")
        resp = self._get_once(path, params)
        try:
            data = resp.json()
        except json.JSONDecodeError as exc:
            # Cookie transport returns an HTML login page when the session has expired.
            hint = " (session cookies expired? re-run `draft-ai session import`)" if self.transport == "cookie" else ""
            raise YahooApiError(resp.status_code, path, f"non-JSON body{hint}: {resp.text[:300]}") from exc
        if raw_name:
            self.dump_raw(raw_name, data)
        return data

    def content(self, path: str, **kw: Any) -> dict[str, Any]:
        """GET and unwrap the top-level `fantasy_content` envelope."""
        return self.get(path, **kw)["fantasy_content"]

    def dump_raw(self, name: str, data: Any) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        path = self.settings.raw_dir / f"{safe}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data, indent=1))
        return path

    # ----- helpers ---------------------------------------------------------------------
    def iter_league_players(
        self,
        league_key: str,
        subresource: str,
        *,
        position: str = "ALL",
        filters: str = "",
        page_size: int = 100,
        max_players: int | None = None,
        raw_prefix: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Page through `league/<key>/players;position=..;start=N;count=M<filters>/<subresource>`.
        Yields the inner `player` dicts (json_f shape)."""
        start = 0
        while True:
            path = f"league/{league_key}/players;position={position};start={start};count={page_size}{filters}/{subresource}"
            raw_name = f"{raw_prefix}_{position}_{start}" if raw_prefix else None
            fc = self.content(path, raw_name=raw_name)
            league = fc.get("league") or {}
            players = league.get("players") or []
            for entry in players:
                yield entry.get("player", entry)
            start += len(players)
            if len(players) < page_size or (max_players and start >= max_players):
                return
