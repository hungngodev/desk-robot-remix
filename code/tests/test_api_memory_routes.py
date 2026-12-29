"""Preserve operator memory route contracts across registrar decomposition."""

import asyncio
import sqlite3
import threading
from contextlib import closing
from types import SimpleNamespace
from unittest.mock import create_autospec

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.api_memory_mutations import create_memory_mutation_owner
from desk_robot.api_memory_routes import (
    CoreMemoryMutationSuperseded,
    EpisodeMemoryMutationSuperseded,
    _read_voice_records,
    register_memory_routes,
)
from desk_robot.attention import AttentionLedger
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.memory_worker import MemoryAdmissionController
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
    admission = MemoryAdmissionController()
    app.state.runtime = SimpleNamespace(
        memory=memory, conversation=conversation,
        multimodal=SimpleNamespace(hub=hub), attention=attention,
        memory_admission=admission,
    )
    settings = SimpleNamespace(
        robots=[SimpleNamespace(id="robot-01"), SimpleNamespace(id="robot-02")],
    )

    def operator(authorization: str = Header(default="")):
        if authorization != "operator":
            raise HTTPException(403, "Operator required")

    register_memory_routes(
        app, settings, operator=operator,
        apply_mutation=create_memory_mutation_owner(app, settings),
    )
    try:
        yield app, memory, conversation, hub, attention
    finally:
        admission.close()


@pytest.mark.asyncio
async def test_injected_runtime_without_required_owner_cannot_write_memory(
    settings, tokens, tmp_path, monkeypatch,
):
    # A missing required controller is only a deliberately injected test
    # runtime, not an alternate production storage owner.
    robot_ids = [robot.id for robot in settings.robots]
    robot_id = robot_ids[0]
    memory = MemoryStore(tmp_path / "no-owner-private", robot_ids)
    slot = "favorite_color"
    assert memory.set_core_fact(robot_id, slot, "original")
    reserve = memory.reserve_core_fact_mutation
    mutate = memory.set_core_fact
    calls, invalidations = [], []

    def observe_reserve(*args, **kwargs):
        calls.append("reserve")
        return reserve(*args, **kwargs)

    def observe_mutate(*args, **kwargs):
        calls.append("mutate")
        return mutate(*args, **kwargs)

    monkeypatch.setattr(memory, "reserve_core_fact_mutation", observe_reserve)
    monkeypatch.setattr(memory, "set_core_fact", observe_mutate)

    async def noop():
        pass

    runtime = SimpleNamespace(
        memory=memory, start=noop, close=noop,
        conversation=SimpleNamespace(invalidate_private_memory=invalidations.append),
    )
    app = create_app(settings, runtime=runtime)
    path = f"/v1/pet/{robot_id}/core-memory/{slot}"
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False),
        base_url="http://127.0.0.1", trust_env=False,
    ) as client:
        denied = await client.put(path, json={"value": "unauthorized"})
        assert denied.status_code == 401
        wrong_token = await client.put(path, headers={
            "Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"],
        }, json={"value": "unauthorized"})
        assert wrong_token.status_code == 403
        result = await client.put(path, headers=auth, json={"value": "new"})
        assert not app.state._has_pending_memory_mutations()
        assert result.status_code == 503, (result.status_code, calls)
        assert result.json() == {"detail": "Runtime unavailable"}
        assert calls == invalidations == []
        assert memory.core_facts(robot_id)[0].value == "original"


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


@pytest.mark.parametrize("method,path,body", [row[:3] for row in OPERATIONS])
@pytest.mark.parametrize("failure", ["locked", "notadb"])
def test_operator_mutation_reports_real_storage_unavailable(
    settings, tokens, method, path, body, failure,
):
    robot = settings.robots[0].id
    prefix = f"/v1/pet/{robot}"
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    with TestClient(create_app(settings), headers=auth, raise_server_exceptions=False) as client:
        runtime = client.app.state.runtime
        memory = runtime.memory
        assert memory.remember(
            robot, "event_a", "Original notebook description", source_robot=robot,
            kind="object", witnessed=True,
        )
        assert memory.set_core_fact(robot, "favorite_color", "blue")
        read_path = prefix + "/" + path.split("/", 1)[0]
        before = client.get(read_path).raise_for_status().json()
        database = memory.root / f"{robot}.sqlite3"
        if failure == "locked":
            # The actual mutation worker gets SQLite's real busy timeout.
            with closing(sqlite3.connect(database)) as lock:
                lock.execute("BEGIN IMMEDIATE")
                try:
                    rejected = client.request(method, f"{prefix}/{path}", json=body)
                finally:
                    lock.rollback()
        else:
            parked = database.with_suffix(".parked")
            database.rename(parked)
            try:
                database.touch(mode=0o600, exist_ok=False)
                contents = b"Not a SQLite database" * 1024
                database.write_bytes(contents)
                with pytest.raises(sqlite3.DatabaseError) as storage_error:
                    memory.recent(robot)
                assert storage_error.value.sqlite_errorcode == sqlite3.SQLITE_NOTADB
                rejected = client.request(method, f"{prefix}/{path}", json=body)
                assert database.read_bytes() == contents
            finally:
                parked.replace(database)

        assert not client.app.state._has_pending_memory_mutations(robot)
        assert client.get(read_path).raise_for_status().json() == before
        accepted = client.request(method, f"{prefix}/{path}", json=body)
        assert accepted.status_code == 200
        flag = {"PUT": "changed", "PATCH": "corrected", "DELETE": "removed"}[method]
        assert accepted.json()[flag] is True
        assert client.get(read_path).raise_for_status().json() != before
        assert rejected.status_code == 503
        assert rejected.json() == {"detail": "Local memory unavailable"}


@pytest.mark.parametrize("method,path,body,reserve", [row[:4] for row in OPERATIONS])
@pytest.mark.parametrize("after_reservation", [False, True])
def test_operator_mutation_reports_missing_database(
    settings, tokens, monkeypatch, method, path, body, reserve, after_reservation,
):
    robot = settings.robots[0].id
    prefix = f"/v1/pet/{robot}"
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    with TestClient(create_app(settings), headers=auth, raise_server_exceptions=False) as client:
        runtime = client.app.state.runtime
        assert isinstance(runtime.memory_admission, MemoryAdmissionController)
        memory = runtime.memory
        assert memory.remember(
            robot, "event_a", "Original notebook description", source_robot=robot,
            kind="object", witnessed=True,
        )
        assert memory.set_core_fact(robot, "favorite_color", "blue")
        read_path = prefix + "/" + path.split("/", 1)[0]
        before = client.get(read_path).json()
        database = memory.root / f"{robot}.sqlite3"
        parked = database.with_suffix(".parked")
        if after_reservation:
            original_reserve = getattr(memory, reserve)

            def reserve_then_park(*args, **kwargs):
                generation = original_reserve(*args, **kwargs)
                database.rename(parked)
                return generation

            monkeypatch.setattr(memory, reserve, reserve_then_park)
        else:
            database.rename(parked)
        try:
            rejected = client.request(method, f"{prefix}/{path}", json=body)
            assert rejected.status_code == 503
            assert rejected.json() == {"detail": "Local memory unavailable"}
            assert not database.exists()
            assert not client.app.state._has_pending_memory_mutations(robot)
        finally:
            if parked.exists():
                parked.rename(database)
            if after_reservation:
                monkeypatch.setattr(memory, reserve, original_reserve)
        assert client.get(read_path).json() == before

        accepted = client.request(method, f"{prefix}/{path}", json=body)
        assert accepted.status_code == 200
        flag = {"PUT": "changed", "PATCH": "corrected", "DELETE": "removed"}[method]
        assert accepted.json()[flag] is True
        after = client.get(read_path).json()
        if method == "DELETE":
            assert after.get("records", after.get("core_facts")) == []
        elif method == "PATCH":
            assert after["records"] == [
                {**before["records"][0], "summary": body["summary"], "operator_edited": True}
            ]
        else:
            assert after["core_facts"][0]["value"] == body["value"]


@pytest.mark.parametrize(("after_commit", "error", "status"), [
    (False, sqlite3.OperationalError, 503),
    (False, OSError, 503),
    (False, sqlite3.ProgrammingError, 500),
    (False, sqlite3.DatabaseError, 500),
    (False, RuntimeError, 500),
    (True, OSError, 500),
])
def test_operator_mutation_classifies_storage_errors_not_invalidator_errors(
    settings, tokens, monkeypatch, after_commit, error, status,
):
    robot = settings.robots[0].id
    path = f"/v1/pet/{robot}/memories"
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    with TestClient(create_app(settings), headers=auth, raise_server_exceptions=False) as client:
        runtime = client.app.state.runtime
        runtime.memory.remember(
            robot, "event_a", "Original notebook description", source_robot=robot,
            kind="object", witnessed=True,
        )

        def fail(*args, **kwargs):
            raise error("private backend /local/pet.db")

        if after_commit:
            monkeypatch.setattr(runtime.pet, "discard_camera_episode", fail)
        else:
            monkeypatch.setattr(runtime.memory, "reserve_episode_mutation", fail)
        response = client.patch(path + "/event_a", json={"summary": "Corrected text"})
        assert response.status_code == status
        if status == 503:
            assert response.json() == {"detail": "Local memory unavailable"}
        else:
            assert response.text == "Internal Server Error"
        assert not client.app.state._has_pending_memory_mutations(robot)
        record = client.get(path).json()["records"][0]
        assert record["summary"] == (
            "Corrected text" if after_commit else "Original notebook description"
        )
        assert record.get("operator_edited", False) is after_commit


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
@pytest.mark.parametrize(("error", "status"), [
    (sqlite3.OperationalError, 503), (OSError, 503),
    (sqlite3.DatabaseError, 500), (sqlite3.ProgrammingError, 500), (RuntimeError, 500),
])
def test_operator_read_classifies_known_storage_errors(route_app, path, reader, error, status):
    app, memory, *_ = route_app
    read = getattr(memory, reader)
    read.side_effect = error("private backend /local/pet.db")
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get(f"/v1/pet/robot-01/{path}", headers={"Authorization": "operator"})
    assert response.status_code == status
    if status == 503:
        assert response.json() == {"detail": "Local memory unavailable"}
    else:
        assert response.text == "Internal Server Error"
    read.assert_called_once()


@pytest.mark.parametrize("path", ["memories", "core-memory"])
def test_operator_read_reports_wrong_database_format(settings, tokens, path):
    robot = settings.robots[0].id
    url = f"/v1/pet/{robot}/{path}"
    auth = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    with TestClient(create_app(settings), headers=auth, raise_server_exceptions=False) as client:
        memory = client.app.state.runtime.memory
        assert memory.remember(
            robot, "event_a", "A green notebook", source_robot=robot,
            kind="object", witnessed=True,
        )
        assert memory.set_core_fact(robot, "favorite_color", "green")
        good = client.get(url)
        assert good.status_code == 200
        database = memory.root / f"{robot}.sqlite3"
        parked = database.with_suffix(".parked")
        database.rename(parked)
        try:
            missing = client.get(url)
            assert missing.status_code == 503
            assert missing.json() == {"detail": "Local memory unavailable"}
            database.touch(mode=0o600, exist_ok=False)
            contents = b"Not a SQLite database" * 1024
            database.write_bytes(contents)
            # Use a real SQLite diagnostic, not an exception with a fabricated code.
            with pytest.raises(sqlite3.DatabaseError) as failure:
                memory.recent(robot)
            assert failure.value.sqlite_errorcode == sqlite3.SQLITE_NOTADB
            unreadable = client.get(url)
            assert unreadable.status_code == 503
            assert unreadable.json() == {"detail": "Local memory unavailable"}
            assert database.read_bytes() == contents
        finally:
            parked.replace(database)
        restored = client.get(url)
        assert restored.status_code == 200
        assert restored.json() == good.json()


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
