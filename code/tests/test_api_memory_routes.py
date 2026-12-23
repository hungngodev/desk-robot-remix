"""Preserve operator memory route contracts across registrar decomposition."""

import asyncio
import sqlite3
import threading
from types import SimpleNamespace
from unittest.mock import create_autospec

import httpx
import pytest
from desk_robot.api_memory_routes import (
    CoreMemoryMutationSuperseded,
    EpisodeMemoryMutationSuperseded,
    _read_voice_records,
    register_memory_routes,
)
from desk_robot.attention import AttentionLedger
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.multimodal import CameraFrameHub
from fastapi import FastAPI, Header, HTTPException
from fastapi.testclient import TestClient


@pytest.fixture
def route_app():
    app = FastAPI()
    memory = create_autospec(MemoryStore, instance=True)
    conversation = create_autospec(Conversation, instance=True)
    hub = create_autospec(CameraFrameHub, instance=True)
    attention = create_autospec(AttentionLedger, instance=True)
    app.state.runtime = SimpleNamespace(
        memory=memory, conversation=conversation,
        multimodal=SimpleNamespace(hub=hub), attention=attention,
    )
    settings = SimpleNamespace(
        robots=[SimpleNamespace(id="robot-01"), SimpleNamespace(id="robot-02")],
    )

    def operator(authorization: str = Header(default="")):
        if authorization != "operator":
            raise HTTPException(403, "Operator required")

    register_memory_routes(app, settings, operator=operator)
    return app, memory, conversation, hub, attention


OPERATIONS = [
    ("PUT", "core-memory/favorite_color", {"value": "red"},
     "reserve_core_fact_mutation", "set_core_fact", CoreMemoryMutationSuperseded),
    ("DELETE", "core-memory/favorite_color", None,
     "reserve_core_fact_mutation", "forget_core_fact", CoreMemoryMutationSuperseded),
    ("PATCH", "memories/event_a", {"summary": "corrected"},
     "reserve_episode_mutation", "correct_episode", EpisodeMemoryMutationSuperseded),
    ("DELETE", "memories/event_a", None,
     "reserve_episode_mutation", "forget_episode", EpisodeMemoryMutationSuperseded),
]


@pytest.mark.parametrize("method,path,body,reserve,mutate,superseded", OPERATIONS)
@pytest.mark.parametrize("phase", ["reserve", "mutate"])
@pytest.mark.parametrize("status", [409, 422])
def test_mutation_errors(route_app, method, path, body, reserve, mutate,
                         superseded, phase, status):
    app, memory, conversation, hub, attention = route_app
    error = superseded if status == 409 else ValueError
    episode = path.startswith("memories")
    if status == 409:
        category = "episode" if episode else "memory"
        detail = f"A newer operator {category} mutation superseded this request"
    else:
        detail = "Invalid memory event ID" if episode else "Invalid core memory slot"
    getattr(memory, reserve).return_value = 7
    getattr(memory, reserve if phase == "reserve" else mutate).side_effect = error(detail)
    with TestClient(app) as client:
        response = client.request(method, f"/v1/pet/robot-01/{path}",
                                  json=body, headers={"Authorization": "operator"})
    assert response.status_code == status
    assert response.json() == {"detail": detail}
    conversation.invalidate_private_memory.assert_not_called()
    hub.discard_memory_tools.assert_not_called()
    hub.discard_heard.assert_not_called()
    attention.discard_heard.assert_not_called()
    if phase == "reserve":
        expected_reserve_args = (
            ("robot-01", "favorite_color", "red")
            if method == "PUT"
            else ("robot-01", "favorite_color")
            if method == "DELETE" and not episode
            else ("robot-01", "event_a", "corrected")
            if method == "PATCH"
            else ("robot-01", "event_a")
        )
        getattr(memory, reserve).assert_called_once_with(*expected_reserve_args)
        getattr(memory, mutate).assert_not_called()


@pytest.mark.parametrize("method,path,body,reserve,mutate,superseded", OPERATIONS)
@pytest.mark.parametrize("changed", [True, False])
def test_mutation_invalidation(route_app, method, path, body, reserve, mutate,
                               superseded, changed):
    app, memory, conversation, hub, attention = route_app
    getattr(memory, reserve).return_value = 7
    getattr(memory, mutate).return_value = changed
    with TestClient(app) as client:
        response = client.request(method, f"/v1/pet/robot-01/{path}",
                                  json=body, headers={"Authorization": "operator"})
    assert response.status_code == 200
    episode = path.startswith("memories")
    expected_payload = (
        {
            "robot_id": "robot-01",
            "slot": "favorite_color",
            "changed": changed,
            "operator_curated": True,
            "motor_authorized": False,
        }
        if method == "PUT"
        else {"robot_id": "robot-01", "slot": "favorite_color", "removed": changed}
        if method == "DELETE" and not episode
        else {
            "robot_id": "robot-01",
            "event_id": "event_a",
            "corrected": changed,
            "provenance_preserved": True,
            "local_only": True,
            "motor_authorized": False,
        }
        if method == "PATCH"
        else {
            "robot_id": "robot-01",
            "event_id": "event_a",
            "removed": changed,
            "local_only": True,
        }
    )
    assert response.json() == expected_payload
    expected_args = (
        ("robot-01", "favorite_color", "red")
        if method == "PUT"
        else ("robot-01", "favorite_color")
        if method == "DELETE" and not episode
        else ("robot-01", "event_a", "corrected")
        if method == "PATCH"
        else ("robot-01", "event_a")
    )
    getattr(memory, reserve).assert_called_once_with(*expected_args)
    getattr(memory, mutate).assert_called_once_with(*expected_args, mutation_generation=7)
    retract = episode and (changed or method == "DELETE")
    if changed or retract:
        conversation.invalidate_private_memory.assert_called_once_with("robot-01")
        hub.discard_memory_tools.assert_called_once_with("robot-01")
    else:
        conversation.invalidate_private_memory.assert_not_called()
        hub.discard_memory_tools.assert_not_called()
    if retract:
        hub.discard_heard.assert_called_once_with("robot-01", "event_a")
        attention.discard_heard.assert_called_once_with("robot-01", "event_a")
    else:
        hub.discard_heard.assert_not_called()
        attention.discard_heard.assert_not_called()


@pytest.mark.parametrize("method,path,body", [
    ("GET", "memories", None), ("GET", "core-memory", None),
    *(row[:3] for row in OPERATIONS),
])
def test_operator_dependency(route_app, method, path, body):
    app, memory, *_ = route_app
    with TestClient(app) as client:
        response = client.request(method, f"/v1/pet/robot-01/{path}", json=body)
    assert response.status_code == 403
    assert memory.mock_calls == []


def test_read_limits(route_app):
    app, memory, *_ = route_app
    memory.recent.return_value = []
    memory.core_facts.return_value = []
    with TestClient(app, headers={"Authorization": "operator"}) as client:
        assert client.get("/v1/pet/robot-01/memories?limit=0").status_code == 422
        assert client.get("/v1/pet/robot-01/memories?limit=51").status_code == 422
        assert client.get("/v1/pet/robot-01/memories").json() == {
            "robot_id": "robot-01", "records": [],
        }
        assert client.get("/v1/pet/robot-01/core-memory").json() == {
            "robot_id": "robot-01", "operator_curated_only": True, "core_facts": [],
        }
    memory.recent.assert_called_once_with("robot-01", limit=12)
    memory.core_facts.assert_called_once_with("robot-01", limit=24)


@pytest.mark.parametrize("path,reader", [("memories", "recent"), ("core-memory", "core_facts")])
@pytest.mark.parametrize("error", [sqlite3.OperationalError, OSError])
def test_operator_read_reports_unavailable(route_app, path, reader, error):
    app, memory, *_ = route_app
    read = getattr(memory, reader)
    read.side_effect = error("private backend /local/pet.db")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(f"/v1/pet/robot-01/{path}", headers={"Authorization": "operator"})
    assert response.status_code == 503
    assert response.json() == {"detail": "Local memory unavailable"}
    read.assert_called_once()


@pytest.mark.parametrize("method,path,body,reserve,mutate,superseded", OPERATIONS)
@pytest.mark.parametrize("phase", ["reserve", "mutate"])
@pytest.mark.parametrize("status", [409, 422])
@pytest.mark.parametrize("diagnostic", ["private backend /local/pet.db", "private\ud800"])
def test_mutation_backend_diagnostic_not_exposed(
    route_app, method, path, body, reserve, mutate, superseded, phase, status, diagnostic,
):
    app, memory, conversation, hub, attention = route_app
    error = superseded if status == 409 else ValueError
    getattr(memory, reserve).return_value = 7
    getattr(memory, reserve if phase == "reserve" else mutate).side_effect = error(diagnostic)
    with TestClient(app) as client:
        response = client.request(
            method, f"/v1/pet/robot-01/{path}",
            json=body, headers={"Authorization": "operator"},
        )
    assert response.status_code == status
    category = "episode" if path.startswith("memories") else "memory"
    expected = (
        f"A newer operator {category} mutation superseded this request"
        if status == 409 else "Invalid memory request"
    )
    assert response.json() == {"detail": expected}
    conversation.invalidate_private_memory.assert_not_called()
    hub.discard_heard.assert_not_called()
    attention.discard_heard.assert_not_called()


@pytest.mark.parametrize("query", [None, "silver key"])
@pytest.mark.parametrize("diagnostic", [
    "private backend /local/pet.db",
    "private\ud800",
    "Bounded memory question and limit required",
])
def test_voice_read_backend_diagnostic_not_exposed(query, diagnostic):
    memory = create_autospec(MemoryStore, instance=True)
    memory.recent.side_effect = memory.search.side_effect = ValueError(diagnostic)
    with pytest.raises(HTTPException) as caught:
        asyncio.run(_read_voice_records(memory, "robot-01", query, True))
    assert caught.value.status_code == 422
    expected = (
        diagnostic if diagnostic == "Bounded memory question and limit required"
        else "Invalid memory request"
    )
    assert caught.value.detail == expected
    caught.value.detail.encode("utf-8")


@pytest.mark.asyncio
async def test_memory_mutation_interleaving_keeps_other_robot_unblocked(route_app):
    app, memory, conversation, hub, _attention = route_app
    entered = threading.Event()
    release = threading.Event()
    memory.reserve_core_fact_mutation.side_effect = [11, 22]

    def set_core(robot_id: str, slot: str, value: str, *, mutation_generation: int | None = None):
        if robot_id == "robot-01":
            entered.set()
            assert release.wait(timeout=3)
        return True

    memory.set_core_fact.side_effect = set_core
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        first = asyncio.create_task(
            client.put(
                "/v1/pet/robot-01/core-memory/favorite_color",
                json={"value": "blue"},
                headers={"Authorization": "operator"},
            )
        )
        try:
            assert await asyncio.to_thread(entered.wait, 2)
            assert app.state._has_pending_memory_mutations("robot-01") is True
            assert app.state._has_pending_memory_mutations("robot-02") is False

            # A concurrent robot-02 mutation completes while robot-01 is blocked off-loop.
            second = await asyncio.wait_for(
                client.put(
                    "/v1/pet/robot-02/core-memory/favorite_color",
                    json={"value": "green"},
                    headers={"Authorization": "operator"},
                ),
                timeout=2,
            )
            assert second.status_code == 200
            assert second.json() == {
                "robot_id": "robot-02",
                "slot": "favorite_color",
                "changed": True,
                "operator_curated": True,
                "motor_authorized": False,
            }

            release.set()
            first_resp = await asyncio.wait_for(first, timeout=2)
            assert first_resp.status_code == 200
            assert first_resp.json() == {
                "robot_id": "robot-01",
                "slot": "favorite_color",
                "changed": True,
                "operator_curated": True,
                "motor_authorized": False,
            }
            assert app.state._has_pending_memory_mutations("robot-01") is False
            assert conversation.invalidate_private_memory.call_count == 2
            assert hub.discard_memory_tools.call_count == 2
        finally:
            release.set()
            if not first.done():
                await asyncio.gather(first, return_exceptions=True)
