"""A caption is not a discovery or evidence of who owns an object."""

import asyncio
import json
import time
from dataclasses import replace
from io import BytesIO

import httpx
import pytest
from desk_robot.memory import MemoryStore
from desk_robot.pet_brain import build_active_tool_registry
from desk_robot.proactive_brain import BrainDecision, InteractionTurn, ToolCall, TurnState
from desk_robot.sleep_clock import continuous_monotonic
from desk_robot.transport import HttpHead
from desk_robot.vision import OllamaScene
from PIL import Image
from test_phase1_brain_reconciliation import _make_pet

RID = "robot-01"
MESSAGE = "Pack the spare fob."


def frame(color):
    data = BytesIO()
    image = Image.new("RGB", (32, 32), "white")
    image.paste(color, (8, 8, 24, 24))
    image.save(data, "JPEG")
    return data.getvalue()


async def compare_and_store(pet, description, sighting, subject, *, virtual=False):
    # Exercise the normal comparison parser and eyewitness writer. No device or model I/O.
    def completion(request):
        assert request.url.path == "/api/chat"
        body = {
            "kind": "key", "description": description, "notable": True, "confidence": 0.97,
            "sighting": sighting, "subject": subject,
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(body)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(completion)) as client:
        model = OllamaScene(client, url="http://localhost:11434", model="fixture")
        if not virtual:
            pet.heads[RID] = HttpHead(pet.settings.robot(RID), client)
        received, continuous = time.monotonic(), continuous_monotonic()
        change = await model.compare(frame("grey"), frame("red"))
        assert change is not None
        observation = await pet._store_observation(
            RID, change, camera_derived=True, camera_received_at=received,
            camera_received_continuous_at=continuous, source_head=pet.heads[RID],
        )
    assert observation is not None
    return observation, change, received, continuous


@pytest.mark.parametrize("description,sighting,subject", [
    ("Someone holds up red keys for comparison", "demonstration", "red keys"),
    ("A screen shows red keys", "depiction", "red keys"),
    ("Two similar sets of red keys", "ambiguous", "red keys"),
    ("A blue mug moved beside the red keys", "discovery", "blue mug"),
    ("Red keys on the mat", None, None),
    ("Red keys on the mat", ["discovery"], "red keys"),
    ("Red keys on the mat", "discovery", "red keys with a tag"),
    ("Red keys on the mat", "discovery", {}),
    ("Red keyswitches appeared", "discovery", "Red keys"),
])
async def test_non_discovery_retained_without_authority(tmp_path, description, sighting, subject):
    cfg, memory, _, speaker, _, pet = _make_pet(tmp_path)
    try:
        item = memory.create_standing_intent(RID, "visual", "red keys", MESSAGE)
        observation, *_ = await compare_and_store(pet, description, sighting, subject)
        reopened = MemoryStore(cfg.memory_dir, list(pet.heads))
        assert reopened.get_episode(RID, observation.event_id).summary == description
        assert reopened.claim_standing_intent(
            replace(item, trigger_query="blue mug"), "attempt",
            source=(observation.event_id, description),
        ) is None
        assert observation.matched_intents == ()
        assert reopened.get_standing_intent(item.id) == item and not speaker.spoken
    finally:
        await pet.close()


async def remind(pet, text, event_id, **arguments):
    state = TurnState()
    generation = state.on_human_speech_onset().value
    turn = InteractionTurn(
        RID, generation, "human", text, is_directed=True, source_event_id=event_id,
    )
    registry = build_active_tool_registry(pet, RID)
    call = ToolCall("save", "remind", arguments, generation)
    result, = await registry.execute_batch([call], turn, state)
    assert result.ok
    return pet.memory.get_standing_intent(result.data["intent_id"])


async def offer(pet, receipt):
    observation, change, received, continuous = receipt
    pet._consider_speech(
        RID, change, pet.states[RID].generation, camera_derived=True, received_at=received,
        received_continuous_at=continuous, camera_episode_id=observation.event_id,
        observation=observation, source_head=pet.heads[RID],
    )
    tasks = list(pet._owned_task_meta)
    if pet._speech_task is not None:
        tasks.append(pet._speech_task)
    if tasks:
        await asyncio.gather(*tasks)


@pytest.mark.parametrize("proposed_kind", ["observation", "virtual"])
async def test_private_question_then_owner_disambiguation_and_delivery(tmp_path, proposed_kind):
    question = "Is the set with the star tag yours?"
    contexts = []

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            contexts.append(context)
            if context.get("event", {}).get("sighting") == "ambiguous":
                return BrainDecision(action="speak", text=question, turn_generation=turn_generation)
            return BrainDecision(action="silence", turn_generation=turn_generation)

    _, memory, _, speaker, _, pet = _make_pet(tmp_path, chat=Planner())
    try:
        pet.states[RID].enabled = True
        item = await remind(
            pet, "Remind me when you see my keys to pack the spare fob.", "request",
            op="create", trigger_kind=proposed_kind, trigger_query="keys", message=MESSAGE,
        )
        assert (item.trigger_kind, item.trigger_query) == ("visual", "my keys")
        description = "Red keys with a star tag on the mat"
        subject = "Red keys with a star tag"
        virtual = await compare_and_store(pet, description, "discovery", subject, virtual=True)
        assert not virtual[0].matched_intents

        for summary in ("A visitor's keys appeared", "My keys appeared", description):
            observation, *_ = await compare_and_store(
                pet, summary, "discovery", summary.split(" appeared")[0],
            )
            assert not observation.matched_intents
            assert memory.claim_standing_intent(
                replace(item, trigger_query="keys"), "attempt",
                source=(observation.event_id, summary),
            ) is None

        await offer(pet, await compare_and_store(
            pet, "Two similar sets of keys, one with a star tag", "ambiguous", "keys",
        ))
        assert contexts, (pet.states[RID].last_initiative_suppression, pet.states[RID].last_error)
        assert speaker.spoken == [(RID, question)], contexts[0].get("event")
        assert contexts[0]["standing_intents"][0]["trigger_query"] == "my keys"
        assert "message" not in contexts[0]["standing_intents"][0]
        assert contexts[0]["event"]["ownership"] == "unknown"
        assert memory.get_standing_intent(item.id) == item

        updated = await remind(
            pet, "Yes, use red keys with a star tag for this reminder.", "correction",
            op="update", intent_id=item.id, trigger_query="red keys with a star tag",
        )
        assert updated.id == item.id and updated.revision > item.revision
        wrong = await compare_and_store(
            pet, "Red keys with a blue tag", "discovery", "Red keys with a blue tag",
        )
        assert not wrong[0].matched_intents
        found = await compare_and_store(pet, description, "discovery", subject)
        assert found[0].matched_intents == (updated,)
        await offer(pet, found)
        again = await compare_and_store(pet, description, "discovery", subject)
        assert not again[0].matched_intents
        assert speaker.spoken == [(RID, question), (RID, MESSAGE)]
        assert memory.get_standing_intent(item.id).state == "delivered"
    finally:
        await pet.close()


async def test_explicit_virtual_target_uses_virtual_evidence(tmp_path):
    _, memory, _, _, _, pet = _make_pet(tmp_path)
    try:
        item = await remind(
            pet, "Remind me when you see red keys on the virtual desk.", "virtual-request",
            op="create", trigger_kind="virtual", trigger_query="red keys", message=MESSAGE,
        )
        description = "Red keys appeared on the mat"
        observation, *_ = await compare_and_store(
            pet, description, "discovery", "Red keys", virtual=True,
        )
        assert observation.matched_intents == (item,)
        assert memory.claim_standing_intent(
            item, "attempt", source=(observation.event_id, description),
        ) is not None
    finally:
        await pet.close()


@pytest.mark.parametrize("remove", ["none", "demo", "seen"])
async def test_identical_key_descriptions_keep_separate_authority(tmp_path, remove):
    cfg, memory, _, speaker, _, pet = _make_pet(tmp_path)
    text = "Red keys on the mat"
    robots = list(pet.heads)
    try:
        item = memory.create_standing_intent(RID, "visual", "red keys", MESSAGE)
        assert memory.remember(
            RID, "story", "Red keys on the shelf", kind="fictional_dream",
            source_robot=RID, witnessed=True,
        )
        assert [row.event_id for row in memory.search(RID, "shelf")] == ["story"]
        assert memory.correct_episode(RID, "story", text)
        demo, *_ = await compare_and_store(pet, text, "demonstration", "Red keys")
        seen, *_ = await compare_and_store(pet, text, "discovery", "Red keys")
        assert not demo.matched_intents and seen.matched_intents == (item,)
        ids = {"demo": demo.event_id, "seen": seen.event_id, "story": "story"}
        assert len(set(ids.values())) == 3
        assert {row.event_id for row in memory.search(RID, "red keys")} == set(ids.values())
        if remove != "none":
            assert memory.forget_episode(RID, ids[remove])
        keep = {eid for name, eid in ids.items() if name != remove}

        def check_sources(db):
            assert not db.search(RID, "shelf")
            rows = db.search(RID, "red keys")
            assert {row.event_id for row in rows} == keep
            assert all(row.summary == text for row in rows)
            assert db.witnessed_episode_revision(RID, "story") is None
            for name, eid in ids.items():
                camera = name not in ("story", remove)
                assert (db.get_camera_provenance(RID, eid) is not None) == camera
                if camera:
                    assert db.witnessed_episode_revision(RID, eid) == (text, 0)

        check_sources(memory)
    finally:
        await pet.close()

    reopened = MemoryStore(cfg.memory_dir, robots)
    check_sources(reopened)
    for source in (("story", text), (demo.event_id, text), (seen.event_id, "Red keys elsewhere")):
        assert reopened.claim_standing_intent(item, "denied", source=source) is None
        assert reopened.get_standing_intent(item.id) == item
    claim = reopened.claim_standing_intent(item, "found", source=(seen.event_id, text))
    if remove == "seen":
        assert claim is None and reopened.get_standing_intent(item.id) == item
    else:
        assert claim and claim.state == "claimed" and claim.revision == item.revision + 1
        assert claim.delivery_count == 0 and claim.attempt_id == "found"
        assert reopened.get_standing_intent(item.id) == claim
    assert not speaker.spoken
