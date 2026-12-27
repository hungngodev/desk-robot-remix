"""Voice recall keeps admission, consent and receipt ordering across SQLite awaits."""
import json
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from desk_robot.api_memory_routes import register_voice_context_route
from desk_robot.memory import MemoryStore, yesterday_local_window
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient


@pytest.mark.parametrize("query", [None, "favorite color"])
@pytest.mark.parametrize("change", [
    "none", "memory", "sharing", "camera", "room", "revision", "other_revision",
    "conversation", "turn",
])
@pytest.mark.parametrize("phase", ["records", "core"])
def test_voice_context_read_fences(query, change, phase):
    app = FastAPI()
    settings = SimpleNamespace(
        robots=[SimpleNamespace(id="pet")],
        voice_memory_tools_enabled=True, voice_memory_consent_generation=0,
        fleet_text_sharing_enabled=False, fleet_sharing_consent_generation=0,
        voice_vision_tools_enabled=True, camera_consent_generation=0,
        camera_consent_started_at=0, room_station_context_enabled=True,
        room_station_consent_generation=0,
    )
    conversation = SimpleNamespace(_private_memory_generation={"pet": 1})
    receipts = []
    reads = []
    own = SimpleNamespace(
        robot_id="pet", source_robot="pet", witnessed=True, kind="scene",
        summary="silver key", event_id="own", observed_at=1.0, confidence=0.8,
    )
    peer = SimpleNamespace(
        robot_id="pet", source_robot="other", witnessed=False, kind="scene",
        summary="peer key", event_id="peer", observed_at=2.0, confidence=0.8,
    )

    def mutate(at):
        if at != phase:
            return
        if change == "memory":
            settings.voice_memory_consent_generation += 1
        elif change == "sharing":
            settings.fleet_sharing_consent_generation += 1
        elif change == "camera":
            settings.camera_consent_generation += 1
        elif change == "room":
            settings.room_station_consent_generation += 1
        elif change == "revision":
            conversation._private_memory_generation["pet"] += 1
        elif change == "other_revision":
            conversation._private_memory_generation["other"] = 2
        elif change == "conversation":
            app.state.runtime.conversation = SimpleNamespace(
                _private_memory_generation={"pet": 1},
            )

    def recent(robot_id, *, limit, own_only=False):
        reads.append((robot_id, limit, own_only))
        mutate("records")
        return [own, peer]

    def search(robot_id, text, *, limit, own_only=False):
        assert text == query
        return recent(robot_id, limit=limit, own_only=own_only)

    def core_facts(robot_id, *, limit):
        assert (robot_id, limit) == ("pet", 24 if query is not None else 8)
        mutate("core")
        return [SimpleNamespace(slot="favorite_color", value="blue")]

    def current(_owner, _robot_id, message):
        if change == "turn":
            raise HTTPException(409, message)

    timeline = [
        {"channel": "camera"}, {"channel": "room_station"},
        {"channel": "tool", "kind": "memory_recall"}, {"channel": "sensor"},
    ]
    hub = SimpleNamespace(
        recent_events=lambda *_: [{"kind": "touch"}],
        recent_tool_context=lambda *_: [{"kind": "memory_recall"}, {"kind": "visual_look"}],
        interaction_timeline=lambda *_, **__: timeline,
    )
    app.state.runtime = SimpleNamespace(
        conversation=conversation, multimodal=SimpleNamespace(hub=hub),
        memory=SimpleNamespace(recent=recent, search=search, core_facts=core_facts),
    )
    register_voice_context_route(
        app, settings, authorize=lambda: None,
        requested_tool_context=lambda *_: "turn", remember_tool_context=lambda *a: receipts.append(a),
        current_tool_context=current,
    )
    with TestClient(app) as client:
        response = client.get(
            "/v1/pet/pet/voice-context", params={} if query is None else {"query": query},
            headers={"x-desk-robot-tool-receipt": "1"},
        )
    assert reads == [("pet", 6, True)]
    failures = {
        "memory": (403, "Voice memory consent revoked during read"),
        "sharing": (403, "Fleet sharing consent revoked during memory read"),
        "revision": (409, "Private memory changed during retrieval"),
        "conversation": (409, "Private memory changed during retrieval"),
        "turn": (409, "Voice tool turn superseded during memory retrieval"),
    }
    if change in failures:
        status, detail = failures[change]
        assert response.status_code == status
        assert response.json() == {"detail": detail}
        assert receipts == []
        return
    assert response.status_code == 200
    data = response.json()
    assert [entry["event_id"] for entry in data["memories"]] == ["own"]
    assert data["private_memory_generation"] == 1
    assert data["selected_core_fact"] == (
        {"slot": "favorite_color", "value": "blue"} if query else None
    )
    assert data["no_new_motion_permission"] is True
    assert data["current_interaction_timeline"] == (
        [] if change == "camera" else [
            item for item in timeline
            if item.get("kind") != "memory_recall"
            and not (change == "room" and item["channel"] == "room_station")
        ]
    )
    assert data["recent_tool_interpretations"] == (
        [] if change == "camera" else [{"kind": "visual_look"}]
    )
    assert receipts == [("turn", "pet", "memory_recall", (
        "operator curated fact: favorite_color: blue" if query
        else "My camera model suggested: silver key"
    ))]


@pytest.mark.parametrize("fillers", [6, 7, 22])
def test_targeted_voice_recall_ranks_full_curated_notebook(settings, tokens, fillers):
    from functools import partial

    from desk_robot.api import create_app
    from desk_robot.proactive_brain import execute_extended_proactive_tool

    settings.voice_memory_tools_enabled = settings.fleet_text_sharing_enabled = True
    owner, peer = [robot.id for robot in settings.robots]
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    older = {"slot": "campus_contact_name", "value": "Alex Rivera"}
    newer = {"slot": "name", "value": "Miso"}
    entries = [
        older,
        *({"slot": f"other_{index}", "value": "Unrelated"} for index in range(fillers)),
        newer,
    ]

    with TestClient(create_app(settings)) as client:
        for robot, facts in ((owner, entries), (peer, [{**older, "value": "Peer Alex"}])):
            for fact in facts:
                response = client.put(
                    f"/v1/pet/{robot}/core-memory/{fact['slot']}",
                    headers=operator, json={"value": fact["value"]},
                )
                assert response.status_code == 200 and response.json()["changed"] is True

        def voice(question=None):
            params = {"query": question} if question is not None else None
            response = client.get(f"/v1/pet/{owner}/voice-context", params=params, headers=tool)
            assert response.status_code == 200
            return response.json()

        question = "What is the campus contact name?"
        runtime = client.app.state.runtime
        proactive = client.portal.call(partial(
            execute_extended_proactive_tool, runtime.pet, owner, "memory_recall",
            query_hint=question,
        ))
        assert proactive["data"]["memory_recall"]["selected_core_fact"] == older

        raw = entries[::-1][:8]
        for headline in (None, "name"):
            response = voice(headline)
            assert response["core_facts"] == raw and response["selected_core_fact"] == newer
        for headline in ("violin", "Do you remember campus contact name yesterday?"):
            response = voice(headline)
            assert response["core_facts"] == raw
            assert response["matched"] is False and response["selected_core_fact"] is None
        for headline, scope in (
            ("What did we discuss about the campus contact name?", "conversation"),
            ("What did I say about the campus contact name?", "human"),
        ):
            response = voice(headline)
            assert response["speech_scope"] == scope and response["core_facts"] == []
            assert response["matched"] is False and response["selected_core_fact"] is None

        response = voice(question)
        assert response["core_facts"] == raw and len(response["core_facts"]) == 8
        assert response["selected_core_fact"] == older



def test_voice_and_proactive_recall_match_explicit_favourite_colour(settings, tokens):
    from functools import partial

    from desk_robot.api import create_app
    from desk_robot.proactive_brain import execute_extended_proactive_tool

    settings = settings.model_copy(update={"robots": settings.robots[:1]})
    settings.voice_memory_tools_enabled = True
    robot = settings.robots[0].id
    operator = {"Authorization": "Bearer " + tokens["DESK_ROBOT_API_TOKEN"]}
    tool = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    fav = {"slot": "favorite_color", "value": "xanh lá"}

    with TestClient(create_app(settings)) as client:
        def put(fact):
            result = client.put(
                f"/v1/pet/{robot}/core-memory/{fact['slot']}",
                headers=operator, json={"value": fact["value"]},
            )
            assert result.status_code == 200 and result.json()["changed"]

        def check(question, expected, *, observation=None):
            voice = client.get(
                f"/v1/pet/{robot}/voice-context", headers=tool, params={"query": question},
            )
            assert voice.status_code == 200
            response = voice.json()
            assert response["selected_core_fact"] == expected, question
            assert response["matched"] is (expected is not None or observation is not None)
            if observation is not None:
                (row,) = response["memories"]
                assert row["summary"] == observation
                assert row["kind"] == "object"
            proactive = client.portal.call(partial(
                execute_extended_proactive_tool, client.app.state.runtime.pet,
                robot, "memory_recall", query_hint=question,
            ))
            assert proactive["data"]["memory_recall"]["selected_core_fact"] == expected

        check("Do you remember my favourite colour?", None)
        put(fav)
        for style in ("favorite color", "favourite color", "favorite colour", "favourite colour"):
            check(f"Do you remember my {style}?", fav)
        check("  FAVOURITE   COLOUR?  ", fav)
        for question in (
            "Do you remember my favorite flower?",
            "What colour is my backpack?",
            "What colour do I not like?",
            "Do I not like my favourite colour?",
            "Where did I leave my favourite colour-changing mug?",
            "Do you remember where I left my favourite colour-coded notebook?",
            "Did I say my favourite colour was green when I bought the backpack?",
            "What did I say about my favourite colour?",
            "Do you remember your favourite colour?",
            "Do you remember my favourite colour from yesterday?",
        ):
            check(question, None)

        observation = "Backpack colour is orange."
        assert client.app.state.runtime.memory.remember(
            robot, "backpack-observation", observation, kind="object",
            source_robot=robot, witnessed=True, observed_at=time.time(), confidence=0.9,
        )
        check("What colour is my backpack?", None, observation=observation)

        literal = {"slot": "favourite_colour", "value": "tím"}
        put(literal)
        check("Do you remember my favourite colour?", literal)
        check("Do you remember my favorite color?", fav)

def test_voice_recall_selects_speech_before_limiting(settings, tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "laptop/server/overlay"))
    from desk_robot_omni_http_protocol import build_tool_completion_payload
    from desk_robot_voice_intents import (
        native_grounded_fact,
        native_readonly_request,
        pack_grounded_facts,
    )

    settings.voice_memory_tools_enabled = True
    settings.voice_transcript_memory_enabled = True
    settings.fleet_text_sharing_enabled = False
    ids = [robot.id for robot in settings.robots]
    pet, peer = ids[:2]
    store = MemoryStore(tmp_path, ids)
    app = FastAPI()
    app.state.runtime = SimpleNamespace(
        conversation=SimpleNamespace(_private_memory_generation={pet: 3}),
        memory=store,
    )
    receipts = []
    register_voice_context_route(
        app, settings, authorize=lambda: None, requested_tool_context=lambda *_: "turn",
        remember_tool_context=lambda *args: receipts.append(args[-1]),
        current_tool_context=lambda *_: None,
    )
    path = f"/v1/pet/{pet}/voice-context"
    topical = "What did I tell you about my violin?"
    yesterday, today = yesterday_local_window(time.time())
    now = today + 3600
    monkeypatch.setattr(time, "time", lambda: now)
    with TestClient(app) as client:
        def ask(question):
            route, fields = native_readonly_request(question)
            assert route == "voice-context"
            params = {"query": fields["question"]} if fields else {}
            response = client.get(path, params=params)
            assert response.status_code == 200
            fact = native_grounded_fact(route, response.json())
            assert fact["private_memory_generation"] == 3
            packed = pack_grounded_facts([fact])
            payload = build_tool_completion_payload(
                model="offline", robot=pet, voice_persona="",
                question_json=json.dumps(question), packed_facts=packed,
                scene_json='""', dialogue_json="[]",
            )
            assert packed in payload["messages"][-1]["content"]
            return packed

        for question in ("What did we discuss?", "What did I say?", topical):
            assert json.loads(ask(question))[0]["available"] is False
        assert store.remember(
            pet, "human", "Someone spoke (uncertain ASR): My violin audition is Tuesday.",
            kind="heard_human", source_robot=pet, witnessed=True, observed_at=now - 20,
            confidence=0.6,
        )
        app.state.runtime.memory = MemoryStore(tmp_path, ids)
        assert "Tuesday" in ask(topical)
        assert store.set_core_fact(pet, "violin", "Notebook only")
        for index in range(6):
            assert store.remember(
                pet, f"pet-{index}", f"Enjoy violin exercise {index}.",
                kind="own_utterance", source_robot=pet, witnessed=True, observed_at=now - 10 + index,
            )
        assert store.remember(
            pet, "remote", "Violin on Monday.", kind="heard_human",
            source_robot=peer, witnessed=False, observed_at=now - 2,
        )
        assert store.remember(
            pet, "scene", "A violin case.", kind="object", source_robot=pet,
            witnessed=True, observed_at=now - 1,
        )
        for question in ("What did I say?", "What did I tell you?", topical):
            content = ask(question)
            assert "uncertain ASR" in content and "Tuesday" in content
            assert not any(word in content for word in ("Monday", "exercise", "Notebook", "case"))
            assert "uncertain transcription" in receipts[-1]
        dialogue = ask("What did we discuss?")
        assert "Tuesday" in dialogue and "exercise 5" in dialogue and "case" not in dialogue
        assert "summary_source" not in json.loads(dialogue)[0]["recollections"][0]
        edited = "Practice violin exercise five."
        assert store.correct_episode(pet, "pet-5", edited)
        corrected = ask("What did we discuss?")
        assert "exercise 5" not in corrected
        reply, human = json.loads(corrected)[0]["recollections"]
        assert reply["event_id"] == "pet-5" and reply["summary"] == edited
        assert reply["summary_source"] == "Operator edit, not verbatim speech"
        assert "summary_source" not in human
        edited_human = "The violin audition is on Tuesday afternoon."
        assert store.correct_episode(pet, "human", edited_human)
        (edited_report,) = json.loads(ask(topical))[0]["recollections"]
        assert edited_report == {
            **human, "summary": edited_human, "summary_source": "Operator edit, not verbatim speech",
        }
        assert receipts[-1].startswith("Operator-edited human speech summary")
        raw = client.get(path, params={"query": topical}).json()
        (record,) = raw["memories"]
        assert record["operator_edited"] is True
        for invalid in (
            {"operator_edited": False}, {"operator_edited": 1}, {"operator_edited": "true"},
            {"witnessed": False}, {"source_robot": peer},
            {"operator_edited": False, "summary_source": "Pretend operator edit"},
        ):
            forged = {**raw, "memories": [{**record, **invalid}]}
            (grounded,) = native_grounded_fact("voice-context", forged)["recollections"]
            assert "summary_source" not in grounded

        case_query = "Do you remember the case?"
        (original,) = json.loads(ask(case_query))[0]["recollections"]
        assert "summary_source" not in original
        assert store.correct_episode(pet, "scene", "The case is near the lamp.")
        assert store.remember(
            pet, "peer-case", "A case in the hall.", kind="object",
            source_robot=peer, witnessed=False,
        )
        assert store.correct_episode(pet, "peer-case", "The case is by the door.")
        (own,) = json.loads(ask(case_query))[0]["recollections"]
        assert own == {**original, "summary": "The case is near the lamp.",
                       "summary_source": "Operator edit of a camera guess"}
        settings.fleet_text_sharing_enabled = True
        (report,) = json.loads(ask("Do you remember the door?"))[0]["recollections"]
        assert report["source_robot"] == peer and report["witnessed"] is False
        assert report["summary_source"] == own["summary_source"]
        settings.fleet_text_sharing_enabled = False

        for question in ("What did I say about my passport?", "What did I say about the?",
                         "What did I tell you about?"):
            assert "no_matching_retained_human_statement" in ask(question)
        assert "exercise" in ask("What do you remember?")
        general = ask("Do you remember the violin?")
        assert "exercise" in general and "Notebook only" in general
        assert "exercise" in ask("Do you remember the exercise?")
        assert store.forget_episode(pet, "human")
        missing = ask(topical)
        assert "no_matching_retained_human_statement" in missing
        assert "exercise" not in missing and "Notebook" not in missing
        assert receipts[-1] == "No matching retained human statement"

        day = "What did we talk about yesterday?"
        topic = "What did we discuss about the cello?"
        assert store.set_core_fact(pet, "cello", "Sheet music")
        for i in range(6):
            assert store.remember(
                pet, f"object-{i}", f"Cello case {i}", kind="object", source_robot=pet,
                witnessed=True, observed_at=yesterday + 3600 + i,
            )
        assert ask("Have we talked?") == ask("What did we discuss?")
        questions = (
            day, topic, "Have we discussed the cello?", "Have we talked about the cello yesterday?",
        )
        for question in (*questions, "What did we discuss about the violin yesterday?"):
            assert "no_matching_retained_memory" in ask(question)
        assert "case" in ask("Do you remember yesterday?")
        assert "Sheet music" in ask("Do you remember the cello?")
        for event, kind, source in (
            ("request", "heard_human", pet), ("reply", "own_utterance", pet),
            ("shared", "peer_utterance", peer),
        ):
            assert store.remember(
                pet, event, f"Cello {event}", kind=kind, source_robot=source,
                witnessed=source == pet, observed_at=yesterday + 1800,
            )
        for question in (*questions, "What did we discuss about the cello yesterday?"):
            result = json.loads(ask(question))[0]
            assert {m["event_id"] for m in result["recollections"]} == {"request", "reply"}
            assert "operator_curated_preference" not in result
        assert "no_matching_retained_memory" in ask("What did we discuss about Monday?")
        settings.fleet_text_sharing_enabled = True
        assert "Monday" in ask(topical)
        assert "Monday" in ask("What did we discuss about Monday?")
        shared = json.loads(ask(topic))[0]["recollections"]
        assert {(m["event_id"], m["source_robot"]) for m in shared} == {
            ("request", pet), ("reply", pet), ("shared", peer),
        }

        for kind, source, topic, line in (
            ("own_utterance", pet, "owning a car", "We own one."),
            ("peer_utterance", peer, "peer feedback", "Peer feedback helped."),
        ):
            question = f"What did we discuss about {topic}?"
            assert "no_matching_retained_memory" in ask(question)
            assert store.remember(
                pet, f"spoken-{kind}", line, kind=kind, source_robot=source,
                witnessed=source == pet,
            )
            result = json.loads(ask(question))[0]
            assert [m["summary"] for m in result["recollections"]] == [line]

        settings.voice_memory_tools_enabled = False
        assert client.get(path, params={"query": topical}).status_code == 403


@pytest.mark.parametrize(("question", "expected"), [
    ("office", "office"),
    ("Do you remember office?", "office"),
    ("Do you remember offshore?", "offshore"),
    ("Do you remember Ofelia?", "ofelia"),
    ("Do you remember aboutness?", "aboutness"),
    ("Do you remember about office?", "office"),
    ("Remind me of office?", "office"),
    ("Do you remember about Ofelia?", "ofelia"),
    ("Do you remember violin?", None),
])
def test_recall_wrappers_leave_initial_topic_words_intact(settings, tokens, question, expected):
    from functools import partial

    from desk_robot.api import create_app
    from desk_robot.proactive_brain import execute_extended_proactive_tool

    settings.voice_memory_tools_enabled = True
    robot = settings.robots[0].id
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings), headers=headers) as client:
        runtime = client.app.state.runtime
        for summary in ("Office", "Offshore", "Ofelia", "Aboutness"):
            assert runtime.memory.remember(
                robot, summary.lower(), summary,
                kind="object", source_robot=robot, witnessed=True,
            )
        assert runtime.memory.set_core_fact(robot, "workplace", "Office")
        response = client.get(f"/v1/pet/{robot}/voice-context", params={"query": question})
        assert response.status_code == 200
        receipt = client.portal.call(partial(
            execute_extended_proactive_tool, runtime.pet, robot, "memory_recall",
            query_hint=question,
        ))
        for data, key in ((response.json(), "memories"), (receipt["data"]["memory_recall"], "episodes")):
            assert data["matched"] is (expected is not None)
            assert [row["event_id"] for row in data[key]] == ([expected] if expected else [])
            expected_core = {"slot": "workplace", "value": "Office"} if expected == "office" else None
            assert data["selected_core_fact"] == expected_core
