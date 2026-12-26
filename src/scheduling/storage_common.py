"""Shared SQLite storage exceptions and deterministic JSON encoding/hashing helpers."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any
from uuid import UUID

_UNESCAPED_NUL_RE = re.compile(r"(?<!\\)(?:\\\\)*\\u0000")


class Conflict(ValueError):
    def __init__(self, code: str, *, details: dict[str, Any] | None = None):
        super().__init__(code)
        self.code = code
        self.details = details


class NotFound(LookupError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def encoded(value: Any) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    if "\x00" in raw or _UNESCAPED_NUL_RE.search(raw):
        raise ValueError("JSON payload must not contain NUL (\\x00) characters")
    return raw


def digest(value: Any) -> str:
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def canon_uuid(value: str | UUID) -> str:
    try:
        return str(UUID(str(value)))
    except ValueError:
        return str(value)
