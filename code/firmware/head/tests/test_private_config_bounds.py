"""Bound private board template parsing before publishing credentials."""

import importlib.util
import json
import sys
from pathlib import Path

import pytest

SPEC = importlib.util.spec_from_file_location(
    "private_config_bounds", Path(__file__).resolve().parents[1] / "private_config.py"
)
private = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(private)

LIMIT = 65536
TOKEN = "x" * 40


@pytest.fixture
def board(tmp_path, monkeypatch):
    fleet = tmp_path / "fleet.toml"
    fleet.write_text('[[robots]]\nid="robot-01"\ntoken_env="DRX_BOUNDS_TOKEN"\n')
    monkeypatch.setattr(private, "ROOT", tmp_path)
    monkeypatch.setenv("DRX_BOUNDS_TOKEN", TOKEN)
    monkeypatch.setattr(sys, "argv", [
        "private_config.py", "--board", "sense", "--robot", "robot-01",
        "--server-ip", "192.168.1.15", "--config", str(fleet),
    ])
    board = tmp_path / "firmware/head/build/xiaozhi-sense/main/boards/desk-robot/desk-robot-sense-s3"
    board.mkdir(parents=True)
    (board / "config.json").write_text('{"builds":[{"sdkconfig_append":[]}]}')
    private.main()
    return board


def test_template_at_byte_limit(board):
    source = board / "config.json"
    raw = source.read_bytes()
    source.write_bytes(raw + b" " * (LIMIT - len(raw)))
    private.main()
    settings = json.loads((board / "config.private.json").read_text())
    assert f'CONFIG_DESK_ROBOT_TOKEN="{TOKEN}"' in settings["builds"][0]["sdkconfig_append"]


@pytest.mark.parametrize("kind", ["oversized", "nested", "invalid_utf8"])
def test_invalid_template_preserves_previous(board, monkeypatch, capsys, kind):
    source = board / "config.json"
    target = board / "config.private.json"
    previous = target.read_bytes()
    raw = source.read_bytes()
    if kind == "oversized":
        raw += b" " * (LIMIT + 1 - len(raw))
    elif kind == "nested":
        depth = 128
        raw = (b'{"builds":[{"sdkconfig_append":[]}],"metadata":'
               + b"[" * depth + b"0" + b"]" * depth + b"}")
    else:
        raw = b"\xff"
    source.write_bytes(raw)
    monkeypatch.setenv("DRX_BOUNDS_TOKEN", "y" * 40)
    with pytest.raises(SystemExit) as error:
        private.main()
    assert error.value.code == 2
    assert target.read_bytes() == previous
    assert not list(board.glob(".config.private.*.tmp"))
    output = capsys.readouterr()
    assert "template is missing or invalid" in output.err
    assert TOKEN not in output.out + output.err
    assert "y" * 40 not in output.out + output.err
