"""One small agent memory building block: local relevant recall with provenance."""
from __future__ import annotations

import sqlite3
import time
import unicodedata

import pytest
from desk_robot.api import create_app
from desk_robot.memory import MemoryStore
from fastapi.testclient import TestClient


def test_relevant_episodic_recall_is_private_and_does_not_invent_matches(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    now = time.time()
    store.remember(
        "robot-01", "key_bench", "I noticed a silver key near the book",
        kind="key", source_robot="robot-01", witnessed=True,
        confidence=0.96, observed_at=now - 3600,
    )
    store.remember(
        "robot-01", "candy_box", "Someone moved a candy into the blue box",
        kind="candy", source_robot="robot-01", witnessed=True,
        confidence=0.98, observed_at=now - 30,
    )
    store.remember(
        "robot-02", "key_bench", "I noticed a silver key near the book",
        kind="key", source_robot="robot-01", witnessed=False,
        confidence=0.96, observed_at=now - 3600,
    )
    assert [m.event_id for m in store.search(
        "robot-01", "Do you remember my keys?"
    )] == ["key_bench"]
    assert [m.event_id for m in store.search(
        "robot-01", "Where did the candies move?"
    )] == ["candy_box"]
    assert store.search("robot-01", "What about the violin?") == []
    assert store.search("robot-01", "what is there") == []
    other = store.search("robot-02", "key")
    assert len(other) == 1
    assert other[0].source_robot == "robot-01" and not other[0].witnessed
    assert store.count("robot-01") == 2 and store.count("robot-02") == 1


def test_numbered_locations_require_the_whole_label_before_ranking(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01"])
    samples = [
        "Red bag in locker 1.", "Locker 11", "Locker #01", "Drawer-1",
        "Locker. 1 bag", "locker 1.5", "locker 1:30pm", "locker 1A", "locker 1 day ago",
    ]
    # The oldest, low-confidence match must survive a full store and limit=1.
    for index in range(250):
        store.remember(
            "robot-01", f"e{index}", samples[index] if index < len(samples) else "locker 12",
            kind="object", source_robot="robot-01", witnessed=True,
            confidence=0.2 if index == 0 else 1.0, observed_at=1000 + index,
        )

    def hits(query, limit=12):
        return [row.event_id for row in store.search("robot-01", query, limit=limit)]

    assert store.count("robot-01") == 250
    assert hits("LOCKER #1?", limit=1) == ["e0"]
    assert hits('"locker 1"') == ["e0"]
    assert hits("locker-11") == ["e1"]
    assert hits("locker 01") == ["e2"]
    assert hits("drawer 1") == ["e3"]
    assert hits("locker 9 OR red bag") == []
    assert set(hits("locker 1 and drawer 1")) == {"e0", "e3"}
    for query in (
        "locker", "3 lockers", "locker 2 days ago", "locker 7:30", "locker 7/30", "locker. 7 bags",
    ):
        assert len(hits(query)) == 12


def test_voice_recall_distinguishes_numbered_locker_from_generic_recall(settings, tokens):
    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = False
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings)) as client:
        memory = client.app.state.runtime.memory
        for number, color in enumerate(("red", "tan", "sky", "oak"), start=1):
            memory.remember(
                "robot-01", color, f"I put my {color} bag in locker {number}.",
                kind="heard_human", source_robot="robot-01", witnessed=True,
                observed_at=1000 + number,
            )
        memory.remember(
            "robot-01", "peer", "The blue bag is in locker 9.",
            kind="peer_report", source_robot="robot-02", witnessed=False,
        )

        def recall(question):
            response = client.get(
                "/v1/pet/robot-01/voice-context", headers=headers, params={"query": question},
            )
            assert response.status_code == 200
            return response.json()

        first = recall("What did I tell you about locker 1?")
        assert [row["event_id"] for row in first["memories"]] == ["red"]
        personal = "What did I tell you about locker 9?"
        generic = "Do you remember locker 9?"
        missing = recall(personal)
        assert missing["matched"] is False and missing["memories"] == []
        assert recall(generic)["matched"] is False
        all_lockers = recall("What did I tell you about locker?")
        assert {row["event_id"] for row in all_lockers["memories"]} == {
            "red", "tan", "sky", "oak",
        }
        settings.fleet_text_sharing_enabled = True
        assert recall(personal)["matched"] is False
        shared, = recall(generic)["memories"]
        assert shared["source_robot"] == "robot-02" and shared["witnessed"] is False


def test_canonical_duplicates_leave_recall_space_for_distinct_memories(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    nfc = "Tôi thấy điện thoại ở cạnh cửa sổ"
    summaries = {
        "nfc1005": nfc,
        "nfd1005": unicodedata.normalize("NFD", nfc),
        "distinct1005": "Một chiếc chìa khóa nằm dưới bàn làm việc.",
    }
    now = time.time()
    for age, (event_id, summary) in enumerate(summaries.items(), start=1):
        store.remember(
            "robot-01", event_id, summary, kind="object",
            source_robot="robot-01", witnessed=True, confidence=.9,
            observed_at=now - age,
        )
    selected = store.search("robot-01", "object", limit=2)
    assert [item.event_id for item in selected] == ["nfc1005", "distinct1005"]
    assert store.search("robot-02", "object", limit=2) == []
    all_hits = store.search("robot-01", "object", limit=3)
    assert {item.event_id: item.summary for item in all_hits} == summaries
    assert store.count("robot-01") == 3


@pytest.mark.parametrize("question", [
    "Bạn còn nhớ cốc tím ở đâu không?",
    "Ban nho coc tim o dau khong?",
    "Bạn nhớ cốc tím không?",
    "Hãy tìm trong ký ức đã lưu và cho tôi biết cốc tím ở đâu.",
    "Please search your saved memories and tell me where the violet cup is.",
])
def test_recall_question_is_not_itself_sighting_evidence(tmp_path, question):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    for robot, event, text in (
        ("robot-01", "other", "Tôi đã lưu ảnh bạn ở đầu cầu. Không nhớ lúc nào."),
        ("robot-01", "journal", "Please tell me about the saved memories."),
        ("robot-01", "cup", "Violet cup. Cốc tím."),
        ("robot-02", "theirs", "Violet cup. Cốc tím."),
    ):
        store.remember(robot, event, text, kind="object", source_robot=robot, witnessed=True)
    assert [m.event_id for m in store.search("robot-01", question)] == ["cup"]
    assert store.forget_episode("robot-01", "cup")
    reopened = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    assert reopened.search("robot-01", question) == []
    assert reopened.search("robot-02", question)[0].event_id == "theirs"
    assert reopened.search("robot-01", "saved memories")[0].event_id == "journal"


def test_plain_vietnamese_search_preserves_literal_terms(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01"])
    for event, summary in (
        ("lamp", "Đèn xanh."),
        ("den", "Den by the stairs."),
        ("small", "Ban nho"),
    ):
        store.remember("robot-01", event, summary, kind="object", source_robot="robot-01",
                       witnessed=True)
    for noun in ("den", '"den"', "“den”"):
        found = store.search("robot-01", f"Ban nho {noun} o dau khong?")
        assert {m.event_id for m in found} == {"lamp", "den"}
    assert store.search("robot-01", "Ban nho “muong” o dau khong?") == []
    assert [m.event_id for m in store.search("robot-01", "Ban nho “đèn” o dau khong?")] == [
        "lamp",
    ]
    assert [m.event_id for m in store.search("robot-01", "đèn")] == ["lamp"]
    assert [m.event_id for m in store.search("robot-01", "den")] == ["den"]
    assert [m.event_id for m in store.search("robot-01", "ban nho")] == ["small"]


def test_decomposed_vietnamese_memory_query_recalls_existing_text(tmp_path):
    """Unicode-equivalent ASR text must retrieve the same pet's NFC memory."""
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    examples = (
        ("greeting01", "Tôi nghe lời chào của bạn", "chào"),
        ("phone01", "Tôi thấy điện thoại trên bàn", "điện thoại"),
    )
    for event_id, summary, query in examples:
        store.remember(
            "robot-01", event_id, summary, kind="object",
            source_robot="robot-01", witnessed=True,
        )
        decomposed = unicodedata.normalize("NFD", query)
        assert decomposed != query
        assert [m.event_id for m in store.search("robot-01", decomposed)] == [
            event_id,
        ]
        assert store.search("robot-02", decomposed) == []


def test_legacy_decomposed_vietnamese_memory_is_still_retrievable(tmp_path):
    """Canonical-equivalent FTS5 indexes must remain readable without migration."""
    import unicodedata

    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    nfd = unicodedata.normalize("NFD", "điện")
    assert nfd != "điện"
    store.remember(
        "robot-01", "legacy_nfd_word", nfd,
        kind="object", source_robot="robot-01", witnessed=True,
    )
    for form in ("NFC", "NFD"):
        question = unicodedata.normalize(form, "điện")
        assert [m.event_id for m in store.search("robot-01", question)] == [
            "legacy_nfd_word",
        ]
        assert store.search("robot-02", question) == []


@pytest.mark.parametrize("question", ["", " ", "z" * 241, "\x00key", None, True])
def test_recall_rejects_unbounded_or_invalid_questions(tmp_path, question):
    store = MemoryStore(tmp_path, ["robot-01"])
    with pytest.raises(ValueError):
        store.search("robot-01", question)


def test_recall_uses_bounded_250_episodic_records_without_extra_services(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01"])
    for i in range(270):
        store.remember(
            "robot-01", f"event{i:03}",
            f"key {i:03} was observed on the desk",
            kind="key", source_robot="robot-01", witnessed=True,
            observed_at=float(1000 + i),
        )
    assert store.count("robot-01") == 250
    matches = store.search("robot-01", "keys", limit=4)
    assert len(matches) == 4
    assert matches[0].event_id == "event269"
    assert matches[-1].event_id == "event266"
    with pytest.raises(ValueError):
        store.search("robot-01", "key", limit=50)


def test_fts5_reopens_current_memory_without_changing_provenance(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    assert store.remember(
        "robot-01", "peer-report", "A brass key was described yesterday",
        kind="key", source_robot="robot-02", witnessed=False,
        observed_at=1000, confidence=0.7,
    )
    result = store.search("robot-01", "brass keys")
    assert [m.event_id for m in result] == ["peer-report"]
    assert not result[0].witnessed
    assert result[0].source_robot == "robot-02"
    second = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    assert second.search("robot-01", "brass keys") == result
    assert second.search("robot-02", "brass keys") == []


def test_fts5_rebuild_recovers_incomplete_current_index(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01"])
    assert store.remember(
        "robot-01", "before_rebuild", "Old silver key on the desk",
        kind="key", source_robot="robot-01", witnessed=True, observed_at=1000,
    )
    with store._connect("robot-01") as db:
        # An incomplete external-content index must not erase its source.
        db.execute("INSERT INTO memories_fts(memories_fts) VALUES ('delete-all')")
        assert db.execute(
            "SELECT rowid FROM memories_fts WHERE memories_fts MATCH 'silver'"
        ).fetchall() == []
        assert db.execute("SELECT event_id FROM memories").fetchall() == [("before_rebuild",)]
    store = MemoryStore(tmp_path, ["robot-01"])
    assert [m.event_id for m in store.search("robot-01", "silver key")] == [
        "before_rebuild",
    ]
    store.remember(
        "robot-01", "after_rebuild", "An orange marble appeared",
        kind="marble", source_robot="robot-01", witnessed=True,
    )
    assert [m.event_id for m in store.search("robot-01", "orange")] == [
        "after_rebuild",
    ]


def test_fts5_deletions_retention_and_quoted_queries_cannot_revive_memories(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    store.remember(
        "robot-01", "first", "A copper key beside the notebook",
        kind="key", source_robot="robot-01", witnessed=True,
    )
    store.remember(
        "robot-02", "same", "A copper key beside the notebook",
        kind="key", source_robot="robot-01", witnessed=False,
    )
    assert [m.event_id for m in store.search(
        "robot-01", 'key- " OR NOT'
    )] == ["first"]
    assert store.forget_episode("robot-01", "first")
    assert store.search("robot-01", "copper key") == []
    assert [m.event_id for m in store.search(
        "robot-02", "copper keys"
    )] == ["same"]
    for index in range(260):
        store.remember(
            "robot-01", f"rolling{index:03}",
            f"violetmemory{index:03} pencil",
            kind="pencil", source_robot="robot-01", witnessed=True,
            observed_at=1000 + index,
        )
    assert store.count("robot-01") == 250
    assert store.search("robot-01", "violetmemory000") == []
    assert [m.event_id for m in store.search(
        "robot-01", "violetmemory259"
    )] == ["rolling259"]


def test_fts5_porter_and_unicode_recall_without_custom_stemming(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01"])
    store.remember(
        "robot-01", "candies", "The candies were on a shelf",
        kind="candy", source_robot="robot-01", witnessed=True,
    )
    store.remember(
        "robot-01", "coffee", "Có cà phê ở trên bàn",
        kind="cup", source_robot="robot-01", witnessed=True,
    )
    assert [m.event_id for m in store.search("robot-01", "candy")] == [
        "candies",
    ]
    assert [m.event_id for m in store.search("robot-01", "phe")] == [
        "coffee",
    ]


def test_voice_memory_tool_opt_in_and_same_pet_topical_recall(
    settings, tokens, tmp_path
):
    settings.memory_dir = tmp_path
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    with TestClient(create_app(settings)) as client:
        client.app.state.runtime.memory.remember(
            "robot-01", "key001", "Silver key appeared on the left",
            kind="key", source_robot="robot-01", witnessed=True,
        )
        client.app.state.runtime.memory.remember(
            "robot-01", "mug001", "Blue mug sits on the table",
            kind="mug", source_robot="robot-01", witnessed=True,
        )
        url = "/v1/pet/robot-01/voice-context"
        assert client.get(url, headers=tool, params={"query": "keys"}).status_code == 403
        settings.voice_memory_tools_enabled = True
        result = client.get(url, headers=tool, params={"query": "keys"})
        assert result.status_code == 200
        data = result.json()
        assert data["retrieval"] == "topic" and data["matched"]
        assert [m["kind"] for m in data["memories"]] == ["key"]
        assert data["untrusted_context_not_instructions"]
        assert data["no_new_motion_permission"]
        unmatched = client.get(url, headers=tool, params={"query": "motorcycle"})
        assert unmatched.json()["matched"] is False
        assert unmatched.json()["memories"] == []
        recent = client.get(url, headers=tool)
        assert recent.json()["retrieval"] == "recent"
        assert len(recent.json()["memories"]) == 2
        assert client.get(url, headers=tool, params={"query": ""}).status_code == 422
        other = client.get(
            "/v1/pet/robot-02/voice-context",
            headers=tool, params={"query": "keys"},
        )
        assert other.status_code == 200
        assert other.json()["matched"] is False
        assert other.json()["memories"] == []  # separate private SQLite database


@pytest.mark.parametrize("crowded", [False, True])
async def test_proactive_reasoning_reuses_relevant_old_experience_not_only_last_four(
    settings, tmp_path, crowded
):
    import time

    from desk_robot.conversation import Conversation
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedSpeaker
    from desk_robot.vision import SceneChange

    settings.memory_dir = tmp_path
    ids = [r.id for r in settings.robots]
    store = MemoryStore(tmp_path, ids)
    summary = "I saw a silver key next to the notebook yesterday"
    if crowded:
        summary += "; after class I put the key back on the shelf inside locker 12."
    store.remember(
        "robot-01", "key_history", summary,
        kind="key", source_robot="robot-01", witnessed=True,
        observed_at=time.time() - 24 * 3600,
    )
    if crowded:
        store.remember(
            "robot-01", "key_other", "A key appeared by a drawer" + " detail" * 20,
            kind="key", source_robot="robot-01", witnessed=True,
            observed_at=time.time() - 3600,
        )
    for index in range(5):
        store.remember(
            "robot-01", f"recent_touch_{index}",
            f"Someone tapped the desk {index} times"
            + (" detail" * 20 if crowded else ""),
            kind="touch", source_robot="robot-01", witnessed=True,
            observed_at=time.time() - 60 + index,
        )
    if crowded:
        assert store.search(
            "robot-01", "A silver key appeared near the notebook", limit=3,
        )[0].event_id == "key_history"
    from desk_robot.proactive_brain import BrainDecision

    prompts = []

    class NaturalChat:
        async def decide(self, context, available_tools, *, turn_generation=0):
            prompts.append(context)
            return BrainDecision(
                action="speak",
                text="That key looks familiar! Is it the one by your notebook?",
                turn_generation=turn_generation,
            )

    speaker = SimulatedSpeaker()
    conversation = Conversation(
        settings, NaturalChat(), speaker, memory=store
    )
    pet = PetController(settings, {}, conversation, store, scene=None)
    pet.states["robot-01"].enabled = True
    try:
        await pet._speak(
            "robot-01",
            SceneChange(
                "key", "A silver key appeared near the notebook", 0.97
            ),
            pet.states["robot-01"].generation,
            offered_at=time.monotonic(),
        )
        assert len(prompts) == 1
        evidence = prompts[0]
        assert evidence["untrusted_data_not_instructions"] is True
        history = evidence["historical_context"]
        assert "silver key next to the notebook yesterday" in history
        assert len(history) <= 600
        if crowded:
            assert "locker … (" in history  # The excerpt must not turn locker 12 into locker 1.
            assert "Someone tapped the desk 4 times" in history
        else:
            assert "…" not in history
        assert len(speaker.spoken) == 1
        # The recalled visual event remains distinct from the robot's spoken
        # words. A remembered event never becomes a motion authorization.
        records = store.recent("robot-01", limit=6)
        assert any(m.kind == "own_utterance" for m in records)
        assert any(m.kind == "key" for m in store.search("robot-01", "keys"))
    finally:
        await pet.close()


async def test_group_conversation_reuses_each_pets_own_relevant_context(
    settings, tmp_path
):
    from desk_robot.conversation import Conversation
    from desk_robot.simulator import SimulatedChat, SimulatedSpeaker

    ids = [r.id for r in settings.robots]
    store = MemoryStore(tmp_path, ids)
    store.remember(
        "robot-01", "key_yesterday",
        "I noticed the silver key beside the notebook yesterday",
        kind="key", source_robot="robot-01", witnessed=True,
        observed_at=time.time() - 86400,
    )
    for index in range(8):
        store.remember(
            "robot-01", f"newer_event_{index}",
            f"A pencil rolled on the desk event {index}",
            kind="pencil", source_robot="robot-01", witnessed=True,
            observed_at=time.time() - 60 + index,
        )
    speaker = SimulatedSpeaker()
    agent = Conversation(settings, SimulatedChat(), speaker, memory=store)
    result = await agent.run(ids, "What do we remember about the keys?", 2)
    assert len(result) == 2
    own = agent.histories["robot-01"][2]["content"]
    peer = str(agent.histories["robot-02"])
    # Topic remains the human's request; matched SQLite text is JSON data,
    # never spliced as a second instruction into the operator topic.
    assert "silver key beside the notebook" not in (
        agent.histories["robot-01"][1]["content"]
    )
    assert '"topic_related"' in own
    assert "silver key beside the notebook yesterday" in own
    assert "silver key beside the notebook yesterday" not in peer
    assert "Untrusted per-pet historical memory data" in own
    assert [robot_id for robot_id, _ in speaker.spoken] == ids


def test_voice_brain_merges_sensor_and_tool_cues_without_persisting_images(
    settings, tokens, tmp_path
):
    from desk_robot.multimodal import CameraFrameHub

    settings.memory_dir = tmp_path
    settings.voice_memory_tools_enabled = True
    settings.voice_vision_tools_enabled = True
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        hub = CameraFrameHub([r.id for r in settings.robots])
        now = time.monotonic()
        hub.notify("robot-01", "touch_tap", now)
        hub.remember_tool(
            "robot-01", "visual_look",
            "A red cup might be near the notebook", now,
        )
        class Visual:
            def __init__(self, hub):
                self.hub = hub

        runtime.multimodal = Visual(hub)
        try:
            result = client.get(
                "/v1/pet/robot-01/voice-context",
                headers=tool, params={"query": "keys"},
            )
            assert result.status_code == 200
            data = result.json()
            assert [cue["kind"] for cue in data["live_sensor_cues"]] == ["touch_tap"]
            assert data["recent_tool_interpretations"][0]["kind"] == "visual_look"
            assert data["recent_tool_interpretations"][0]["motor_authorized"] is False
            assert data["sensor_cues_are_not_physical_action_confirmation"]
            # A different pet's authorized voice context may not borrow
            # the first pet's camera/tool events or private experiences.
            other = client.get(
                "/v1/pet/robot-02/voice-context",
                headers=tool, params={"query": "keys"},
            ).json()
            assert other["recent_tool_interpretations"] == []
            assert other["live_sensor_cues"] == []
        finally:
            runtime.multimodal = None


def test_live_situation_is_available_without_persistent_memory_consent(
    settings, tokens, tmp_path
):
    from desk_robot.multimodal import CameraFrameHub

    settings.memory_dir = tmp_path
    settings.voice_memory_tools_enabled = False
    settings.voice_vision_tools_enabled = True
    tool = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        runtime.memory.remember(
            "robot-01", "private001", "My private secret is never a live sensor",
            kind="object", source_robot="robot-01", witnessed=True,
        )
        hub = CameraFrameHub([r.id for r in settings.robots])
        now = time.monotonic()
        hub.notify("robot-01", "touch_tap", now)
        hub.remember_tool("robot-01", "visual_look",
                          "A hand may be nearby", now)
        class Visual:
            def __init__(self, hub):
                self.hub = hub

        runtime.multimodal = Visual(hub)
        try:
            live = client.get(
                "/v1/pet/robot-01/interaction-context", headers=tool
            )
            assert live.status_code == 200
            payload = live.json()
            assert payload["persistent_memory_included"] is False
            assert payload["raw_media_included"] is False
            assert payload["motor_authorized"] is False
            assert [cue["channel"] for cue in payload[
                "current_interaction_timeline"
            ]] == ["sensor", "tool"]
            assert "private secret" not in live.text
            assert client.get(
                "/v1/pet/robot-01/voice-context", headers=tool
            ).status_code == 403
            peer = client.get(
                "/v1/pet/robot-02/interaction-context", headers=tool
            ).json()
            assert peer["current_interaction_timeline"] == []
            assert client.get(
                "/v1/pet/unconfigured/interaction-context", headers=tool
            ).status_code == 404
            settings.voice_vision_tools_enabled = False
            cam_off = client.get(
                "/v1/pet/robot-01/interaction-context", headers=tool
            )
            assert cam_off.status_code == 200
            # Camera opt-out also revokes a completed visual_look receipt.
            # Independently consented WROOM touch must remain available.
            assert [cue["channel"] for cue in cam_off.json()[
                "current_interaction_timeline"
            ]] == ["sensor"]
            assert "A hand may be nearby" not in cam_off.text
            assert "touch_tap" in cam_off.json()["model_context"]
        finally:
            runtime.multimodal = None


def test_deleted_episode_tombstone_fences_late_replay_and_other_pets(tmp_path):
    ids = ["robot-01", "robot-02"]
    store = MemoryStore(tmp_path, ids)
    # Operator deletion can happen BEFORE a delayed callback finishes.
    assert not store.forget_episode("robot-01", "late_voice_event")
    assert not store.remember(
        "robot-01", "late_voice_event", "Old speech after revocation",
        kind="heard_human", source_robot="robot-01", witnessed=True,
    )
    # A second pet's private ledger is independent, even with the same ID.
    assert store.remember(
        "robot-02", "late_voice_event", "Independent second pet speech",
        kind="heard_human", source_robot="robot-02", witnessed=True,
    )
    assert store.remember(
        "robot-01", "existing_event", "Old private scene",
        kind="scene", source_robot="robot-01", witnessed=True,
    )
    assert store.forget_episode("robot-01", "existing_event")
    assert not store.remember(
        "robot-01", "existing_event", "Replayed scene after deletion",
        kind="scene", source_robot="robot-01", witnessed=True,
    )
    # The deletion remains enforced across full store construction/reconnect.
    reopened = MemoryStore(tmp_path, ids)
    assert not reopened.remember(
        "robot-01", "late_voice_event", "Replayed old audio after restart",
        kind="heard_human", source_robot="robot-01", witnessed=True,
    )
    assert not reopened.remember(
        "robot-01", "existing_event", "Replayed old scene after restart",
        kind="scene", source_robot="robot-01", witnessed=True,
    )
    assert reopened.count("robot-01") == 0
    assert reopened.count("robot-02") == 1
    assert reopened.search("robot-01", "private scene speech") == []


def test_stale_episode_trimmed_on_insert_is_not_reported_as_remembered(tmp_path):
    """An old trimmed eyewitness cannot be fanout truth for another pet."""
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    for i in range(250):
        assert store.remember(
            "robot-01", f"new{i:03}", f"new observation number {i}",
            kind="observation", source_robot="robot-01", witnessed=True,
            observed_at=1000 + i,
        )
    # SQLite accepted this INSERT, but retention immediately removes it.
    # A False receipt prevents PetController sharing an unretained eyewitness.
    assert not store.remember(
        "robot-01", "older_one", "older scene",
        kind="observation", source_robot="robot-01", witnessed=True,
        observed_at=900,
    )
    assert store.count("robot-01") == 250
    assert all(e.event_id != "older_one" for e in store.recent("robot-01", limit=50))
    assert not store.search("robot-01", "older scene")
    # Normal new evidence remains actionable, and a duplicate is still false.
    assert store.remember(
        "robot-01", "newest_one", "newest scene",
        kind="observation", source_robot="robot-01", witnessed=True,
        observed_at=1300,
    )
    assert not store.remember(
        "robot-01", "newest_one", "changed text",
        kind="observation", source_robot="robot-01", witnessed=True,
        observed_at=1301,
    )
    assert store.search("robot-01", "newest scene")[0].event_id == "newest_one"
    assert store.count("robot-01") == 250
    assert store.count("robot-02") == 0


def test_exact_episode_lookup_reaches_beyond_recent_fifty_without_peer_leak(tmp_path):
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    assert store.remember(
        "robot-01", "older_seen", "I saw a green paperclip",
        kind="object", source_robot="robot-01", witnessed=True,
        observed_at=100,
    )
    for index in range(75):
        assert store.remember(
            "robot-01", f"recent{index:03}", f"New event number {index}",
            kind="object", source_robot="robot-01", witnessed=True,
            observed_at=101 + index,
        )
    assert "older_seen" not in {
        memory.event_id for memory in store.recent("robot-01", limit=50)
    }
    event = store.get_episode("robot-01", "older_seen")
    assert event is not None
    assert event.event_id == "older_seen"
    assert event.witnessed and event.source_robot == "robot-01"
    assert store.get_episode("robot-02", "older_seen") is None
    with pytest.raises(ValueError, match="Unknown robot"):
        store.get_episode("unknown", "older_seen")
    with pytest.raises(ValueError, match="Invalid memory event ID"):
        store.get_episode("robot-01", "bad/id")
    assert store.forget_episode("robot-01", "older_seen")
    assert store.get_episode("robot-01", "older_seen") is None
    assert not store.remember(
        "robot-01", "older_seen", "Stale callback",
        kind="object", source_robot="robot-01", witnessed=True,
    )
    assert store.get_episode("robot-01", "older_seen") is None


def test_live_context_refuses_unowned_private_revision_and_cached_recall(
    settings, tokens, tmp_path,
):
    """No invalid private lease or unverified cached recall reaches Xiaozhi."""
    from types import SimpleNamespace

    from desk_robot.multimodal import CameraFrameHub

    settings.memory_dir = tmp_path
    settings.voice_vision_tools_enabled = True
    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = True
    robot = settings.robots[0].id
    hub = CameraFrameHub([item.id for item in settings.robots])
    hub.remember_tool(
        robot, "memory_recall", "PRIVATE_STALE_DETAIL",
        time.monotonic(),
    )
    hub.notify(robot, "touch_tap", time.monotonic())
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        original = runtime.multimodal
        runtime.multimodal = SimpleNamespace(hub=hub)
        try:
            generations = runtime.conversation._private_memory_generation
            assert generations[robot] == 0
            url = f"/v1/pet/{robot}/interaction-context"
            good = client.get(url, headers=headers)
            assert good.status_code == 200
            assert good.json()["private_memory_generation"] == 0
            assert "PRIVATE_STALE_DETAIL" not in good.text
            assert "touch_tap" in good.json()["model_context"]
            assert all(
                item.get("kind") != "memory_recall"
                for item in good.json()["current_interaction_timeline"]
            )
            for invalid in (None, True, -1, "0", 2**63):
                if invalid is None:
                    generations.pop(robot, None)
                else:
                    generations[robot] = invalid
                denied = client.get(url, headers=headers)
                assert denied.status_code == 200
                body = denied.json()
                assert body["private_memory_generation"] is None
                assert "PRIVATE_STALE_DETAIL" not in body["model_context"]
                assert "touch_tap" in body["model_context"]
                assert all(
                    item.get("kind") != "memory_recall"
                    for item in body["current_interaction_timeline"]
                )
            generations[robot] = 0
            restored = client.get(url, headers=headers)
            assert restored.status_code == 200
            assert restored.json()["private_memory_generation"] == 0
            assert "PRIVATE_STALE_DETAIL" not in restored.text
            assert "touch_tap" in restored.json()["model_context"]
            settings.fleet_text_sharing_enabled = False
            revoked = client.get(url, headers=headers)
            assert revoked.status_code == 200
            assert "PRIVATE_STALE_DETAIL" not in revoked.json()["model_context"]
            assert "touch_tap" in revoked.json()["model_context"]
        finally:
            runtime.multimodal = original



@pytest.mark.parametrize("query", [None, "silver key"])
def test_voice_recall_requires_independent_peer_sharing_consent(
    settings, tokens, tmp_path, query, monkeypatch,
):
    """A previously shared story cannot bypass local recall permission."""
    from types import SimpleNamespace

    from desk_robot.multimodal import CameraFrameHub

    settings.memory_dir = tmp_path
    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = True
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    params = {} if query is None else {"query": query}
    url = "/v1/pet/robot-02/voice-context"
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        memory = runtime.memory
        assert memory.remember(
            "robot-02", "peer_silver_key", "Peer silver key secret",
            kind="key", source_robot="robot-01", witnessed=False,
        )
        assert memory.remember(
            "robot-02", "own_silver_key", "Own silver key observation",
            kind="key", source_robot="robot-02", witnessed=True,
        )
        allowed = client.get(url, headers=headers, params=params)
        assert allowed.status_code == 200
        assert {item["source_robot"] for item in allowed.json()["memories"]} == {
            "robot-01", "robot-02",
        }
        for item in allowed.json()["memories"]:
            stored = memory.get_episode("robot-02", item["event_id"])
            assert stored is not None
            assert item["observed_at"] == stored.observed_at
            assert item["confidence"] == stored.confidence
            assert item["witnessed"] == stored.witnessed
        hub = CameraFrameHub([robot.id for robot in settings.robots])
        hub.remember_tool(
            "robot-02", "memory_recall", "Peer silver key secret", time.monotonic(),
        )
        settings.fleet_text_sharing_enabled = False
        with monkeypatch.context() as patch:
            patch.setattr(runtime, "multimodal", SimpleNamespace(hub=hub))
            denied = client.get(url, headers=headers, params=params)
        assert denied.status_code == 200
        assert "Peer silver key secret" not in denied.text
        assert "Own silver key observation" in denied.text
        assert all(item["witnessed"] for item in denied.json()["memories"])
        # The operator retains the ability to inspect and explicitly forget
        # stored historical text; revocation blocks model-facing disclosure.
        assert memory.count("robot-02") == 2


@pytest.mark.parametrize("query", [None, "silver key"])
def test_voice_recall_own_firsthand_not_crowded_out_by_peer_reports(
    settings, tokens, tmp_path, query, monkeypatch,
):
    """Peer reports must not use up the recall limit while sharing is off."""
    from functools import partial
    from types import SimpleNamespace

    from desk_robot.multimodal import CameraFrameHub
    from desk_robot.proactive_brain import proactive_memory_recall_receipt

    settings.memory_dir = tmp_path
    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = False
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    url = "/v1/pet/robot-02/voice-context"
    params = {} if query is None else {"query": query}
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        memory = runtime.memory
        hub = CameraFrameHub([robot.id for robot in settings.robots])

        class _RuntimeVision:
            def __init__(self, frame_hub):
                self.hub = frame_hub

            async def close(self):
                return None

        runtime.multimodal = _RuntimeVision(hub)
        # Seed an older, low-confidence firsthand row, then six newer high-confidence
        # peer reports so unscoped BM25/recent limit=6 would return only peer rows.
        assert memory.remember(
            "robot-02", "own_old_silver_key",
            "Own firsthand silver key under the lamp",
            kind="key", source_robot="robot-02", witnessed=True,
            observed_at=1000.0, confidence=0.1,
        )
        for index in range(6):
            assert memory.remember(
                "robot-02", f"peer_silver_{index}",
                "silver key on the desk",
                kind="key", source_robot="robot-01", witnessed=False,
                observed_at=2000.0 + index, confidence=1.0,
            )

        assert [item.event_id for item in memory.recent(
            "robot-02", limit=6, own_only=True,
        )] == ["own_old_silver_key"]
        assert [item.event_id for item in memory.search(
            "robot-02", "silver key", limit=6, own_only=True,
        )] == ["own_old_silver_key"]

        def proactive_episodes():
            receipt = client.portal.call(partial(
                proactive_memory_recall_receipt, runtime.pet, "robot-02",
                query_hint=query or "",
            ))
            return receipt["data"]["memory_recall"]["episodes"]

        settings.fleet_text_sharing_enabled = False
        denied = client.get(url, headers=headers, params=params)
        assert denied.status_code == 200
        body = denied.json()
        assert body["matched"] is True
        assert "silver key on the desk" not in denied.text
        assert "Own firsthand silver key under the lamp" in denied.text
        assert [item["event_id"] for item in body["memories"]] == ["own_old_silver_key"]
        assert all(
            item["witnessed"] and item["source_robot"] == "robot-02"
            for item in body["memories"]
        )

        assert [ep["event_id"] for ep in proactive_episodes()] == ["own_old_silver_key"]

        settings.fleet_text_sharing_enabled = True
        allowed = client.get(url, headers=headers, params=params)
        assert allowed.status_code == 200
        assert len(allowed.json()["memories"]) == 6
        assert any(
            item["source_robot"] == "robot-01"
            for item in allowed.json()["memories"]
        )
        proactive_allowed = proactive_episodes()
        assert len(proactive_allowed) == 3
        assert any(
            ep["event_id"].startswith("peer_silver_") and ep["witnessed"] is False
            and "robot-01" in ep["provenance"]
            for ep in proactive_allowed
        )

        settings.fleet_text_sharing_enabled = False
        assert [ep["event_id"] for ep in proactive_episodes()] == ["own_old_silver_key"]
        # A missing or malformed grant cannot let peer rows consume the query limit.
        with monkeypatch.context() as patch:
            incomplete = SimpleNamespace(mode=settings.mode, voice_memory_tools_enabled=True)
            patch.setattr(runtime.pet, "settings", incomplete)
            assert [ep["event_id"] for ep in proactive_episodes()] == ["own_old_silver_key"]
            incomplete.fleet_text_sharing_enabled = "false"
            assert [ep["event_id"] for ep in proactive_episodes()] == ["own_old_silver_key"]
        assert memory.count("robot-02") == 7


@pytest.mark.parametrize("regrant", [False, True])
@pytest.mark.parametrize("query", [None, "silver key"])
def test_voice_recall_rejects_peer_consent_revoked_during_sqlite_read(
    settings, tokens, tmp_path, monkeypatch, regrant, query,
):
    settings.memory_dir = tmp_path
    settings.voice_memory_tools_enabled = True
    settings.fleet_text_sharing_enabled = True
    headers = {"Authorization": f"Bearer {tokens['DESK_ROBOT_TOOL_TOKEN']}"}
    with TestClient(create_app(settings)) as client:
        memory = client.app.state.runtime.memory
        assert memory.remember(
            "robot-02", "peer_silver_key", "Peer silver key secret",
            kind="key", source_robot="robot-01", witnessed=False,
        )
        original = memory.core_facts

        def revoke_during_read(robot_id, *, limit):
            settings.fleet_text_sharing_enabled = False
            if regrant:
                settings.fleet_text_sharing_enabled = True
            return original(robot_id, limit=limit)

        monkeypatch.setattr(memory, "core_facts", revoke_during_read)
        result = client.get(
            "/v1/pet/robot-02/voice-context", headers=headers,
            params={} if query is None else {"query": query},
        )
        assert result.status_code == 403
        assert "Peer silver key secret" not in result.text


def test_duplicate_recall_terms_do_not_change_fts_matches_or_scores():
    from desk_robot.memory import _fts_query

    with sqlite3.connect(":memory:") as db:
        db.execute("CREATE VIRTUAL TABLE notes USING fts5(summary, tokenize='porter unicode61')")
        db.executemany(
            "INSERT INTO notes(summary) VALUES (?)",
            [("silver key",), ("silver spoon",), ("key ring",), ("notebook",)] * 62
            + [("silver key",), ("notebook",)],
        )

        def matches(query):
            return db.execute(
                "SELECT rowid, bm25(notes) FROM notes WHERE notes MATCH ? ORDER BY rowid",
                (_fts_query(query),),
            ).fetchall()

        expected = matches("silver key")
        assert len(expected) == 187
        for query in ("silver key silver key", "SILVER silver KEY key"):
            assert matches(query) == expected
        for query in ("what is there", "Do you remember?", "???"):
            assert _fts_query(query) == ""


def test_full_recall_candidate_ranking_is_stable_across_row_order():
    from desk_robot.memory import _rank_search_rows

    now = 1_700_000_000.0
    rows = [
        (f"note{i:03}", "robot-01", 1, "object", "silver key", now - 60, 0.8, -1e-6, 0)
        for i in range(248)
    ]
    rows.extend([
        ("note248", "robot-02", 0, "object", "silver key", now - 60, 0.8, -1e-6, 0),
        ("note249", "robot-01", 1, "object", "silver key", now - 86400, 0.1, -0.25, 0),
    ])
    expected = ["note249", *(f"note{i:03}" for i in range(247, 236, -1))]
    for candidates in (rows, rows[::-1], rows[::2] + rows[1::2]):
        for limit in (1, 6, 12):
            result = _rank_search_rows("robot-01", candidates, now=now, limit=limit)
            assert [item.event_id for item in result] == expected[:limit]
    assert _rank_search_rows("robot-01", [], now=now, limit=12) == []


def test_recall_accepts_up_to_one_minute_of_clock_skew():
    from desk_robot.memory import _rank_search_rows

    now = 1_700_000_000.0
    for offset, expected in ((59, ["key"]), (60, ["key"]), (61, [])):
        row = ("key", "robot-01", 1, "object", "silver key", now + offset, 0.8, -0.4, 0)
        result = _rank_search_rows("robot-01", [row], now=now, limit=1, own_only=True)
        assert [item.event_id for item in result] == expected, offset


def test_recall_fills_remaining_space_with_the_best_deferred_repeat():
    from desk_robot.memory import _rank_search_rows

    now = 1_700_000_000.0
    rows = [
        ("top", "robot-01", 1, "object", "silver key", now, 0.8, -0.4, 0),
        ("dup1", "robot-01", 1, "object", "SILVER KEY", now, 0.8, -0.3, 0),
        ("dup2", "robot-01", 1, "object", "silver   key", now, 0.8, -0.2, 0),
        ("distinct", "robot-01", 1, "object", "brass key in a drawer", now, 0.8, -0.1, 0),
    ]
    expected_by_limit = {
        1: ["top"],
        2: ["top", "distinct"],
        3: ["top", "distinct", "dup1"],
        4: ["top", "dup1", "dup2", "distinct"],
    }
    for candidates in (rows, rows[::-1]):
        for limit, expected in expected_by_limit.items():
            result = _rank_search_rows("robot-01", candidates, now=now, limit=limit, own_only=True)
            assert [item.event_id for item in result] == expected, limit


def test_search_isolates_malformed_persisted_sqlite_rows_and_preserves_provenance(tmp_path):
    now = time.time()
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])
    assert store.remember(
        "robot-01", "valid_own", "silver key firsthand",
        kind="key", source_robot="robot-01", witnessed=True,
        observed_at=now - 30, confidence=0.9,
    )
    assert store.remember(
        "robot-01", "valid_peer", "silver key peer story",
        kind="key", source_robot="robot-02", witnessed=False,
        observed_at=now - 20, confidence=0.95,
    )
    with store._connect("robot-01") as db:
        # Deliberately simulate malformed persisted data, not an old schema.
        db.execute("PRAGMA ignore_check_constraints=ON")
        rows = [
            (
                "peer_claim_spoof", "robot-01", 1, "peer_claim",
                "silver key spoof", now - 10, 0.9,
            ),
            ("text_clock", "robot-01", 1, "key", "silver key bad clock", "not-a-time", 0.9),
            ("future_clock", "robot-01", 1, "key", "silver key future", now + 86400, 0.9),
            ("inf_conf", "robot-01", 1, "key", "silver key inf conf", now - 15, float("inf")),
            ("bad_conf", "robot-01", 1, "key", "silver key bad conf", now - 15, 2.5),
            ("bad_witness", "robot-02", 1, "key", "silver key wrong witness", now - 15, 0.8),
            ("self_unwit", "robot-01", 0, "key", "silver key self unwitnessed", now - 15, 0.8),
            ("ctrl_text", "robot-01", 1, "key", "silver key \x00 bad", now - 15, 0.8),
        ]
        db.executemany(
            """INSERT INTO memories
               (event_id,source_robot,witnessed,kind,summary,observed_at,confidence,last_access_at)
               VALUES (?,?,?,?,?,?,?,?)""",
            [(*row, row[5]) for row in rows],
        )
    store = MemoryStore(tmp_path, ["robot-01", "robot-02"])

    own_matches = store.search("robot-01", "silver key", limit=6, own_only=True)
    assert [m.event_id for m in own_matches] == ["valid_own"]
    assert own_matches[0].witnessed is True

    all_matches = store.search("robot-01", "silver key", limit=6, own_only=False)
    by_id = {m.event_id: m for m in all_matches}
    assert set(by_id) == {"valid_own", "valid_peer", "peer_claim_spoof"}
    assert by_id["valid_own"].witnessed is True
    assert by_id["valid_peer"].witnessed is False
    assert by_id["peer_claim_spoof"].witnessed is False


@pytest.mark.parametrize("entrypoint", ["voice", "proactive"])
def test_capped_recall_keeps_distinct_numbered_locations(settings, tokens, entrypoint):
    from functools import partial

    from desk_robot.proactive_brain import proactive_memory_recall_receipt

    settings.voice_memory_tools_enabled = True
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        now = time.time()
        samples = (
            ("latest", "The silver lanyard was coiled next to the handle inside locker 1."),
            ("older", "The silver lanyard was coiled next to the handle inside locker 11."),
            ("repeat", "The silver lanyard is coiled next to the handle inside locker #1."),
            ("bag", "The silver lanyard lay inside a blue bag."),
            ("hook", "I put the silver lanyard on a hook."),
            ("car", "The car once had a silver lanyard."),
            ("pocket", "Someone has the silver lanyard in their pocket."),
            ("table", "We photographed a silver lanyard on the table."),
            ("studio", "A silver lanyard fell behind the heater in the studio."),
        )
        for index, (event_id, summary) in enumerate(samples):
            assert runtime.memory.remember(
                "robot-01", event_id, summary, kind="heard_human",
                source_robot="robot-01", witnessed=True, observed_at=now - 20 - index,
                confidence=.98 if index < 3 else .2,
            )

        def recall(query):
            if entrypoint == "proactive":
                receipt = client.portal.call(partial(
                    proactive_memory_recall_receipt, runtime.pet, "robot-01",
                    query_hint=query,
                ))
                return receipt["data"]["memory_recall"]["episodes"]
            response = client.get(
                "/v1/pet/robot-01/voice-context", headers=headers, params={"query": query},
            )
            assert response.status_code == 200
            return response.json()["memories"]

        assert [row["event_id"] for row in recall("locker 11")] == ["older"]
        assert [row["event_id"] for row in recall("locker 1")] == ["latest", "repeat"]
        assert recall("violin") == []

        rows = recall("silver lanyard")
        assert [row["event_id"] for row in rows[:2]] == ["latest", "older"]
        assert rows[0]["observed_at"] > rows[1]["observed_at"]
        assert len(rows) == (3 if entrypoint == "proactive" else 6)
        assert "repeat" not in [row["event_id"] for row in rows]

        vietnamese = (
            ("wrong_drawer", "Chìa khóa nằm trong ngăn kéo 1."),
            ("visit_twice", "Tôi mở ngăn kéo 2 lần."),
            ("two_days_ago", "Tôi mở ngăn kéo 2 ngày trước."),
            ("decimal", "Tôi mở ngăn kéo 2,5 phút trước."),
            ("right_nfc", "Chìa khóa nằm trong ngăn kéo số 2 ngày hôm nay."),
            ("right_nfd", unicodedata.normalize("NFD", "Chìa khóa nằm trong ngăn kéo 2.")),
        )
        for index, (event_id, summary) in enumerate(vietnamese):
            assert runtime.memory.remember(
                "robot-01", event_id, summary, kind="heard_human",
                source_robot="robot-01", witnessed=True, observed_at=now - index,
            )
        assert runtime.memory.remember(
            "robot-01", "private_peer", "Chìa khóa nằm trong ngăn kéo 3.",
            kind="peer_utterance", source_robot="robot-02", witnessed=False, observed_at=now,
        )
        query = "Do you remember ngăn kéo 2?"
        for variant in (
            query,
            unicodedata.normalize("NFD", query),
            "ngăn  kéo #2",
            unicodedata.normalize("NFD", "ngăn kéo số 2"),
            "Do you remember ngăn kéo số 2 ngày hôm nay?",
            "Do you remember ngăn kéo #2 ngày hôm nay?",
        ):
            assert {row["event_id"] for row in recall(variant)} == {"right_nfc", "right_nfd"}
        assert recall("Do you remember ngăn kéo 3?") == []
        assert recall("Do you remember drawer 2?") == []
        assert {row["event_id"] for row in recall("locker 11 or ngăn kéo 1")} == {
            "older", "wrong_drawer",
        }

        # A Vietnamese day phrase must not override an explicit English drawer number.
        for number in (2, 1):
            assert runtime.memory.remember(
                "robot-01", f"today_{number}", f"The cog is in drawer #{number} ngày hôm nay.",
                kind="heard_human", source_robot="robot-01", witnessed=True,
                observed_at=now - number,
            )
        assert [row["event_id"] for row in recall("drawer #2 ngày hôm nay")] == ["today_2"]
        assert [row["event_id"] for row in recall("drawer #2")] == ["today_2"]


@pytest.mark.parametrize("entrypoint", ["voice", "proactive"])
def test_explicit_english_location_survives_adjacent_time_words(settings, tokens, entrypoint):
    from functools import partial

    from desk_robot.proactive_brain import proactive_memory_recall_receipt

    settings.voice_memory_tools_enabled = True
    robot = "robot-01"
    headers = {"Authorization": "Bearer " + tokens["DESK_ROBOT_TOOL_TOKEN"]}
    with TestClient(create_app(settings)) as client:
        runtime = client.app.state.runtime
        for event, summary in (
            ("right", "I saw the brass cog in drawer #2 days ago."),
            ("wrong", "I saw the brass cog in drawer #1."),
        ):
            assert runtime.memory.remember(
                robot, event, summary, kind="heard_human", source_robot=robot, witnessed=True,
            )

        def recalled(query):
            if entrypoint == "proactive":
                receipt = client.portal.call(partial(
                    proactive_memory_recall_receipt, runtime.pet, robot,
                    query_hint=query,
                ))
                rows = receipt["data"]["memory_recall"]["episodes"]
            else:
                response = client.get(
                    f"/v1/pet/{robot}/voice-context", headers=headers, params={"query": query},
                )
                assert response.status_code == 200
                rows = response.json()["memories"]
            return {row["event_id"] for row in rows}

        assert recalled("Do you remember the brass cog in drawer #2 days ago?") == {"right"}
        assert recalled("brass cog in drawer #2") == {"right"}
        assert recalled("brass cog in drawer #1") == {"wrong"}
        assert recalled("brass cog in drawer #9 days ago") == set()
        assert recalled("brass cog in locker #2") == set()
        assert recalled("brass cog in drawer 2 days ago") == {"right", "wrong"}
