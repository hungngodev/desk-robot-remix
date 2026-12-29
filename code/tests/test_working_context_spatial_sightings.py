"""Keep remembered spatial labels local and stamped without blocking explicit tools."""

import json
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from desk_robot.conversation import Conversation
from desk_robot.memory import MemoryStore
from desk_robot.object_targets import ObjectEvidence
from desk_robot.pet import PetController
from desk_robot.proactive_brain import InteractionTurn, proactive_spatial_recall_receipt
from desk_robot.simulator import SimulatedHead, SimulatedScene, SimulatedSpeaker
from desk_robot.spatial_runtime import SpatialRuntime
from desk_robot.speech_adapters import OllamaChat


@pytest.mark.parametrize("mode", ["hardware", "simulation"])
@pytest.mark.parametrize(
    ("endpoint", "remote"),
    [
        ("http://127.0.0.1:11434", False),
        ("http://[::1]:11434", False),
        ("http://fixture.local:11434", True),
        ("https://inert-planner.invalid", True),
    ],
)
async def test_ordinary_spatial_context_requires_local_endpoint_and_current_camera(
    settings, tmp_path, mode, endpoint, remote,
):
    settings.mode = mode
    settings.camera_enabled = True
    settings.voice_vision_tools_enabled = mode == "hardware"
    settings.model_endpoint_url = endpoint
    settings.model_name = "inert-model"
    settings.model_api_format = "ollama"
    robot = settings.robots[0].id
    memory = MemoryStore(tmp_path, [robot])
    spatial = SpatialRuntime(settings, memory)
    state = spatial.states[robot]
    state.origin_id = "test-origin"
    state.grid = SimpleNamespace(anchored=True)
    captured = time.monotonic_ns() // 1000
    observed = ObjectEvidence(
        robot, "saffron key", "camera_seen", time.time(),
        receipt_us=captured, captured_us=captured,
        origin_id=state.origin_id, epoch=state.epoch,
        anchor_id=state.anchor_id, calibration_id=state.calibration_id,
        camera_boot=state.camera_boot, host_boot_id=spatial.host_boot_id,
        camera_grant=settings.camera_consent_generation, frame_seq=99, confidence=0.9,
    )
    # These can coexist with a current observation without becoming visual evidence.
    state.observations[:] = [
        replace(observed, label="old origin", origin_id="obsolete", frame_seq=103),
        replace(observed, label="unstamped sample", camera_grant=None, frame_seq=102),
        replace(observed, label="unclocked sample", captured_us=None, frame_seq=98),
        ObjectEvidence(
            robot, "reported key", "user_reported", 101.0,
            origin_id=state.origin_id, epoch=state.epoch,
            host_boot_id=spatial.host_boot_id, reported_us=captured,
        ),
        observed,
    ]
    messages = []
    request_tool = False

    def planner(request):
        assert request.url.path == "/api/chat"
        body = json.loads(json.loads(request.content)["messages"][-1]["content"])
        messages.append(body)
        if request_tool and not body.get("tool_results"):
            return httpx.Response(200, json={"message": {"content": "", "tool_calls": [{
                "id": "requested-spatial",
                "function": {"name": "recall", "arguments": {"scope": "spatial"}},
            }]}})
        return httpx.Response(200, json={"message": {"content": ""}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as client:
        conversation = Conversation(
            settings, OllamaChat(settings, client), SimulatedSpeaker(), memory=memory,
        )
        pet = PetController(
            settings, {robot: SimulatedHead(robot)}, conversation, memory, SimulatedScene(),
        )
        pet.spatial = spatial

        async def turn(name):
            return await pet.run_brain_turn(
                robot,
                InteractionTurn(
                    robot, 0, "human", "What is nearby?",
                    is_directed=True, source_event_id=name,
                ),
            )

        def asserted_context(context, expected_label):
            obs = context["observations"]
            labels = [{"label": expected_label, "source": "camera_seen"}] if expected_label else []
            assert obs.get("recent_sightings", []) == labels
            assert obs["pose_anchored"] is True
            assert "status" in context["available_inspect_targets"]
            assert "dock_charging_inhibited" in obs and "safety_fault" in obs

        try:
            await turn("first-grant")
            asserted_context(messages[-1], None if remote else observed.label)
            # Operator export is expressly local even if the configured model is remote.
            asserted_context(pet.build_working_context(robot, include_private=True), observed.label)
            settings.camera_enabled = False
            settings.voice_vision_tools_enabled = False
            await turn("camera-muted")
            asserted_context(messages[-1], None)
            asserted_context(pet.build_working_context(robot, include_private=True), None)

            # The shipped simulator starts with Camera on but the hardware voice
            # flag off. Its first Camera regrant changes grant start, not generation.
            settings.camera_enabled = True
            settings.voice_vision_tools_enabled = True
            assert (settings.camera_consent_generation == observed.camera_grant) == (
                mode == "simulation"
            )
            assert captured < int(settings.camera_consent_started_at * 1_000_000)
            await turn("regranted-without-new-evidence")
            asserted_context(messages[-1], None)

            # New frame sequence can start low; the retired high same-label result
            # must not occupy the receipt's dedup slot or block the fresh sighting.
            now = time.monotonic_ns() // 1000
            fresh = replace(
                observed, seen_at_wall_s=time.time(), receipt_us=now, captured_us=now,
                camera_grant=settings.camera_consent_generation, frame_seq=1,
            )
            state.observations.append(fresh)
            await turn("fresh-grant")
            asserted_context(messages[-1], None if remote else fresh.label)
            asserted_context(pet.build_working_context(robot, include_private=True), fresh.label)
            if not remote:
                request_tool = True
                await turn("explicit-spatial")
                rows = messages[-1]["tool_results"][0]["data"]["spatial_recall"]["sightings"]
                current = next(row for row in rows if row["label"] == fresh.label)
                assert current["frame_seq"] == 1
                assert current["current_presence"] == "unknown"
                if mode == "simulation":
                    # Unsupported unstamped rows are never auto-exported, but
                    # explicit simulation fixture behavior is intentionally unchanged.
                    assert any(row["label"] == "unstamped sample" for row in rows)
            if remote:
                assert all(
                    "recent_sightings" not in context["observations"] for context in messages
                )
        finally:
            await pet.close()
            await spatial.close()


@pytest.mark.parametrize("shadow", ["same_label", "full_receipt"])
async def test_unclocked_simulated_sightings_do_not_shadow_automatic_context(
    settings, tmp_path, shadow,
):
    settings.mode = "simulation"
    settings.camera_enabled = True
    settings.model_endpoint_url = "http://127.0.0.1:11434"
    settings.model_name = "inert-model"
    settings.model_api_format = "ollama"
    robot = settings.robots[0].id
    memory = MemoryStore(tmp_path, [robot])
    spatial = SpatialRuntime(settings, memory)
    state = spatial.states[robot]
    captured = time.monotonic_ns() // 1000
    current = ObjectEvidence(
        robot, "current key", "camera_seen", time.time(),
        receipt_us=captured, captured_us=captured,
        origin_id=state.origin_id, epoch=state.epoch,
        anchor_id=state.anchor_id, calibration_id=state.calibration_id,
        camera_boot=state.camera_boot, host_boot_id=spatial.host_boot_id,
        camera_grant=settings.camera_consent_generation, frame_seq=1, confidence=0.9,
    )
    labels = [current.label] if shadow == "same_label" else ["desk", "cup", "case"]
    assert spatial.record_object_sighting(robot, current)
    for index, label in enumerate(labels):
        assert spatial.record_object_sighting(
            robot, replace(current, label=label, captured_us=None, frame_seq=99 - index),
        )
    prompts = []

    def planner(request):
        assert request.url.path == "/api/chat"
        message = json.loads(request.content)["messages"][-1]
        prompts.append(json.loads(message["content"]))
        return httpx.Response(200, json={"message": {"content": ""}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as client:
        chat = Conversation(
            settings, OllamaChat(settings, client), SimulatedSpeaker(), memory=memory,
        )
        pet = PetController(settings, {}, chat, memory, SimulatedScene())
        pet.spatial = spatial
        try:
            explicit = proactive_spatial_recall_receipt(pet, robot)["data"]["spatial_recall"]
            assert [(row["label"], row["captured_us"]) for row in explicit["sightings"]] == [
                (label, None) for label in labels
            ]
            await pet.run_brain_turn(
                robot, InteractionTurn(robot, 0, "human", "What is nearby?", is_directed=True),
            )
            assert len(prompts) == 1
            assert prompts[0]["observations"]["recent_sightings"] == [
                {"label": current.label, "source": "camera_seen"},
            ]
        finally:
            await pet.close()
            await spatial.close()


@pytest.mark.parametrize(
    "scope,mode",
    [
        ("all", "regrant"),
        ("all", "fresh"),
        ("all", "off"),
        ("memory", "regrant"),
        ("spatial", "regrant"),
        ("spatial", "fresh"),
        ("direct", "regrant"),
        ("direct", "off"),
        ("direct", "fresh"),
        ("all", "pending"),
    ],
)
async def test_recall_after_camera_grant_changes(settings, tokens, scope, mode):
    import asyncio

    from desk_robot.api import create_app

    old = "retired amber model"
    fresh = "current blue model"
    report = "user reported paper model"
    note = "I left the toy key in the blue box."

    settings.camera_enabled = True
    # The first simulator grant can preserve the generation but advances the actual grant clock.
    settings.voice_vision_tools_enabled = False
    settings.voice_memory_tools_enabled = True
    settings.model_endpoint_url = (
        "https://inert-planner.invalid" if scope == "direct" else "http://127.0.0.1:11434"
    )
    settings.model_name = "inert-review"
    settings.model_api_format = "ollama"
    app = create_app(settings)
    prompts = []
    ready, release = asyncio.Event(), asyncio.Event()

    async def model(req):
        assert scope != "direct", "direct local-only recall unexpectedly contacted provider"
        context = json.loads(json.loads(req.content)["messages"][-1]["content"])
        prompts.append(context)
        if not context.get("tool_results"):
            choice = {
                "action": "tool",
                "text": "",
                "mood": "none",
                "active_target": None,
                "tool_calls": [
                    {"name": "recall", "arguments": {"scope": scope, "query": "toy key"}}
                ],
            }
        else:
            if mode == "pending":
                ready.set()
                await release.wait()
                choice = {
                    "action": "speak",
                    "text": f"User reported: {report}.",
                    "mood": "none",
                    "active_target": None,
                    "tool_calls": [],
                }
            else:
                choice = {
                    "action": "silence",
                    "text": "",
                    "mood": "none",
                    "active_target": None,
                    "tool_calls": [],
                }
        return httpx.Response(200, json={"message": {"content": json.dumps(choice)}})

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local,
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://test",
            headers={"Authorization": f"Bearer {tokens['DESK_ROBOT_API_TOKEN']}"},
            trust_env=False,
        ) as client,
    ):
        rt = app.state.runtime
        rt.conversation.chat = OllamaChat(settings, local)
        rt.pet.set_voice_monitor_ready(True)
        rid = settings.robots[0].id
        path = f"/v1/pet/{rid}"
        state = rt.spatial.states[rid]
        assert rt.memory.remember(
            rid, "review-key", note, kind="heard_human", source_robot=rid, witnessed=True
        )

        def camera(label, seq):
            captured = time.monotonic_ns() // 1000
            ev = ObjectEvidence(
                rid,
                label,
                "camera_seen",
                time.time(),
                receipt_us=captured,
                captured_us=captured,
                origin_id=state.origin_id,
                epoch=state.epoch,
                anchor_id=state.anchor_id,
                calibration_id=state.calibration_id,
                camera_boot=state.camera_boot,
                host_boot_id=rt.spatial.host_boot_id,
                camera_grant=settings.camera_consent_generation,
                frame_seq=seq,
                confidence=0.9,
            )
            assert rt.spatial.record_object_sighting(rid, ev)
            return ev

        retired = camera(old, 99)
        # Preserve explicit user-supplied information independently of retired camera observations.
        assert rt.spatial.record_object_sighting(
            rid,
            ObjectEvidence(
                rid,
                report,
                "user_reported",
                time.time(),
                origin_id=state.origin_id,
                epoch=state.epoch,
            ),
        )
        off = await client.post(f"{path}/permissions", json={"camera_enabled": False})
        assert off.status_code == 200 and off.json()["camera_enabled"] is False
        if mode != "off":
            on = await client.post(f"{path}/permissions", json={"camera_enabled": True})
            assert on.status_code == 200 and on.json()["camera_enabled"] is True
            assert retired.captured_us < int(settings.camera_consent_started_at * 1_000_000)
        else:
            assert settings.camera_enabled is False
        if mode == "fresh":
            camera(fresh, 1)
        turn = {
            "event_id": "review-grant-turn",
            "text": "Remember the toy key.",
            "active_target": "toy key",
        }
        if mode == "pending":
            pending = asyncio.create_task(client.post(f"{path}/turn", json=turn))
            try:
                await asyncio.wait_for(ready.wait(), 2)
                generation = settings.camera_consent_generation
                revoked = await client.post(f"{path}/permissions", json={"camera_enabled": False})
                assert revoked.status_code == 200 and revoked.json()["camera_enabled"] is False
                assert settings.camera_consent_generation != generation
            finally:
                release.set()
            response = await asyncio.wait_for(pending, 2)
        else:
            response = await client.post(f"{path}/turn", json=turn)
        assert response.status_code == 200, response.text
        result = response.json()
        if scope == "direct":
            assert not prompts
            assert note in result["text"]
            assert rt.conversation.speaker.spoken == [(rid, result["text"])]
            assert old not in result["text"], result
            assert f"User-reported: {report}." in result["text"], result
            if mode == "fresh":
                assert f"Recent sightings: {fresh}." in result["text"], result
            else:
                assert "Recent sightings:" not in result["text"], result
            return
        assert len(prompts) == 2, prompts
        assert all(old not in json.dumps(p["observations"]) for p in prompts)
        [receipt] = result["tool_results"]
        assert receipt["ok"], receipt
        data = receipt["data"]
        assert prompts[-1]["tool_results"] == result["tool_results"]
        assert old not in json.dumps(data.get("spatial_recall", {})), data
        if scope in ("all", "memory"):
            assert [row["summary"] for row in data["memory_recall"]["episodes"]] == [note]
        if scope == "all":
            assert report in {row["label"] for row in data["sightings"]}
            if mode == "fresh":
                assert fresh in {row["label"] for row in data["sightings"]}
                assert fresh in {row["label"] for row in data["spatial_recall"]["sightings"]}
        assert old not in json.dumps(data), data
        if mode == "off":
            assert "spatial_recall" not in data, data
        if mode == "pending":
            assert not data.get("spatial_recall", {}).get("sightings")
            assert result["text"] == f"User reported: {report}."
            assert rt.conversation.speaker.spoken == [(rid, result["text"])]
