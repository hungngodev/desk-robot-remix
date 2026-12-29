"""Actual operator entity mutations remain owned until native SQLite completion."""
import asyncio
import sqlite3
from contextlib import ExitStack, closing, contextmanager
from pathlib import Path
from threading import Event, local

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, load_settings
from test_phase7_virtual_sessions import _set_env_tokens


@pytest.fixture
def operator_settings(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    settings = load_settings(
        Path(__file__).resolve().parents[1] / "config/simulation.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_autostart_enabled": False,
            "pet_quiet_hours": None,
            "camera_enabled": False,
            "mic_enabled": False,
            "chat_backend": "simulated",
            "speaker_backend": "simulated",
        },
    )
    for robot in settings.robots:
        robot.motion_enabled = False
    return settings, {"Authorization": f"Bearer {token}"}


def _client(app, auth):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False),
        base_url="http://127.0.0.1", trust_env=False, headers=auth,
    )


def _observe_native_write(monkeypatch, memory, method, on_begin):
    """Observe the real native write lease without replacing its SQL/result."""
    active = local()
    returned, errors = [], []
    finished = Event()
    original_connect = memory._connect
    original = getattr(memory, method)

    @contextmanager
    def traced_connect(*args, **kwargs):
        with original_connect(*args, **kwargs) as db:
            robot_id = getattr(active, "robot", None)
            if robot_id is not None:
                db.set_trace_callback(
                    lambda stmt: on_begin(robot_id)
                    if stmt.strip().upper() == "BEGIN IMMEDIATE" else None
                )
            yield db

    def observe(robot_id, *args, **kwargs):
        active.robot = robot_id
        try:
            result = original(robot_id, *args, **kwargs)
            returned.append(result)
            return result
        except BaseException as exc:
            errors.append(type(exc).__name__)
            raise
        finally:
            active.robot = None
            finished.set()

    monkeypatch.setattr(memory, "_connect", traced_connect)
    monkeypatch.setattr(memory, method, observe)
    return finished, returned, errors


_ENTITIES = [
    pytest.param("projects", "update_project", "list_projects", "summary", {
        "summary": "Authorized project update A",
    }, id="project"),
    pytest.param("reminders", "create_standing_intent", "list_standing_intents", "message", {
        "trigger_kind": "sound", "trigger_query": "whistle",
        "message": "Authorized reminder A",
    }, id="reminder"),
    pytest.param("ideas", "save_idea", "list_active_ideas", "summary", {
        "summary": "Authorized idea A", "context_tags": ["work"],
    }, id="idea"),
]


def _retain_requests(memory, robot_id, *event_ids):
    for event_id in event_ids:
        assert memory.remember(
            robot_id, event_id, f"Synthetic operator request {event_id}",
            kind="heard_human", source_robot=robot_id, witnessed=True,
        )


@pytest.mark.parametrize("entity,method,list_method,text_field,body", _ENTITIES)
@pytest.mark.parametrize("detach", [False, True], ids=["healthy", "detached"])
async def test_entity_write_remains_owned_through_actual_runtime_close(
    operator_settings, monkeypatch, entity, method, list_method, text_field, body, detach,
):
    settings, auth = operator_settings
    app = create_app(settings)
    life = app.router.lifespan_context(app)
    await life.__aenter__()
    rt = app.state.runtime
    rid, peer = (robot.id for robot in settings.robots)
    path, peer_path = f"/v1/pet/{rid}/{entity}", f"/v1/pet/{peer}/{entity}"
    source, fresh_source = "entity-request-A", "entity-request-B"
    request = close = None
    closed = False
    false_confirmation = False
    pending_at_cancel = None

    async with _client(app, auth) as client:
        try:
            if entity == "projects":
                original = rt.memory.create_project(rid, "Desk experiment", "Original summary")
                rt.memory.create_project(peer, "Independent project", "Unrelated peer summary")
                request_path = path + "/" + original.id
                request_body = dict(body, expected_revision=original.revision)
                initial_rows = [original]
            else:
                _retain_requests(rt.memory, rid, source, fresh_source)
                request_path = path
                request_body = dict(body, source_event_id=source)
                initial_rows = []
                peer_body = dict(body, **{text_field: "Independent peer entity"})
                peer_entity = (
                    await client.post(peer_path, json=peer_body)
                ).raise_for_status().json()
                assert peer_entity["source_event_id"] is None

            before = (await client.get(path)).raise_for_status().json()[entity]
            peer_before = (await client.get(peer_path)).raise_for_status().json()[entity]
            assert len(before) == len(initial_rows) and len(peer_before) == 1
            entered = Event()
            native_done, returned, errors = _observe_native_write(
                monkeypatch, rt.memory, method, lambda _: entered.set(),
            )
            own_rows = getattr(rt.memory, list_method)
            with closing(sqlite3.connect(rt.memory.root / f"{rid}.sqlite3")) as writer:
                writer.execute("BEGIN IMMEDIATE")
                try:
                    request = asyncio.create_task(client.post(request_path, json=request_body))
                    # Real native BEGIN has entered SQLite under an external
                    # write lock. The worker has not committed or returned.
                    assert await asyncio.to_thread(entered.wait, 2)
                    assert not native_done.is_set() and not request.done()
                    assert list(own_rows(rid)) == initial_rows
                    if detach:
                        request.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await request
                        assert not native_done.is_set()
                        pending_at_cancel = app.state._has_pending_memory_mutations()
                        # Entity writes do not embargo unrelated private reads.
                        assert not app.state._has_pending_memory_mutations(rid)
                        close = asyncio.create_task(life.__aexit__(None, None, None))
                        done, _ = await asyncio.wait({close}, timeout=1.0)
                        false_confirmation = (
                            close in done and rt.process_shutdown_confirmed
                            and not native_done.is_set()
                        )
                        assert not native_done.is_set(), "Native timeout before explicit unlock"
                        assert list(own_rows(rid)) == initial_rows
                    writer.rollback()
                finally:
                    writer.rollback()
                assert await asyncio.to_thread(native_done.wait, 2)
            assert errors == [] and len(returned) == 1
            saved = returned[0]
            assert getattr(saved, text_field) == body[text_field]
            if entity == "projects":
                assert saved.revision == original.revision + 1
            else:
                assert saved.source_event_id == source
            if not detach:
                response = await request
                assert response.status_code == 200 and response.json()["id"] == saved.id
                close = asyncio.create_task(life.__aexit__(None, None, None))
            await asyncio.wait_for(close, 3)
            closed = True
            assert rt.process_shutdown_confirmed
            assert app.state.runtime_retiring_owner is None
            assert not app.state._has_pending_memory_mutations()
        finally:
            if request is not None:
                await asyncio.gather(request, return_exceptions=True)
            if not closed:
                if close is not None:
                    await asyncio.gather(close, return_exceptions=True)
                else:
                    await life.__aexit__(None, None, None)

        # A genuine same-app reboot must see exact committed row and preserve
        # native idempotence, source deletion and peer state.
        async with app.router.lifespan_context(app):
            new = app.state.runtime
            assert new is not rt
            rows = (await client.get(path)).raise_for_status().json()[entity]
            assert len(rows) == 1 and rows[0]["id"] == saved.id
            if entity == "projects":
                stale = await client.post(request_path, json={
                    "expected_revision": original.revision, "summary": "Stale A",
                })
                assert stale.status_code == 409
                newer = (await client.post(request_path, json={
                    "expected_revision": saved.revision, "summary": "Authorized project update B",
                })).raise_for_status().json()
                assert newer["revision"] == saved.revision + 1
                assert newer["summary"] == "Authorized project update B"
            else:
                assert rows[0]["source_event_id"] == source
                repeated = (await client.post(path, json=request_body)).raise_for_status().json()
                assert repeated["id"] == saved.id
                assert (await client.get(path)).raise_for_status().json()[entity] == rows
                forgotten = await client.post(
                    f"/v1/pet/{rid}/forget", json={"event_ids": [source]},
                )
                assert forgotten.status_code == 200
                assert new.memory.get_episode(rid, source) is not None
                assert (await client.get(path)).raise_for_status().json()[entity] == []
                replay = await client.post(path, json=request_body)
                assert replay.status_code == 422
                assert replay.json()["detail"] == "Source event was forgotten"
                fresh = (await client.post(path, json=dict(
                    body, source_event_id=fresh_source,
                ))).raise_for_status().json()
                assert fresh["id"] != saved.id and fresh["source_event_id"] == fresh_source
                assert (await client.get(path)).raise_for_status().json()[entity] == [fresh]
            assert (await client.get(peer_path)).raise_for_status().json()[entity] == peer_before
    if detach:
        assert not false_confirmation
        assert pending_at_cancel


@pytest.mark.parametrize("entity,method,list_method,text_field,body", _ENTITIES[1:])
@pytest.mark.parametrize("matching", [True, False], ids=["matching", "unrelated"])
async def test_forgotten_link_rejects_create_admitted_before_exact_forget_commit(
    operator_settings, monkeypatch, entity, method, list_method, text_field, body, matching,
):
    settings, auth = operator_settings
    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app, auth) as client:
        rt = app.state.runtime
        rid = settings.robots[0].id
        source, other_source = "entity-request-A", "entity-request-other"
        _retain_requests(rt.memory, rid, source, other_source)
        path = f"/v1/pet/{rid}/{entity}"
        entered, release = Event(), Event()

        def hold_begin(_):
            entered.set()
            release.wait(5)

        _observe_native_write(monkeypatch, rt.memory, method, hold_begin)
        request = asyncio.create_task(client.post(path, json=dict(body, source_event_id=source)))
        try:
            # Pause at the original SQLite trace before acquiring its write lease.
            assert await asyncio.to_thread(entered.wait, 2)
            assert not request.done()
            forgotten_id = source if matching else other_source
            forgotten = await asyncio.wait_for(client.post(
                f"/v1/pet/{rid}/forget", json={"event_ids": [forgotten_id]},
            ), 2)
            assert forgotten.status_code == 200
            assert rt.memory.get_episode(rid, forgotten_id) is not None
            assert not request.done()
        finally:
            release.set()
            response = await asyncio.wait_for(request, 3)
        rows = (await client.get(path)).raise_for_status().json()[entity]
        if matching:
            assert response.status_code == 422
            assert response.json()["detail"] == "Source event was forgotten"
            assert rows == []
        else:
            assert response.status_code == 200 and response.json()["source_event_id"] == source
            assert rows == [response.json()]


async def test_third_pet_entity_create_uses_existing_required_capacity(
    operator_settings, monkeypatch,
):
    settings, auth = operator_settings
    settings.robots.append(RobotConfig(
        id="robot-03", name="Independent third pet", token_env="DESK_ROBOT_HEAD_03_TOKEN",
        device_id="dev-03", head_url="http://127.0.0.1:8083", motion_enabled=False,
    ))
    app = create_app(settings)
    async with app.router.lifespan_context(app), _client(app, auth) as client:
        rt = app.state.runtime
        a, b, c = (robot.id for robot in settings.robots)
        entered = {rid: Event() for rid in (a, b)}
        _observe_native_write(monkeypatch, rt.memory, "set_habit", lambda rid: entered[rid].set())
        body = {"trigger_kind": "sound", "trigger_query": "whistle",
                "message": "Third pet authorized reminder", "source_event_id": "third-request"}
        _retain_requests(rt.memory, c, body["source_event_id"])
        requests = []
        with ExitStack() as stack:
            writers = [stack.enter_context(closing(sqlite3.connect(
                rt.memory.root / f"{rid}.sqlite3",
            ))) for rid in (a, b)]
            for writer in writers:
                writer.execute("BEGIN IMMEDIATE")
            try:
                for rid in (a, b):
                    requests.append(asyncio.create_task(client.post(
                        f"/v1/pet/{rid}/habits", json={
                            "key": "response_style", "value": f"Manual {rid}",
                        },
                    )))
                for rid in (a, b):
                    assert await asyncio.to_thread(entered[rid].wait, 2)
                assert all(not request.done() for request in requests)
                assert app.state._has_pending_memory_mutations()
                assert not app.state._has_pending_memory_mutations(c)
                # Distinct third database is unlocked; both existing required
                # workers are genuinely occupied at native BEGIN.
                first = await asyncio.wait_for(client.post(
                    f"/v1/pet/{c}/reminders", json=body,
                ), 1.0)
                assert all(not request.done() for request in requests)
                during = rt.memory.list_standing_intents(c)
            finally:
                for writer in writers:
                    writer.rollback()
                responses = await asyncio.gather(*requests)
            assert all(response.status_code == 200 for response in responses)
        await asyncio.sleep(0)
        assert not app.state._has_pending_memory_mutations()
        assert first.status_code == 503
        assert first.json()["detail"] == "Required memory lane busy; retry"
        assert not during
        fresh = (await client.post(f"/v1/pet/{c}/reminders", json=body)).raise_for_status().json()
        rows = (await client.get(f"/v1/pet/{c}/reminders")).raise_for_status().json()["reminders"]
        assert rows == [fresh]
        assert fresh["source_event_id"] == body["source_event_id"]
        assert all(not rt.memory.list_standing_intents(rid) for rid in (a, b))
        assert not app.state._has_pending_memory_mutations()
