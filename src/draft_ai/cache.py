"""Tiny JSON disk cache with TTL, used to cap third-party fetches (hourly) and survive outages."""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)


class CacheEntry:
    def __init__(self, data: Any, fetched_at: float, stale: bool) -> None:
        self.data, self.fetched_at, self.stale = data, fetched_at, stale


def cached_json(
    cache_dir: Path,
    name: str,
    ttl_seconds: float,
    fetch: Callable[[], Any],
    *,
    force_refresh: bool = False,
    offline: bool = False,
) -> CacheEntry:
    """Return cached data if younger than `ttl_seconds`; otherwise call `fetch()` and store it.
    If `fetch()` raises, fall back to the stale cache (flagged stale) rather than failing."""
    path = cache_dir / f"{name}.json"
    cached: dict[str, Any] | None = None
    if path.exists():
        try:
            cached = json.loads(path.read_text())
        except (OSError, ValueError):
            cached = None
    now = time.time()
    if cached and not force_refresh and (offline or now - cached.get("fetched_at", 0) < ttl_seconds):
        return CacheEntry(cached["data"], cached["fetched_at"], stale=False)
    if offline:
        raise RuntimeError(f"offline and no cache for {name}")
    try:
        data = fetch()
    except Exception as exc:
        if cached:
            log.warning("%s: fetch failed (%s); using stale cache from %.0f min ago", name, exc, (now - cached["fetched_at"]) / 60)
            return CacheEntry(cached["data"], cached["fetched_at"], stale=True)
        raise
    cache_dir.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"fetched_at": now, "data": data}))
    return CacheEntry(data, now, stale=False)
