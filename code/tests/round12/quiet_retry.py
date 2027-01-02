"""Same event vs a fresh request on both sides of a persisted Quiet deadline."""
import time
from types import SimpleNamespace

import pytest
from desk_robot import conversation
from desk_robot.api import create_app
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens


@pytest.mark.parametrize("elapsed", [299, 300, 301])
@pytest.mark.parametrize("mode", ["live", "reopen", "unread", "fresh"])
async def test_quiet_replay_boundary(tmp_path, monkeypatch, elapsed, mode):
    token, _ = _set_env_tokens(monkeypatch)
    start = now = time.time()
    monkeypatch.setattr(
        conversation, "time", SimpleNamespace(time=lambda: now, monotonic=time.monotonic),
    )
    rid = "robot-01"

    def app():
        settings = _make_settings(tmp_path)
        settings.pet_autostart_enabled = False
        return create_app(settings)

    async def submit(rt, client, event):
        response = await client.post(
            f"/v1/pet/{rid}/turn", headers={"Authorization": f"Bearer {token}"},
            json={"event_id": event, "text": "Please be quiet for five minutes"},
        )
        assert response.raise_for_status().json()["action"] == "silence"
        assert not rt.conversation.speaker.spoken and not rt.coordinator.jobs

    async def check(rt, client):
        if mode != "unread":
            assert rt.conversation.timed_quiet_active(rid) == (elapsed < 300)
        await submit(rt, client, "new" if mode == "fresh" else "original")
        active = rt.conversation.timed_quiet_active(rid)
        extended = rt.conversation.timed_quiet_active(rid, now_wall=start + 301)
        print(mode, elapsed, active, extended)
        assert (active, extended) == (elapsed < 300 or mode == "fresh", mode == "fresh")

    async with _open_app(app()) as (rt, client):
        await submit(rt, client, "original")
        assert rt.conversation.timed_quiet_active(rid)
        now = start + elapsed
        if mode == "live":
            await check(rt, client)
            return
    async with _open_app(app()) as (rt, client):
        await check(rt, client)
