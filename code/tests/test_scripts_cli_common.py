"""Unit tests for shared CLI endpoint and strict JSONL helpers."""
from __future__ import annotations

import _cli_common as cli
import pytest


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:8765",
    "http://127.0.0.1:8765/",
    "http://localhost:8765",
    "http://[::1]:8765",
    "https://robot-mac.example:8765",
])
def test_validate_endpoint_url_accepts_loopback_http_and_https(url):
    assert cli.validate_endpoint_url(url) == url


@pytest.mark.parametrize("url", [
    "",
    " http://127.0.0.1:8765",
    "http://127.0.0.1:8765 ",
    "http://127.0.0.1:8765\n",
    "http://127.0.0.1:8765\x7f",
    "http://127.0.0.1:8765\\",
    "http://127.0.0.1:abc",
    "http://127.0.0.1:0",
    "http://127.0.0.1:65536",
    "http://127.0.0.1:99999",
    "http://192.168.1.50:8765",
    "http://example.com:8765",
    "http://user:pass@127.0.0.1:8765",
    "https://user@example.com:8765",
    "https://example.com:8765#frag",
    "https://example.com:8765/api",
    "https://example.com:8765/?token=leak",
    "ftp://127.0.0.1:8765",
    123,
])
def test_validate_endpoint_url_rejects_unsafe_or_malformed_http(url):
    with pytest.raises(ValueError):
        cli.validate_endpoint_url(url)


def test_validate_endpoint_url_ws_rules_reject_bad_port_and_remote_plaintext():
    assert cli.validate_endpoint_url(
        "ws://127.0.0.1:8099/v1/realtime?duplex=1",
        schemes=("ws", "wss"),
        loopback_plain_schemes=("ws",),
        paths=("/v1/realtime",),
        query="duplex=1",
    ) == "ws://127.0.0.1:8099/v1/realtime?duplex=1"
    for bad in (
        "ws://127.0.0.1:0/v1/realtime?duplex=1",
        "ws://127.0.0.1:70000/v1/realtime?duplex=1",
        "ws://127.0.0.1:nope/v1/realtime?duplex=1",
        "ws://10.0.0.5:8099/v1/realtime?duplex=1",
        "wss://user:pw@voice.example/v1/realtime?duplex=1",
        "wss://voice.example/v1/realtime?duplex=0",
        "wss://voice.example/other?duplex=1",
        "wss://voice.example/v1/realtime?duplex=1#x",
        "wss://voice.example/v1/realtime?duplex=1\\",
    ):
        with pytest.raises(ValueError):
            cli.validate_endpoint_url(
                bad,
                schemes=("ws", "wss"),
                loopback_plain_schemes=("ws",),
                paths=("/v1/realtime",),
                query="duplex=1",
            )


def test_operator_robot_endpoint_validates_robot_and_suffix():
    assert cli.operator_robot_endpoint(cli.DEFAULT_API_URL + "/", "robot-01", suffix="status") == (
        "http://127.0.0.1:8765/v1/robots/robot-01/status"
    )
    assert cli.operator_robot_endpoint(cli.DEFAULT_API_URL + "/", "robot-01") == (
        "http://127.0.0.1:8765"
    )
    for bad_robot in ("", "../r", "robot/1", "r" * 41, None):
        with pytest.raises(ValueError, match="robot identity"):
            cli.operator_robot_endpoint(cli.DEFAULT_API_URL, bad_robot, suffix="status")


def test_load_jsonl_objects_strict_checks_and_unicode_preservation():
    payload = '{"a":"bàn\u2028thử"}\r\n{"a":2}\r\n'
    assert cli.load_jsonl_objects(payload, require_trailing_newline=True) == [
        {"a": "bàn\u2028thử"},
        {"a": 2},
    ]
    with pytest.raises(ValueError, match="Incomplete"):
        cli.load_jsonl_objects('{"a":1}', require_trailing_newline=True)
    with pytest.raises(ValueError, match="Blank"):
        cli.load_jsonl_objects('{"a":1}\n\n{"a":2}\n', reject_blank=True)
    with pytest.raises(ValueError, match="line 2.*must be an object"):
        cli.load_jsonl_objects('{"a":1}\n[1, 2]\n', line_prefix="line")
    with pytest.raises(ValueError, match="Duplicate JSON field"):
        cli.load_jsonl_objects('{"a":1,"a":2}\n')
    with pytest.raises(ValueError, match="Nonfinite JSON constant"):
        cli.load_jsonl_objects('{"a":NaN}\n')
    with pytest.raises(ValueError, match="Nonfinite JSON number"):
        cli.load_jsonl_objects('{"a":1e309}\n', finite_float_prefix="Nonfinite JSON number: ")
    with pytest.raises(ValueError, match=r"\Aline 1: Duplicate JSON field\Z"):
        cli.load_jsonl_objects(
            '{"secret-key":1,"secret-key":2}\n',
            line_prefix="line",
            redact_error_details=True,
        )
    with pytest.raises(ValueError, match=r"\Aline 1: Expecting value\Z"):
        cli.load_jsonl_objects(
            '{"secret-key": }\n',
            line_prefix="line",
            redact_error_details=True,
        )


def test_load_jsonl_objects_redacts_recursion_error_accurately(monkeypatch):
    def explode(*_args, **_kwargs):
        raise RecursionError("private nesting detail")

    monkeypatch.setattr(cli.json, "loads", explode)
    with pytest.raises(ValueError, match=r"\Aline 1: JSON is nested too deeply\Z"):
        cli.load_jsonl_objects(
            '{"secret-key":1}\n',
            line_prefix="line",
            redact_error_details=True,
        )
