"""Mac consent reaches the device without reviving old streams or old grants."""

from types import SimpleNamespace

import httpx
import pytest
from desk_robot import transport
from desk_robot.config import RobotConfig
from desk_robot.transport import HeadError, HttpHead


@pytest.fixture
def camera_owner(monkeypatch):
    monkeypatch.setenv("CAMERA_TOKEN", "test-camera-token-not-a-secret-0001")
    clock = [10.0]
    consent = [0, True]
    state = dict(robot_id="pip", head_boot=7, generation=0, enabled=False, lease_limit_ms=3000)
    calls = []
    monkeypatch.setattr(transport, "time", SimpleNamespace(monotonic=lambda: clock[0]))

    def respond(request):
        calls.append(request)
        assert request.headers["authorization"] == "Bearer test-camera-token-not-a-secret-0001"
        assert request.url.path == "/api/camera.permission"
        if request.method == "POST":
            assert not request.content
            if (request.headers["x-desk-camera-boot"] != str(state["head_boot"])
                    or request.headers["x-desk-camera-generation"] != str(state["generation"])):
                return httpx.Response(409)
            action = request.headers["x-desk-camera-action"]
            if action != "renew":
                state["generation"] += 1
                state["enabled"] = action == "grant"
        return httpx.Response(200, json=state)

    client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
    head = HttpHead(RobotConfig(id="pip", name="Pip", token_env="CAMERA_TOKEN"), client,
                    camera_grant=lambda: tuple(consent))
    return head, client, consent, clock, state, calls


async def test_device_grant_renew_and_revoke_have_distinct_receipts(camera_owner):
    head, client, consent, clock, state, calls = camera_owner
    try:
        await head._ensure_camera_permission(fresh=True)
        assert head._camera_device_grant == (0, 7, 1)
        await head._ensure_camera_permission()
        assert len(calls) == 2  # No uncontrolled per-frame grant churn.
        clock[0] += .8
        await head._ensure_camera_permission()
        assert head._camera_device_grant == (0, 7, 1)
        assert calls[-1].headers["x-desk-camera-action"] == "renew"
        head._stream_latest, head._stream_connected = b"old-frame", True
        consent[:] = [1, False]
        head.retire_camera_permission()
        assert head._stream_latest is None and head._stream_connected is False
        await head.revoke_camera_permission()
        assert state["enabled"] is False and state["generation"] == 2
        consent[:] = [2, True]
        await head._ensure_camera_permission(fresh=True)
        assert head._camera_device_grant == (2, 7, 3)
    finally:
        await client.aclose()


async def test_old_stream_epoch_and_old_revoke_cannot_touch_new_grant(camera_owner):
    head, client, consent, _clock, state, calls = camera_owner
    try:
        await head._ensure_camera_permission(fresh=True)
        old_epoch = tuple(consent)
        consent[:] = [2, True]
        head.retire_camera_permission()
        with pytest.raises(HeadError, match="superseded"):
            await head._ensure_camera_permission(expected_epoch=old_epoch)
        assert len(calls) == 2
        await head.revoke_camera_permission()
        assert len(calls) == 2  # Late revoke has no authority over the new consent.
        await head._ensure_camera_permission(fresh=True)
        assert state["enabled"] and head._camera_device_grant == (2, 7, 2)
    finally:
        await client.aclose()


@pytest.mark.parametrize("change", ["boot", "generation"])
async def test_reconnect_requires_a_new_grant_after_device_owner_changes(camera_owner, change):
    head, client, _consent, clock, state, calls = camera_owner
    try:
        await head._ensure_camera_permission(fresh=True)
        state["head_boot" if change == "boot" else "generation"] += 1
        clock[0] += 1
        with pytest.raises(HeadError):
            await head._ensure_camera_permission()
        assert len(calls) == 3  # Never silently regrant/retry a failed renewal.
        await head._ensure_camera_permission(fresh=True)
        assert head._camera_device_grant[1:] == (state["head_boot"], state["generation"])
    finally:
        await client.aclose()


async def test_old_firmware_cannot_silently_bypass_device_privacy(monkeypatch):
    monkeypatch.setenv("CAMERA_TOKEN", "test-camera-token-not-a-secret-0001")
    calls = []

    def unsupported(request):
        calls.append(request.url.path)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(unsupported)) as client:
        head = HttpHead(RobotConfig(id="pip", name="Pip", token_env="CAMERA_TOKEN"), client,
                        camera_grant=lambda: (0, True))
        with pytest.raises(HeadError):
            await head.snapshot()
    assert calls == ["/api/camera.permission"]


async def test_revocation_during_grant_ack_cannot_publish_a_local_permission(monkeypatch):
    monkeypatch.setenv("CAMERA_TOKEN", "test-camera-token-not-a-secret-0001")
    consent = [0, True]

    def respond(request):
        if request.method == "POST":
            consent[:] = [2, True]  # OFF/ON while the old response was pending.
        return httpx.Response(200, json=dict(
            robot_id="pip", head_boot=7, generation=int(request.method == "POST"),
            enabled=request.method == "POST", lease_limit_ms=3000,
        ))

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        head = HttpHead(RobotConfig(id="pip", name="Pip", token_env="CAMERA_TOKEN"), client,
                        camera_grant=lambda: tuple(consent))
        with pytest.raises(HeadError, match="retired"):
            await head._ensure_camera_permission(fresh=True)
        assert head._camera_device_grant is None


async def test_runtime_retains_revocation_listener_and_fences_heads_before_rpc(
    settings, monkeypatch,
):
    import asyncio
    import gc
    from unittest.mock import AsyncMock, Mock

    from desk_robot.runtime import Runtime

    runtime = Runtime(settings)
    heads = list(runtime.coordinator.heads.values())
    for head in heads:
        monkeypatch.setattr(head, "retire_camera_permission", Mock(), raising=False)
        monkeypatch.setattr(head, "revoke_camera_permission", AsyncMock(), raising=False)
    try:
        gc.collect()  # Settings holds weak references; runtime must keep this callback alive.
        settings.voice_vision_tools_enabled = True
        settings.voice_vision_tools_enabled = False
        for head in heads:
            head.retire_camera_permission.assert_called_once()
            head.revoke_camera_permission.assert_not_awaited()
        await asyncio.gather(*tuple(runtime._camera_permission_tasks))
        for head in heads:
            head.revoke_camera_permission.assert_awaited_once()
        assert not runtime._camera_revoke_unconfirmed
    finally:
        await runtime.close()


async def test_shutdown_waits_for_peer_camera_revoke_after_one_head_fails():
    import asyncio

    from desk_robot.runtime import Runtime

    entered, release = asyncio.Event(), asyncio.Event()

    async def failing(*, force):
        assert force
        await entered.wait()
        raise OSError("revoke unavailable")

    async def delayed(*, force):
        assert force
        entered.set()
        await release.wait()

    def head(revoke):
        return SimpleNamespace(
            retire_camera_permission=lambda: None, camera_permission_needs_revoke=True,
            revoke_camera_permission=revoke,
        )

    runtime = Runtime.__new__(Runtime)
    runtime.coordinator = SimpleNamespace(heads={"a": head(failing), "b": head(delayed)})
    cleanup = asyncio.create_task(runtime._close_device_camera_permissions())
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        done, _ = await asyncio.wait({cleanup}, timeout=0.02)
    finally:
        release.set()
        with pytest.raises(OSError, match="revoke unavailable"):
            await cleanup
    assert not done, "Shutdown lost the second head's pending revoke"


@pytest.mark.parametrize("invalid", [
    {"robot_id": "another-pet"}, {"head_boot": -1}, {"head_boot": True},
    {"generation": True}, {"generation": 2**32}, {"enabled": "false"},
    {"lease_limit_ms": 3001}, {"unexpected": "field"},
])
async def test_invalid_device_permission_receipt_cannot_enable_capture(monkeypatch, invalid):
    monkeypatch.setenv("CAMERA_TOKEN", "test-camera-token-not-a-secret-0001")
    calls = []

    def respond(request):
        calls.append(request)
        data = dict(robot_id="pip", head_boot=7, generation=0, enabled=False, lease_limit_ms=3000)
        return httpx.Response(200, json={**data, **invalid})

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        head = HttpHead(RobotConfig(id="pip", name="Pip", token_env="CAMERA_TOKEN"), client,
                        camera_grant=lambda: (0, True))
        with pytest.raises(HeadError, match="Invalid device camera permission receipt"):
            await head.snapshot()
        assert head._camera_device_grant is None
        assert not head.camera_permission_needs_revoke
    assert len(calls) == 1 and calls[0].url.path == "/api/camera.permission"
