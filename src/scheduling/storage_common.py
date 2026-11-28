"""Shared SQLite storage exceptions and deterministic JSON encoding/hashing helpers."""

from __future__ import annotations

import hashlib
import json
from typing import Any
from uuid import UUID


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
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value: Any) -> str:
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def canon_uuid(value: str | UUID) -> str:
    try:
        return str(UUID(str(value)))
    except ValueError:
        return str(value)
