"""Delay only the simulated drive receipt, not the motion or the safety stop."""

import asyncio

import pytest
from desk_robot.api import create_app
from test_phase7_virtual_sessions import _csrf_from_ui, _make_settings, _open_app, _set_env_tokens


@pytest.mark.parametrize("late", [False, True], ids=["before-swap", "after-swap"])
async def test_drive_receipt_across_body_swap(tmp_path, monkeypatch, late):
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = settings.camera_enabled = False
    settings.chat_backend = settings.speaker_backend = "simulated"
    monkeypatch.delenv(settings.speech_bridge_token_env, raising=False)
    rid, cmd = "robot-01", "drive 40 40 180"
    ui, api = f"/ui/api/pet/{rid}", f"/v1/robots/{rid}"
    entered, release, returned = (asyncio.Event() for _ in range(3))
    held = []

    async with _open_app(create_app(settings)) as (rt, client):
        csrf = {"X-Desk-Robot-UI-CSRF": _csrf_from_ui((await client.get("/ui")).text)}
        auth = {"Authorization": "Bearer " + token}
        coord = rt.coordinator

        async def post(path, data=None):
            headers = csrf if path.startswith("/ui/") else auth
            response = await client.post(path, headers=headers, json=data)
            return response.raise_for_status().json()

        async def move():
            assert (await post(ui + "/permissions", {"motion_enabled": True}))["motion_enabled"]
            assert (await post(api + "/enable"))["operator_permit"]
            jid = (await post(api + "/move", {"command": cmd}))["id"]
            return coord.jobs[jid], coord.tasks[jid]

        def position(head):
            return head.world.x_mm, head.world.y_mm

        def instrument(head, delay):
            real = head.command

            async def command(text):
                ack = await real(text)
                if text == cmd:
                    start = position(head)
                    head.world.step(150)
                    assert ack["ok"] and head.world.x_mm > start[0]
                    if delay:
                        held.append(asyncio.current_task())
                        entered.set()
                        while not release.is_set():
                            try:
                                await release.wait()
                            except asyncio.CancelledError:
                                continue  # Transport already accepted the pulse.
                        returned.set()
                return ack

            monkeypatch.setattr(head, "command", command)

        await post(ui + "/start")
        project = rt.memory.create_project(rid, "Find the cup")
        before = rt.device_sessions.current(rid)
        old = before.head
        instrument(old, True)
        try:
            job, task = await move()
            await asyncio.wait_for(entered.wait(), 3)
            if not late:
                release.set()
                await asyncio.wait_for(asyncio.shield(task), 5)
                assert job.state == "succeeded"
            swap = await asyncio.wait_for(post(ui + "/desk/action", {"action": "swap_body"}), 8)
            assert swap["ok"]
            after = rt.device_sessions.current(rid)
            new = after.head
            assert after.session_epoch == before.session_epoch + 1 and new is not old
            assert new is coord.heads[rid] is rt.pet.heads[rid]
            assert rt.memory.get_project(rid, project.id).title == project.title
            assert not settings.robot(rid).motion_enabled
            for head in (old, new):
                assert not head.world.armed and head.world.motor == (0, 0)
            old_stop, new_start = position(old), position(new)
            if late:
                assert not returned.is_set()
            release.set()
            await asyncio.wait_for(asyncio.gather(*held, return_exceptions=True), 3)
            await asyncio.wait_for(asyncio.shield(task), 5)
            assert returned.is_set()
            if late:
                assert job.state in {"failed", "cancelled"} and job.result is None
            assert position(old) == old_stop and position(new) == new_start
            assert cmd not in new.commands
            await post(ui + "/stop")
            assert not coord.has_motion_authority(rid)
            await post(ui + "/start")
            assert (await client.post(api + "/enable", headers=auth)).status_code == 409
            instrument(new, False)
            fresh, task = await move()
            await asyncio.wait_for(asyncio.shield(task), 5)
            assert fresh.state == "succeeded" and new.world.x_mm > new_start[0]
            assert position(old) == old_stop
            assert old.commands.count(cmd) == new.commands.count(cmd) == 1
            assert not new.world.armed and new.world.motor == (0, 0)
        finally:
            release.set()
            await asyncio.wait_for(asyncio.gather(*held, return_exceptions=True), 3)
