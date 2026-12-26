"""Shared CLI endpoint, identity, and strict JSONL helpers for bench scripts."""
from __future__ import annotations

import ipaddress
import json
import re
from urllib.parse import urlsplit

from desk_robot.json_strict import (
    make_finite_float_parser,
    make_nonfinite_rejector,
    make_unique_pairs_hook,
)

DEFAULT_API_URL = "http://127.0.0.1:8765"
DEFAULT_API_TOKEN_ENV = "DESK_ROBOT_API_TOKEN"
ROBOT_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")


def validate_endpoint_url(
    url: str,
    *,
    schemes: tuple[str, ...] = ("http", "https"),
    loopback_plain_schemes: tuple[str, ...] = ("http",),
    paths: tuple[str, ...] = ("", "/"),
    query: str = "",
    label: str = "API origin",
    plain_remote_error: str = "Bearer token requires loopback HTTP or HTTPS",
) -> str:
    """Validate an endpoint URL without sending secrets over unencrypted remotes."""
    if (
        type(url) is not str
        or url != url.strip()
        or any(ord(ch) < 32 or ord(ch) == 127 or ch == "\\" for ch in url)
    ):
        raise ValueError(f"Invalid {label}")
    try:
        parsed = urlsplit(url)
    except ValueError as exc:
        raise ValueError(f"Invalid {label}") from exc
    try:
        port = parsed.port  # urlsplit alone does not validate an explicitly supplied port.
    except ValueError as exc:
        raise ValueError(f"Invalid {label} or port") from exc
    if port == 0:
        raise ValueError(f"Invalid {label} or port")
    if (
        parsed.scheme not in schemes
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.path not in paths
        or parsed.query != query
    ):
        raise ValueError(f"Invalid {label}")
    if parsed.scheme in loopback_plain_schemes:
        try:
            loopback = (
                parsed.hostname == "localhost"
                or ipaddress.ip_address(parsed.hostname).is_loopback
            )
        except ValueError:
            loopback = False
        if not loopback:
            raise ValueError(plain_remote_error)
    return url


def _operator_status_client():
    """Keep operator credentials off ambient proxy routes and redirects."""
    import httpx

    return httpx.AsyncClient(trust_env=False, follow_redirects=False)


def operator_robot_endpoint(
    base_url: str,
    robot: str,
    *,
    suffix: str = "",
    label: str = "API origin",
) -> str:
    """Validate robot identity and private operator origin, returning origin or route URL."""
    if type(robot) is not str or not ROBOT_ID_RE.fullmatch(robot):
        raise ValueError("Require exact configured robot identity")
    origin = validate_endpoint_url(base_url, label=label).rstrip("/")
    if not suffix:
        return origin
    return f"{origin}/v1/robots/{robot}/{suffix}"


def load_jsonl_objects(
    contents: str,
    *,
    duplicate_prefix: str = "Duplicate JSON field: ",
    nonfinite_prefix: str = "Nonfinite JSON constant: ",
    finite_float_prefix: str | None = None,
    require_trailing_newline: bool = False,
    reject_blank: bool = False,
    row_label: str = "JSONL record",
    non_object_error: str | None = None,
    line_prefix: str | None = None,
    redact_error_details: bool = False,
) -> list[dict]:
    """Parse strict JSONL object rows without last-key-wins or non-finite values."""
    if require_trailing_newline and contents and not contents.endswith("\n"):
        raise ValueError(f"Incomplete {row_label}")
    unique_pairs = make_unique_pairs_hook(duplicate_prefix)
    reject_nonfinite = make_nonfinite_rejector(nonfinite_prefix)
    parse_float = (
        None if finite_float_prefix is None else make_finite_float_parser(finite_float_prefix)
    )
    non_object_msg = f"{row_label} must be an object" if non_object_error is None else (
        non_object_error
    )
    lines = contents.split("\n")
    if contents.endswith("\n"):
        lines = lines[:-1]
    records: list[dict] = []
    for line_number, raw_line in enumerate(lines, start=1):
        if not raw_line.strip():
            if reject_blank:
                raise ValueError(f"Blank {row_label}")
            continue
        try:
            row = json.loads(
                raw_line,
                object_pairs_hook=unique_pairs,
                parse_constant=reject_nonfinite,
                parse_float=parse_float,
            )
            if not isinstance(row, dict):
                raise ValueError(non_object_msg)
            records.append(row)
        except (ValueError, RecursionError) as exc:
            if line_prefix is None:
                raise
            if redact_error_details:
                if isinstance(exc, json.JSONDecodeError):
                    reason = exc.msg
                elif str(exc).startswith(duplicate_prefix):
                    reason = duplicate_prefix.rstrip(": ")
                elif str(exc) == non_object_msg:
                    reason = non_object_msg
                elif isinstance(exc, RecursionError):
                    reason = "JSON is nested too deeply"
                else:
                    reason = nonfinite_prefix.rstrip(": ")
            else:
                reason = str(exc)
            raise ValueError(f"{line_prefix} {line_number}: {reason}") from exc
    return records
