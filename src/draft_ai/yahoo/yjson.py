"""Helpers for Yahoo's peculiar JSON shape.

Yahoo serialises XML into JSON, so collections look like
    {"leagues": {"0": {"league": [ {...meta...}, {"settings": [...]}, ... ]}, "count": 1}}
and a resource is a *list* of partial dicts that must be merged. These helpers flatten that.
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any


def merge_parts(parts: Any) -> dict[str, Any]:
    """Merge Yahoo's list-of-partial-dicts into one dict. Non-dict entries are ignored.
    A list of lists (as in the first element of `league`/`team`) is merged recursively."""
    if isinstance(parts, dict):
        return parts
    out: dict[str, Any] = {}
    if not isinstance(parts, list):
        return out
    for part in parts:
        if isinstance(part, dict):
            out.update(part)
        elif isinstance(part, list):
            out.update(merge_parts(part))
    return out


def iter_collection(node: Any, item_key: str) -> Iterator[dict[str, Any]]:
    """Yield merged items from a `{"0": {item_key: [...]}, "1": ..., "count": N}` collection."""
    if not isinstance(node, dict):
        return
    for k, v in node.items():
        if k == "count" or not isinstance(v, dict):
            continue
        if item_key in v:
            yield merge_parts(v[item_key])


def collection_count(node: Any) -> int:
    if isinstance(node, dict):
        try:
            return int(node.get("count", 0))
        except (TypeError, ValueError):
            return 0
    return 0


def first(node: Any, key: str) -> Any:
    """Find the first value for `key` searching depth-first through dicts/lists."""
    if isinstance(node, dict):
        if key in node:
            return node[key]
        for v in node.values():
            found = first(v, key)
            if found is not None:
                return found
    elif isinstance(node, list):
        for v in node:
            found = first(v, key)
            if found is not None:
                return found
    return None


def as_int(v: Any, default: int = 0) -> int:
    try:
        return int(v)
    except (TypeError, ValueError):
        return default


def as_float(v: Any, default: float = 0.0) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def as_bool(v: Any) -> bool:
    return str(v).strip().lower() in {"1", "true", "yes"}
