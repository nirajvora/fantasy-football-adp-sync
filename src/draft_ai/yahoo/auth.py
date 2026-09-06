"""Yahoo OAuth 2.0 (authorization-code) with persisted tokens and silent refresh.

Yahoo specifics:
  * Authorize:  https://api.login.yahoo.com/oauth2/request_auth
  * Token:      https://api.login.yahoo.com/oauth2/get_token
  * Access tokens live 3600s; refresh tokens are long-lived.
  * redirect_uri must match the app registration exactly. "oob" (out-of-band) shows the
    code on a Yahoo page for the user to paste; an https://localhost:PORT URI is served by a
    tiny local HTTPS server with a self-signed cert.
"""

from __future__ import annotations

import base64
import http.server
import json
import logging
import secrets
import ssl
import subprocess
import threading
import time
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from pydantic import BaseModel

from draft_ai.config import Settings

log = logging.getLogger(__name__)

AUTH_URL = "https://api.login.yahoo.com/oauth2/request_auth"
TOKEN_URL = "https://api.login.yahoo.com/oauth2/get_token"


class AuthError(RuntimeError):
    pass


class NotAuthenticated(AuthError):
    pass


class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_at: float  # unix epoch seconds
    scope: str | None = None
    xoauth_yahoo_guid: str | None = None

    @classmethod
    def from_response(cls, data: dict, *, previous_refresh: str | None = None) -> Token:
        expires_in = float(data.get("expires_in", 3600))
        return cls(
            access_token=data["access_token"],
            # Yahoo returns a refresh_token on every grant; keep the old one if absent.
            refresh_token=data.get("refresh_token") or previous_refresh or "",
            token_type=data.get("token_type", "bearer"),
            expires_at=time.time() + expires_in,
            scope=data.get("scope"),
            xoauth_yahoo_guid=data.get("xoauth_yahoo_guid"),
        )

    def is_expired(self, skew_seconds: float = 90.0) -> bool:
        return time.time() >= self.expires_at - skew_seconds

    @property
    def seconds_remaining(self) -> float:
        return max(0.0, self.expires_at - time.time())


class YahooAuth:
    def __init__(self, settings: Settings, http: httpx.Client | None = None) -> None:
        if not settings.client_id or not settings.client_secret:
            raise AuthError("CLIENT_ID / CLIENT_SECRET missing from .env (only needed for the OAuth path).")
        self.settings = settings
        self.http = http or httpx.Client(timeout=30.0)

    # ----- persistence -----------------------------------------------------------------
    def load_token(self) -> Token | None:
        path = self.settings.token_path
        if not path.exists():
            return None
        try:
            return Token.model_validate_json(path.read_text())
        except (ValueError, OSError) as exc:  # corrupt file: treat as unauthenticated
            log.warning("Ignoring unreadable token file %s: %s", path, exc)
            return None

    def save_token(self, token: Token) -> None:
        path = self.settings.token_path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(token.model_dump_json(indent=2) + "\n")
        try:
            path.chmod(0o600)
        except OSError:
            pass
        log.debug("Saved token to %s (expires in %.0fs)", path, token.seconds_remaining)

    # ----- grants --------------------------------------------------------------------
    def authorization_url(self, state: str) -> str:
        params = {
            "client_id": self.settings.client_id,
            "redirect_uri": self.settings.yahoo_redirect_uri,
            "response_type": "code",
            "state": state,
            "language": "en-us",
        }
        if self.settings.yahoo_scope:
            params["scope"] = self.settings.yahoo_scope
        return f"{AUTH_URL}?{urlencode(params)}"

    def _basic_auth_header(self) -> dict[str, str]:
        raw = f"{self.settings.client_id}:{self.settings.client_secret}".encode()
        return {"Authorization": "Basic " + base64.b64encode(raw).decode()}

    def _token_request(self, form: dict[str, str], previous_refresh: str | None) -> Token:
        resp = self.http.post(
            TOKEN_URL,
            data=form,
            headers={**self._basic_auth_header(), "Content-Type": "application/x-www-form-urlencoded"},
        )
        if resp.status_code != 200:
            raise AuthError(
                f"Yahoo token endpoint returned HTTP {resp.status_code} for grant "
                f"{form.get('grant_type')}: {resp.text[:1000]}"
            )
        data = resp.json()
        if "access_token" not in data:
            raise AuthError(f"Token response missing access_token: {json.dumps(data)[:1000]}")
        return Token.from_response(data, previous_refresh=previous_refresh)

    def exchange_code(self, code: str) -> Token:
        token = self._token_request(
            {
                "grant_type": "authorization_code",
                "redirect_uri": self.settings.yahoo_redirect_uri,
                "code": code.strip(),
            },
            previous_refresh=None,
        )
        self.save_token(token)
        return token

    def refresh(self, token: Token) -> Token:
        log.info("Refreshing Yahoo access token")
        new = self._token_request(
            {
                "grant_type": "refresh_token",
                "redirect_uri": self.settings.yahoo_redirect_uri,
                "refresh_token": token.refresh_token,
            },
            previous_refresh=token.refresh_token,
        )
        self.save_token(new)
        return new

    def get_valid_token(self) -> Token:
        """Return a usable access token, refreshing silently if needed. Never interactive."""
        token = self.load_token()
        if token is None:
            raise NotAuthenticated("No saved Yahoo token. Run `draft-ai auth` first.")
        if token.is_expired():
            token = self.refresh(token)
        return token

    # ----- interactive login ---------------------------------------------------------
    def interactive_login(self, open_browser: bool = True) -> Token:
        state = secrets.token_urlsafe(16)
        url = self.authorization_url(state)
        redirect = self.settings.yahoo_redirect_uri
        print("\nOpen this URL in a browser and authorize the app:\n")
        print(f"  {url}\n")
        if open_browser and not webbrowser.open(url):
            log.info("Could not open a browser automatically; open the URL manually.")

        if redirect.lower() == "oob":
            code = input("Paste the authorization code Yahoo shows you: ").strip()
            if not code:
                raise AuthError("Empty authorization code.")
        else:
            code = _wait_for_callback(redirect, expected_state=state, secrets_dir=self.settings.secrets_dir)
        token = self.exchange_code(code)
        log.info("Authenticated; token expires in %.0fs", token.seconds_remaining)
        return token


# ----- local HTTPS callback server -------------------------------------------------------
def _ensure_self_signed_cert(secrets_dir: Path) -> tuple[Path, Path]:
    cert, key = secrets_dir / "localhost-cert.pem", secrets_dir / "localhost-key.pem"
    if cert.exists() and key.exists():
        return cert, key
    secrets_dir.mkdir(parents=True, exist_ok=True)
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "825",
            "-subj", "/CN=localhost", "-keyout", str(key), "-out", str(cert),
        ],
        check=True,
        capture_output=True,
    )
    return cert, key


def _wait_for_callback(redirect_uri: str, expected_state: str, secrets_dir: Path, timeout: float = 300) -> str:
    parsed = urlparse(redirect_uri)
    host = parsed.hostname or "localhost"
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    result: dict[str, str] = {}
    done = threading.Event()

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *_args) -> None:  # silence default stderr logging
            pass

        def do_GET(self) -> None:
            qs = parse_qs(urlparse(self.path).query)
            code = qs.get("code", [""])[0]
            state = qs.get("state", [""])[0]
            if code and state == expected_state:
                result["code"] = code
                body = b"<h2>draft-ai: authorized. You can close this tab.</h2>"
                self.send_response(200)
            else:
                result["error"] = f"bad callback: {self.path}"
                body = b"<h2>draft-ai: missing code or state mismatch.</h2>"
                self.send_response(400)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(body)
            done.set()

    server = http.server.HTTPServer((host, port), Handler)
    if parsed.scheme == "https":
        cert, key = _ensure_self_signed_cert(secrets_dir)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(cert), str(key))
        server.socket = ctx.wrap_socket(server.socket, server_side=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    print(f"Waiting for Yahoo to redirect to {redirect_uri} ... (self-signed cert: accept the browser warning)")
    try:
        if not done.wait(timeout):
            raise AuthError("Timed out waiting for the OAuth callback.")
    finally:
        server.shutdown()
    if "error" in result:
        raise AuthError(result["error"])
    return result["code"]
