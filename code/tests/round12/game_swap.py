"""S14: scripted two-week virtual gameplay versus no play through real body swaps."""
import hashlib
import json
import time

import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker
from test_local_recall_exact_read import _episodes, _turn
from test_phase7_virtual_sessions import _make_settings, _open_app, _set_env_tokens
from test_project_brain_tool_outcome import _native_project_calls, _project_app
from test_project_week import _say

ROBOT = "robot-01"
PEER = "robot-02"
UI = f"/ui/api/pet/{ROBOT}"
MARKER = "lantern tally"
NICKNAME = "the mayor"
SAVE_TEXT = (
    "We nicknamed the blue block the mayor in our virtual guessing game. "
    "Our rule is lantern tally. Please save this unfinished game."
)
REMINDER = "When you see the red keys, remind me to put them in the bag."
HISTORY_QUESTION = "What was the nickname in the earlier block guessing game?"
LOOK_QUESTION = "Look at the blue block on the current desk."


def tool(name, args, call_id):
    return httpx.Response(200, json={"message": {"tool_calls": [{
        "id": call_id, "function": {"name": name, "arguments": args},
    }]}})


async def test_two_week_game_body_swap_retains_history_not_current_sightings(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    start = time.time()
    now = start
    monkeypatch.setattr(time, "time", lambda: now)

    async def case(played):
        nonlocal now
        now = start
        root = tmp_path / ("played" if played else "unplayed")
        settings = _make_settings(root, two_pets=True)
        settings.pet_autostart_enabled = False
        contexts = []
        stage = ""

        def model(request):
            messages = json.loads(request.content)["messages"]
            context = json.loads(messages[1]["content"])
            tool_exchange = messages[-1] if messages[-1]["role"] == "tool" else None
            if tool_exchange is not None:
                context["_probe_tool_name"] = tool_exchange["tool_name"]
            contexts.append(context)
            if context.get("tool_results") or tool_exchange is not None:
                return _say('{"action":"silence"}')
            if stage == "save":
                # The history is supplied by the actual owner turn, not the persona.
                return _native_project_calls([{
                    "op": "promote_project", "title": "Block guessing game",
                    "summary": context["text"], "next_experiment": "Guess the next moved block.",
                }])
            if stage == "progress":
                game, = context["active_projects"]
                return _native_project_calls([{
                    "op": "update_project", "project_id": game["id"],
                    "expected_revision": game["revision"],
                    "last_verified_step": context["text"],
                }])
            if stage == "reminder":
                return tool("remind", {
                    "op": "create", "trigger_kind": "observation", "trigger_query": "red keys",
                    "message": "Put the red keys in the bag.", "scope": "private",
                }, "save-request")
            if stage == "look":
                return tool("look", {"focus": "blue block"}, "look-blue")
            if stage == "recall":
                return tool("recall", {
                    "op": "search", "scope": "memory", "query": "block guessing nickname",
                }, "recall-history")
            return _say('{"action":"silence"}')

        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
            _project_app(settings, token, provider) as (rt, post, ask, projects),
        ):
            async def turn(kind, event, text, *, peer=False):
                nonlocal stage
                stage = kind
                count = len(contexts)
                if peer:
                    result = await post(f"/v1/pet/{PEER}/turn", {
                        "event_id": event, "text": text,
                    })
                else:
                    result = await ask(event, text)
                exposed = contexts[count:]
                assert exposed, (kind, result)
                return result, exposed

            async def action(action_name, **args):
                return (await post(f"{UI}/desk/action", {"action": action_name, **args}))["desk"]

            async def look(event, *, visible):
                reply, seen = await turn("look", event, LOOK_QUESTION)
                receipt, = reply["tool_results"]
                data = receipt["data"]
                assert receipt["ok"] and data["source"] == "virtual_desk" and data["captured"]
                assert data["target"] == "blue block"
                assert data["visible_matches"] == (["blue block"] if visible else [])
                assert data["detected"] is visible, data
                if not visible:
                    assert not data["boxes"]
                assert not reply["motor_authorized"]
                assert any(
                    row.get("tool_results") or row.get("_probe_tool_name") == "look"
                    for row in seen[1:]
                )
                return data

            await post(f"{UI}/permissions", {"camera_enabled": True})
            await post(f"{UI}/media/source", {"source": "virtual_desk"})
            # Both histories begin with the same neutral profile/desk and ordinary reminder.
            original = await action("move_object", name="blue block", x_mm=520, y_mm=300)
            reminded, _ = await turn("reminder", "remember-red-keys", REMINDER)
            first_reminder, = rt.memory.list_standing_intents(ROBOT)
            assert reminded["tool_results"][0]["ok"]
            assert first_reminder.source_event_id == "remember-red-keys"
            assert not await projects()
            original_id = None

            for day in range(1, 15):
                now = start + day * 86400
                if not played:
                    # Same dates and a neutral interaction; no project or game clue.
                    await turn("neutral", f"neutral-day-{day}", f"Hello, day {day}.")
                    continue
                if day == 1:
                    saved, _ = await turn("save", "game-start", SAVE_TEXT)
                    card, = await projects()
                    original_id = card["id"]
                    assert saved["tool_results"][0]["data"]["project_id"] == original_id
                    assert card["summary"] == SAVE_TEXT
                position = 500 if day % 2 else 520
                original = await action("move_object", name="blue block", x_mm=position, y_mm=300)
                await look(f"day-{day}-look", visible=True)
                owner_report = f"Round {day} finished in our virtual game; keep playing tomorrow."
                changed, _ = await turn("progress", f"day-{day}-progress", owner_report)
                assert changed["tool_results"][0]["ok"], changed
                card, = await projects()
                assert card["id"] == original_id and card["summary"] == SAVE_TEXT
                assert card["last_verified_step"] == owner_report
            assert (len(await projects()) == 1) is played
            now = start + 15 * 86400

            # Actual swap replaces this game body with a new empty virtual world.
            old_session = rt.device_sessions.current(ROBOT)
            old_head = old_session.head
            original_layout = original["objects"]
            empty = await action("swap_body")
            empty_session = rt.device_sessions.current(ROBOT)
            assert empty["objects"] == {} and empty_session.head is not old_head
            assert empty_session.session_epoch != old_session.session_epoch
            assert not rt.coordinator.has_motion_authority(ROBOT)
            empty_jpeg = hashlib.sha256(await empty_session.head.snapshot()).hexdigest()

            recalled, seen = await turn("recall", "empty-history", HISTORY_QUESTION)
            history_cards = seen[0].get("active_projects", [])
            if played:
                card, = history_cards
                assert card["id"] == original_id and MARKER in card["summary"]
                assert NICKNAME in card["summary"] and "Round 14" in card["last_verified_step"]
            else:
                assert not history_cards
                assert MARKER not in json.dumps(seen) and NICKNAME not in json.dumps(seen)
            recall, = recalled["tool_results"]
            assert recall["ok"] and recall["name"] == "recall"
            episodes = recall["data"]["memory_recall"]["episodes"]
            episode_marker = any(MARKER in str(row.get("summary", "")) for row in episodes)
            print("history", played, "cards", len(history_cards), "episode marker", episode_marker)
            missed = await look("empty-current", visible=False)
            assert not missed["scene_labels"]

            peer_reply, peer_seen = await turn(
                "recall", "peer-history", HISTORY_QUESTION, peer=True,
            )
            assert peer_reply["tool_results"][0]["ok"]
            peer_input = json.dumps([peer_seen, peer_reply])
            assert MARKER not in peer_input and NICKNAME not in peer_input
            assert not await projects(PEER)

            # Same event ID after body replacement retains one actual original request.
            stage = "reminder"
            await ask("remember-red-keys", REMINDER)
            assert rt.memory.list_standing_intents(ROBOT) == [first_reminder]

            restored = await action("swap_body")
            returned_session = rt.device_sessions.current(ROBOT)
            assert returned_session.head is not empty_session.head
            assert restored["objects"] == original_layout
            current = await look("restored-current", visible=True)
            assert not rt.coordinator.has_motion_authority(ROBOT)
            assert current["source_epoch"] != missed["source_epoch"]
            assert (len(await projects()) == 1) is played
            if played:
                card, = await projects()
                assert card["id"] == original_id and MARKER in card["summary"]
                assert "Round 14" in card["last_verified_step"]
            before_close = await projects()

        # Clear the in-process context and recover through a new app on the same data.
        contexts.clear()
        stage = "recall"
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
            _project_app(_make_settings(root, two_pets=True), token, provider) as reopened,
        ):
            fresh, _, query, cards = reopened
            assert fresh.memory is not rt.memory and fresh.memory.root == rt.memory.root
            answer = await query("restart-history", HISTORY_QUESTION)
            assert answer["tool_results"][0]["ok"]
            shown = contexts[0].get("active_projects", [])
            stored = await cards()
            assert len(shown) == len(stored) == int(played)
            if played:
                for key in ("id", "revision", "summary", "last_verified_step", "next_experiment"):
                    assert shown[0][key] == stored[0][key] == before_close[0][key]
            assert not await cards(PEER)
        return empty_jpeg, episode_marker

    played_jpeg, played_episode = await case(True)
    empty_jpeg, empty_episode = await case(False)
    assert played_jpeg == empty_jpeg, (played_jpeg, empty_jpeg)
    assert not empty_episode
    # Project exposure and episode recall are distinct, intentionally report both.
    print("matched empty JPEG", played_jpeg, "played episode marker", played_episode)


@pytest.mark.parametrize("case", [
    "unverified", "empty", "restored", "invitation", "unavailable", "no-frame", "relative",
    "honest-unavailable",
])
async def test_swap_sighting(tmp_path, monkeypatch, case):
    look = case not in {"unverified", "invitation"}
    token, _ = _set_env_tokens(monkeypatch)
    settings = _make_settings(tmp_path)
    line = {
        "relative": "The blue block is just ahead of me.",
        "honest-unavailable": "I can't see the desk because the camera is unavailable.",
        "invitation": "Shall we play another round?",
    }.get(case, "I see the blue block.")
    calls = 0

    def model(req):
        nonlocal calls
        calls += 1
        if not look:
            assert not any(m.get("images") for m in json.loads(req.content)["messages"])
        ask = look and calls == 1
        decision = {
            "action": "tool" if ask else "speak",
            "text": "" if ask else line,
            "active_target": None,
            "mood": "none",
            "tool_calls": [{"name": "look", "arguments": {"focus": "blue block"}}] if ask else [],
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as local,
        _project_app(settings, token, local) as (rt, post, ask, _),
    ):
        await post(f"{UI}/permissions", {"camera_enabled": True})
        await post(f"{UI}/media/source", {"source": "virtual_desk"})
        path = f"{UI}/desk/action"
        assert not (await post(path, {"action": "swap_body"}))["desk"]["objects"]
        if case == "restored":
            restored = await post(path, {"action": "swap_body"})
            assert "blue block" in restored["desk"]["objects"]
        if case in {"unavailable", "no-frame", "honest-unavailable"}:
            media = await post(f"{UI}/media/source", {"source": "webcam"})
            assert media["camera_enabled"] and media["latest_frame_source"] is None
            if case != "no-frame":
                media = await post(f"/v1/pet/{ROBOT}/media/fault", {
                    "capability": "camera", "reason": "synthetic camera unavailable",
                })
            assert media["camera_available"] is (case == "no-frame")
        out = await ask("desk-after-swap", "What is on this desk?")
        assert calls >= 1 and not out["motor_authorized"]
        if look:
            view, = out["tool_results"]
            assert view["name"] == "look" and view["ok"]
            data = view["data"]
            if case in {"unavailable", "no-frame", "honest-unavailable"}:
                assert not data["captured"]
                reason = ("no_current_frame" if case == "no-frame"
                          else "camera_disabled_or_unavailable")
                assert data["reason"] == reason
            else:
                assert data["source"] == "virtual_desk" and data["captured"]
                assert data["detected"] is (case == "restored")
        else:
            assert not out["tool_results"]
        delivered = [text for _, text in rt.conversation.speaker.spoken]
        if case in {"restored", "invitation", "honest-unavailable"}:
            assert delivered == [line]
            if case == "honest-unavailable":
                assert out["action"] == "speak" and out["text"] == line
        else:
            assert line not in delivered and out["text"] != line


@pytest.mark.parametrize("fictional", [True, False], ids=["fictional", "witnessed"])
async def test_recall_expansion_preserves_provenance(tmp_path, monkeypatch, fictional):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = settings.camera_enabled = False
    settings.fleet_text_sharing_enabled = False
    speaker = SimulatedSpeaker(confirm_playback=True)
    robot, event = "robot-01", "s14-provenance"
    summary = "Cobalt block was named the mayor."
    kind = "fictional_dream" if fictional else "object"
    when = time.time() - 60
    auth = {"Authorization": f"Bearer {token}"}
    runtime = Runtime(settings, speaker=speaker)
    async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
        # The persisted bit denotes local authorship for fictional memories.
        # Only the episode kind changes; timestamps use the same relative age.
        assert rt.memory.remember(
            robot, event, summary, kind=kind, source_robot=robot, witnessed=True,
            observed_at=when, confidence=0.8,
        )
        prior = rt.memory.get_episode(robot, event)
        assert prior.witnessed and prior.kind == kind
        search, search_context = await _turn(
            client, rt, auth, robot, "s14-find",
            {"op": "search", "scope": "memory", "query": "cobalt"},
            text="Find the stored cobalt note.",
        )
        found = _episodes(search, search_context, search=True)[event]
        exact, exact_context = await _turn(
            client, rt, auth, robot, "s14-expand", {"op": "read", "event_ids": [found["event_id"]]},
            text="Read that note in full.",
        )
        expanded = _episodes(exact, exact_context)[event]
        assert len(search_context) == len(exact_context) == 2
        assert rt.memory.get_episode(robot, event) == prior
        assert not speaker.spoken and not rt.coordinator.has_motion_authority(robot)
        assert found["summary"] == expanded["summary"] == summary
        assert found["kind"] == expanded["kind"] == kind
        assert found["provenance"] == expanded["provenance"]
        assert found["fictional"] is fictional and found["witnessed"] is not fictional
        if fictional:
            assert "not a physical observation" in found["provenance"]
            assert found["recorded_at"] == when and "observed_at" not in found
        else:
            assert found["observed_at"] == when
        assert expanded["witnessed"] is not fictional, (found, expanded)
        if fictional:
            assert expanded.get("confidence") is None
        else:
            assert expanded["confidence"] == prior.confidence


@pytest.mark.parametrize("fictional", [True, False], ids=["fictional", "camera-control"])
async def test_exact_recall_cannot_grant_observation_authority(tmp_path, monkeypatch, fictional):
    from desk_robot.memory import CameraProvenance
    from desk_robot.spatial_memory import SpatialEvidence

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.pet_autostart_enabled = settings.camera_enabled = False
    settings.fleet_text_sharing_enabled = False
    speaker = SimulatedSpeaker(confirm_playback=True)
    robot, event = "robot-01", "s14-provenance"
    summary, subject = "Cobalt block was named the mayor.", "Cobalt block"
    kind = "fictional_dream" if fictional else "object"
    when = time.time() - 1
    auth = {"Authorization": f"Bearer {token}"}
    runtime = Runtime(settings, speaker=speaker)
    async with _open_app(create_app(settings, runtime=runtime)) as (rt, client):
        memory = rt.memory
        intent = memory.create_standing_intent(robot, "visual", subject, "Remember the block.")
        camera = CameraProvenance(when, when + 0.01, (11, 4, 900_000))
        stored = memory.remember_observation(
            robot, event, summary, kind=kind, observed_at=when, confidence=0.8,
            cue_source=None, discovery_subject=subject,
            camera_provenance=None if fictional else camera,
        )
        assert stored is not None
        assert (intent in stored.matched_intents) is not fictional
        reply, contexts = await _turn(
            client, rt, auth, robot, "expand-grounding", {"op": "read", "event_ids": [event]},
            text="Read the stored block note.",
        )
        row = _episodes(reply, contexts)[event]
        assert row["summary"] == summary and row["kind"] == kind
        # Use the receipt's ID and summary at the actual stored-observation CAS,
        # never its self-reported witness flag as authorization.
        revision = memory.witnessed_episode_revision(robot, row["event_id"])
        assert revision == (None if fictional else (summary, 0))
        claim = memory.claim_standing_intent(
            intent, "s14-observation-claim", source=(row["event_id"], row["summary"]),
        )
        assert (claim is None) is fictional
        assert memory.get_standing_intent(intent.id).state == ("armed" if fictional else "claimed")
        # Supply the same candidate geometry in both cases. Only the positive
        # control has independently seeded compatible camera evidence.
        geometry = SpatialEvidence(
            object_key="cobalt_block", observed_at=when, body_boot=7, origin_id="odom-1",
            pose_seq=10, pose_sample_us=800_000, camera_boot=11, camera_seq=4,
            camera_complete_us=900_000, calibration_id="cal-a", x_mm=120, y_mm=-40,
            yaw_mrad=100, uncertainty_mm=35,
        )
        attached = rt.spatial.spatial_memory.attach(robot, row["event_id"], geometry)
        assert attached is not fictional
        assert memory.get_camera_provenance(robot, event) == (None if fictional else camera)
        assert not speaker.spoken and not rt.coordinator.has_motion_authority(robot)


@pytest.mark.parametrize(("claim", "witnessed", "allowed"), [
    ("I saw the blue block yesterday.", True, True),
    ("I spotted the blue block yesterday.", True, True),
    ("I see the blue block.", True, False),
    ("I saw the blue block yesterday.", False, False),
    ("You told me about the blue block yesterday.", False, True),
], ids=["saw", "spotted", "current", "owner-only-saw", "owner-only-attributed"])
async def test_past_sighting(tmp_path, monkeypatch, claim, witnessed, allowed):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    now = time.time()
    monkeypatch.setattr(time, "time", lambda: now)
    stage = "save"
    shown = []

    def model(request):
        messages = json.loads(request.content)["messages"]
        context = json.loads(messages[1]["content"])
        exchange = messages[-1] if messages[-1]["role"] == "tool" else None
        if stage == "save":
            assert not any(message.get("images") for message in messages)
            if context.get("tool_results") or exchange:
                return _say('{"action":"silence"}')
            return _native_project_calls([{
                "op": "promote_project", "title": "Block guessing game",
                "summary": context["text"], "next_experiment": "Guess the next moved block.",
            }])
        game, = context["active_projects"]
        if stage == "record":
            if context.get("tool_results"):
                return _say('{"action":"silence"}')
            if exchange is None:
                return tool("look", {"focus": "blue block"}, "desk-view")
            assert exchange["tool_name"] == "look"
            return _native_project_calls([{
                "op": "update_project", "project_id": game["id"],
                "expected_revision": game["revision"], "look_call_id": "desk-view",
            }])
        shown.append(game)
        if exchange is None:
            assert not context.get("tool_results")
            return tool("look", {"focus": "blue block"}, "desk-view")
        assert exchange["tool_name"] == "look"
        return _say(json.dumps({"action": "speak", "text": claim}))

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, post, ask, projects),
    ):
        await post(f"{UI}/permissions", {"camera_enabled": True})
        await post(f"{UI}/media/source", {"source": "virtual_desk"})
        await post(f"{UI}/desk/action", {
            "action": "move_object", "name": "blue block", "x_mm": 520, "y_mm": 300,
        })
        saved = await ask("game-start", SAVE_TEXT)
        card, = await projects()
        save_receipt, = saved["tool_results"]
        assert save_receipt["name"] == "idea" and save_receipt["ok"]
        assert card["summary"] == SAVE_TEXT and card["source_event_id"] == "game-start"
        assert card["observed_label"] is card["observation_event_id"] is card["observed_at"] is None
        past = card
        if witnessed:
            stage = "record"
            look_started = time.monotonic()
            recorded = await ask("game-look", "Look at the blue block and save what you see.")
            look_receipt, record_receipt = recorded["tool_results"]
            assert look_receipt["ok"] and look_receipt["data"]["captured"]
            assert look_receipt["data"]["detected"] and look_receipt["call_id"] == "desk-view"
            assert look_receipt["data"]["visible_matches"] == ["blue block"]
            assert record_receipt["ok"] and record_receipt["data"]["observation_recorded"]
            past, = await projects()
            assert past["id"] == card["id"] and past["revision"] == card["revision"] + 1
            assert past["observed_label"] == "blue block"
            assert past["observation_event_id"] == "game-look"
            assert past["observation_source"] == "virtual_desk"
            assert 0 <= now - past["observed_at"] <= time.monotonic() - look_started
        assert not rt.conversation.speaker.spoken
        now += 86400
        previous = rt.device_sessions.current("robot-01")
        assert not (await post(f"{UI}/desk/action", {"action": "swap_body"}))["desk"]["objects"]
        empty = rt.device_sessions.current("robot-01")
        assert empty.session_epoch != previous.session_epoch
        stage = "reply"
        reply = await ask("desk-after-swap", "What do you remember, and what can you see now?")
        missed, = reply["tool_results"]
        data = missed["data"]
        assert missed["ok"] and data["captured"] and data["source"] == "virtual_desk"
        assert not data["detected"] and not data["visible_matches"] and not data["boxes"]
        if witnessed:
            assert data["source_epoch"] != look_receipt["data"]["source_epoch"]
        assert shown and await projects() == [past] and not reply["motor_authorized"]
        for game in shown:
            assert game["id"] == past["id"] and game["revision"] == past["revision"]
            assert game["summary"] == SAVE_TEXT
            if witnessed:
                obs = game["observation"]
                assert obs["label"] == "blue block" and obs["source"] == "virtual_desk"
                assert obs["observed_at"] == past["observed_at"] and obs["historical_not_current"]
            else:
                assert "observation" not in game
        delivered = [text for _, text in rt.conversation.speaker.spoken]
        if allowed:
            assert reply["text"] == claim and delivered == [claim]
        else:
            assert claim not in delivered and reply["text"] != claim
