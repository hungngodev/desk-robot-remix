"""Deterministic integration & unit tests for Wave D memory, planner & async tools.

Covers RFCs #212, #213, #216, #217, #221, and #230 with asyncio barriers and SQLite stores.
No real hardware, external LLMs, or network calls.
"""
from __future__ import annotations

import asyncio
import gc
import hashlib
import hmac
import json
import threading
import time
import weakref
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.api_memory_mutations import create_memory_mutation_owner
from desk_robot.api_memory_routes import (
    register_memory_routes,
    register_voice_context_route,
)
from desk_robot.api_readonly_planner import register_readonly_planner_routes
from desk_robot.async_tool_scheduler import (
    AsyncToolLease,
    AsyncToolScheduler,
    ProgressAckPolicy,
    validate_readonly_observation_plan,
)
from desk_robot.config import secret
from desk_robot.memory import MemoryStore
from desk_robot.memory_worker import (
    DIRECTED_TERMINAL_SOURCE,
    MemoryAdmissionController,
    MemoryWriteBackpressure,
)
from desk_robot.runtime import Runtime
from fastapi import FastAPI
from fastapi.testclient import TestClient


@pytest.mark.asyncio
async def test_async_tool_scheduler_delivery_dedup_exit_and_progress():
    """#212: lifecycle states, dedup, SILENT/WHEN_IDLE/INTERRUPT, P0 preemption, ack policy."""
    clock = [100.0]
    scheduler = AsyncToolScheduler(max_per_robot=2, max_fleet=4, clock=lambda: clock[0])
    policy = ProgressAckPolicy(ack_delay_s=0.85, progress_delay_s=5.0, max_progress_updates=1)

    entered = asyncio.Event()
    release_cleanup = asyncio.Event()

    async def slow_look():
        entered.set()
        try:
            await asyncio.sleep(10.0)
        finally:
            await release_cleanup.wait()

    lease = AsyncToolLease(
        tool_call_id="call-1",
        route="look",
        robot_id="robot-01",
        connection_id="conn-a",
        turn_gen=4,
        consent_epoch=2,
        delivery_policy="WHEN_IDLE",
        created_at=100.0,
        deadline_at=112.0,
    )
    assert scheduler.admit(lease, slow_look, request_signature="sig-look", now=100.0) == "call-1"
    await entered.wait()

    # Duplicate signature in SAME turn deduplicates to existing call-1 without consuming a slot.
    dup_lease = AsyncToolLease(
        tool_call_id="call-dup",
        route="look",
        robot_id="robot-01",
        connection_id="conn-a",
        turn_gen=4,
        consent_epoch=2,
        delivery_policy="WHEN_IDLE",
        created_at=100.1,
        deadline_at=112.0,
    )
    assert scheduler.admit(
        dup_lease, lambda: asyncio.sleep(0), request_signature="sig-look", now=100.1
    ) == "call-1"

    # Ack policy suppresses during human speaking, quiet, or before ack_delay_s.
    assert policy.should_emit_ack(
        now=100.5, lease=lease, human_speaking=False, quiet=False,
        consent_valid=True, completed=False, already_acked=False,
    ) is False
    assert policy.should_emit_ack(
        now=100.9, lease=lease, human_speaking=True, quiet=False,
        consent_valid=True, completed=False, already_acked=False,
    ) is False
    assert policy.should_emit_ack(
        now=100.9, lease=lease, human_speaking=False, quiet=False,
        consent_valid=True, completed=False, already_acked=False,
    ) is True
    assert policy.should_emit_progress(
        now=105.5, lease=lease, stage_changed=True, updates_sent=0,
        human_speaking=False, quiet=False, consent_valid=True, completed=False,
    ) is True
    assert policy.should_emit_progress(
        now=106.0, lease=lease, stage_changed=True, updates_sent=1,
        human_speaking=False, quiet=False, consent_valid=True, completed=False,
    ) is False
    hb = policy.heartbeat(lease, "inferring", now=106.0)
    assert hb["deadline_at"] == 112.0

    # Cancelling does NOT pretend exit until coroutine actually exits finally.
    assert scheduler.cancel_turn("robot-01", older_than_or_equal_turn=4) == ["call-1"]
    assert await scheduler.await_retired("call-1", timeout=0.02) is False
    release_cleanup.set()
    assert await scheduler.await_retired("call-1", timeout=1.0) is True
    assert scheduler.state("call-1") == "cancelled"

    # Fast succeeding tool under SILENT vs INTERRUPT delivery policy & P0/VAD fences.
    silent_lease = AsyncToolLease(
        tool_call_id="call-silent",
        route="status",
        robot_id="robot-01",
        connection_id="conn-a",
        turn_gen=5,
        consent_epoch=2,
        delivery_policy="SILENT",
        created_at=101.0,
        deadline_at=112.0,
    )

    async def fast_ok():
        return {"ok": True}

    scheduler.admit(silent_lease, fast_ok, now=101.0)
    assert await scheduler.await_retired("call-silent", timeout=1.0) is True
    assert scheduler.can_publish_context(
        "call-silent", now=101.1, current_turn_gen=5,
        current_connection_id="conn-a", current_consent_epoch=2,
    ) is True
    assert scheduler.can_speak_result(
        "call-silent", now=101.1, current_turn_gen=5,
        current_connection_id="conn-a", current_consent_epoch=2,
        human_speaking=False, floor_idle=True, safety_stop_active=False,
    ) is False

    intr_lease = AsyncToolLease(
        tool_call_id="call-intr",
        route="status",
        robot_id="robot-01",
        connection_id="conn-a",
        turn_gen=5,
        consent_epoch=2,
        delivery_policy="INTERRUPT",
        created_at=101.0,
        deadline_at=112.0,
    )
    scheduler.admit(intr_lease, fast_ok, request_signature="sig-intr", now=101.0)
    assert await scheduler.await_retired("call-intr", timeout=1.0) is True
    # INTERRUPT can speak even while robot floor is busy, but NEVER over P0 or human VAD.
    assert scheduler.can_speak_result(
        "call-intr", now=101.2, current_turn_gen=5,
        current_connection_id="conn-a", current_consent_epoch=2,
        human_speaking=False, floor_idle=False, safety_stop_active=False,
    ) is True
    assert scheduler.can_speak_result(
        "call-intr", now=101.2, current_turn_gen=5,
        current_connection_id="conn-a", current_consent_epoch=2,
        human_speaking=True, floor_idle=False, safety_stop_active=False,
    ) is False
    assert scheduler.can_speak_result(
        "call-intr", now=101.2, current_turn_gen=5,
        current_connection_id="conn-a", current_consent_epoch=2,
        human_speaking=False, floor_idle=False, safety_stop_active=True,
    ) is False


@pytest.mark.parametrize(("route", "collision"), [
    ("linked", "none"), ("episode", "none"),
    ("linked", "same_value"), ("episode", "same_value"),
    ("linked", "different_value"), ("episode", "different_value"),
    ("linked_batch", "same_value"),
])
async def test_forgetting_feedback_retires_only_its_semantic_support(
    settings, tokens, route, collision,
):
    settings.pet_autostart_enabled = False
    robot = settings.robots[0].id
    prefix = "Feedback-Key-ABCDEFGHIJK"
    first = prefix + "-A"
    second = (
        "separate-feedback" if collision == "none"
        else prefix.lower().replace("-", "_") + "-B"
    )
    values = {first: "Helpful", second: "Helpful" if collision == "same_value" else "Not helpful"}

    def key(event_id):
        return "feedback_" + event_id[:24].lower().replace("-", "_")

    first_key, second_key = key(first), key(second)
    assert (first_key == second_key) is (collision != "none")
    removed_first = second if collision == "different_value" else first
    auth = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    pet_path = f"/v1/pet/{robot}"
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        memory = app.state.runtime.memory

        def feedback_facts():
            return {row.fact_key: (row.value, row.observation_count)
                    for row in memory.active_semantic_facts(robot, predicate="operator_feedback")}

        async def feedback(event_id):
            response = await client.post(f"{pet_path}/feedback", headers=auth, json={
                "event_id": event_id, "feedback": values[event_id],
            })
            assert response.status_code == 200
            return response.json()["updated"]

        async def forget(*event_ids):
            previous = {event_id: memory.get_episode(robot, event_id) for event_id in event_ids}
            assert all(previous.values())
            if route != "episode":
                response = await client.post(f"{pet_path}/forget", headers=auth,
                                             json={"event_ids": list(event_ids)})
            else:
                (event_id,) = event_ids
                response = await client.delete(f"{pet_path}/memories/{event_id}", headers=auth)
                assert response.json()["removed"]
            assert response.status_code == 200
            for event_id in previous:
                assert memory.get_episode(robot, event_id) == (
                    previous[event_id] if route != "episode" else None
                )
                assert await feedback(event_id) == 0
                # A retained witnessed episode cannot renew forgotten feedback
                # through an ordinary deferred consolidation.
                assert memory.consolidate_semantic_fact(
                    robot, fact_key="forgotten.feedback.retry", predicate="operator_feedback",
                    value=values[event_id], source_event_ids=[event_id], confidence=.9,
                    consent_epoch=0, verified_at=time.time(),
                ) is None

        for event_id in values:
            memory.remember(
                robot, event_id=event_id, source_robot=robot, witnessed=True,
                kind="user_statement", summary="The keys are on the desk",
                observed_at=time.time(), confidence=.9,
            )
            memory.record_outcome(
                robot, event_id=event_id, cue="directed", chosen_action="speak",
                outcome="spoken_confirmed",
            )
            assert await feedback(event_id) == 1
        initial = {first_key: ("Helpful", 2 if collision == "same_value" else 1)}
        if collision == "different_value":
            # A shared normalized prefix cannot erase a distinct opinion.
            second_key, = feedback_facts().keys() - {first_key}
        if collision != "same_value":
            initial[second_key] = ("Not helpful", 1)
        assert feedback_facts() == initial
        ordinary = memory.consolidate_semantic_fact(
            robot, fact_key="keys.location", predicate="location", value="desk",
            source_event_ids=[removed_first], confidence=.9, consent_epoch=0,
            verified_at=time.time(),
        )
        assert ordinary is not None
        assert memory.set_core_fact(robot, "favorite_color", "blue")
        core = memory.core_facts(robot)

        if route == "linked_batch":
            await forget(first, second, first)
        else:
            await forget(removed_first)
            expected = (
                {second_key: ("Not helpful", 1)} if collision == "none"
                else {first_key: ("Helpful", 1)}
            )
            assert feedback_facts() == expected
            await forget(first if removed_first == second else second)
        assert feedback_facts() == {}
        assert memory.active_semantic_facts(robot, predicate="location") == (
            [ordinary] if route != "episode" else []
        )
        assert memory.core_facts(robot) == core


@pytest.mark.parametrize("seal", [False, True])
@pytest.mark.parametrize("route", ["keep", "linked", "episode"])
async def test_deferred_feedback_consolidation_rechecks_source_admission(
    settings, tokens, monkeypatch, seal, route,
):
    from desk_robot import api_pet_routes
    from desk_robot import memory as memory_module

    monkeypatch.setattr(memory_module, "_MAX_DELETED_EPISODE_IDS", 2 if seal else 100)
    settings.pet_autostart_enabled = False
    robot = settings.robots[0].id
    target = "feedback-in-flight"
    old = ("older-one", "older-two")
    independent = "retained-ordinary-observation"
    auth = {"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"}
    pet_path = f"/v1/pet/{robot}"
    app = create_app(settings)
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        memory = app.state.runtime.memory
        for event_id in (target, independent, *old):
            assert memory.remember(
                robot, event_id=event_id, source_robot=robot, witnessed=True,
                kind="user_statement", summary="A witnessed observation",
                observed_at=time.time(), confidence=.9,
            )
        selected = memory.record_outcome(
            robot, event_id=target, cue="directed", chosen_action="speak",
            outcome="spoken_confirmed",
        )
        entered, release = threading.Event(), threading.Event()
        original = api_pet_routes.record_feedback_fact

        def defer_fact(*args, **kwargs):
            entered.set()
            assert release.wait(10), "deferred feedback was not released"
            return original(*args, **kwargs)

        monkeypatch.setattr(api_pet_routes, "record_feedback_fact", defer_fact)
        pending = asyncio.create_task(client.post(f"{pet_path}/feedback", headers=auth, json={
            "event_id": target, "outcome_id": selected.id, "feedback": "Helpful",
        }))
        try:
            assert await asyncio.to_thread(entered.wait, 5)
            # The authorized annotation really committed before the writer paused.
            assert memory.get_outcome(robot, selected.id).feedback == "Helpful"
            assert memory.active_semantic_facts(robot, predicate="operator_feedback") == []
            for old_event in old:
                response = await client.delete(f"{pet_path}/memories/{old_event}", headers=auth)
                assert response.status_code == 200 and response.json()["removed"]
            with memory._connect(robot) as db:
                assert db.execute("SELECT writes_sealed FROM deletion_fence_guard").fetchone() == (
                    int(seal),
                )
            if route == "linked":
                response = await client.post(f"{pet_path}/forget", headers=auth,
                                             json={"event_ids": [target]})
                assert response.status_code == 200
            elif route == "episode":
                response = await client.delete(f"{pet_path}/memories/{target}", headers=auth)
                assert response.status_code == 200 and response.json()["removed"]
            assert (memory.get_episode(robot, target) is not None) is (route != "episode")

            # The seal must not disable independently sourced ordinary facts or
            # operator-curated memory edits.
            ordinary = memory.consolidate_semantic_fact(
                robot, fact_key="retained.location", predicate="location", value="desk",
                source_event_ids=[independent], confidence=.9, consent_epoch=0,
                verified_at=time.time(),
            )
            assert ordinary is not None
            assert memory.set_core_fact(robot, "favorite_color", "blue")
            core = memory.core_facts(robot)
        finally:
            release.set()
            completed = await asyncio.wait_for(pending, timeout=5)
        assert completed.status_code == 200 and completed.json()["updated"] == 1
        current = memory.active_semantic_facts(robot, predicate="operator_feedback")
        assert [(fact.value, fact.observation_count) for fact in current] == (
            [("Helpful", 1)] if not seal and route == "keep" else []
        )
        assert memory.active_semantic_facts(robot, predicate="location") == [ordinary]
        assert memory.core_facts(robot) == core


def test_semantic_consolidation_triggers_and_curated_slot_lookup(tmp_path):
    """#213: provenance-scoped consolidation, invalidation, and older curated facts."""
    store = MemoryStore(tmp_path / "mem", ["robot-01", "robot-02"])
    store.remember(
        "robot-01",
        event_id="ev_seen_1",
        source_robot="robot-01",
        witnessed=True,
        kind="visual_observation",
        summary="Saw blue keys on wooden desk",
        observed_at=100.0,
        confidence=0.9,
    )
    store.remember(
        "robot-01",
        event_id="ev_seen_2",
        source_robot="robot-01",
        witnessed=True,
        kind="visual_observation",
        summary="Confirmed blue keys still on wooden desk",
        observed_at=200.0,
        confidence=0.95,
    )
    store.remember(
        "robot-01",
        event_id="ev_dream_1",
        source_robot="robot-01",
        witnessed=True,
        kind="fictional_dream",
        summary="Dreamt keys flew away",
        observed_at=300.0,
        confidence=0.8,
    )

    # Dreams / peer rumors never promote to derived semantic facts.
    assert store.consolidate_semantic_fact(
        "robot-01",
        fact_key="keys.dream_loc",
        predicate="location",
        value="cloud",
        source_event_ids=["ev_dream_1"],
        confidence=0.9,
        consent_epoch=1,
        verified_at=300.0,
    ) is None

    # Replaying the exact same event_id does not inflate observation_count.
    fact1 = store.consolidate_semantic_fact(
        "robot-01",
        fact_key="keys.location",
        predicate="object_location",
        value="wooden desk",
        source_event_ids=["ev_seen_1", "ev_seen_1"],
        confidence=0.9,
        consent_epoch=1,
        verified_at=100.0,
    )
    assert fact1 is not None and fact1.observation_count == 1
    assert store.core_facts("robot-01") == []  # CoreFact stays operator-only
    assert store.active_semantic_facts("robot-02") == []  # Per-robot isolated

    # Distinct second firsthand observation reinforces count to 2.
    fact2 = store.consolidate_semantic_fact(
        "robot-01",
        fact_key="keys.location",
        predicate="object_location",
        value="wooden desk",
        source_event_ids=["ev_seen_2"],
        confidence=0.95,
        consent_epoch=1,
        verified_at=200.0,
    )
    assert fact2 is not None and fact2.observation_count == 2

    # SQLite AFTER UPDATE OF summary trigger invalidates single-source derived facts on correction.
    store.consolidate_semantic_fact(
        "robot-01",
        fact_key="temp.fact",
        predicate="note",
        value="red mug",
        source_event_ids=["ev_seen_2"],
        confidence=0.8,
        consent_epoch=1,
        verified_at=210.0,
    )
    gen_ep = store.reserve_episode_mutation("robot-01", "ev_seen_2")
    store.correct_episode(
        "robot-01", "ev_seen_2", "Corrected: green mug on desk", mutation_generation=gen_ep
    )
    assert [f.fact_key for f in store.active_semantic_facts("robot-01")] == ["keys.location"]

    # SQLite AFTER DELETE trigger invalidates remaining source cleanly even across reopen.
    gen_del = store.reserve_episode_mutation("robot-01", "ev_seen_1")
    store.forget_episode("robot-01", "ev_seen_1", mutation_generation=gen_del)
    reopened = MemoryStore(tmp_path / "mem", ["robot-01", "robot-02"])
    assert reopened.active_semantic_facts("robot-01") == []

    # Older curated CoreFact slot (>8 newest) found by topical voice-context query.
    for idx in range(12):
        slot_name = f"slot_{idx:02d}"
        val = "silver chamomile tea" if idx == 0 else f"generic item {idx}"
        gen_c = reopened.reserve_core_fact_mutation("robot-01", slot_name)
        reopened.set_core_fact("robot-01", slot_name, val, mutation_generation=gen_c)

    app = FastAPI()
    runtime = SimpleNamespace(
        memory=reopened,
        conversation=SimpleNamespace(_private_memory_generation={"robot-01": 1}),
        multimodal=SimpleNamespace(hub=SimpleNamespace(
            recent_events=lambda *_a: [],
            recent_tool_context=lambda *_a: [],
            interaction_timeline=lambda *_a, **_kw: [],
        )),
    )
    app.state.runtime = runtime
    settings = SimpleNamespace(
        robots=[SimpleNamespace(id="robot-01")],
        voice_memory_tools_enabled=True,
        voice_memory_consent_generation=1,
        fleet_text_sharing_enabled=False,
        fleet_sharing_consent_generation=1,
        voice_vision_tools_enabled=False,
        camera_consent_generation=0,
        camera_consent_started_at=0.0,
        room_station_context_enabled=False,
        room_station_consent_generation=0,
    )
    register_voice_context_route(
        app,
        settings,
        authorize=lambda: None,
        requested_tool_context=lambda *_a: None,
        remember_tool_context=lambda *_a: None,
        current_tool_context=lambda *_a: None,
    )
    client = TestClient(app)
    resp = client.get("/v1/pet/robot-01/voice-context", params={"query": "silver chamomile"})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["core_facts"]) == 8
    assert body["selected_core_fact"] == {"slot": "slot_00", "value": "silver chamomile tea"}


@pytest.mark.asyncio
async def test_look_route_signed_turn_supersession_barrier(settings, monkeypatch):
    """#216: normal POST /v1/pet/{robot_id}/look enforces signed source-turn barrier."""
    monkeypatch.setenv(settings.coordinator_token_env, "op-" + "a" * 32)
    monkeypatch.setenv(settings.tools_token_env, "tl-" + "b" * 32)
    monkeypatch.setenv(settings.speech_bridge_token_env, "br-" + "c" * 32)
    for r in settings.robots:
        monkeypatch.setenv(r.token_env, "rb-" + "d" * 32)
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = True
    robot_id = settings.robots[0].id
    device_id = settings.robots[0].device_id or "mac-01"
    settings.robots[0].device_id = device_id

    app = create_app(settings)
    entered_look = asyncio.Event()
    release_look = asyncio.Event()
    look_calls: list[str] = []

    class FakeVisual:
        def __init__(self) -> None:
            self._turn_epoch = {robot_id: 1}
            self.hub = SimpleNamespace()

        async def look(
            self, rid: str, question: str, *,
            turn_is_current=None, voice_turn_generation=None,
        ):
            look_calls.append(question)
            entered_look.set()
            await release_look.wait()
            if turn_is_current is not None and not turn_is_current():
                raise RuntimeError("Visual question superseded by source voice turn")
            return {"robot_id": rid, "answer": "a blue mug"}

    visual = FakeVisual()
    app.state.runtime = SimpleNamespace(
        coordinator=SimpleNamespace(robot=lambda rid: rid),
        multimodal=visual,
        _voice_turn_generations={robot_id: 5},
        voice_events=SimpleNamespace(
            monitor_ready=True, _event_generation=1,
            bridge_session_id="fixture-bridge-session",
        ),
        pet=SimpleNamespace(voice_monitor_ready=True),
    )
    tool_token = secret(settings.tools_token_env)
    app.state.operator_token = secret(settings.coordinator_token_env)
    app.state.tool_token = tool_token
    signing_token = secret(settings.speech_bridge_token_env)

    def _signed_headers(
        generation: int, receipt_hex: str, json_body: dict,
    ) -> dict[str, str]:
        from desk_robot.realtime_omni_protocol import tool_receipt_message

        issued_us = time.monotonic_ns() // 1000
        body_bytes = json.dumps(
            json_body, separators=(",", ":"), ensure_ascii=False,
        ).encode("utf-8")
        body_sha256 = hashlib.sha256(body_bytes).hexdigest()
        sig = hmac.new(
            signing_token.encode("utf-8"),
            tool_receipt_message(
                robot_id, device_id, "fixture-bridge-session", generation, "POST",
                f"/v1/pet/{robot_id}/look", "", body_sha256, issued_us, receipt_hex,
            ),
            hashlib.sha256,
        ).hexdigest()
        return {
            "Authorization": f"Bearer {tool_token}",
            "Content-Type": "application/json",
            "x-desk-robot-tool-receipt": "1",
            "x-desk-robot-tool-receipt-id": receipt_hex,
            "x-desk-robot-tool-receipt-at-us": str(issued_us),
            "x-desk-robot-tool-receipt-device": device_id,
            "x-desk-robot-bridge-session": "fixture-bridge-session",
            "x-desk-robot-tool-receipt-generation": str(generation),
            "x-desk-robot-tool-receipt-signature": sig,
        }

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        # Stale generation (4 != 5) is rejected BEFORE visual.look is called.
        stale_body = {"question": "what do you see"}
        stale_raw = json.dumps(stale_body, separators=(",", ":"), ensure_ascii=False).encode()
        stale = await client.post(
            f"/v1/pet/{robot_id}/look",
            headers=_signed_headers(4, "1" * 32, stale_body),
            content=stale_raw,
        )
        assert stale.status_code == 409
        assert look_calls == []

        # Current generation enters visual.look, pauses while source generation advances,
        # and rejects publication with 409 even though local Mac _turn_epoch did not move.
        body2 = {"question": "what is on the desk"}
        raw2 = json.dumps(body2, separators=(",", ":"), ensure_ascii=False).encode()
        req_task = asyncio.create_task(
            client.post(
                f"/v1/pet/{robot_id}/look",
                headers=_signed_headers(5, "2" * 32, body2),
                content=raw2,
            )
        )
        await entered_look.wait()
        app.state.runtime._voice_turn_generations[robot_id] = 6
        release_look.set()
        res = await req_task
        assert res.status_code == 409

        # Fresh turn succeeds.
        body3 = {"question": "what is on the desk now"}
        raw3 = json.dumps(body3, separators=(",", ":"), ensure_ascii=False).encode()
        res_ok = await client.post(
            f"/v1/pet/{robot_id}/look",
            headers=_signed_headers(6, "3" * 32, body3),
            content=raw3,
        )
        assert res_ok.status_code == 200
        assert res_ok.json()["answer"] == "a blue mug"

        # Tampered body fails closed with 409.
        tampered = await client.post(
            f"/v1/pet/{robot_id}/look",
            headers=_signed_headers(6, "4" * 32, body3),
            content=json.dumps(
                {"question": "tampered question"}, separators=(",", ":"),
            ).encode(),
        )
        assert tampered.status_code == 409


@pytest.mark.asyncio
async def test_memory_commit_invalidation_barrier_and_agm_belief_revision(tmp_path):
    """#217: voice-context blocked during SQLite-commit-to-invalidate gap + AGM contraction."""
    store = MemoryStore(tmp_path / "mem2", ["robot-01"])
    committed_barrier = threading.Event()
    allow_return = threading.Event()
    orig_set_core = store.set_core_fact

    def blocked_after_commit(robot_id, slot, value, *, mutation_generation=None):
        changed = orig_set_core(
            robot_id, slot, value, mutation_generation=mutation_generation
        )
        committed_barrier.set()
        allow_return.wait(timeout=2.0)
        return changed

    store.set_core_fact = blocked_after_commit
    priv_gens = {"robot-01": 1}

    class FakeConv:
        def __init__(self):
            self._private_memory_generation = priv_gens

        def invalidate_private_memory(self, rid):
            priv_gens[rid] += 1

    app = FastAPI()
    admission = MemoryAdmissionController()
    app.state.runtime = SimpleNamespace(
        memory=store,
        conversation=FakeConv(),
        memory_admission=admission,
        multimodal=SimpleNamespace(hub=SimpleNamespace(
            recent_events=lambda *_a: [],
            recent_tool_context=lambda *_a: [],
            interaction_timeline=lambda *_a, **_kw: [],
            discard_memory_tools=lambda *_a: None,
        )),
    )
    settings = SimpleNamespace(
        robots=[SimpleNamespace(id="robot-01")],
        voice_memory_tools_enabled=True,
        voice_memory_consent_generation=1,
        fleet_text_sharing_enabled=False,
        fleet_sharing_consent_generation=1,
        voice_vision_tools_enabled=False,
        camera_consent_generation=0,
        camera_consent_started_at=0.0,
        room_station_context_enabled=False,
        room_station_consent_generation=0,
    )
    register_memory_routes(
        app, settings, operator=lambda: None,
        apply_mutation=create_memory_mutation_owner(app, settings),
    )
    register_voice_context_route(
        app,
        settings,
        authorize=lambda: None,
        requested_tool_context=lambda *_a: None,
        remember_tool_context=lambda *_a: None,
        current_tool_context=lambda *_a: None,
    )

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        put_task = asyncio.create_task(
            client.put("/v1/pet/robot-01/core-memory/favorite_tea", json={"value": "oolong"})
        )
        try:
            # Wait until SQLite COMMIT happened in thread while invalidate() has NOT run yet!
            while not committed_barrier.is_set():
                await asyncio.sleep(0.01)

            race_read = await client.get("/v1/pet/robot-01/voice-context")
            assert race_read.status_code == 409
            allow_return.set()
            put_res = await put_task
            assert put_res.status_code == 200
            assert priv_gens["robot-01"] == 2

            clean_read = await client.get("/v1/pet/robot-01/voice-context")
            assert clean_read.status_code == 200
            assert clean_read.json()["private_memory_generation"] == 2
        finally:
            allow_return.set()
            await asyncio.gather(put_task, return_exceptions=True)
            await admission.seal_and_drain(extra_drain=app.state._drain_operator_memory_mutations)
            admission.close()

    # AGM contraction & supersession retain episode provenance without inventing values.
    store.remember(
        "robot-01",
        event_id="ev_tea_old",
        source_robot="robot-01",
        witnessed=True,
        kind="user_statement",
        summary="Favorite tea is green tea",
        observed_at=100.0,
        confidence=0.9,
    )
    store.remember(
        "robot-01",
        event_id="ev_tea_new",
        source_robot="robot-01",
        witnessed=True,
        kind="user_statement",
        summary="Actually favorite tea is oolong",
        observed_at=200.0,
        confidence=0.95,
    )
    assert store.consolidate_semantic_fact(
        "robot-01",
        fact_key="tea.pref.v1",
        predicate="favorite_tea",
        value="green tea",
        source_event_ids=["ev_tea_old"],
        confidence=0.9,
        consent_epoch=1,
        verified_at=100.0,
    ) is not None
    assert store.contract_semantic_fact("robot-01", fact_key="tea.pref.v1") is True
    assert store.active_semantic_facts("robot-01") == []
    assert store.count("robot-01") == 2  # Original episode provenance preserved!

    # Supersession links old fact -> new replacement.
    store.consolidate_semantic_fact(
        "robot-01",
        fact_key="tea.pref.v1",
        predicate="favorite_tea",
        value="green tea",
        source_event_ids=["ev_tea_old"],
        confidence=0.9,
        consent_epoch=1,
        verified_at=100.0,
    )
    sup = store.supersede_semantic_fact(
        "robot-01",
        old_fact_key="tea.pref.v1",
        new_fact_key="tea.pref.v2",
        predicate="favorite_tea",
        value="oolong",
        source_event_ids=["ev_tea_new"],
        confidence=0.95,
        consent_epoch=1,
        verified_at=200.0,
    )
    assert sup is not None and sup.value == "oolong"
    assert [f.value for f in store.active_semantic_facts("robot-01")] == ["oolong"]

    # Contradictory value or altered consent epoch on the same fact_key cannot
    # inherit existing source provenance or reactivate a superseded claim (#307).
    assert store.consolidate_semantic_fact(
        "robot-01",
        fact_key="tea.pref.v2",
        predicate="favorite_tea",
        value="matcha",
        source_event_ids=["ev_tea_old"],
        confidence=0.9,
        consent_epoch=1,
        verified_at=210.0,
    ) is None
    assert store.consolidate_semantic_fact(
        "robot-01",
        fact_key="tea.pref.v2",
        predicate="favorite_tea",
        value="oolong",
        source_event_ids=["ev_tea_old"],
        confidence=0.9,
        consent_epoch=2,
        verified_at=210.0,
    ) is None
    assert store.consolidate_semantic_fact(
        "robot-01",
        fact_key="tea.pref.v1",
        predicate="favorite_tea",
        value="green tea",
        source_event_ids=["ev_tea_old"],
        confidence=0.9,
        consent_epoch=1,
        verified_at=210.0,
    ) is None
    assert [f.fact_key for f in store.active_semantic_facts("robot-01")] == ["tea.pref.v2"]

    # Partial source deletion recomputes observation_count while active,
    # then deactivates when no verified source remains.
    store.remember(
        "robot-01",
        event_id="ev_tea_second",
        source_robot="robot-01",
        witnessed=True,
        kind="user_statement",
        summary="Confirmed oolong again",
        observed_at=220.0,
        confidence=0.96,
    )
    reinforced = store.consolidate_semantic_fact(
        "robot-01",
        fact_key="tea.pref.v2",
        predicate="favorite_tea",
        value="oolong",
        source_event_ids=["ev_tea_second"],
        confidence=0.96,
        consent_epoch=1,
        verified_at=220.0,
    )
    assert reinforced is not None and reinforced.observation_count == 2
    del_gen = store.reserve_episode_mutation("robot-01", "ev_tea_second")
    store.forget_episode("robot-01", "ev_tea_second", mutation_generation=del_gen)
    remaining = store.active_semantic_facts("robot-01")
    assert len(remaining) == 1 and remaining[0].observation_count == 1

    # Atomic supersession: concurrent reader outside BEGIN IMMEDIATE never
    # observes both old and new fact keys active simultaneously.
    store.remember(
        "robot-01",
        event_id="ev_tea_v3",
        source_robot="robot-01",
        witnessed=True,
        kind="user_statement",
        summary="Now prefers chamomile",
        observed_at=230.0,
        confidence=0.97,
    )
    observed_active_sets: list[list[str]] = []
    writer_done = threading.Event()

    def _run_supersede() -> None:
        try:
            res = store.supersede_semantic_fact(
                "robot-01",
                old_fact_key="tea.pref.v2",
                new_fact_key="tea.pref.v3",
                predicate="favorite_tea",
                value="chamomile",
                source_event_ids=["ev_tea_v3"],
                confidence=0.97,
                consent_epoch=1,
                verified_at=230.0,
            )
            assert res is not None and res.fact_key == "tea.pref.v3"
        finally:
            writer_done.set()

    worker = threading.Thread(target=_run_supersede)
    worker.start()
    while not writer_done.is_set():
        observed_active_sets.append(
            [f.fact_key for f in store.active_semantic_facts("robot-01")]
        )
    worker.join()
    assert all(len(keys) <= 1 for keys in observed_active_sets)
    assert [f.fact_key for f in store.active_semantic_facts("robot-01")] == ["tea.pref.v3"]


def test_validated_observation_plan_and_planner_route(settings):
    """#221: unified observation validation, dedup, capacity telemetry & FastAPI wiring."""
    intents = {
        "power-status": True,
        "voice-context": True,
        "look": False,
        "status": False,
        "aux-status": True,
        "latest-pickup": True,
        "interaction-context": True,
    }
    plan = validate_readonly_observation_plan(
        [
            {"route": "status"},  # Rewritten to power-status for battery-only
            {"route": "power-status"},  # Deduped against rewritten power-status
            {"route": "look"},  # Rejected because camera_enabled=False
            {"route": "aux-status"},
            {"route": "latest-pickup"},
            {"route": "interaction-context"},  # Exceeds max_routes=3
        ],
        recall_only=False,
        intents=intents,
        camera_enabled=False,
        memory_allowed=True,
    )
    assert plan.routes == ("power-status", "aux-status", "latest-pickup")
    assert plan.deduped_routes == ("power-status",)
    assert plan.rejected_routes == ("look",)
    assert plan.capacity_exceeded is True

    app = FastAPI()
    settings.mode = "hardware"
    settings.voice_vision_tools_enabled = False
    settings.voice_memory_tools_enabled = True
    robot_id = settings.robots[0].id
    async def _fake_plan(_msgs):
        return (
            '{"tools":[{"route":"status"},{"route":"power-status"},'
            '{"route":"voice-context"}]}'
        )

    app.state.runtime = SimpleNamespace(
        conversation=SimpleNamespace(
            chat=SimpleNamespace(readonly_tool_plan=_fake_plan)
        ),
        multimodal=SimpleNamespace(
            _turn_epoch={robot_id: 1},
            hub=SimpleNamespace(interaction_timeline=lambda *_a, **_kw: []),
        ),
    )
    register_readonly_planner_routes(app, settings, authorize=lambda: None)
    client = TestClient(app)
    resp = client.post(
        f"/v1/pet/{robot_id}/plan-readonly",
        json={"transcript": "check my battery level and what did i say"},
    )
    assert resp.status_code == 200
    assert [tool["route"] for tool in resp.json()["tools"]] == [
        "power-status",
        "voice-context",
    ]


@pytest.mark.asyncio
async def test_memory_admission_controller_fairness_coalesce_receipt_and_shutdown():
    """#230: per-robot fairness, compatible-key coalescing, required receipts & runtime drain."""
    clock = [100.0]
    ctrl = MemoryAdmissionController(
        optional_workers=4,
        per_robot_optional_limit=1,
        reserved_required_slots=1,
        coalesce_max_age_s=2.0,
        clock=lambda: clock[0],
    )
    try:
        entered_r1 = threading.Event()
        release_r1 = threading.Event()
        executed_tags: list[str] = []

        t1 = asyncio.create_task(
            ctrl.submit_optional(
                request_id="opt-1",
                robot_id="robot-01",
                source="touch",
                kind="pet_touch",
                consent_epoch=1,
                observed_at=100.0,
                write=lambda: (
                    entered_r1.set(),
                    release_r1.wait(timeout=2.0),
                    executed_tags.append("r1-first"),
                )[-1],
            )
        )
        while not entered_r1.is_set():
            await asyncio.sleep(0.01)

        # Compatible same-key optional burst coalesces safely without spawning extra worker.
        coal = await ctrl.submit_optional(
            request_id="opt-1b",
            robot_id="robot-01",
            source="touch",
            kind="pet_touch",
            consent_epoch=1,
            observed_at=100.2,
            write=lambda: executed_tags.append("r1-coalesced"),
        )
        assert coal.coalesced is True and coal.committed is False

        # Distinct kind cannot coalesce and hits per-robot quota=1 without blocking robot-02!
        with pytest.raises(MemoryWriteBackpressure):
            await ctrl.submit_optional(
                request_id="opt-distinct",
                robot_id="robot-01",
                source="camera",
                kind="scene_changed",
                consent_epoch=1,
                observed_at=100.3,
                write=lambda: None,
            )

        # Another robot (robot-02) progresses freely on optional lane while robot-01 is saturated!
        r2_rec = await ctrl.submit_optional(
            request_id="opt-r2",
            robot_id="robot-02",
            source="touch",
            kind="pet_touch",
            consent_epoch=1,
            observed_at=100.3,
            write=lambda: executed_tags.append("r2"),
        )
        assert r2_rec.committed is True

        # Dedicated required lane succeeds with explicit MemoryCommitReceipt & idempotent retry.
        req_calls = [0]

        def req_write():
            req_calls[0] += 1

        req_rec = await ctrl.submit_required(
            request_id="req-1", robot_id="robot-01", write=req_write
        )
        req_rec_dup = await ctrl.submit_required(
            request_id="req-1", robot_id="robot-01", write=req_write
        )
        assert req_rec.committed is True and req_rec == req_rec_dup
        assert req_calls[0] == 1

        # Failing required write records committed=False with error name (never false success).
        def fail_write():
            raise RuntimeError("sqlite busy")

        fail_rec = await ctrl.submit_required(
            request_id="req-fail", robot_id="robot-01", write=fail_write
        )
        assert fail_rec.committed is False and fail_rec.error == "RuntimeError"

        # Seal & drain waits honestly for unsettled transaction + operator drain hook.
        assert await ctrl.seal_and_drain(timeout_s=0.02) is False
        release_r1.set()
        await t1
        extra_drained = [False]

        async def extra_drain():
            extra_drained[0] = True

        assert await ctrl.seal_and_drain(timeout_s=1.0, extra_drain=extra_drain) is True
        assert extra_drained[0] is True
        with pytest.raises(MemoryWriteBackpressure):
            await ctrl.submit_required(
                request_id="req-after-seal", robot_id="robot-01", write=lambda: None
            )
    finally:
        ctrl.close()

    # Runtime.close drains operator mutations alongside its memory admission owner.
    drained_op = asyncio.Event()

    async def op_drain():
        drained_op.set()

    async def noop_async():
        return None

    rt = Runtime.__new__(Runtime)
    rt._room_dispatch_lock = threading.Lock()
    rt._room_dispatch_pending = None
    rt._room_dispatch_enqueued = False
    rt._voice_task = None
    rt.multimodal = None
    rt.settings = SimpleNamespace(mode="simulation", robots=[])
    rt.coordinator = SimpleNamespace(
        robots=lambda: (),
        close=noop_async,
        shutdown_stop_failures={},
        vision=SimpleNamespace(close=noop_async),
    )
    rt.pet = SimpleNamespace(close=noop_async)
    rt.conversation = SimpleNamespace(stop=noop_async)
    rt.client = SimpleNamespace(aclose=noop_async)
    rt._drain_operator_memory_mutations = op_drain
    rt._has_pending_memory_mutations = lambda: not drained_op.is_set()
    await rt.close()
    assert drained_op.is_set()
    assert rt.process_shutdown_confirmed is True


@pytest.mark.asyncio
async def test_directed_terminal_has_one_exact_optional_slot_without_stealing_required(tmp_path):
    import sqlite3
    from contextlib import closing

    ctrl = MemoryAdmissionController(optional_workers=8, per_robot_optional_limit=4)
    rid, peer = "robot-01", "robot-02"
    db_path = tmp_path / "admitted.sqlite3"
    releases = {"ordinary": threading.Event(), "direct": threading.Event()}
    entered: dict[str, threading.Event] = {}
    tasks: dict[str, asyncio.Task] = {}
    with closing(sqlite3.connect(db_path)) as db, db:
        db.execute("CREATE TABLE commits(tag TEXT PRIMARY KEY)")

    def commit(tag, gate=None):
        if gate is not None:
            entered[tag].set()
            assert releases[gate].wait(6), "Test did not release admitted native worker"
        with closing(sqlite3.connect(db_path, timeout=3)) as db, db:
            db.execute("INSERT INTO commits VALUES (?)", (tag,))

    async def submit(tag, robot, *, directed=False, gate=None, coalescable=False):
        return await ctrl.submit_optional(
            request_id=tag, robot_id=robot,
            source=DIRECTED_TERMINAL_SOURCE if directed else "peer_conversation",
            kind="outcome" if directed else "own_utterance",
            consent_epoch=0, observed_at=1.0, coalescable=coalescable,
            write=lambda: commit(tag, gate),
        )

    async def start(tag, robot, *, directed=False, gate="ordinary"):
        entered[tag] = threading.Event()
        task = asyncio.create_task(submit(tag, robot, directed=directed, gate=gate))
        tasks[tag] = task
        assert await asyncio.to_thread(entered[tag].wait, 2), (
            f"Expected actual admitted {tag}; "
            + str(task.exception() if task.done() else "pending")
        )
        return task

    try:
        for i in range(4):
            await start(f"ordinary-{i}", rid)
        # Genuine directed terminal source is one distinct, noncoalescable
        # slot in the same optional capacity, not another scheduler.
        direct = await start("direct-1", rid, directed=True, gate="direct")
        with pytest.raises(MemoryWriteBackpressure, match="Per-robot optional memory quota busy"):
            await submit("ordinary-refused", rid)
        with pytest.raises(MemoryWriteBackpressure, match="Per-robot optional memory quota busy"):
            await submit("direct-refused", rid, directed=True)
        with pytest.raises(ValueError, match="cannot be coalesced"):
            await submit("invalid-coalesce", peer, directed=True, coalescable=True)
        for i in range(3):
            await start(f"peer-{i}", peer)
        assert ctrl.metrics()["pending_count"] == 8
        with pytest.raises(MemoryWriteBackpressure, match="Global optional memory capacity busy"):
            await submit("global-refused", peer, directed=True)

        required = await ctrl.submit_required(
            request_id="required", robot_id=rid, write=lambda: commit("required"),
        )
        assert required.committed and required.lane == "required"
        assert ctrl.metrics()["pending_count"] == 8

        direct.cancel()
        with pytest.raises(asyncio.CancelledError):
            await direct
        with pytest.raises(MemoryWriteBackpressure, match="Per-robot optional memory quota busy"):
            await submit("still-owned-refused", rid, directed=True)
        assert ctrl.metrics()["pending_count"] == 8
        releases["direct"].set()
        async with asyncio.timeout(3):
            while ctrl._optional_in_flight.get((rid, True), 0):
                await asyncio.sleep(.005)
        assert ctrl.metrics()["pending_count"] == 7

        # Actual native retirement, not caller cancellation, restores only
        # the directed class slot; four ordinary selected-pet slots remain.
        fresh = await start("direct-2", rid, directed=True)
        assert ctrl.metrics()["pending_count"] == 8
        releases["ordinary"].set()
        receipt = await fresh
        assert receipt.committed and receipt.lane == "optional" and not receipt.coalesced
        await ctrl.drain()
        all_results = await asyncio.gather(*tasks.values(), return_exceptions=True)
        assert sum(isinstance(item, asyncio.CancelledError) for item in all_results) == 1
        assert all(
            isinstance(item, asyncio.CancelledError) or item.committed for item in all_results
        )
        with closing(sqlite3.connect(db_path)) as db:
            actual = {row[0] for row in db.execute("SELECT tag FROM commits")}
        assert actual == {
            "required", "direct-1", "direct-2",
            *(f"ordinary-{i}" for i in range(4)), *(f"peer-{i}" for i in range(3)),
        }
        assert ctrl.metrics()["dropped_optional_counts"] == {rid: 3, peer: 1}
        assert ctrl.metrics()["pending_count"] == 0
        assert ctrl.metrics()["committed_required_count"] == 1
        assert not ctrl._optional_in_flight
        assert await ctrl.seal_and_drain(timeout_s=1)
        with pytest.raises(MemoryWriteBackpressure, match="Memory admission is sealed"):
            await submit("sealed-refused", rid, directed=True)
        assert not ctrl.has_pending()
    finally:
        for event in releases.values():
            event.set()
        await asyncio.gather(*tasks.values(), return_exceptions=True)
        await ctrl.drain()
        ctrl.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("directed", [False, True])
async def test_optional_memory_submit_failure_releases_reservation(directed):
    ctrl = MemoryAdmissionController(optional_workers=1, clock=lambda: 100.0)
    executed: list[bool] = []
    try:
        ctrl._optional_executor.shutdown()
        # The same actor must not coalesce or hit its quota; a peer must not hit shared capacity.
        for robot_id in ("robot-01", "robot-01", "robot-02"):
            with pytest.raises(RuntimeError, match="cannot schedule new futures after shutdown"):
                await ctrl.submit_optional(
                    request_id="rejected-write",
                    robot_id=robot_id,
                    source=DIRECTED_TERMINAL_SOURCE if directed else "touch",
                    kind="outcome" if directed else "pet_touch",
                    consent_epoch=1,
                    observed_at=100.0,
                    write=lambda: executed.append(True),
                    coalescable=not directed,
                )
        assert not executed
        assert not ctrl.has_pending() and not ctrl._optional_in_flight
        assert ctrl.metrics()["admitted_optional_count"] == 0
    finally:
        ctrl.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("preempt", ["turn", "safety"])
async def test_cancel_before_tool_start_retires_and_releases_capacity(preempt):
    scheduler = AsyncToolScheduler(max_per_robot=1, max_fleet=1, clock=lambda: 100.0)
    lease = AsyncToolLease(
        "call-1", "look", "robot-01", "connection", 1, 1, "WHEN_IDLE", 100.0, 110.0,
    )
    started = []

    async def work():
        started.append(True)
        return "current result"

    for index in range(5):
        candidate = replace(lease, tool_call_id=f"call-{index}")
        scheduler.admit(candidate, work)
        if preempt == "turn":
            scheduler.cancel_turn("robot-01", older_than_or_equal_turn=1)
        else:
            scheduler.p0_preempt_robot("robot-01")
        assert await scheduler.await_retired(candidate.tool_call_id, timeout=0.1)
        assert scheduler.state(candidate.tool_call_id) == "cancelled"
        assert scheduler.result(candidate.tool_call_id) is None
    assert started == []
    scheduler.admit(replace(lease, tool_call_id="next-human-request"), work)
    assert await scheduler.await_retired("next-human-request")
    assert scheduler.result("next-human-request") == "current result"


@pytest.mark.asyncio
async def test_runtime_shutdown_reports_unfinished_tool_cleanup_and_can_retry(monkeypatch):
    monkeypatch.setattr("desk_robot.runtime._RUNTIME_TOOL_SHUTDOWN_TIMEOUT_S", 0.05, raising=False)
    scheduler = AsyncToolScheduler(clock=lambda: 100.0)
    lease = AsyncToolLease(
        "read", "status", "robot-01", "connection", 1, 0, "SILENT", 100.0, 110.0,
    )
    entered, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    closed = []

    async def reader():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()

    async def stop_body():
        closed.append("body")

    async def stop_audio():
        closed.append("audio")

    async def noop():
        pass

    rt = Runtime.__new__(Runtime)
    rt._room_dispatch_lock = threading.Lock()
    rt._room_dispatch_enqueued = False
    rt._voice_task = None
    rt.multimodal = None
    rt.settings = SimpleNamespace(mode="simulation", robots=[SimpleNamespace(id="robot-01")])
    rt.coordinator = SimpleNamespace(close=stop_body, vision=SimpleNamespace(close=noop))
    rt.pet = SimpleNamespace(close=noop)
    rt.conversation = SimpleNamespace(stop=stop_audio)
    rt.client = SimpleNamespace(aclose=noop)
    rt.tool_scheduler = scheduler

    scheduler.admit(lease, reader)
    try:
        await asyncio.wait_for(entered.wait(), timeout=1)
        scheduler.p0_preempt_robot("robot-01")
        await asyncio.wait_for(cleaning.wait(), timeout=1)
        with pytest.raises(TimeoutError, match="Read-only tools shutdown unconfirmed"):
            await rt.close()
        assert closed == ["body", "audio"]
        assert rt.process_shutdown_confirmed is False
        with pytest.raises(RuntimeError, match="sealed"):
            scheduler.admit(replace(lease, tool_call_id="late"), reader)
        assert not await scheduler.await_retired("read", timeout=0)
    finally:
        release.set()
        assert await scheduler.await_retired("read")
    await rt.close()
    assert rt.process_shutdown_confirmed is True
    assert closed == ["body", "audio"]


@pytest.mark.asyncio
async def test_expired_before_start_skips_factory_and_p0_revokes_uncancellable_worker():
    clock = [100.0]
    scheduler = AsyncToolScheduler(max_per_robot=2, max_fleet=2, clock=lambda: clock[0])
    called = []

    async def skipped():
        called.append(True)
        return "stale"

    expired = AsyncToolLease(
        "expired-1", "status", "robot-01", "connection", 1, 1, "WHEN_IDLE", 100.0, 100.5,
    )
    scheduler.admit(expired, skipped)
    clock[0] = 101.0
    assert await scheduler.await_retired("expired-1", timeout=0.2)
    assert called == []
    assert scheduler.state("expired-1") == "timed_out"

    shielded_entered, shielded_done = asyncio.Event(), asyncio.Event()

    async def shielded():
        shielded_entered.set()
        try:
            await asyncio.sleep(0.05)
        except asyncio.CancelledError:
            await asyncio.sleep(0.02)
        shielded_done.set()
        return "zombie"

    resilient = AsyncToolLease(
        "resilient-1", "status", "robot-01", "connection", 1, 1, "WHEN_IDLE", 101.0, 120.0,
    )
    scheduler.admit(resilient, shielded)
    await shielded_entered.wait()
    scheduler.p0_preempt_robot("robot-01")
    await shielded_done.wait()
    assert await scheduler.await_retired("resilient-1", timeout=0.5)
    assert scheduler.result("resilient-1") is None
    assert not scheduler.can_publish_context(
        "resilient-1", now=102.0, current_turn_gen=1,
        current_connection_id="connection", current_consent_epoch=1,
    )


@pytest.mark.asyncio
async def test_failed_tool_history_does_not_retain_worker_temporaries():
    scheduler = AsyncToolScheduler(clock=lambda: 100.0)
    lease = AsyncToolLease(
        "failed", "status", "robot-01", "connection", 1, 1, "SILENT", 100.0, 110.0,
    )
    refs = []

    class WorkLocal:
        pass

    async def work():
        temporary = WorkLocal()
        refs.append(weakref.ref(temporary))
        raise ValueError("synthetic read failure")

    scheduler.admit(lease, work)
    assert await scheduler.await_retired(lease.tool_call_id)
    assert scheduler.state(lease.tool_call_id) == "failed"
    assert scheduler.result(lease.tool_call_id) is None
    gc.collect()
    assert len(refs) == 1 and refs[0]() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("revoke_at", ["running", "worker_exited", "retired"])
async def test_revoked_tool_history_releases_payload_after_actual_exit(revoke_at):
    scheduler = AsyncToolScheduler(clock=lambda: 100.0)
    lease = AsyncToolLease(
        "private", "voice-context", "robot-01", "connection", 1, 1, "WHEN_IDLE", 100.0, 110.0,
    )
    entered, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    refs = []
    race_cancelled = []

    def revoke():
        return scheduler.cancel_turn("robot-01", older_than_or_equal_turn=1)

    class PrivatePayload:
        pass

    async def reader():
        entered.set()
        try:
            await release.wait()
        except asyncio.CancelledError:
            cleaning.set()
            await release.wait()
        payload = PrivatePayload()
        refs.append(weakref.ref(payload))
        if revoke_at == "worker_exited":
            # This callback runs after the execution task is done but before
            # its shield/wait_for completion can resume the scheduler runner.
            asyncio.get_running_loop().call_soon(lambda: race_cancelled.append(revoke()))
        return payload

    scheduler.admit(lease, reader)
    try:
        await asyncio.wait_for(entered.wait(), timeout=2)
        if revoke_at == "running":
            assert revoke() == ["private"]
            await asyncio.wait_for(cleaning.wait(), timeout=2)
            assert scheduler.state("private") == "running"
            assert scheduler.result("private") is None
        else:
            release.set()
            assert await scheduler.await_retired("private")
            if revoke_at == "retired":
                assert scheduler.result("private") is not None
                assert revoke() == []
            else:
                assert race_cancelled == [[]]
    finally:
        release.set()
        assert await scheduler.await_retired("private")
    assert scheduler.state("private") == ("succeeded" if revoke_at == "retired" else "cancelled")
    assert scheduler.result("private") is None
    gc.collect()
    assert len(refs) == 1 and refs[0]() is None


@pytest.mark.asyncio
async def test_terminal_task_releases_capacity_before_done_callback_runs():
    scheduler = AsyncToolScheduler(max_per_robot=1, max_fleet=1, clock=lambda: 100.0)
    lease = AsyncToolLease(
        "first", "look", "robot-01", "connection", 1, 1, "WHEN_IDLE", 100.0, 110.0,
    )

    async def work():
        return "current"

    scheduler.admit(lease, work)
    scheduler.cancel_turn("robot-01", older_than_or_equal_turn=1)
    await asyncio.sleep(0)  # Task is terminal; its scheduled done callback has not run.
    scheduler.admit(replace(lease, tool_call_id="replacement"), work)
    assert scheduler.state("first") == "cancelled"
    assert await scheduler.await_retired("replacement")
    assert scheduler.result("replacement") == "current"


@pytest.mark.asyncio
@pytest.mark.parametrize("draining", [False, True])
async def test_tool_history_evicts_oldest_retired_results_while_cleanup_drains(draining):
    scheduler = AsyncToolScheduler(max_per_robot=1, max_fleet=2, clock=lambda: 100.0)
    slow = AsyncToolLease(
        "slow", "look", "robot-01", "connection", 1, 1, "WHEN_IDLE", 100.0, 110.0,
    )
    started, cleaning, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def cleanup():
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleaning.set()
            await release.wait()

    if draining:
        scheduler.admit(slow, cleanup)
        await asyncio.wait_for(started.wait(), timeout=1)
        assert scheduler.p0_preempt_robot(slow.robot_id) == ["slow"]
        await asyncio.wait_for(cleaning.wait(), timeout=1)
    try:
        limit = scheduler.MAX_RETAINED_RETIRED
        for i in range(limit + 8):
            tool_id = f"fast-{i}"
            lease = replace(slow, tool_call_id=tool_id, robot_id="robot-02")
            scheduler.admit(lease, lambda: asyncio.sleep(0, result="current"))
            assert await scheduler.await_retired(tool_id)
            assert scheduler.result(tool_id) == "current"
        assert scheduler.state("fast-7") is None
        assert scheduler.result("fast-8") == "current"
        if draining:
            assert scheduler.state("slow") == "running"
            assert scheduler.p0_preempt_robot(slow.robot_id) == []
            with pytest.raises(RuntimeError, match="capacity"):
                scheduler.admit(replace(slow, tool_call_id="replacement"), cleanup)
    finally:
        release.set()
        assert await scheduler.await_retired("slow")


@pytest.mark.asyncio
async def test_repeated_preemption_preserves_awaited_tool_cleanup():
    scheduler = AsyncToolScheduler(max_per_robot=1, max_fleet=1, clock=lambda: 100.0)
    lease = AsyncToolLease(
        "first", "look", "robot-01", "connection", 1, 1, "WHEN_IDLE", 100.0, 110.0,
    )
    entered, cleanup_entered = asyncio.Event(), asyncio.Event()
    release, cleaned = asyncio.Event(), asyncio.Event()

    async def work():
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            cleanup_entered.set()
            await release.wait()
            cleaned.set()

    scheduler.admit(lease, work)
    try:
        await entered.wait()
        assert scheduler.cancel_turn("robot-01", older_than_or_equal_turn=1) == ["first"]
        await cleanup_entered.wait()
        scheduler.p0_preempt_robot("robot-01")
        scheduler.cancel_turn("robot-01", older_than_or_equal_turn=1)
        assert not await scheduler.await_retired("first", timeout=0.02)
        with pytest.raises(RuntimeError, match="capacity"):
            scheduler.admit(replace(lease, tool_call_id="too-early"), work)
    finally:
        release.set()
        assert await scheduler.await_retired("first")
    assert cleaned.is_set()
    assert scheduler.result("first") is None
    scheduler.admit(replace(lease, tool_call_id="replacement"), lambda: asyncio.sleep(0))
    assert await scheduler.await_retired("replacement")


@pytest.mark.asyncio
@pytest.mark.parametrize("preempt", [False, True])
async def test_preemption_during_timeout_waits_for_actual_tool_cleanup(preempt):
    scheduler = AsyncToolScheduler(max_per_robot=1, max_fleet=1, clock=lambda: 100.0)
    lease = AsyncToolLease(
        "expiring", "look", "robot-01", "connection", 1, 1, "WHEN_IDLE", 100.0, 100.02,
    )
    cleanup_entered, release, cleaned = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def work():
        try:
            await asyncio.Event().wait()
        finally:
            cleanup_entered.set()
            await release.wait()
            cleaned.set()

    scheduler.admit(lease, work)
    try:
        await asyncio.wait_for(cleanup_entered.wait(), timeout=1)
        if preempt:
            scheduler.p0_preempt_robot("robot-01")
        assert not await scheduler.await_retired("expiring", timeout=0.02)
        with pytest.raises(RuntimeError, match="capacity"):
            scheduler.admit(replace(lease, tool_call_id="too-early", deadline_at=110.0), work)
    finally:
        release.set()
        assert await scheduler.await_retired("expiring")
    assert cleaned.is_set()
    assert scheduler.result("expiring") is None
    assert scheduler.state("expiring") == "timed_out"
