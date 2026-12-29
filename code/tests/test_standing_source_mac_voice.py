"""Current local Mac voice source admission, using the actual inert MacVoice owner."""

import asyncio
import base64
import json
import sqlite3
import sys
import time
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from threading import Event, get_ident

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.mac_voice import MacVoice
from desk_robot.runtime import Runtime
from desk_robot.speech_adapters import OllamaChat
from desk_robot.vision import SceneChange

CUE = "Operator reports a nearby whistle at the lamp."
OTHER = "Operator reports a distant clap by the window."
MESSAGE = "Water the mint when convenient."
REQUEST_ID = "original-reminder-request"
PCM = b"\x01\x00" * 320


async def until(predicate, timeout=3):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


@asynccontextmanager
async def open_mac(tmp_path, tokens, monkeypatch, *, scene=None, expired=False):
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config/virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "trials.csv",
            "pet_quiet_hours": None,
            **({"vision_model": "mock-vlm"} if scene is not None else {}),
        },
    )
    cfg.pet_autostart_enabled = False
    monkeypatch.delenv(cfg.speech_bridge_token_env, raising=False)
    entered, release = asyncio.Event(), asyncio.Event()
    wav = BytesIO()
    with wave.open(wav, "wb") as stream:
        stream.setparams((1, 2, 16000, 0, "NONE", ""))
        stream.writeframes(PCM)

    async def service(request):
        payload = json.loads(request.content)
        if request.url.path == "/api/chat":
            return httpx.Response(
                200,
                json={
                    "message": {
                        "content": json.dumps(
                            {
                                "action": "silence",
                            }
                        )
                    }
                },
            )
        assert request.url.path == "/v1/audio/speech"
        assert payload["input"] == MESSAGE
        entered.set()
        await release.wait()
        return httpx.Response(200, content=wav.getvalue())

    async with httpx.AsyncClient(
        transport=httpx.MockTransport(service), trust_env=False
    ) as provider:
        rt = await Runtime.create(cfg, chat=OllamaChat(cfg, provider), scene=scene)
        rt.conversation.speaker.client = provider
        if expired:
            rt.pet.max_observation_age = 1.5
        app = create_app(cfg, runtime=rt)
        out = []
        voice = MacVoice(rt, out.append)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app, raise_app_exceptions=False),
                base_url="http://127.0.0.1",
                trust_env=False,
                headers={"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]},
            ) as user,
        ):
            voice.attach()
            await voice.event(
                {
                    "event": "mic",
                    "epoch": rt.virtual_media.status(voice.rid)["mic_epoch"],
                    "status": "listening",
                }
            )
            try:
                yield rt, user, voice, out, entered, release
            finally:
                release.set()
                await voice.close()


@pytest.mark.parametrize("trigger", ["visual", "virtual", "sound"])
async def test_sound_report_cannot_substitute_for_sight(tmp_path, tokens, monkeypatch, trigger):
    async with open_mac(tmp_path, tokens, monkeypatch) as (rt, user, voice, out, entered, release):
        api = f"/v1/pet/{voice.rid}"
        (await user.post(api + "/start")).raise_for_status()
        await until(lambda: rt.pet.states[voice.rid].last_safety_ready is True)
        query = "whistle" if trigger == "sound" else "red keys"
        if trigger == "visual":
            from desk_robot.api_native_omni_routes import parse_spoken_reminder

            trigger, query, _ = parse_spoken_reminder(
                "Remind me when you see red keys to pack them"
            )
        created = await user.post(api + "/reminders", json={
            "scope": "private", "trigger_kind": trigger, "trigger_query": query,
            "message": MESSAGE,
        })
        intent_id = created.raise_for_status().json()["id"]
        report = await user.post(api + "/sound-event", json={
            "kind": "whistle", "description": "A whistle beside a photo of red keys.",
        })
        report.raise_for_status()

        def settled():
            return all(
                task.done() or meta[1] not in ("standing_intent", "standing_floor")
                for task, meta in rt.pet._owned_task_meta.items()
            )

        release.set()
        await until(lambda: any(cmd["op"] == "play" for cmd in out) or settled())
        plays = [cmd for cmd in out if cmd["op"] == "play"]
        for cmd in plays:
            await voice.event({"event": "ended", "id": cmd["id"], "played": True})
        await until(settled)
        records = (await user.get(api + "/reminders")).raise_for_status().json()["reminders"]
        row = next(row for row in records if row["id"] == intent_id)
        if trigger == "sound":
            assert entered.is_set() and len(plays) == 1
            assert (row["state"], row["delivery_count"]) == ("delivered", 1)
        else:
            assert not entered.is_set() and not plays
            assert (row["state"], row["delivery_count"]) == ("armed", 0)


@pytest.mark.parametrize(
    "change",
    [
        "fresh",
        "person_private",
        "person_shared",
        "unrelated",
        "delete",
        "same_text",
        "aba",
        "linked_witness",
        "invalid",
        "committed_failure",
        "target_cancel",
        "target_forget",
        "expired",
        "after_take",
        "pending_source",
        "pending_unrelated",
        "pending_target_cancel",
        "pending_other_target_cancel",
        "pending_target_forget",
        "pending_target_episode",
        "target_wrong_token",
        "target_failed",
        "target_after_take",
    ],
)
async def test_mac_first_transfer_source_and_existing_target_authority(
    tmp_path, tokens, monkeypatch, change
):
    async with open_mac(tmp_path, tokens, monkeypatch, expired=change == "expired") as (
        rt,
        user,
        voice,
        out,
        entered,
        release,
    ):
        rid = voice.rid
        api = f"/v1/pet/{rid}"
        speaker = rt.conversation.speaker

        def played():
            return [cmd for cmd in out if cmd["op"] == "play"]

        async def report(kind, text):
            return (
                (await user.post(api + "/sound-event", json={"kind": kind, "description": text}))
                .raise_for_status()
                .json()
            )

        async def records():
            return (await user.get(api + "/memories?limit=50")).raise_for_status().json()["records"]

        async def source_for(text, *, exclude=None):
            matching = [
                row
                for row in await records()
                if row["summary"] == text and row["event_id"] != exclude
            ]
            assert len(matching) == 1
            return matching[0]["event_id"]

        (await user.post(api + "/start")).raise_for_status()
        await until(lambda: rt.pet.states[rid].last_safety_ready is True)
        await report("sound_clap", OTHER)
        other = await source_for(OTHER)
        await until(lambda: rt.pet._speech_task is None or rt.pet._speech_task.done())
        # Let a prior normal same-text observation's optional social turn
        # settle before creating this reminder. The next genuine report has
        # a distinct persisted source but no concurrent optional model work;
        # this isolates the standing source owner from unrelated SQLite work.
        await report("whistle", CUE)
        prior = await source_for(CUE)
        await until(lambda: rt.pet._speech_task is None or rt.pet._speech_task.done())
        if change == "target_wrong_token":
            assert rt.memory.remember(
                rid,
                REQUEST_ID,
                "Operator requested watering.",
                kind="heard_human",
                source_robot=rid,
                witnessed=True,
                insert_token="2" * 32,
            )
        intent = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby whistle",
                        **({"scope": "shared"} if change == "person_shared" else {}),
                        "message": MESSAGE,
                        "source_event_id": REQUEST_ID,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        other_intent = None
        if change == "pending_other_target_cancel":
            other_intent = (
                (
                    await user.post(
                        api + "/reminders",
                        json={
                            "trigger_kind": "observation",
                            "trigger_query": "red notebook",
                            "message": "Other reminder.",
                            "source_event_id": "other-request",
                        },
                    )
                )
                .raise_for_status()
                .json()
            )
        await report("whistle", CUE)
        await asyncio.wait_for(entered.wait(), 2)
        source = await source_for(CUE, exclude=prior)
        claim = rt.memory.get_standing_intent(intent["id"])
        assert claim.state == "claimed" and claim.delivery_count == 0
        assert source not in {other, REQUEST_ID}
        assert speaker.last_playback_receipt_for(rid).utterance_id == claim.attempt_id
        assert not played()
        rejected = change in {
            "person_private",
            "delete",
            "same_text",
            "aba",
            "expired",
            "target_cancel",
            "target_forget",
            "pending_source",
            "committed_failure",
            "pending_target_cancel",
            "pending_target_forget",
            "pending_target_episode",
        }
        db = mutation = None
        reserve_started = Event()
        original_reserve = rt.memory.reserve_episode_mutation

        def observe_reservation(*args, **kwargs):
            reserve_started.set()
            return original_reserve(*args, **kwargs)

        try:
            if change in {"person_private", "person_shared"}:
                state = rt.pet.states[rid]
                rt.pet._consider_speech(
                    rid, SceneChange("person", "Someone came into view.", 0.99),
                    state.generation, camera_derived=True,
                )
                assert state.scene_checkpoint.change.kind == "person"
                assert state.scene_checkpoint.summary(rt.pet, rid) is not None
            elif change in {"delete", "unrelated"}:
                target = source if change == "delete" else other
                result = await user.delete(api + "/memories/" + target)
                assert result.raise_for_status().json()["removed"] == 1
            elif change in {"same_text", "aba", "invalid"}:
                if change == "aba":
                    (
                        await user.patch(api + "/memories/" + source, json={"summary": "Lamp."})
                    ).raise_for_status()
                response = await user.patch(
                    api + "/memories/" + source,
                    json={
                        "summary": " " if change == "invalid" else CUE,
                    },
                )
                if change == "invalid":
                    assert response.status_code == 422
                else:
                    assert response.raise_for_status().json()["corrected"] is (change == "aba")
            elif change == "committed_failure":
                with sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3")) as fault:
                    fault.execute(
                        "CREATE TRIGGER fail_source_edit BEFORE UPDATE OF summary "
                        "ON memories BEGIN SELECT RAISE(ABORT, 'fixture failure'); END"
                    )
                result = await user.patch(api + "/memories/" + source, json={"summary": "Updated."})
                assert result.status_code >= 500
                assert rt.memory.witnessed_episode_revision(rid, source) == (CUE, 1)
            elif change in {"linked_witness", "target_forget"}:
                target = source if change == "linked_witness" else REQUEST_ID
                (await user.post(api + "/forget", json={"event_ids": [target]})).raise_for_status()
                assert source in {row["event_id"] for row in await records()}
            elif change == "target_cancel":
                (await user.delete(api + "/reminders/" + intent["id"])).raise_for_status()
            elif change == "target_wrong_token":
                # A real stale conditional cleanup must preserve the
                # operator's existing request and its linked target.
                before = rt.memory.get_episode(rid, REQUEST_ID)
                assert before is not None
                assert not await asyncio.to_thread(
                    rt.memory.forget_episode,
                    rid,
                    REQUEST_ID,
                    if_insert_token="1" * 32,
                )
                assert rt.memory.get_episode(rid, REQUEST_ID) == before
            elif change == "target_failed":
                # Actual SQLite abort, not a fake API completion.
                with sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3")) as fault:
                    fault.execute(
                        "CREATE TRIGGER fail_target_cancel BEFORE UPDATE OF state "
                        "ON standing_intents WHEN NEW.state='canceled' "
                        "BEGIN SELECT RAISE(ABORT, 'fixture failure'); END"
                    )
                response = await user.delete(api + "/reminders/" + intent["id"])
                assert response.status_code >= 500
                assert rt.memory.get_standing_intent(intent["id"]) == claim
            elif change == "expired":
                await asyncio.sleep(1.6)
            elif change.startswith("pending_"):
                db = sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3"))
                db.execute("BEGIN IMMEDIATE")
                if change in {"pending_source", "pending_unrelated", "pending_target_episode"}:
                    monkeypatch.setattr(rt.memory, "reserve_episode_mutation", observe_reservation)
                    target = (
                        source
                        if change == "pending_source"
                        else other
                        if change == "pending_unrelated"
                        else REQUEST_ID
                    )
                    mutation = asyncio.create_task(user.delete(api + "/memories/" + target))
                else:
                    name = (
                        "cancel_standing_intent"
                        if change in {"pending_target_cancel", "pending_other_target_cancel"}
                        else "forget_linked_context"
                    )
                    original = getattr(rt.memory, name)

                    def entered_target(*args, **kwargs):
                        reserve_started.set()
                        return original(*args, **kwargs)

                    monkeypatch.setattr(rt.memory, name, entered_target)
                    request = (
                        user.delete(api + "/reminders/" + intent["id"])
                        if change == "pending_target_cancel"
                        else user.delete(api + "/reminders/" + other_intent["id"])
                        if change == "pending_other_target_cancel"
                        else user.post(api + "/forget", json={"event_ids": [REQUEST_ID]})
                    )
                    mutation = asyncio.create_task(request)
                await until(lambda: reserve_started.is_set() or mutation.done())
                assert not mutation.done(), mutation.result().text if mutation.done() else ""
                assert reserve_started.is_set()
                if change == "pending_other_target_cancel":
                    # The required mutation is owned/drained, not a blanket
                    # private-read fence on another still-current reminder.
                    pending = rt.conversation._has_pending_memory_mutations
                    assert callable(pending) and pending(), "Target write is not owned/drained"
                    assert rt._has_pending_memory_mutations is pending
                    assert not pending(rid)
            release.set()
            if change == "pending_source" or change.startswith("pending_target_"):
                # Exact source/target retirement fence precedes the worker's actual commit.
                await asyncio.sleep(0.08)
                assert not played()
                assert not mutation.done()
                db.rollback()
                result = (await asyncio.wait_for(mutation, 3)).raise_for_status().json()
                if change == "pending_target_episode":
                    # No original request episode is retained, but its linked
                    # target really was deleted; do not infer this from removed.
                    assert not result["removed"]
                if change == "pending_target_forget":
                    assert result["intents_removed"] == 1
            if not rejected:
                await until(lambda: bool(played()))
                (cmd,) = played()
                assert base64.b64decode(cmd["pcm"]) == PCM and cmd["rate"] == 16000
                if change == "after_take":
                    removed = await user.delete(api + "/memories/" + source)
                    assert removed.raise_for_status().json()["removed"] == 1
                if change == "target_after_take":
                    canceled = await user.delete(api + "/reminders/" + intent["id"])
                    assert canceled.raise_for_status().json()["state"] == "canceled"
                    await until(
                        lambda: any(
                            item["op"] == "stop" and item["id"] == cmd["id"] for item in out
                        )
                    )
                await voice.event({"event": "ended", "id": cmd["id"], "played": True})
                if change in {"pending_unrelated", "pending_other_target_cancel"}:
                    assert not mutation.done()
                    db.rollback()
                    result = (await asyncio.wait_for(mutation, 3)).raise_for_status().json()
                    if change == "pending_other_target_cancel":
                        assert result["state"] == "canceled" and result["id"] == other_intent["id"]
            if rejected:
                await until(
                    lambda: (
                        bool(played())
                        or all(
                            task.done() or meta[1] not in ("standing_intent", "standing_floor")
                            for task, meta in rt.pet._owned_task_meta.items()
                        )
                    )
                )
                assert not played()
            await until(
                lambda: all(
                    task.done() or meta[1] not in ("standing_intent", "standing_floor")
                    for task, meta in rt.pet._owned_task_meta.items()
                )
            )
            row = rt.memory.get_standing_intent(intent["id"])
            assert bool(played()) is (not rejected)
            if change in {"target_forget", "pending_target_forget", "pending_target_episode"}:
                assert row is None
            elif change in {"target_cancel", "pending_target_cancel", "target_after_take"}:
                assert row.state == "canceled" and row.delivery_count == 0
            elif rejected:
                assert row.state == "armed" and row.delivery_count == 0 and row.attempt_id is None
            else:
                assert row.state == "delivered" and row.delivery_count == 1
            assert speaker.last_playback_confirmed_for(rid) is (
                not rejected and change != "target_after_take"
            )
            assert not rt.settings.robot(rid).motion_enabled
        finally:
            if db:
                db.rollback()
                db.close()
            if mutation is not None:
                await asyncio.gather(mutation, return_exceptions=True)


@pytest.mark.parametrize("source_change", ["fresh", "webcam", "consent_regrant"])
async def test_mac_virtual_camera_original_grant(tmp_path, tokens, monkeypatch, source_change):
    import re

    from desk_robot.virtual_desk import HonestDeskVision

    async with open_mac(tmp_path, tokens, monkeypatch, scene=HonestDeskVision()) as (
        rt,
        user,
        voice,
        out,
        entered,
        release,
    ):
        rid = voice.rid
        api, ui = f"/v1/pet/{rid}", f"/ui/api/pet/{rid}"
        page = (await user.get("/ui")).raise_for_status()
        csrf = {
            "X-Desk-Robot-UI-CSRF": re.search(
                r'name="desk-robot-csrf" content="([^"]+)"',
                page.text,
            ).group(1)
        }

        async def ui_post(suffix, payload):
            return (
                (await user.post(ui + suffix, headers=csrf, json=payload)).raise_for_status().json()
            )

        def played():
            return [cmd for cmd in out if cmd["op"] == "play"]

        async def settled():
            await until(
                lambda: all(
                    task.done() or meta[1] not in ("standing_intent", "standing_floor")
                    for task, meta in rt.pet._owned_task_meta.items()
                )
            )

        rt.pet.interval = 0.08
        await ui_post(
            "/desk/action",
            {"action": "move_object", "name": "wrapped candy", "x_mm": 400, "y_mm": 328},
        )
        await ui_post(
            "/desk/action", {"action": "set_occluded", "name": "wrapped candy", "occluded": True}
        )
        virtual = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "virtual",
                        "trigger_query": "yellow",
                        "message": MESSAGE,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        real = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "yellow",
                        "message": "Pack the actual object.",
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        (await user.post(api + "/start")).raise_for_status()
        await until(
            lambda: (
                rt.pet.states[rid].gate._baseline is not None
                and rt.pet.states[rid].last_safety_ready is True
            )
        )
        await ui_post(
            "/desk/action", {"action": "set_occluded", "name": "wrapped candy", "occluded": False}
        )
        await asyncio.wait_for(entered.wait(), 8)
        claim = rt.memory.get_standing_intent(virtual["id"])
        assert claim.state == "claimed" and not played()
        records = (await user.get(api + "/memories")).raise_for_status().json()["records"]
        assert any(row["kind"] == "object" and "yellow" in row["summary"] for row in records)
        old_epoch = rt.virtual_media.desk_epoch(rid)
        if source_change == "webcam":
            await ui_post("/media/source", {"source": "webcam"})
            assert rt.virtual_media.desk_epoch(rid) not in (None, old_epoch)
        elif source_change == "consent_regrant":
            await ui_post("/permissions", {"camera_enabled": False})
            assert rt.virtual_media.desk_epoch(rid) not in (None, old_epoch)
            await ui_post("/permissions", {"camera_enabled": True})
            assert rt.virtual_media.desk_epoch(rid) != old_epoch
        release.set()
        if source_change == "fresh":
            await until(lambda: bool(played()))
            (cmd,) = played()
            assert base64.b64decode(cmd["pcm"]) == PCM
            await voice.event({"event": "ended", "id": cmd["id"], "played": True})
        if source_change != "fresh":
            await until(
                lambda: (
                    bool(played())
                    or all(
                        task.done() or meta[1] not in ("standing_intent", "standing_floor")
                        for task, meta in rt.pet._owned_task_meta.items()
                    )
                )
            )
            assert not played()
        await settled()
        row = rt.memory.get_standing_intent(virtual["id"])
        assert row.state == ("delivered" if source_change == "fresh" else "armed")
        assert row.delivery_count == int(source_change == "fresh")
        assert bool(played()) is (source_change == "fresh")
        assert rt.memory.get_standing_intent(real["id"]).state == "armed"
        assert not rt.settings.robot(rid).motion_enabled


async def test_mac_known_unsent_settlement_owned_through_close_and_repeated_cancel(
    tmp_path,
    tokens,
    monkeypatch,
):
    async with open_mac(tmp_path, tokens, monkeypatch, expired=True) as (
        rt,
        user,
        voice,
        out,
        entered,
        release,
    ):
        rid = voice.rid
        api = f"/v1/pet/{rid}"
        (await user.post(api + "/start")).raise_for_status()
        await until(lambda: rt.pet.states[rid].last_safety_ready is True)
        saved = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby whistle",
                        "message": MESSAGE,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        (
            await user.post(api + "/sound-event", json={"kind": "whistle", "description": CUE})
        ).raise_for_status()
        await asyncio.wait_for(entered.wait(), 2)
        assert rt.memory.get_standing_intent(saved["id"]).state == "claimed"
        worker_entered, worker_finished = Event(), Event()
        original_release = rt.memory.release_standing_intent_claim

        def observe(*args, **kwargs):
            worker_entered.set()
            try:
                return original_release(*args, **kwargs)
            finally:
                worker_finished.set()

        monkeypatch.setattr(rt.memory, "release_standing_intent_claim", observe)
        await asyncio.sleep(1.6)
        db = sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3"))
        shutdown = second = None
        try:
            db.execute("BEGIN IMMEDIATE")
            release.set()
            await until(worker_entered.is_set)
            assert not worker_finished.is_set()
            (owner,) = (
                task
                for task, meta in rt.pet._owned_task_meta.items()
                if meta == (rid, "standing_intent")
            )
            owner.cancel()
            await asyncio.sleep(0.03)
            owner.cancel()
            await asyncio.sleep(0.03)
            assert not owner.done(), "Native settlement still owned on repeated cancellation"
            shutdown = asyncio.create_task(rt.close())
            second = asyncio.create_task(rt.close())
            await asyncio.sleep(0.02)
            second.cancel()
            await asyncio.sleep(0.15)
            assert not getattr(rt, "process_shutdown_confirmed", False)
            assert not worker_finished.is_set()
            db.rollback()
            await asyncio.wait_for(shutdown, 3)
            with pytest.raises(asyncio.CancelledError):
                await second
            await until(worker_finished.is_set)
            row = rt.memory.get_standing_intent(saved["id"])
            assert row.state == "armed" and row.delivery_count == 0 and row.attempt_id is None
            assert not any(cmd["op"] == "play" for cmd in out)
            assert rt.process_shutdown_confirmed
        finally:
            db.rollback()
            db.close()
            if shutdown is not None:
                await asyncio.gather(shutdown, second, return_exceptions=True)


@pytest.mark.parametrize(
    "boundary",
    [
        "deleted_before_claim",
        "edited_before_claim",
        "no_store",
        "locked_stop",
        "cancel_claim",
        "quiet_cycle_claim",
        "target_cancel_claim",
    ],
)
async def test_mac_actual_source_insert_and_claim_owner(tmp_path, tokens, monkeypatch, boundary):
    async with open_mac(tmp_path, tokens, monkeypatch) as (rt, user, voice, out, entered, release):
        rid = voice.rid
        api = f"/v1/pet/{rid}"

        async def report():
            return (
                await user.post(api + "/sound-event", json={"kind": "whistle", "description": CUE})
            ).raise_for_status()

        (await user.post(api + "/start")).raise_for_status()
        await until(lambda: rt.pet.states[rid].last_safety_ready is True)
        await report()
        await until(lambda: rt.pet._speech_task is None or rt.pet._speech_task.done())
        saved = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby whistle",
                        "message": MESSAGE,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        source_stored, release_source = asyncio.Event(), asyncio.Event()
        claim_committed, release_claim = Event(), Event()
        original_store = rt.pet._store_observation
        original_claim = rt.memory.claim_standing_intent
        source_id = None

        async def held_store(robot, change, **kwargs):
            nonlocal source_id
            value = await original_store(robot, change, **kwargs)
            if change.kind == "whistle" and not source_stored.is_set():
                source_id = value.event_id if value is not None else None
                source_stored.set()
                await release_source.wait()
            return value

        def held_claim(*args, **kwargs):
            value = original_claim(*args, **kwargs)
            if value is not None and not claim_committed.is_set():
                claim_committed.set()
                assert release_claim.wait(3)
            return value

        monkeypatch.setattr(rt.pet, "_store_observation", held_store)
        if boundary in {"cancel_claim", "quiet_cycle_claim", "target_cancel_claim"}:
            monkeypatch.setattr(rt.memory, "claim_standing_intent", held_claim)
        db = report_task = None
        try:
            if boundary == "no_store":
                with sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3")) as fault:
                    fault.execute(
                        "CREATE TRIGGER ignore_source_fixture BEFORE INSERT ON memories "
                        "WHEN NEW.summary = 'Operator reports a nearby whistle at the lamp.' "
                        "BEGIN SELECT RAISE(IGNORE); END"
                    )
            report_task = asyncio.create_task(report())
            await asyncio.wait_for(source_stored.wait(), 2)
            if boundary == "no_store":
                assert source_id is None
            else:
                assert source_id is not None
                rows = (await user.get(api + "/memories")).raise_for_status().json()["records"]
                assert any(row["event_id"] == source_id and row["summary"] == CUE for row in rows)
            if boundary == "deleted_before_claim":
                removed = await user.delete(api + "/memories/" + source_id)
                assert removed.raise_for_status().json()["removed"] == 1
            elif boundary == "edited_before_claim":
                corrected = await user.patch(api + "/memories/" + source_id, json={"summary": CUE})
                assert not corrected.raise_for_status().json()["corrected"]
            elif boundary == "locked_stop":
                db = sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3"))
                db.execute("BEGIN IMMEDIATE")
            release_source.set()
            await asyncio.wait_for(report_task, 2)
            if boundary == "locked_stop":
                await until(lambda: rt.memory_admission.metrics()["pending_count"] >= 1)
                started = time.monotonic()
                stop = await user.post(f"/v1/robots/{rid}/stop")
                assert stop.status_code == 200, stop.text
                assert time.monotonic() - started < 1
                assert rt.memory_admission.metrics()["pending_count"] >= 1
                db.rollback()
            elif boundary == "cancel_claim":
                await until(claim_committed.is_set)
                (owner,) = (
                    task
                    for task, meta in rt.pet._owned_task_meta.items()
                    if meta == (rid, "standing_intent") and not task.done()
                )
                owner.cancel()
                await asyncio.sleep(0.03)
                owner.cancel()
                release_claim.set()
                with pytest.raises(asyncio.CancelledError):
                    await asyncio.wait_for(owner, 2)
            elif boundary == "target_cancel_claim":
                # Real cancellation transaction after claim commit but before
                # its receipt binds in the matcher. The direct store owner is
                # the same owner used by the authorized Remind cancel tool.
                await until(claim_committed.is_set)
                old_claim = rt.memory.get_standing_intent(saved["id"])
                assert old_claim.state == "claimed"
                canceled = await asyncio.to_thread(
                    rt.memory.cancel_standing_intent,
                    rid,
                    saved["id"],
                )
                assert canceled.state == "canceled" and canceled.revision == old_claim.revision + 1
                release_claim.set()
            elif boundary == "quiet_cycle_claim":
                # The exact claim committed, but its owner has not resumed.
                # Explicit Quiet on/off must retire that original acquisition.
                await until(claim_committed.is_set)
                state = rt.pet.states[rid]
                original_generation = state.generation
                original_quiet_revision = state.quiet_revision
                assert rt.memory.get_standing_intent(saved["id"]).state == "claimed"
                (await user.post(api + "/quiet", json={"quiet": True})).raise_for_status()
                (await user.post(api + "/quiet", json={"quiet": False})).raise_for_status()
                assert state.enabled and not state.quiet
                assert state.generation == original_generation
                assert state.quiet_revision == original_quiet_revision + 2
                release_claim.set()
                await until(
                    lambda: (
                        entered.is_set()
                        or all(
                            task.done() or meta[1] not in ("standing_intent", "standing_floor")
                            for task, meta in rt.pet._owned_task_meta.items()
                        )
                    )
                )
                assert not entered.is_set(), "Quiet cycle retired the old source before synthesis"
            await until(
                lambda: all(
                    task.done() or meta[1] not in ("standing_intent", "standing_floor")
                    for task, meta in rt.pet._owned_task_meta.items()
                )
            )
            row = rt.memory.get_standing_intent(saved["id"])
            assert row.state == ("canceled" if boundary == "target_cancel_claim" else "armed")
            assert row.delivery_count == 0 and row.attempt_id is None
            assert not entered.is_set()
            assert not any(cmd["op"] == "play" for cmd in out)
            if boundary not in {"locked_stop", "target_cancel_claim"}:
                if boundary == "no_store":
                    with sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3")) as fault:
                        fault.execute("DROP TRIGGER ignore_source_fixture")
                # A distinct current acquisition of the same cue still qualifies.
                release.set()
                await report()
                await until(lambda: any(cmd["op"] == "play" for cmd in out))
                (cmd,) = (cmd for cmd in out if cmd["op"] == "play")
                await voice.event({"event": "ended", "id": cmd["id"], "played": True})
                await until(lambda: rt.memory.get_standing_intent(saved["id"]).state == "delivered")
        finally:
            release_claim.set()
            release_source.set()
            if db:
                db.rollback()
                db.close()
            if report_task:
                await asyncio.gather(report_task, return_exceptions=True)


@pytest.mark.parametrize("locked", [False, True])
async def test_mac_target_permission_never_reads_sqlite_on_stop_loop(
    tmp_path, tokens, monkeypatch, locked
):
    async with open_mac(tmp_path, tokens, monkeypatch) as (rt, user, voice, out, entered, release):
        rid = voice.rid
        api = f"/v1/pet/{rid}"
        (await user.post(api + "/start")).raise_for_status()
        await until(lambda: rt.pet.states[rid].last_safety_ready is True)

        async def report():
            return (
                await user.post(
                    api + "/sound-event",
                    json={
                        "kind": "whistle",
                        "description": CUE,
                    },
                )
            ).raise_for_status()

        await report()
        await until(lambda: rt.pet._speech_task is None or rt.pet._speech_task.done())
        saved = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby whistle",
                        "message": MESSAGE,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        await report()
        await asyncio.wait_for(entered.wait(), 2)
        assert rt.memory.get_standing_intent(saved["id"]).state == "claimed"
        original = rt.memory.get_standing_intent
        loop_id = get_ident()
        synchronous_reads = []

        def observed(*args, **kwargs):
            if get_ident() == loop_id:
                synchronous_reads.append(args)
            return original(*args, **kwargs)

        monkeypatch.setattr(rt.memory, "get_standing_intent", observed)
        child = None
        try:
            if locked:
                # Separate genuine SQLite writer; no fake permission callback.
                child = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-c",
                    "import sqlite3,sys,time; "
                    "db=sqlite3.connect(sys.argv[1]); db.execute('BEGIN EXCLUSIVE'); "
                    "print('ready',flush=True); time.sleep(.65); db.rollback()",
                    str(rt.settings.memory_dir / (rid + ".sqlite3")),
                    stdout=asyncio.subprocess.PIPE,
                )
                assert (await asyncio.wait_for(child.stdout.readline(), 2)).strip() == b"ready"
            started = time.monotonic()
            heartbeat = asyncio.get_running_loop().create_future()
            stop_started = []

            async def stop():
                stop_started.append(time.monotonic())
                return await user.post(f"/v1/robots/{rid}/stop")

            release.set()
            stopped = asyncio.create_task(stop())
            asyncio.get_running_loop().call_soon(lambda: heartbeat.set_result(time.monotonic()))
            tick = await asyncio.wait_for(heartbeat, 2)
            assert (await asyncio.wait_for(stopped, 3)).raise_for_status().json()["ok"]
            assert not synchronous_reads, "Target playback permission must be metadata-only"
            assert tick - started < 0.25 and stop_started[0] - started < 0.25
            assert not rt.conversation.speaker.last_playback_confirmed_for(rid)
        finally:
            if child is not None:
                await child.wait()


async def test_detached_reminder_cancel_stays_owned_until_native_commit(
    tmp_path, tokens, monkeypatch
):
    async with open_mac(tmp_path, tokens, monkeypatch) as (rt, user, voice, _, _, _):
        rid = voice.rid
        api = f"/v1/pet/{rid}"
        saved = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby whistle",
                        "message": MESSAGE,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        worker_started, worker_finished = Event(), Event()
        original = rt.memory.cancel_standing_intent

        def observe(*args, **kwargs):
            worker_started.set()
            try:
                return original(*args, **kwargs)
            finally:
                worker_finished.set()

        monkeypatch.setattr(rt.memory, "cancel_standing_intent", observe)
        db = sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3"))
        request = shutdown = None
        try:
            db.execute("BEGIN IMMEDIATE")
            request = asyncio.create_task(user.delete(api + "/reminders/" + saved["id"]))
            await until(worker_started.is_set)
            request.cancel()
            with pytest.raises(asyncio.CancelledError):
                await request
            shutdown = asyncio.create_task(rt.close())
            await asyncio.sleep(0.15)
            assert not worker_finished.is_set()
            assert not shutdown.done() and not getattr(rt, "process_shutdown_confirmed", False)
            db.rollback()
            await asyncio.wait_for(shutdown, 3)
            assert worker_finished.is_set() and rt.process_shutdown_confirmed
            actual = rt.memory.get_standing_intent(saved["id"])
            assert actual.state == "canceled" and actual.revision == saved["revision"] + 1
            assert actual.delivery_count == 0
        finally:
            db.rollback()
            db.close()
            if request is not None:
                await asyncio.gather(request, return_exceptions=True)
            if shutdown is not None:
                await asyncio.gather(shutdown, return_exceptions=True)


async def test_actual_locked_target_delete_returns_redacted_503_and_leaves_fresh_cue(
    tmp_path, tokens, monkeypatch
):
    async with open_mac(tmp_path, tokens, monkeypatch) as (rt, user, voice, out, entered, release):
        rid = voice.rid
        api = f"/v1/pet/{rid}"
        (await user.post(api + "/start")).raise_for_status()
        await until(lambda: rt.pet.states[rid].last_safety_ready is True)
        await user.post(api + "/sound-event", json={"kind": "whistle", "description": CUE})
        await until(lambda: rt.pet._speech_task is None or rt.pet._speech_task.done())
        saved = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby whistle",
                        "message": MESSAGE,
                    },
                )
            )
            .raise_for_status()
            .json()
        )
        db = sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3"))
        try:
            db.execute("BEGIN IMMEDIATE")
            started = time.monotonic()
            error = await asyncio.wait_for(user.delete(api + "/reminders/" + saved["id"]), 5)
            duration = time.monotonic() - started
            assert duration >= 2.8
            assert db.in_transaction
        finally:
            db.rollback()
            db.close()
        # Existing worker owner may have been either rejected or actually
        # failed; neither may permanently retire the surviving target.
        before = rt.memory.get_standing_intent(saved["id"])
        assert before.state == "armed" and before.revision == saved["revision"]
        pending = rt.conversation._has_pending_memory_mutations
        assert callable(pending) and not pending()
        fresh = CUE + " Again."
        (
            await user.post(api + "/sound-event", json={"kind": "whistle", "description": fresh})
        ).raise_for_status()
        await asyncio.wait_for(entered.wait(), 2)
        release.set()
        await until(lambda: any(cmd["op"] == "play" for cmd in out))
        (cmd,) = (c for c in out if c["op"] == "play")
        await voice.event({"event": "ended", "id": cmd["id"], "played": True})
        await until(lambda: rt.memory.get_standing_intent(saved["id"]).state == "delivered")
        assert rt.memory.get_standing_intent(saved["id"]).delivery_count == 1
        print(
            "ACTUAL_LOCKED_DELETE",
            error.status_code,
            repr(error.text),
            round(duration, 3),
            "fresh_count1",
        )
        assert error.status_code == 503
        assert error.json() == {"detail": "Local memory unavailable"}
