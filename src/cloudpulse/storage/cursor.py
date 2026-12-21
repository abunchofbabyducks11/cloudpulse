"""Opaque cursor encoding for paginated history queries."""

from __future__ import annotations

import base64
import json
import re
from typing import Any


class InvalidCursorError(ValueError):
    """Raised when a history cursor cannot be decoded."""


def encode_cursor(payload: dict[str, Any]) -> str:
    raw = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> dict[str, Any]:
    if not isinstance(cursor, str) or not cursor or not re.fullmatch(r"[A-Za-z0-9_-]+", cursor):
        raise InvalidCursorError("invalid cursor")
    padding = "=" * (-len(cursor) % 4)
    try:
        raw = base64.urlsafe_b64decode(cursor + padding)
        payload = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise InvalidCursorError("invalid cursor") from None
    if not isinstance(payload, dict):
        raise InvalidCursorError("invalid cursor")
    return payload
