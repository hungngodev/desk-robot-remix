"""Shared strict JSON parsing and bounded numeric helpers."""

from __future__ import annotations

import json
import math
from typing import Any, Callable, NoReturn


def is_finite_number(value: object) -> bool:
    """Return True for int/float that converts to a finite IEEE-754 float."""
    if type(value) not in (int, float):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        # Arbitrary-precision Python ints (> 1e308) overflow float conversion.
        return False


def is_nonnegative_finite_number(value: object) -> bool:
    """Return True for non-bool int/float timestamps/durations >= 0."""
    return is_finite_number(value) and value >= 0.0


def reject_nonfinite_json(token: str) -> NoReturn:
    """Fail closed on NaN/Infinity/-Infinity JSON tokens."""
    raise ValueError(f"Non-finite JSON constant: {token}")


def unique_json_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    """Fail closed on duplicate JSON object keys."""
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def make_nonfinite_rejector(
    prefix: str = "Non-finite JSON constant: ",
) -> Callable[[str], NoReturn]:
    """Build a JSON parse_constant hook with a domain-specific message prefix."""

    def _reject(token: str) -> NoReturn:
        raise ValueError(f"{prefix}{token}")

    return _reject


def make_finite_float_parser(
    prefix: str = "Non-finite JSON number: ",
) -> Callable[[str], float]:
    """Build a JSON parse_float hook rejecting IEEE-754 overflow literals (e.g. 1e500)."""

    def _parse(token: str) -> float:
        value = float(token)
        if not math.isfinite(value):
            raise ValueError(f"{prefix}{token}")
        return value

    return _parse


def make_unique_pairs_hook(
    prefix: str = "Duplicate JSON key: ",
) -> Callable[[list[tuple[str, object]]], dict[str, object]]:
    """Build an object_pairs_hook rejecting duplicate keys with a domain prefix."""

    def _pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
        out: dict[str, object] = {}
        for key, value in pairs:
            if key in out:
                raise ValueError(f"{prefix}{key}")
            out[key] = value
        return out

    return _pairs


def loads_strict(
    raw: str | bytes | bytearray,
    *,
    duplicate_prefix: str = "Duplicate JSON key: ",
    nonfinite_prefix: str = "Non-finite JSON constant: ",
    parse_float: Callable[[str], Any] | None = None,
) -> Any:
    """Reject duplicate keys and non-finite constants; keep default floats finite.

    An explicit parse_float hook owns decimal conversion.
    """
    return json.loads(
        raw,
        object_pairs_hook=make_unique_pairs_hook(duplicate_prefix),
        parse_constant=make_nonfinite_rejector(nonfinite_prefix),
        parse_float=make_finite_float_parser() if parse_float is None else parse_float,
    )
