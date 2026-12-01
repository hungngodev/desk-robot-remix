import httpx
import pytest
from desk_robot.transport import HeadError, HttpHead


@pytest.mark.parametrize("legacy_status", [None, 404, 405])
async def test_advertised_bodyless_halt_and_legacy_fallback(settings, legacy_status, monkeypatch):
    requests = []
    robot = settings.robots[0]
    monkeypatch.setenv(robot.token_env, "h" * 40)

    async def handle(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(
                200, json={"robot_id": robot.id}, headers={"X-Desk-Urgent-Stop": "1"},
            )
        if request.url.path == "/api/stop" and legacy_status is not None:
            return httpx.Response(legacy_status)
        return httpx.Response(200, json={"robot_id": robot.id, "ok": True, "reply": "OK halt"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        head = HttpHead(robot, client)
        await head.status()
        result = await head.command("halt")
        assert result["reply"] == "OK halt"
        assert requests[1].url.path == "/api/stop"
        assert requests[1].content == b""
        assert requests[1].headers["Authorization"].startswith("Bearer ")
        assert [r.url.path for r in requests[2:]] == (
            ["/api/command"] if legacy_status else []
        )


@pytest.mark.parametrize("failure", ["unavailable", "wrong_ack"])
async def test_uncertain_dedicated_halt_never_retries_or_restores_commands(
    settings, failure, monkeypatch,
):
    robot = settings.robots[0]
    monkeypatch.setenv(robot.token_env, "h" * 40)
    posts = []

    async def handle(request):
        if request.method == "GET":
            return httpx.Response(
                200, json={"robot_id": robot.id}, headers={"X-Desk-Urgent-Stop": "1"},
            )
        posts.append(request.url.path)
        if failure == "unavailable":
            return httpx.Response(503)
        return httpx.Response(200, json={"robot_id": robot.id, "ok": True, "reply": "OK stop"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        head = HttpHead(robot, client)
        await head.status()
        with pytest.raises(HeadError):
            await head.command("halt")
        with pytest.raises(HeadError, match="unconfirmed"):
            await head.command("arm")
        assert posts == ["/api/stop"]
