"""Keep optional JPEG network work below the canonical realtime audio tasks."""

import os
import re
from pathlib import Path

import pytest

HEAD = Path(__file__).resolve().parents[1]


def test_camera_priority_below_pinned_xiaozhi_audio() -> None:
    audio_path = HEAD.parents[1] / "upstream/xiaozhi-esp32/main/audio/audio_service.cc"
    if not audio_path.is_file():
        if os.environ.get("GITHUB_ACTIONS") == "true":
            pytest.fail("CI must restore the pinned Xiaozhi audio source")
        pytest.skip("Pinned Xiaozhi source unavailable")
    audio = audio_path.read_text()
    for name in ("audio_input", "audio_output", "opus_codec"):
        priorities = re.findall(rf'"{name}"\s*,[^,]+,\s*this\s*,\s*(\d+)\s*,', audio)
        assert priorities, f"Missing pinned {name} task configuration"
        assert min(map(int, priorities)) > 1
