"""Fallback data path: Yahoo Fantasy *website* fetched with the user's browser session cookies.

The official Fantasy API rejects both of our apps (403 / invalid_scope), so league settings,
rosters and draft results are read from the pages the browser sees, e.g.
    https://football.fantasysports.yahoo.com/f1                       (my leagues)
    https://football.fantasysports.yahoo.com/f1/<league_id>/settings
    https://football.fantasysports.yahoo.com/f1/<league_id>/draftresults

Cookies come from a "Copy as cURL" of any logged-in Yahoo Fantasy page (Chrome DevTools →
Network → right-click the document request). They are stored in .secrets/ and never logged.
"""

from __future__ import annotations

import json
import logging
import re
import shlex
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse

import httpx
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from draft_ai.config import Settings

log = logging.getLogger(__name__)

FANTASY_WEB = "https://football.fantasysports.yahoo.com"
DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}
# Headers copied from a cURL that we should NOT replay (hop-by-hop / encoding / cache validators).
_SKIP_HEADERS = {"content-length", "host", "accept-encoding", "if-none-match", "if-modified-since", "connection"}


class WebSessionError(RuntimeError):
    pass


class NotLoggedIn(WebSessionError):
    pass


class WebTransientError(WebSessionError):
    pass


@dataclass
class StoredSession:
    cookies: dict[str, str]
    headers: dict[str, str]
    imported_at: float
    source_url: str | None = None

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.__dict__, indent=2) + "\n")
        try:
            path.chmod(0o600)
        except OSError:
            pass

    @classmethod
    def load(cls, path: Path) -> StoredSession | None:
        if not path.exists():
            return None
        try:
            return cls(**json.loads(path.read_text()))
        except (ValueError, TypeError, OSError) as exc:
            log.warning("Ignoring unreadable session file %s: %s", path, exc)
            return None


def parse_curl(text: str) -> StoredSession:
    """Parse a browser 'Copy as cURL' (bash/zsh form) into cookies + replayable headers."""
    # Join backslash-newline continuations, then tokenize like a shell.
    joined = re.sub(r"\\\s*\n", " ", text.strip())
    try:
        tokens = shlex.split(joined)
    except ValueError as exc:
        raise WebSessionError(f"Could not tokenize cURL command: {exc}") from exc
    if not tokens or tokens[0] != "curl":
        raise WebSessionError("Expected text starting with `curl` (use Chrome's 'Copy as cURL').")
    url: str | None = None
    headers: dict[str, str] = {}
    cookie_header: str | None = None
    i = 1
    while i < len(tokens):
        tok = tokens[i]
        if tok in ("-H", "--header") and i + 1 < len(tokens):
            name, _, value = tokens[i + 1].partition(":")
            name, value = name.strip(), value.strip()
            if name.lower() == "cookie":
                cookie_header = value
            elif name.lower() not in _SKIP_HEADERS and not name.startswith(":"):
                headers[name] = value
            i += 2
        elif tok in ("-b", "--cookie") and i + 1 < len(tokens):
            cookie_header = tokens[i + 1]
            i += 2
        elif tok.startswith("-"):
            # flags with a value we don't care about (--compressed has none)
            i += 2 if tok in ("-X", "--request", "--data-raw", "--data", "-d", "-o", "--output") else 1
        else:
            url = tok
            i += 1
    if not cookie_header:
        raise WebSessionError("No Cookie header found in the cURL command; copy it from a logged-in page.")
    cookies: dict[str, str] = {}
    for part in cookie_header.split(";"):
        if "=" in part:
            k, v = part.strip().split("=", 1)
            cookies[k] = v
    return StoredSession(cookies=cookies, headers=headers, imported_at=time.time(), source_url=url)


class YahooWebSession:
    def __init__(self, settings: Settings, min_interval: float | None = None) -> None:
        self.settings = settings
        self.path = settings.secrets_dir / "yahoo_web_session.json"
        self.stored = StoredSession.load(self.path)
        self.min_interval = settings.yahoo_min_interval if min_interval is None else min_interval
        self._lock = threading.Lock()
        self._last = 0.0
        headers = {**DEFAULT_HEADERS, **(self.stored.headers if self.stored else {})}
        self.http = httpx.Client(
            headers=headers,
            cookies=self.stored.cookies if self.stored else None,
            timeout=httpx.Timeout(20.0, connect=10.0),
            follow_redirects=False,
        )

    def require(self) -> None:
        if not self.stored:
            raise NotLoggedIn(f"No Yahoo web session at {self.path}. Run `draft-ai session import <curl.txt>`.")

    def _throttle(self) -> None:
        with self._lock:
            wait = self.min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()

    @retry(
        retry=retry_if_exception_type((WebTransientError, httpx.TransportError)),
        wait=wait_exponential_jitter(initial=2, max=30),
        stop=stop_after_attempt(4),
        reraise=True,
    )
    def get(self, url: str, *, raw_name: str | None = None) -> httpx.Response:
        """GET a Yahoo Fantasy web URL with the stored session. Raises NotLoggedIn on a login redirect."""
        self.require()
        if url.startswith("/"):
            url = FANTASY_WEB + url
        self._throttle()
        started = time.monotonic()
        resp = self.http.get(url)
        log.debug("WEB GET %s -> %s (%d bytes) in %.2fs", url, resp.status_code, len(resp.content), time.monotonic() - started)
        if resp.status_code in (301, 302, 303, 307, 308):
            loc = resp.headers.get("location", "")
            host = urlparse(loc).netloc
            if "login.yahoo.com" in host or "/login" in loc:
                raise NotLoggedIn(f"Yahoo redirected to login ({loc[:120]}); the session cookies are expired.")
            # Same-site redirect (e.g. trailing slash, league URL canonicalisation): follow once.
            log.debug("following redirect to %s", loc)
            if not loc.startswith("http"):
                loc = FANTASY_WEB + loc
            self._throttle()
            resp = self.http.get(loc)
        if resp.status_code == 429 or resp.status_code >= 500:
            raise WebTransientError(f"HTTP {resp.status_code} for {url}")
        if resp.status_code >= 400:
            raise WebSessionError(f"HTTP {resp.status_code} for {url}: {resp.text[:300]}")
        if raw_name:
            self.dump_raw(raw_name, resp)
        return resp

    def dump_raw(self, name: str, resp: httpx.Response) -> Path:
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", name)
        ctype = resp.headers.get("content-type", "")
        ext = ".json" if "json" in ctype else ".html"
        path = self.settings.raw_dir / f"{safe}{ext}"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(resp.content)
        return path
