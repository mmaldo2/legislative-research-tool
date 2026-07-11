"""Canonical bytes and full SHA-256 identities for qualification authority objects."""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any

from pydantic import BaseModel


def _json_value(value: Any) -> Any:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json", exclude_none=False)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        if any(not isinstance(key, str) for key in value):
            raise TypeError("canonical JSON mappings require string keys")
        return {key: _json_value(item) for key, item in value.items()}
    if isinstance(value, (set, frozenset)):
        raise TypeError("sets are not canonical JSON; use an explicitly sorted tuple")
    return value


def canonical_json_bytes(value: Any) -> bytes:
    """Return the one authority encoding. Lists remain order-sensitive; maps do not."""
    try:
        text = json.dumps(
            _json_value(value),
            sort_keys=True,
            separators=(",", ":"),
            ensure_ascii=True,
            allow_nan=False,
        )
    except ValueError as exc:
        raise ValueError(f"non-finite value is not canonical JSON: {exc}") from exc
    return text.encode("utf-8")


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_digest(value: Any) -> str:
    return sha256_bytes(canonical_json_bytes(value))


def validate_canonical_bytes(payload: bytes, model_type: type[BaseModel]) -> BaseModel:
    """Validate an authority object and reject alternate encodings of the same value."""
    try:
        model = model_type.model_validate_json(payload)
    except Exception as exc:
        raise ValueError(f"invalid {model_type.__name__} authority payload: {exc}") from exc
    if canonical_json_bytes(model) != payload:
        raise ValueError(f"noncanonical {model_type.__name__} authority payload")
    return model
