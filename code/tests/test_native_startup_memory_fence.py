"""Native startup must reject private memories invalidated during SQLite reads."""
from __future__ import annotations

import asyncio
import threading
from types import SimpleNamespace

import pytest
from desk_robot.api_memory_mutations import create_memory_mutation_owner
from desk_robot.api_native_omni_routes import register_native_omni_routes
from fastapi import FastAPI, HTTPException
from fastapi.routing import APIRoute


@pytest.mark.parametrize(
    "changed_pet", [
        "self_delete", "self_edit", "other_pet", "bool_alias",
        "owner_restart", "revision_map_restart",
    ],
)
async def test_paused_native_startup_read_is_revision_fenced(settings, changed_pet):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True
    robot, peer = settings.robots[0].id, settings.robots[1].id
    generations = {robot: 1 if changed_pet == "bool_alias" else 3, peer: 8}
    entered, release = threading.Event(), threading.Event()

    class Memory:
        def core_facts(self, robot_id, *, limit):
            assert robot_id == robot and limit == 6
            entered.set()
            assert release.wait(1.5)
            return []

        def recent(self, robot_id, *, limit, own_only=False):
            assert robot_id == robot and limit == 6
            return []

    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        memory=Memory(),
        conversation=SimpleNamespace(_private_memory_generation=generations),
    )
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _: {},
    )
    endpoint = next(
        route.endpoint for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == "/v1/pet/{robot_id}/omni-context"
    )
    task = asyncio.create_task(endpoint(robot))
    try:
        assert await asyncio.to_thread(entered.wait, 1.0)
        if changed_pet == "bool_alias":
            generations[robot] = True
        elif changed_pet == "owner_restart":
            app.state.runtime.conversation = SimpleNamespace(
                _private_memory_generation=generations,
            )
        elif changed_pet == "revision_map_restart":
            app.state.runtime.conversation._private_memory_generation = dict(generations)
        else:
            generations[peer if changed_pet == "other_pet" else robot] += 1
    finally:
        release.set()
    if changed_pet == "other_pet":
        result = await task
        assert result["untrusted_historical_evidence"] == {
            "core": "", "recent": "",
        }
        assert result["private_memory_generation"] == generations[robot]
    else:
        with pytest.raises(HTTPException) as exc:
            await task
        assert exc.value.status_code == 409
        assert "Private memory changed" in exc.value.detail


async def test_missing_native_memory_generation_owner_fails_closed(settings):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True

    class Memory:
        def core_facts(self, *args, **kwargs):
            raise AssertionError("Missing revision owner must prevent reads")

        def recent(self, *args, **kwargs):
            raise AssertionError("Missing revision owner must prevent reads")

    app = FastAPI()
    app.state.runtime = SimpleNamespace(memory=Memory())
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _: {},
    )
    endpoint = next(
        route.endpoint for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == "/v1/pet/{robot_id}/omni-context"
    )
    with pytest.raises(HTTPException) as exc:
        await endpoint(settings.robots[0].id)
    assert exc.value.status_code == 409


@pytest.mark.parametrize("revisions", [
    {},
    {"robot-02": 0},
    {"robot-01": True},
    {"robot-01": -1},
])
async def test_native_startup_requires_exact_pet_integer_revision_owner(
    settings, revisions,
):
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True

    class NeverRead:
        def core_facts(self, *args, **kwargs):
            raise AssertionError("No private SQLite read without owned revision")

        def recent(self, *args, **kwargs):
            raise AssertionError("No private SQLite read without owned revision")

    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        memory=NeverRead(),
        conversation=SimpleNamespace(_private_memory_generation=revisions),
    )
    register_native_omni_routes(
        app, settings, authorize=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
        coordinator=lambda: SimpleNamespace(robot=settings.robot),
        native_pet_speech_policy=lambda _: {},
    )
    endpoint = next(
        route.endpoint for route in app.routes
        if isinstance(route, APIRoute)
        and route.path == "/v1/pet/{robot_id}/omni-context"
    )
    with pytest.raises(HTTPException) as exc:
        await endpoint(settings.robots[0].id)
    assert exc.value.status_code == 409
    assert "revision unavailable" in exc.value.detail



def test_native_historical_context_applies_sharing_scope_before_limit(settings, tokens):
    from desk_robot.api import create_app
    from desk_robot.memory import MemoryStore
    from fastapi.testclient import TestClient

    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = True
    robot, peer = settings.robots[0].id, settings.robots[1].id
    memory = MemoryStore(settings.memory_dir, [robot, peer])
    assert memory.remember(
        robot, "own_key", "Own silver key observation", kind="key",
        source_robot=robot, witnessed=True, observed_at=100.0,
    )
    for i in range(6):
        assert memory.remember(
            robot, f"peer_key_{i}", f"Secret silver key story {i}", kind="key",
            source_robot=peer, witnessed=False, observed_at=200.0 + i,
        )

    async def noop():
        pass

    runtime = SimpleNamespace(
        memory=memory,
        coordinator=SimpleNamespace(robot=settings.robot),
        conversation=SimpleNamespace(_private_memory_generation={robot: 0}),
        start=noop,
        close=noop,
    )
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    route = f"/v1/pet/{robot}/omni-context"
    with TestClient(create_app(settings, runtime=runtime), headers=tool) as client:
        allowed = client.get(route)
        assert allowed.status_code == 200
        recent = allowed.json()["untrusted_historical_evidence"]["recent"]
        assert "Secret silver key story" in recent
        assert "Own silver key observation" not in recent

        settings.fleet_text_sharing_enabled = False
        denied = client.get(route)
        assert denied.status_code == 200
        recent = denied.json()["untrusted_historical_evidence"]["recent"]
        assert "Secret silver key story" not in recent
        assert "Own silver key observation" in recent

        policy = client.get(route, headers={"X-Desk-Robot-Omni-Context": "policy-only"})
        assert policy.status_code == 200
        assert policy.json()["untrusted_historical_evidence"] == {"core": "", "recent": ""}
