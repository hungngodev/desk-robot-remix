"""Compare access to a private write, not the model's willingness to write."""

import json

import httpx
import pytest
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import (
    _ROBOT,
    _activity_prompt,
    _look_call,
    _offers_project_update,
    _opportunity,
    _say,
)


@pytest.mark.parametrize(("steps", "rounds", "attach"), [
    pytest.param(("look",), None, True, id="look"),
    pytest.param(("express", "look"), None, True, id="express-first"),
    pytest.param(("look", "express"), None, True, id="express-last"),
    pytest.param(("inspect", "look"), None, True, id="inspect-first"),
    pytest.param(("look", "inspect"), None, True, id="inspect-last"),
    pytest.param(("express", "look"), 3, True, id="matched-first"),
    pytest.param(("look", "express"), 3, True, id="matched-last"),
    pytest.param(("look", "express"), 3, False, id="proposal-only"),
])
async def test_private_edit_after_look(tmp_path, monkeypatch, steps, rounds, attach):
    token, _ = _set_env_tokens(monkeypatch)
    offers = []
    outcomes = []
    diagnostic = {}
    original = None
    state = None

    def model(request):
        nonlocal original
        body = json.loads(request.content)
        index = len(offers)
        choices = {tool["function"]["name"] for tool in body["tools"]}
        offers.append(choices)
        if steps == ("look", "inspect") and index in (1, 2):
            completed = state["completed_looks"]
            if index == 1:
                original = completed["desk_view"]
            # Read the original grant without restoring it or changing the clock.
            diagnostic["before" if index == 1 else "after"] = (
                original.permitted(), original.label, "desk_view" in completed,
            )
        if index < len(steps):
            assert steps[index] in choices
            if steps[index] == "look":
                call = _look_call()
                call["function"]["arguments"]["focus"] = "red key"
            elif steps[index] == "inspect":
                call = {"id": "status", "function": {
                    "name": "inspect", "arguments": {"target": "status"},
                }}
            else:
                call = {"function": {"name": "express", "arguments": {"mood": "thinking"}}}
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        if index == len(steps):
            context = _activity_prompt(request)
            results = context["tool_results"]
            assert sorted(row["name"] for row in results) == sorted(steps)
            assert all(row["ok"] for row in results)
            look, = [row for row in results if row["name"] == "look"]
            assert look["data"]["visible_matches"] == ["red key"]
            if _offers_project_update(body):
                project, = context["active_projects"]
                return _native_project_calls([{
                    "op": "update_project", "project_id": project["id"],
                    "next_experiment": "Compare with yesterday",
                    **({"look_call_id": look["call_id"]} if attach else {}),
                }])
        else:
            for row in _activity_prompt(request).get("tool_results", []):
                if row["name"] == "idea":
                    outcomes.append((row["ok"], row.get("project_result")))
        return _say('{"action":"silence"}')

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        rt.memory.create_project(_ROBOT, "Find changes")
        if steps == ("look", "inspect"):
            build = rt.pet._build_active_tool_registry

            def capture(*args, **kwargs):
                nonlocal state
                state = kwargs["state_bag"]
                return build(*args, **kwargs)

            monkeypatch.setattr(rt.pet, "_build_active_tool_registry", capture)
        if rounds is not None:
            # Diagnostic control only: offer equal rounds, never extend the deadline.
            run = rt.pet.run_brain_turn

            async def matched(*args, **kwargs):
                return await run(*args, **kwargs, max_tool_rounds=rounds)

            monkeypatch.setattr(rt.pet, "run_brain_turn", matched)
        await _opportunity(rt)
        game, = await projects()
        assert not rt.conversation.speaker.spoken
        assert "idea" in offers[len(steps)], (offers, game["revision"])
        assert len(outcomes) == 1 and outcomes[0][0], (
            diagnostic, steps, outcomes, game["revision"],
        )
        assert game["revision"] == 2
        assert game["observed_label"] == ("red key" if attach else None)
        assert game["next_experiment"] == "Compare with yesterday"


@pytest.mark.parametrize(("revision", "correction"), [
    pytest.param({}, None, id="omitted"),
    pytest.param({"expected_revision": None}, None, id="null"),
    pytest.param({"expected_revision": 2}, None, id="shown"),
    pytest.param({"expected_revision": 1}, None, id="stale"),
    pytest.param({}, "Use the spare key.", id="omitted-after-edit"),
    pytest.param({"expected_revision": None}, "Use the spare key.", id="null-after-edit"),
])
async def test_scheduled_openai_sighting_uses_shown_revision(
    tmp_path, monkeypatch, revision, correction, capsys,
):
    from test_phase7_virtual_sessions import _make_settings
    from test_project_brain_tool_outcome import _project_app

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.model_api_format = "openai"
    shown = 2 if revision.get("expected_revision") else 1
    outcomes = []

    def model(request):
        assert request.url.path == "/v1/chat/completions"
        body = json.loads(request.content)
        context = json.loads(body["messages"][-1]["content"])
        results = context.get("tool_results") or []
        if not results:
            name, arguments = "look", {"view": "virtual_desk", "focus": "red key"}
        elif len(results) == 1:
            look, = results
            assert look["ok"] and look["data"]["visible_matches"] == ["red key"]
            project, = context["active_projects"]
            assert project["revision"] == shown
            if correction:
                # Isolate the writer fence from operator-route turn cancellation.
                rt.memory.update_project(_ROBOT, project["id"], shown, summary=correction)
            name = "idea"
            arguments = {
                "op": "update_project", "project_id": project["id"],
                "look_call_id": look["call_id"], **revision,
            }
        else:
            outcomes.append(results[-1])
            return httpx.Response(200, json={"choices": [{"message": {
                "content": '{"action":"silence"}',
            }}]})
        spec, = [t["function"] for t in body["tools"] if t["function"]["name"] == name]
        if name == "idea":
            fields = spec["parameters"]["properties"]
            assert "null" in fields["expected_revision"]["type"]
        call = {"id": name, "type": "function", "function": {
            "name": name, "arguments": json.dumps(arguments),
        }}
        return httpx.Response(200, json={"choices": [{"message": {
            "content": "", "tool_calls": [call],
        }}]})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, _, _, projects),
    ):
        seed = rt.memory.create_project(_ROBOT, "Find changes")
        if shown == 2:
            rt.memory.update_project(_ROBOT, seed.id, seed.revision, summary="Watch both keys.")
        await _opportunity(rt)
        game, = await projects()
        receipt, = outcomes
        assert receipt["name"] == "idea"
        if correction or revision.get("expected_revision") == 1:
            assert game["summary"] == (correction or "Watch both keys.")
            assert (game["revision"], game["observed_label"]) == (2, None)
            assert not receipt["ok"]
            if correction and "expected_revision" in revision:
                with capsys.disabled():
                    print(
                        "A3 null after edit:", receipt.get("project_result"), receipt.get("error"),
                    )
            else:
                assert receipt["project_result"] == "project_revision_conflict"
            return
        assert receipt["ok"], (receipt.get("error"), game["revision"])
        assert receipt["data"]["observation_recorded"]
        assert (game["revision"], game["observed_label"]) == (shown + 1, "red key")


@pytest.mark.parametrize("case", ["prior", "pending", "retired"])
async def test_mixed_read_and_edit_use_only_current_completed_evidence(tmp_path, monkeypatch, case):
    from desk_robot.memory import MemoryStore
    from test_project_week import _measure_activity, _record_view, _set_scene

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    batches = []

    def model(request):
        body = json.loads(request.content)
        if not batches:
            return _say('{"action":"silence"}')
        calls = batches.pop(0)
        offered = {t["function"]["name"] for t in body["tools"]}
        assert all(call["function"]["name"] in offered for call in calls)
        if case == "retired" and len(calls) == 2:
            rt.virtual_media.retire_desk_view(_ROBOT)
        return httpx.Response(200, json={"message": {"tool_calls": calls}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, post, _, _):
        await _set_scene(post, "red_tape_blue_keys")
        game = rt.memory.create_project(_ROBOT, "Find changes")
        hit, other = _look_call(), _look_call()
        hit["function"]["arguments"]["focus"] = "blue key"
        other["id"] = "other"
        other["function"]["arguments"]["focus"] = "red tape"
        reference = other["id"] if case == "pending" else hit["id"]
        write = {"id": "save", "function": {
            "name": "idea", "arguments": _record_view({"id": game.id}, reference),
        }}
        batches.extend([[hit], [other, write]])
        *_, receipts = await _measure_activity(rt, desk=False)
        assert not batches and not rt.conversation.speaker.spoken
        live = rt.memory.get_project(_ROBOT, game.id)
        first = receipts[0]
        assert first["ok"] and first["data"]["visible_matches"] == ["blue key"]
    saved = MemoryStore(tmp_path / "memory", [_ROBOT]).get_project(_ROBOT, game.id)
    assert saved == live
    if case == "retired":
        assert not any(r["ok"] and r["name"] == "idea" for r in receipts)
        assert saved == game
        return
    _, second, edit = receipts
    assert second["ok"] and second["data"]["visible_matches"] == ["red tape"]
    assert first["data"]["received_at"] < second["data"]["received_at"]
    assert first["data"]["source_epoch"] == second["data"]["source_epoch"]
    assert edit["name"] == "idea"
    if case == "prior":
        assert edit["ok"]
        assert saved.observation_event_id and saved.observation_source == "virtual_desk"
        assert edit["data"]["observation_recorded"]
        assert saved.revision == game.revision + 1 and saved.observed_label == "blue key"
    else:
        assert not edit["ok"]
        assert edit["project_result"] == "project_observation_unavailable"
        assert saved == game


@pytest.mark.parametrize(("case", "outcome"), [
    ("idle", "silence"), ("seen", "tool_only"),
    ("miss", "tool_only"), ("abstain", "tool_failed"),
])
async def test_quiet_choice_after_visual_investigation(tmp_path, monkeypatch, case, outcome):
    import base64

    from desk_robot.memory import MemoryStore
    from test_phase7_virtual_sessions import _make_settings
    from test_project_brain_tool_outcome import _project_app
    from test_project_week import _set_scene

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.vision_model = "test-local-vision"
    prompts = []
    images = []

    def model(request):
        body = json.loads(request.content)
        if body["model"] == settings.vision_model:
            image, = body["messages"][0]["images"]
            assert base64.b64decode(image, validate=True).startswith(b"\xff\xd8")
            images.append(len(image))
            return _say(json.dumps({
                "answer": "No red key is visible." if case == "miss" else "I see a red key.",
                "visually_supported": case != "abstain",
                "confidence": 0.9,
            }))
        rows = _activity_prompt(request).get("tool_results", [])
        prompts.append(rows)
        if case != "idle" and len(prompts) == 1:
            call = _look_call()
            call["function"]["arguments"]["focus"] = "red key"
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        quiet = {"function": {"name": "stay_silent", "arguments": {}}}
        return httpx.Response(200, json={"message": {"tool_calls": [quiet]}})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, post, _, projects),
    ):
        rt.pet.scene.client = provider
        if case == "miss":
            await _set_scene(post, "red_tape_blue_keys")
        state = await _opportunity(rt)
        assert not rt.conversation.speaker.spoken
        assert await projects() == []
        assert state.last_activity_decision == outcome
        assert state.activity_silences == int(case == "idle")
        reason = "tool_failed" if case == "abstain" else "model_chose_silence"
        assert state.last_initiative_suppression == reason
        if case == "idle":
            assert prompts == [[]] and not images
        else:
            assert len(prompts) == 2 and len(images) == 1
            row, = prompts[1]
            assert row["name"] == "look"
            if case == "miss":
                data = row["data"]
                assert row["ok"] and row["status"] == "observed"
                assert data["captured"] and data["source"] == "virtual_desk"
                assert data["detected"] is False and data["visible_matches"] == []
                assert "reason" not in data and data["description"] == "No red key is visible."
            elif case == "seen":
                assert row["data"]["description"] == "I see a red key."
                assert row["ok"] and row["data"]["visible_matches"] == ["red key"]
            else:
                assert not row["ok"] and row["error"] == "observation_unavailable"
                assert not row["data"]

    fresh = MemoryStore(tmp_path / "memory", [_ROBOT])
    rows = fresh.list_outcomes(_ROBOT)
    assert [r.outcome for r in rows] == ([] if case == "idle" else [outcome])
    assert all(r.chosen_action == "silence" and r.feedback is None for r in rows)


async def test_newer_abstention_retires_prior_look_before_private_write(tmp_path, monkeypatch):
    from desk_robot.memory import MemoryStore
    from test_phase7_virtual_sessions import _make_settings
    from test_project_brain_tool_outcome import _project_app
    from test_project_week import _measure_activity, _record_view, _set_scene

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    settings = _make_settings(tmp_path)
    settings.vision_model = "test-local-vision"
    images = []

    def model(request):
        body = json.loads(request.content)
        if body["model"] == settings.vision_model:
            image, = body["messages"][0]["images"]
            images.append(image)
            return _say(json.dumps({
                "answer": "I see a blue key.", "visually_supported": len(images) == 1,
                "confidence": 0.9,
            }))
        rows = _activity_prompt(request).get("tool_results", [])
        if len(rows) < 2:
            call = _look_call()
            call["id"] = "second" if rows else "first"
            call["function"]["arguments"]["focus"] = "blue key"
        elif len(rows) == 2:
            first, second = rows
            assert first["ok"] and first["data"]["visible_matches"] == ["blue key"]
            assert not second["ok"] and second["error"] == "observation_unavailable"
            assert not second["data"]
            call = {"id": "save", "function": {
                "name": "idea", "arguments": _record_view({"id": game.id}, "first"),
            }}
        else:
            return _say('{"action":"silence"}')
        assert call["function"]["name"] in {t["function"]["name"] for t in body["tools"]}
        return httpx.Response(200, json={"message": {"tool_calls": [call]}})

    async with (
        httpx.AsyncClient(transport=httpx.MockTransport(model), trust_env=False) as provider,
        _project_app(settings, token, provider) as (rt, post, _, _),
    ):
        rt.pet.scene.client = provider
        await _set_scene(post, "red_tape_blue_keys")
        game = rt.memory.create_project(_ROBOT, "Find changes")
        *_, receipts = await _measure_activity(rt, desk=False)
        assert len(images) == 2 and images[0] == images[1]
        first, second, edit = receipts
        assert first["ok"] and not second["ok"]
        assert edit["name"] == "idea" and not edit["ok"]
        assert edit["project_result"] == "project_observation_unavailable"
    assert MemoryStore(tmp_path / "memory", [_ROBOT]).get_project(_ROBOT, game.id) == game


@pytest.mark.parametrize("effect, expected", [
    ("both", "tool_only"), ("neither", "tool_failed"),
    ("face", "tool_partial"), ("style", "tool_partial"),
    ("live", "tool_only"), ("expired", "tool_failed"),
])
async def test_private_outcome_tracks_actual_effects(tmp_path, monkeypatch, effect, expected):
    import time

    from desk_robot.transport import HeadError

    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    revisit = effect in {"live", "expired"}
    style = {"blink_cadence_s": 3.5, "gaze_curiosity": 0.8, "resting_mood": "happy"}
    prompts = []
    start = now = time.time()

    async def unavailable(value):
        raise HeadError("Fixture unavailable")

    def model(request):
        nonlocal now
        context = _activity_prompt(request)
        prompts.append(context)
        if len(prompts) > 1:
            quiet = {"function": {"name": "stay_silent", "arguments": {}}}
            return httpx.Response(200, json={"message": {"tool_calls": [quiet]}})
        if revisit:
            card, = context["ideas"]
            assert card["id"] == idea.id
            if effect == "expired":
                now += 301
            return _native_project_calls([{
                "op": "revisit", "idea_id": idea.id, "extend_ttl_s": 3600,
                "reconsider_at": None,
            }])
        call = {"name": "express", "arguments": {"mood": "happy", "style_update": style}}
        return httpx.Response(200, json={"message": {"tool_calls": [{"function": call}]}})

    async with _authorized_project_session(tmp_path, token, model) as (rt, _, _, projects):
        head = rt.pet.heads[_ROBOT]
        original_style = head.expression_style
        if revisit:
            monkeypatch.setattr(time, "time", lambda: now)
            idea = rt.memory.save_idea(
                _ROBOT, "Compare pencil shadows", ttl_s=300, reconsider_at=start,
                source_event_id="pencil-note",
            )
        else:
            face_ok, style_ok = effect in {"face", "both"}, effect in {"style", "both"}
            if not face_ok:
                monkeypatch.setattr(head, "face_event", unavailable)
            if not style_ok:
                monkeypatch.setattr(head, "set_expression_style", unavailable)
        state = await _opportunity(rt)
        assert len(prompts) == 2
        receipt, = prompts[1]["tool_results"]
        data = receipt["data"]
        if revisit:
            live = effect == "live"
            assert receipt["name"] == "idea" and data["revisited"] is live
            active = rt.memory.list_active_ideas(_ROBOT)
            assert bool(active) is live
            if live:
                saved, = active
                assert saved.id == idea.id and saved.expires_at == start + 3600
                assert saved.reconsider_at is None
        else:
            assert receipt["name"] == "express"
            assert data["sent"] is face_ok and data["style_sent"] is style_ok
            assert any(event == "mood:happy" for event, _ in head.face_events) is face_ok
            assert head.expression_style == (style if style_ok else original_style)
        assert not await projects() and not rt.conversation.speaker.spoken
        assert state.activity_silences == 0
        await rt.memory_admission.drain()
        outcome, = rt.memory.list_outcomes(_ROBOT)
        assert (state.last_activity_decision, outcome.outcome) == (expected, expected), (
            effect, receipt["status"], data, state.last_activity_decision, outcome.outcome,
        )
