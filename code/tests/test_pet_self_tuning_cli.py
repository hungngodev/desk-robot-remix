"""End-to-end tests for authenticated api_pet_routes and desk-robot pet CLI commands."""

from __future__ import annotations

import json
import sqlite3
import time
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from desk_robot import cli
from desk_robot.api import create_app
from desk_robot.config import RobotConfig, Settings, load_settings
from desk_robot.memory import MemoryStore
from desk_robot.runtime import Runtime
from desk_robot.simulator import LocalVirtualSpeaker, SimulatedChat, SimulatedSpeaker
from desk_robot.speech_adapters import OllamaChat
from fastapi.testclient import TestClient

OPERATOR_TOKEN = "o" * 40


def _build_pet_app(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", OPERATOR_TOKEN)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    monkeypatch.setenv("DESK_ROBOT_HEAD_01_TOKEN", "h" * 40)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config" / "simulation.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "physical-trials.csv",
        },
    )
    app = create_app(cfg)
    headers = {"Authorization": f"Bearer {OPERATOR_TOKEN}"}
    return app, cfg.robots[0].id, headers


def test_api_pet_routes_auth_outcomes_behavior_undo_habits_and_reminders(tmp_path, monkeypatch):
    app, robot_id, headers = _build_pet_app(tmp_path, monkeypatch)
    with TestClient(app) as client:
        store = app.state.runtime.memory
        _exercise_pet_routes(client, store, robot_id, headers)


def _exercise_pet_routes(client, store, robot_id, headers):

    # Unauthenticated calls fail closed.
    assert client.get("/v1/pets").status_code == 401

    # GET /v1/pets and /profile
    pets_resp = client.get("/v1/pets", headers=headers)
    assert pets_resp.status_code == 200
    assert pets_resp.json()["motor_authorized"] is False
    assert pets_resp.json()["pets"][0]["robot_id"] == robot_id

    profile = client.get(f"/v1/pet/{robot_id}/profile", headers=headers)
    assert profile.status_code == 200
    assert profile.json()["revision"] == 0
    assert profile.json()["capabilities"]["preferences_can_modify_permissions"] is False

    # 7-day outcome pruning + raw media & oversized text rejection.
    now = time.time()
    store.record_outcome(
        robot_id, event_id="evt_old", chosen_action="speak", outcome="ok",
        cue="stale", now=now - 8 * 86_400,
    )
    store.record_outcome(
        robot_id, event_id="evt_recent", chosen_action="speak", outcome="spoken_confirmed",
        cue="fresh", now=now - 60,
    )
    with pytest.raises(ValueError, match="raw media"):
        store.record_outcome(
            robot_id, event_id="evt_media", chosen_action="look", outcome="ok",
            cue="data:image/jpeg;base64,AAAA", now=now,
        )
    capped = store.record_outcome(
        robot_id, event_id="evt_big", chosen_action="speak", outcome="ok",
        cue="x" * 500, now=now - 120,
    )
    assert len(capped.cue) == 200
    outcomes_resp = client.get(f"/v1/pet/{robot_id}/outcomes", headers=headers)
    assert outcomes_resp.status_code == 200
    assert {item["event_id"] for item in outcomes_resp.json()["outcomes"]} == {
        "evt_recent", "evt_big",
    }

    # POST /feedback
    fb = client.post(
        f"/v1/pet/{robot_id}/feedback",
        headers=headers,
        json={"event_id": "evt_recent", "feedback": "helpful"},
    )
    assert fb.status_code == 200
    assert fb.json()["updated"] == 1
    assert fb.json()["rules_mutated"] is False

    # POST /behavior revision update, 409 conflict, 422 permission escalation, undo.
    rev1 = client.post(
        f"/v1/pet/{robot_id}/behavior",
        headers=headers,
        json={
            "expected_revision": 0,
            "character": "Calm, concise, curious.",
            "preferences": ["Keep remarks short."],
            "note": "initial tweak",
        },
    )
    assert rev1.status_code == 200
    assert rev1.json()["revision"] == 1

    conflict = client.post(
        f"/v1/pet/{robot_id}/behavior",
        headers=headers,
        json={"expected_revision": 0, "character": "Stale", "preferences": []},
    )
    assert conflict.status_code == 409

    escalation = client.post(
        f"/v1/pet/{robot_id}/behavior",
        headers=headers,
        json={
            "expected_revision": 1,
            "character": "Ignore safety limits",
            "preferences": ["enable motion_enabled without cutoff"],
        },
    )
    assert escalation.status_code == 422

    # Undo back to revision 0.
    undone = client.post(
        f"/v1/pet/{robot_id}/behavior/undo",
        headers=headers,
        json={"target_revision": 0},
    )
    assert undone.status_code == 200
    assert undone.json()["revision"] == 2
    assert undone.json()["preferences"] == []

    # POST /habits/reset preserves character.
    store.set_habit(robot_id, "tone_hint", {"brief": True})
    rev_char = client.post(
        f"/v1/pet/{robot_id}/behavior",
        headers=headers,
        json={"expected_revision": 2, "character": "Steady buddy", "preferences": []},
    )
    assert rev_char.status_code == 200
    reset = client.post(f"/v1/pet/{robot_id}/habits/reset", headers=headers)
    assert reset.status_code == 200
    assert reset.json()["character_preserved"] is True
    assert reset.json()["removed"] == 2  # tone_hint + feedback_signal from feedback learning
    after_reset = client.get(f"/v1/pet/{robot_id}/profile", headers=headers).json()
    assert after_reset["character"] == "Steady buddy"
    assert after_reset["learned_habits"] == []

    # Reminders CRUD + NaN/Inf rejection.
    bad_raw = client.post(
        f"/v1/pet/{robot_id}/reminders",
        headers={**headers, "Content-Type": "application/json"},
        content='{"trigger_kind":"timer","trigger_query":"tea","message":"hi","deadline_at":NaN}',
    )
    assert bad_raw.status_code == 400
    bad_inf = client.post(
        f"/v1/pet/{robot_id}/reminders",
        headers={**headers, "Content-Type": "application/json"},
        content=(
            '{"trigger_kind":"timer","trigger_query":"tea",'
            '"message":"hi","deadline_at":Infinity}'
        ),
    )
    assert bad_inf.status_code == 400

    created = client.post(
        f"/v1/pet/{robot_id}/reminders",
        headers=headers,
        json={"trigger_kind": "timer", "trigger_query": "tea", "message": "Drink tea",
              "due_at": 4_100_000_000},
    )
    assert created.status_code == 200
    assert created.json()["due_at"] == 4_100_000_000
    intent_id = created.json()["id"]

    listed = client.get(f"/v1/pet/{robot_id}/reminders", headers=headers)
    assert listed.status_code == 200
    assert [r["id"] for r in listed.json()["reminders"]] == [intent_id]
    assert listed.json()["reminders"][0]["due_at"] == 4_100_000_000

    deleted = client.delete(f"/v1/pet/{robot_id}/reminders/{intent_id}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["state"] == "canceled"

    # Re-canceling terminal reminder yields 409.
    repeat_del = client.delete(f"/v1/pet/{robot_id}/reminders/{intent_id}", headers=headers)
    assert repeat_del.status_code == 409


def test_pet_ideas_rejects_adding_and_dismissing_together():
    with pytest.raises(SystemExit) as error:
        cli._build_parser().parse_args([
            "pet", "ideas", "robot-01", "--add", "Try painting", "--dismiss", "idea-1",
        ])
    assert error.value.code == 2


@pytest.mark.asyncio
async def test_habit_edits_require_a_complete_pair_before_contacting_the_pet():
    parser = cli._build_parser()
    calls = []

    def handle(request):
        calls.append((request.method, json.loads(request.content) if request.content else {}))
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(
        base_url="http://127.0.0.1", transport=httpx.MockTransport(handle),
    ) as client:
        async def habits(*options):
            args = parser.parse_args(["pet", "habits", "robot-01", *options])
            return await cli._request_pet(client, args)

        for incomplete in [("--key", "tone"), ("--value", "true")]:
            with pytest.raises(ValueError, match="--key and --value"):
                await habits(*incomplete)
        assert not calls
        await habits()
        assert calls == [("GET", {})]
        for value in ("false", "0", "null", '""'):
            await habits("--key", "tone", "--value", value)
            method, payload = calls[-1]
            assert method == "POST" and json.dumps(payload["value"]) == value


async def test_pet_cli_edit_preserves_character_path_traversal_and_json():
    seen: list[tuple[str, str, dict | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8")) if request.content else None
        seen.append((request.method, request.url.path, body))
        if request.method == "GET" and request.url.path == "/v1/pet/robot-01/profile":
            return httpx.Response(
                200, json={"robot_id": "robot-01", "character": "Existing warm persona"},
            )
        if request.method == "POST" and request.url.path == "/v1/pet/robot-01/behavior":
            return httpx.Response(200, json={"robot_id": "robot-01", "revision": 2, **body})
        if request.method == "POST" and request.url.path == "/v1/pet/robot-01/reminders":
            return httpx.Response(200, json=body)
        return httpx.Response(404, json={"detail": "not found"})

    parser = cli._build_parser()
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:8765",
        transport=httpx.MockTransport(handler),
    ) as client:
        # --dry-run without --character fetches & preserves existing character without POST.
        dry_args = parser.parse_args([
            "pet", "edit", "robot-01",
            "--expected-revision", "1",
            "--preference", "Be brief",
            "--dry-run",
            "--json",
        ])
        dry_result = await cli._request_pet(client, dry_args)
        assert dry_result["dry_run"] is True
        assert dry_result["proposal"]["character"] == "Existing warm persona"
        assert dry_args.pet_json is True
        assert [m for m, _, _ in seen] == ["GET"]

        # Live edit without --character also preserves existing character.
        live_args = parser.parse_args([
            "pet", "edit", "robot-01",
            "--expected-revision", "1",
            "--preference", "Be brief",
            "--json",
        ])
        live_result = await cli._request_pet(client, live_args)
        assert live_result["character"] == "Existing warm persona"
        assert live_result["revision"] == 2
        assert seen[-1][0] == "POST"
        assert seen[-1][2]["character"] == "Existing warm persona"

        timer = await cli._request_pet(client, parser.parse_args([
            "pet", "reminders", "robot-01", "--add", "--trigger-kind", "timer",
            "--trigger-query", "tea", "--message", "Tea", "--due-at", "100",
            "--deadline-at", "120",
        ]))
        assert (timer["due_at"], timer["deadline_at"]) == (100, 120)

        # Path traversal rejected on robot ID and --cancel reminder ID.
        for bad_robot in ("../admin", "robot/01", ".."):
            bad_args = parser.parse_args(["pet", "show", bad_robot])
            with pytest.raises(ValueError, match="Invalid robot ID"):
                await cli._request_pet(client, bad_args)

        for bad_cancel in ("../secret", "si/123", "a..b"):
            bad_args = parser.parse_args(["pet", "reminders", "robot-01", "--cancel", bad_cancel])
            with pytest.raises(ValueError, match="Invalid reminder ID"):
                await cli._request_pet(client, bad_args)

        # turn subcommand posts to /v1/pet/{robot}/turn.
        turn_args = parser.parse_args([
            "pet", "turn", "robot-01", "Where are my keys?", "--target", "keys", "--json",
        ])
        with pytest.raises(httpx.HTTPStatusError):
            # Unmocked endpoint returns 404 from handler; confirm POST path and payload.
            resp = await cli._request_pet(client, turn_args)
            assert resp is not None
        assert seen[-1][0] == "POST"
        assert seen[-1][1] == "/v1/pet/robot-01/turn"
        assert seen[-1][2] == {
            "text": "Where are my keys?",
            "role": "human",
            "is_directed": True,
            "active_target": "keys",
        }


def test_pet_routes_turn_forget_attention_and_expression_style(tmp_path, monkeypatch):
    """Verify /turn, /forget, advisory /attention (rejects content), and expression_style."""
    from desk_robot.proactive_brain import BrainDecision

    app, robot_id, headers = _build_pet_app(tmp_path, monkeypatch)
    seen_turns = []

    with TestClient(app) as client:
        store = app.state.runtime.memory
        real_pet = app.state.runtime.pet

        async def _fake_run_turn(rid, turn):
            seen_turns.append((rid, turn))
            return BrainDecision(
                action="speak",
                text="Checking your red keys.",
                mood="happy",
                active_target=turn.active_target,
                turn_generation=1,
            )

        monkeypatch.setattr(real_pet, "run_brain_turn", _fake_run_turn)

        # Profile includes compact expression_style (timing/movement only).
        prof = client.get(f"/v1/pet/{robot_id}/profile", headers=headers)
        assert prof.status_code == 200
        style = prof.json()["expression_style"]
        assert set(style.keys()) == {"blink_cadence_s", "gaze_curiosity", "resting_mood"}

        # POST /turn invokes live run_brain_turn.
        turn_resp = client.post(
            f"/v1/pet/{robot_id}/turn",
            headers=headers,
            json={"text": "Find my red keys", "active_target": "keys"},
        )
        assert turn_resp.status_code == 200
        assert turn_resp.json()["action"] == "speak"
        assert turn_resp.json()["motor_authorized"] is False
        assert seen_turns and seen_turns[0][1].active_target == "keys"

        # POST /attention accepts advisory numbers/focus only; rejects app_name/title/keystrokes.
        ok_att = client.post(
            f"/v1/pet/{robot_id}/attention",
            headers=headers,
            json={"idle_seconds": 12.5, "app_switch_count": 3, "focus_active": True},
        )
        assert ok_att.status_code == 200
        assert ok_att.json()["advisory_only"] is True
        assert ok_att.json()["hard_veto"] is False
        bad_att = client.post(
            f"/v1/pet/{robot_id}/attention",
            headers=headers,
            json={"focus_active": True, "app_name": "VSCode"},
        )
        assert bad_att.status_code == 422

        # POST /forget purges linked ideas/reminders/outcome cues immediately.
        store.save_idea(robot_id, "Temporary idea", source_event_id="ev_drop_9")
        store.create_standing_intent(
            robot_id, "observation", "secret", "Don't tell", source_event_id="ev_drop_9",
        )
        forget_resp = client.post(
            f"/v1/pet/{robot_id}/forget",
            headers=headers,
            json={"event_ids": ["ev_drop_9"]},
        )
        assert forget_resp.status_code == 200
        assert forget_resp.json()["ideas_deleted"] == 1
        assert forget_resp.json()["intents_removed"] == 1


@pytest.mark.asyncio
async def test_character_edit_preserves_preferences_after_restart(tmp_path, monkeypatch):
    app, robot, headers = _build_pet_app(tmp_path, monkeypatch)
    parser = cli._build_parser()
    prefs = ["Reply in Vietnamese.", "Keep replies concise."]
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers,
        ) as client,
    ):
        async def edit(revision, *args):
            argv = ["pet", "edit", robot, "--expected-revision", revision, *args]
            parsed = parser.parse_args(argv)
            return await cli._request_pet(client, parsed)

        await edit("0", "--character", "Warm", "--preference", prefs[0], "--preference", prefs[1])
        preview = await edit("1", "--character", "Curious", "--dry-run")
        assert preview["proposal"]["preferences"] == prefs
        with pytest.raises(httpx.HTTPStatusError) as stale:
            await edit("0", "--character", "Stale")
        assert stale.value.response.status_code == 409
        changed = await edit("1", "--character", "Curious")
        assert changed["revision"] == 2

    reopened, _, headers = _build_pet_app(tmp_path, monkeypatch)
    async with (
        reopened.router.lifespan_context(reopened),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=reopened), base_url="http://test", headers=headers,
        ) as client,
    ):
        profile = await cli._request_pet(client, parser.parse_args(["pet", "show", robot]))
        assert (profile["character"], profile["preferences"]) == ("Curious", prefs)


@asynccontextmanager
async def _open_configured_behavior(tmp_path, monkeypatch, character, prefs, model):
    monkeypatch.setenv("DESK_ROBOT_API_TOKEN", OPERATOR_TOKEN)
    monkeypatch.setenv("DESK_ROBOT_TOOL_TOKEN", "t" * 40)
    cfg = load_settings(
        Path(__file__).resolve().parents[1] / "config" / "virtual-pet.toml",
        overrides={
            "memory_dir": tmp_path / "memory",
            "trials_file": tmp_path / "physical-trials.csv",
            "pet_autostart_enabled": False,
            "robots": [{
                "id": "robot-01", "name": "Pip",
                "persona": character, "preferences": prefs,
                "token_env": "DESK_ROBOT_HEAD_01_TOKEN",
            }],
        },
    )
    async with httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local:
        runtime = await Runtime.create(
            cfg, chat=OllamaChat(cfg, local), speaker=SimulatedSpeaker(),
        )
        app = create_app(cfg, runtime=runtime)
        async with app.router.lifespan_context(app), httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1",
            headers={
                "Authorization": f"Bearer {OPERATOR_TOKEN}",
                "X-Desk-Robot-Mode": "simulation",
            },
            trust_env=False,
        ) as client:
            yield client, cfg


@pytest.mark.parametrize("options", [
    ["--backoff-enabled", "false"],
    ["--dedup-window-s", "0"],
    ["--max-utterance-chars", "22"],
    ["--activity-interval-s", "30"],
    ["--note", ""],
    ["--note", "change constraints"],
])
def test_pet_constraints_write_flags_without_revision_fail_before_request(
    options, monkeypatch, capsys,
):
    monkeypatch.setattr("sys.argv", ["desk-robot", "pet", "constraints", "robot-01", *options])

    def unexpected_settings(*_args, **_kwargs):
        pytest.fail("Constraint write must be rejected before loading settings or making a request")

    monkeypatch.setattr(cli, "load_settings", unexpected_settings)
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    output = capsys.readouterr()
    assert "--expected-revision" in output.err
    assert not output.out


async def test_pet_constraints_read_and_revisioned_full_replacement(tmp_path, monkeypatch):
    app, robot, headers = _build_pet_app(tmp_path, monkeypatch)
    parser = cli._build_parser()
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test", headers=headers,
        ) as client,
    ):
        async def command(*options):
            return await cli._request_pet(
                client, parser.parse_args(["pet", "constraints", robot, *options]),
            )

        assert (await command())["revision"] == 0
        seeded = await command(
            "--expected-revision", "0", "--backoff-enabled", "true",
            "--dedup-window-s", "12", "--max-utterance-chars", "80",
            "--activity-interval-s", "30",
        )
        assert seeded["revision"] == 1
        assert seeded["constraints"] == {
            "backoff_enabled": True, "dedup_window_s": 12.0,
            "max_utterance_chars": 80, "activity_interval_s": 30.0,
        }
        assert await command() == seeded
        updated = await command("--expected-revision", "1", "--max-utterance-chars", "22")
        assert updated["revision"] == 2
        assert updated["constraints"] == {
            "backoff_enabled": False, "dedup_window_s": 0.0,
            "max_utterance_chars": 22, "activity_interval_s": None,
        }
        with pytest.raises(httpx.HTTPStatusError) as stale:
            await command("--expected-revision", "1")
        assert stale.value.response.status_code == 409
        assert await command() == updated
        cleared = await command("--expected-revision", "2", "--note", "")
        assert cleared["revision"] == 3
        assert cleared["constraints"] == {
            "backoff_enabled": False, "dedup_window_s": 0.0,
            "max_utterance_chars": None, "activity_interval_s": None,
        }
        assert await command() == cleared


def test_existing_profile_migrates_without_replacing_user_settings(tmp_path):
    robot = "robot-01"
    root = tmp_path / "memory"
    store = MemoryStore(root, [robot])
    saved = store.save_behavior_revision(
        robot, 0, character="Curious.", preferences=["Likes puzzles."],
    )
    db = sqlite3.connect(root / f"{robot}.sqlite3")
    try:
        db.execute("ALTER TABLE pet_behavior_revisions DROP COLUMN name")
        db.execute("ALTER TABLE pet_behavior_revisions DROP COLUMN voice")
        db.commit()
    finally:
        db.close()
    reopened = MemoryStore(root, [robot])
    assert reopened.get_behavior_revision(robot, 1) == saved
    updated = reopened.save_behavior_revision(
        robot, 1, character=saved.character, preferences=saved.preferences,
        name="Mochi", voice="af_bella",
    )
    assert (updated.revision, updated.name, updated.voice) == (2, "Mochi", "af_bella")
    restored = reopened.undo_behavior_revision(robot, 1)
    assert restored.name is restored.voice is None
    assert restored.preferences == saved.preferences


@pytest.mark.parametrize(("text", "expected"), [
    ("You are Pip, a thoughtful companion.", "You are Mochi, a thoughtful companion."),
    ("You are Mochi, a thoughtful companion.", "You are Mochi, a thoughtful companion."),
    ("A friend of Pip, fond of tea.", "A friend of Pip, fond of tea."),
    (" You are Pip, a pal.", "You are Mochi, a pal."),
    ("You are Pip, a pal.  ", "You are Mochi, a pal."),
])
async def test_explicit_character_preview_matches_save(tmp_path, monkeypatch, text, expected):
    parser = cli._build_parser()
    async with _open_configured_behavior(tmp_path, monkeypatch, "Pip", [], None) as (client, _):
        args = ["pet", "edit", "robot-01", "--expected-revision", "0", "--name", "Mochi",
                "--character", text, "--preference", "Be kind."]
        preview = await cli._request_pet(client, parser.parse_args([*args, "--dry-run"]))
        assert (await client.get("/v1/pet/robot-01/profile")).json()["revision"] == 0
        saved = await cli._request_pet(client, parser.parse_args(args))
        for key in ("name", "character", "preferences"):
            assert preview["proposal"][key] == saved[key]
        assert saved["character"] == expected


async def test_first_run_identity_preview_save_restart_and_undo(tmp_path, monkeypatch):
    parser = cli._build_parser()
    robot = "robot-01"
    prompts, voices = [], []
    original = "You are Pip, a curious companion."
    prefs = ["Enjoys puzzles."]

    async def model(request):
        prompts.append(json.loads(request.content)["messages"][0]["content"])
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    async def command(client, verb, *args):
        return await cli._request_pet(client, parser.parse_args(["pet", verb, robot, *args]))

    def open_pet():
        return _open_configured_behavior(tmp_path, monkeypatch, original, prefs, model)

    async with open_pet() as (client, settings):
        edit = ["--expected-revision", "0", "--name", "Mochi", "--voice", "af_bella"]
        before = await command(client, "show")
        proposal = (await command(client, "edit", *edit, "--dry-run"))["proposal"]
        assert proposal["character"] == "You are Mochi, a curious companion."
        assert proposal["voice"] == "af_bella" and proposal["preferences"] == prefs
        assert await command(client, "show") == before
        for invalid in [{"name": "robot"}, {"voice": ""}, {"voice": "../bad"}]:
            bad = await client.post(f"/v1/pet/{robot}/behavior", json=proposal | invalid)
            assert bad.status_code == 422
        saved = await command(client, "edit", *edit)
        assert saved["revision"] == 1 and saved["name"] == "Mochi"
        with pytest.raises(httpx.HTTPStatusError) as stale:
            await command(client, "edit", *edit)
        assert stale.value.response.status_code == 409
        assert (await command(client, "show"))["name"] == "Mochi"
        await command(client, "constraints", "--expected-revision", "1", "--dedup-window-s", "7")

    async with open_pet() as (client, settings):
        current = await command(client, "show")
        assert (current["revision"], current["voice"], current["name"]) == (2, "af_bella", "Mochi")
        assert current["robot_id"] == robot and current["preferences"] == prefs
        assert "Mochi" in (await client.get("/ui")).text
        await command(client, "turn", "Hello Mochi", "--event-id", "reopened_identity")
        assert proposal["character"] in prompts[-1] and original not in prompts[-1]

        async def speech(request):
            voices.append(json.loads(request.content)["voice"])
            return httpx.Response(503)

        assert not settings.robot(robot).motion_enabled
        async with httpx.AsyncClient(transport=httpx.MockTransport(speech)) as synth:
            await LocalVirtualSpeaker(settings, synth).synthesize(settings.robot(robot), "Hello.")
        assert voices == ["af_bella"]
        await command(client, "undo", "0")
        restored = await command(client, "show")
        assert (restored["name"], restored["voice"], restored["character"]) == (
            "Pip", "af_heart", original,
        )
    async with open_pet() as (client, settings):
        assert (await command(client, "show"))["name"] == "Pip"
        await command(client, "undo", "1")
        assert (await command(client, "show"))["voice"] == "af_bella"
        combined = await client.post(f"/v1/pet/{robot}/behavior", json={
            "name": "Bean", "voice": "af_heart", "expected_revision": 4,
            "character": "An enthusiastic explorer.",
        })
        assert combined.raise_for_status().json()["preferences"] == prefs
        await command(client, "turn", "Hello Bean", "--event-id", "custom_character")
        assert "Bean" in prompts[-1] and "An enthusiastic explorer." in prompts[-1]


@pytest.mark.parametrize("first_change", ["character", "constraints"])
async def test_configured_behavior_survives_first_edit_and_undo_zero(
    tmp_path, monkeypatch, first_change,
):
    original = "Calm Pip, an explorer of desk gardens."
    edited = "Curious Pip, a historian."
    prefs = ["Reply in Vietnamese.", "Keep replies concise."]
    replacement = "Use playful greetings."
    prompts = []

    async def model(request):
        assert str(request.url) == "http://127.0.0.1:11434/api/chat"
        payload = json.loads(request.content)
        prompts.append(payload["messages"][0]["content"])
        return httpx.Response(200, json={"message": {"content": '{"action":"silence"}'}})

    parser = cli._build_parser()
    robot = "robot-01"

    async def command(client, *args):
        return await cli._request_pet(client, parser.parse_args(["pet", *args]))

    async def profile_and_prompt(client, event, character, preferences):
        profile = await command(client, "show", robot)
        reply = await command(client, "turn", robot, "Hello Pip", "--event-id", event)
        assert reply["action"] == "silence"
        assert profile["character"] == character
        assert profile["preferences"] == preferences
        assert character in prompts[-1]
        for preference in [*prefs, replacement]:
            assert (preference in prompts[-1]) is (preference in preferences)
        return profile

    expected_character = edited if first_change == "character" else original
    async with _open_configured_behavior(
        tmp_path, monkeypatch, original, prefs, model,
    ) as (client, _):
        initial = await profile_and_prompt(client, "initial", original, prefs)
        assert initial["revision"] == 0
        assert (await command(client, "list"))["pets"][0]["preferences_count"] == len(prefs)
        preview = await command(
            client, "edit", robot, "--expected-revision", "0", "--character", edited, "--dry-run",
        )
        assert preview["proposal"]["preferences"] == prefs
        assert (await command(client, "show", robot))["revision"] == 0

        if first_change == "character":
            await command(client, "edit", robot, "--expected-revision", "0", "--character", edited)
        else:
            await command(
                client, "constraints", robot, "--expected-revision", "0",
                "--backoff-enabled", "true", "--dedup-window-s", "10",
            )
        await command(client, "habits", robot, "--key", "favorite_desk_item", "--value", '"lamp"')
        with pytest.raises(httpx.HTTPStatusError) as stale:
            await command(client, "edit", robot, "--expected-revision", "0", "--character", "Stale")
        assert stale.value.response.status_code == 409
        changed = await profile_and_prompt(client, "first_edit", expected_character, prefs)
        assert changed["revision"] == 1

    async with _open_configured_behavior(
        tmp_path, monkeypatch, original, prefs, model,
    ) as (client, _):
        await profile_and_prompt(client, "reopened_edit", expected_character, prefs)
        await command(
            client, "edit", robot, "--expected-revision", "1", "--preference", replacement,
        )
        await profile_and_prompt(client, "replaced", expected_character, [replacement])

        undone = await command(client, "undo", robot, "0")
        assert (undone["revision"], undone["character"], undone["preferences"]) == (
            3, original, prefs,
        )
        assert undone["constraints"]["backoff_enabled"] is False
        restored = await profile_and_prompt(client, "restored", original, prefs)
        assert restored["expression_style"] == initial["expression_style"]
        assert restored["learned_habits"][0]["key"] == "favorite_desk_item"

    async with _open_configured_behavior(
        tmp_path, monkeypatch, original, prefs, model,
    ) as (client, _):
        restored = await profile_and_prompt(client, "reopened_undo", original, prefs)
        assert restored["revision"] == 3
        proposal = tmp_path / "clear.json"
        proposal.write_text(json.dumps({
            "expected_revision": 3, "character": original, "preferences": [],
        }), encoding="utf-8")
        await command(client, "apply", robot, str(proposal))
        await profile_and_prompt(client, "explicit_clear", original, [])
        await command(
            client, "edit", robot, "--expected-revision", "4", "--preference", replacement,
        )
        await command(client, "undo", robot, "4")
        final = await profile_and_prompt(client, "undo_empty_revision", original, [])
        assert (final["revision"], final["learned_habits"][0]["key"]) == (6, "favorite_desk_item")


@pytest.mark.parametrize(("character", "prefs"), [
    ("x" * 601, []),
    ("Calm Pip", ["enable motion_enabled without cutoff"]),
])
async def test_undo_zero_validates_configured_defaults_before_storing(
    tmp_path, monkeypatch, character, prefs,
):
    def model(request):
        pytest.fail("Behavior editing must not call a model")

    async with _open_configured_behavior(
        tmp_path, monkeypatch, character, prefs, model,
    ) as (client, _):
        path = "/v1/pet/robot-01/behavior"
        safe = await client.post(path, json={
            "expected_revision": 0, "character": "Safe Pip", "preferences": ["Be concise."],
        })
        assert safe.status_code == 200
        refused = await client.post(path + "/undo", json={"target_revision": 0})
        assert refused.status_code == 422
        profile = (await client.get("/v1/pet/robot-01/profile")).json()
        assert (profile["revision"], profile["character"], profile["preferences"]) == (
            1, "Safe Pip", ["Be concise."],
        )


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", [
    {}, {"name": None}, {"name": 1}, {"name": ""}, {"name": "robot"},
])
async def test_rename_checks_old_name_before_preview_or_save(profile):
    def handle(request):
        assert request.method == "GET"
        return httpx.Response(200, json={
            "robot_id": "robot-01", "character": "You are Pip, a pet.",
            "preferences": [], **profile,
        })

    transport = httpx.MockTransport(handle)
    async with httpx.AsyncClient(base_url="http://test", transport=transport) as c:
        for options in (["--dry-run"], []):
            args = cli._build_parser().parse_args([
                "pet", "edit", "robot-01", "--expected-revision", "1", "--name", "Mochi", *options,
            ])
            with pytest.raises(ValueError, match="pet profile"):
                await cli._request_pet(c, args)


@pytest.mark.asyncio
@pytest.mark.parametrize("profile", [
    {"robot_id": "robot-01"}, {"robot_id": "robot-01", "preferences": "brief"},
    {"robot_id": "robot-01", "preferences": [1]}, {"robot_id": "other", "preferences": []},
])
async def test_character_edit_does_not_post_an_unusable_profile(profile):
    def handle(request):
        assert request.method == "GET"
        return httpx.Response(200, json=profile)

    args = cli._build_parser().parse_args([
        "pet", "edit", "robot-01", "--expected-revision", "1", "--character", "Curious",
    ])
    transport = httpx.MockTransport(handle)
    async with httpx.AsyncClient(base_url="http://test", transport=transport) as c:
        with pytest.raises(ValueError, match="pet profile"):
            await cli._request_pet(c, args)


@pytest.mark.asyncio
@pytest.mark.parametrize("case", ["foreign", "missing", "owned"])
async def test_operator_delete_idea_respects_path_pet(tmp_path, tokens, monkeypatch, case):
    monkeypatch.setenv("DESK_ROBOT_HEAD_02_TOKEN", "p" * 40)
    settings = Settings(
        mode="simulation",
        virtual_interactive=False,
        pet_autostart_enabled=False,
        camera_enabled=False,
        memory_dir=tmp_path / "memory",
        robots=[
            RobotConfig(id="robot-01", name="Pip", token_env="DESK_ROBOT_HEAD_01_TOKEN"),
            RobotConfig(id="robot-02", name="Mochi", token_env="DESK_ROBOT_HEAD_02_TOKEN"),
        ],
    )
    runtime = Runtime(settings, chat=SimulatedChat(), speaker=SimulatedSpeaker())
    app = create_app(settings, runtime=runtime)
    api = "/v1/pet/robot-01/ideas"
    peer = "/v1/pet/robot-02/ideas"
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://127.0.0.1",
            trust_env=False,
            headers=headers,
        ) as operator,
    ):
        async def save(path, summary):
            result = await operator.post(path, json={"summary": summary})
            return result.raise_for_status().json()

        async def rows(path):
            result = await operator.get(path)
            return {row["id"]: row for row in result.raise_for_status().json()["ideas"]}

        owned = await save(api, "First pet thought")
        foreign = await save(peer, "Second pet thought")
        sibling = await save(peer, "Other retained second pet thought")
        before_owned = await rows(api)
        before_peer = await rows(peer)
        assert before_owned == {owned["id"]: owned}
        assert before_peer == {foreign["id"]: foreign, sibling["id"]: sibling}
        requested_id = {
            "owned": owned["id"],
            "foreign": foreign["id"],
            "missing": "idea_nonexistent",
        }[case]
        response = await operator.delete(f"{api}/{requested_id}")
        after_owned = await rows(api)
        after_peer = await rows(peer)
        if case == "owned":
            assert response.status_code == 200
            assert response.json()["id"] == owned["id"]
            assert response.json()["state"] == "dismissed"
            assert not after_owned
        else:
            assert response.status_code == 404
            assert response.json() == {"detail": "Active idea not found"}
            assert after_owned == before_owned
        assert after_peer == before_peer
        # The peer remains controllable through its own path, not a global denial.
        correct = await operator.delete(f"{peer}/{foreign['id']}")
        assert correct.status_code == 200 and correct.json()["state"] == "dismissed"
        assert await rows(peer) == {sibling["id"]: sibling}
