"""Standalone strict JSON helpers for the Xiaozhi server overlay container."""

from __future__ import annotations

import json
import math
from typing import Any, NoReturn


def is_finite_number(value: object) -> bool:
    """Return True for finite int/float values without bool confusion or int overflow."""
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def is_nonnegative_finite_number(value: object) -> bool:
    """Return True for non-bool int/float timestamps/durations >= 0."""
    return is_finite_number(value) and value >= 0.0


def reject_nonfinite_json(token: str) -> NoReturn:
    """Fail closed on NaN/Infinity/-Infinity JSON constants."""
    raise ValueError(f"Non-finite JSON constant: {token}")


def unique_json_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Fail closed on duplicate JSON object keys."""
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def _parse_finite_float(token: str) -> float:
    value = float(token)
    if not math.isfinite(value):
        raise ValueError(f"Non-finite JSON number: {token}")
    return value


def loads_strict(raw: str | bytes | bytearray) -> Any:
    """Reject duplicate keys, non-finite constants and float overflow."""
    return json.loads(
        raw,
        object_pairs_hook=unique_json_pairs,
        parse_constant=reject_nonfinite_json,
        parse_float=_parse_finite_float,
    )
