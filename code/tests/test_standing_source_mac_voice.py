"""Current local Mac voice source admission, using the actual inert MacVoice owner."""

import asyncio
import base64
import json
import sqlite3
import time
import wave
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from threading import Event

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.config import load_settings
from desk_robot.mac_voice import MacVoice
from desk_robot.runtime import Runtime
from desk_robot.speech_adapters import OllamaChat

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


@pytest.mark.parametrize(
    "change",
    [
        "fresh",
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
        intent = (
            (
                await user.post(
                    api + "/reminders",
                    json={
                        "trigger_kind": "observation",
                        "trigger_query": "nearby whistle",
                        "message": MESSAGE,
                        "source_event_id": REQUEST_ID,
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
            "delete",
            "same_text",
            "aba",
            "expired",
            "target_cancel",
            "target_forget",
            "pending_source",
            "committed_failure",
        }
        db = mutation = None
        reserve_started = Event()
        original_reserve = rt.memory.reserve_episode_mutation

        def observe_reservation(*args, **kwargs):
            reserve_started.set()
            return original_reserve(*args, **kwargs)

        try:
            if change in {"delete", "unrelated"}:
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
            elif change == "expired":
                await asyncio.sleep(1.6)
            elif change in {"pending_source", "pending_unrelated"}:
                db = sqlite3.connect(rt.settings.memory_dir / (rid + ".sqlite3"))
                db.execute("BEGIN IMMEDIATE")
                monkeypatch.setattr(rt.memory, "reserve_episode_mutation", observe_reservation)
                target = source if change == "pending_source" else other
                mutation = asyncio.create_task(user.delete(api + "/memories/" + target))
                await until(lambda: reserve_started.is_set() or mutation.done())
                assert not mutation.done(), mutation.result().text if mutation.done() else ""
                assert reserve_started.is_set()
            release.set()
            if change == "pending_source":
                # Source retirement fence precedes the worker's actual commit.
                await asyncio.sleep(0.08)
                assert not played()
                assert not mutation.done()
                db.rollback()
                (await asyncio.wait_for(mutation, 3)).raise_for_status()
            if not rejected:
                await until(lambda: bool(played()))
                (cmd,) = played()
                assert base64.b64decode(cmd["pcm"]) == PCM and cmd["rate"] == 16000
                if change == "after_take":
                    removed = await user.delete(api + "/memories/" + source)
                    assert removed.raise_for_status().json()["removed"] == 1
                await voice.event({"event": "ended", "id": cmd["id"], "played": True})
                if change == "pending_unrelated":
                    assert not mutation.done()
                    db.rollback()
                    (await asyncio.wait_for(mutation, 3)).raise_for_status()
            if rejected:
                await until(
                    lambda: (
                        bool(played())
                        or all(
                            task.done() or meta[1] != "standing_intent"
                            for task, meta in rt.pet._owned_task_meta.items()
                        )
                    )
                )
                assert not played()
            await until(
                lambda: all(
                    task.done() or meta[1] != "standing_intent"
                    for task, meta in rt.pet._owned_task_meta.items()
                )
            )
            row = rt.memory.get_standing_intent(intent["id"])
            assert bool(played()) is (not rejected)
            if change == "target_forget":
                assert row is None
            elif change == "target_cancel":
                assert row.state == "canceled" and row.delivery_count == 0
            elif rejected:
                assert row.state == "armed" and row.delivery_count == 0 and row.attempt_id is None
            else:
                assert row.state == "delivered" and row.delivery_count == 1
            assert speaker.last_playback_confirmed_for(rid) is (not rejected)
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
                    task.done() or meta[1] != "standing_intent"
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
            assert rt.virtual_media.desk_epoch(rid) is None
        elif source_change == "consent_regrant":
            await ui_post("/permissions", {"camera_enabled": False})
            assert rt.virtual_media.desk_epoch(rid) is None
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
                        task.done() or meta[1] != "standing_intent"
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
                source_id = value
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
        if boundary in {"cancel_claim", "quiet_cycle_claim"}:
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
                    lambda: entered.is_set()
                    or all(
                        task.done() or meta[1] != "standing_intent"
                        for task, meta in rt.pet._owned_task_meta.items()
                    )
                )
                assert not entered.is_set(), "Quiet cycle retired the old source before synthesis"
            await until(
                lambda: all(
                    task.done() or meta[1] != "standing_intent"
                    for task, meta in rt.pet._owned_task_meta.items()
                )
            )
            row = rt.memory.get_standing_intent(saved["id"])
            assert row.state == "armed" and row.delivery_count == 0 and row.attempt_id is None
            assert not entered.is_set()
            assert not any(cmd["op"] == "play" for cmd in out)
            if boundary != "locked_stop":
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
