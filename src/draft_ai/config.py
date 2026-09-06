"""Settings (from .env / environment) and persisted per-league config."""

from __future__ import annotations

import json
from pathlib import Path

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


def find_home(start: Path | None = None) -> Path:
    """Project root: walk up from cwd until a directory holding config.json, pyproject.toml or
    .secrets/ is found (so commands work from any subdirectory); fall back to cwd."""
    cur = (start or Path.cwd()).resolve()
    for d in (cur, *cur.parents):
        if (d / "config.json").exists() or (d / "pyproject.toml").exists() or (d / ".secrets").is_dir():
            return d
    return cur


HOME = find_home()


class Settings(BaseSettings):
    """Secrets and environment knobs. Loaded from `<project root>/.env` and the process environment.
    The Yahoo app credentials are only needed for the (dormant) OAuth path."""

    model_config = SettingsConfigDict(env_file=str(HOME / ".env"), env_file_encoding="utf-8", extra="ignore")

    client_id: str | None = None
    client_secret: str | None = None
    app_id: str | None = None
    yahoo_redirect_uri: str = "oob"
    # OAuth scope to request. Fantasy Sports read is "fspt-r"; empty string = app defaults.
    yahoo_scope: str = "fspt-r"
    # Minimum seconds between any two Yahoo API requests (polling loops use a larger value).
    yahoo_min_interval: float = 1.0
    home: Path = Field(default_factory=lambda: HOME, validation_alias="DRAFT_AI_HOME")

    @property
    def data_dir(self) -> Path:
        return self.home / "data"

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    @property
    def cache_dir(self) -> Path:
        return self.data_dir / "cache"

    @property
    def secrets_dir(self) -> Path:
        return self.home / ".secrets"

    @property
    def token_path(self) -> Path:
        return self.secrets_dir / "yahoo_token.json"

    @property
    def config_path(self) -> Path:
        return self.home / "config.json"


class AppConfig(BaseModel):
    """Persisted, non-secret choices (which league, which team, draft slot)."""

    league_key: str | None = None
    league_name: str | None = None
    team_key: str | None = None
    season: int | None = None
    draft_slot: int | None = None

    @classmethod
    def load(cls, path: Path) -> AppConfig:
        if not path.exists():
            return cls()
        return cls.model_validate_json(path.read_text())

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.model_dump(), indent=2) + "\n")


_env_file_override: str | None = None


def set_env_file(path: str | None) -> None:
    """Point settings at a different dotenv file (e.g. `--env-file .env.bak`)."""
    global _env_file_override
    _env_file_override = path


def load_settings() -> Settings:
    if _env_file_override:
        return Settings(_env_file=_env_file_override)  # type: ignore[call-arg]
    return Settings()  # type: ignore[call-arg]
