"""A measured hard stop is terminal for that response's playback ledger."""
import base64

import pytest
from desk_robot.realtime_omni_protocol import OmniDuplexWire


def _create(wire: OmniDuplexWire, response_id: str, epoch: int = 0) -> dict:
    event = {"type": "response.created", "response_id": response_id, "epoch": epoch}
    wire.handle_event(event)
    return event


def _delta(response_id: str, epoch: int = 0) -> dict:
    return {
        "type": "response.output_audio.delta",
        "response_id": response_id,
        "metadata": {"epoch": epoch},
        "format": "pcm16",
        "sample_rate_hz": 24000,
        "delta": base64.b64encode(bytes(4800)).decode("ascii"),
    }


@pytest.mark.parametrize("done_first", [False, True])
def test_hard_truncate_retires_only_the_current_playback_response(done_first):
    wire = OmniDuplexWire()
    wire.handle_event({"type": "session.created", "session": {"epoch": 0}})
    original = _create(wire, "old")
    assert wire.handle_event(_delta("old")) is not None
    assert wire.playback_ack(response_id="old", actually_played_ms=20)["played_ms"] == 20
    if done_first:
        wire.handle_event({"type": "response.done", "response_id": "old"})
    ack = wire.playback_ack(response_id="old", actually_played_ms=40, truncate=True)
    assert ack["truncate"] is True
    assert ack["played_ms"] == ack["committed_ms"] == 40
    with pytest.raises(ValueError, match="playback evidence"):
        wire.playback_ack(response_id="old", actually_played_ms=60)
    assert wire.played_ms == 40
    assert wire.handle_event(_delta("old")) is None
    wire.handle_event(original)
    assert wire.handle_event(_delta("old")) is None
    wire.handle_event({"type": "response.done", "response_id": "old"})
    _create(wire, "new", 1)
    assert wire.handle_event(_delta("new", 1)) is not None
    with pytest.raises(ValueError, match="playback evidence"):
        wire.playback_ack(response_id="old", actually_played_ms=80)
    wire.handle_event({"type": "response.done", "response_id": "new"})
    assert wire.playback_ack(response_id="new", actually_played_ms=100)["played_ms"] == 100


def test_invalid_truncate_does_not_revoke_playback_authority():
    wire = OmniDuplexWire()
    _create(wire, "live")
    assert wire.handle_event(_delta("live")) is not None
    with pytest.raises(ValueError, match="playback evidence"):
        wire.playback_ack(response_id="live", actually_played_ms=101, truncate=True)
    with pytest.raises(ValueError, match="playback evidence"):
        wire.playback_ack(response_id="live", actually_played_ms=50, truncate=1)
    assert wire.played_ms == 0
    assert wire.handle_event(_delta("live")) is not None
    assert wire.playback_ack(response_id="live", actually_played_ms=200)["played_ms"] == 200
