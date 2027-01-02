"""S05 joined idea ranking, corrected durable reminder, and independent local facts."""
import time

from test_forgotten_turn_replay import _call, _decision, _durable_turn_session, _tools
from test_phase7_virtual_sessions import _set_env_tokens

ROBOT = "robot-01"
API = f"/v1/pet/{ROBOT}"
EXAM = "My statistics exam is tomorrow."
IDEA = "Ask how the statistics exam went."
REMIND = "Remind me to pack my keys when you see them."
CORRECT = "Actually, change that reminder to pack the red keys."
PROBE = "What about the desk notes?"
RECALL = "Where is the lab notebook?"
TOPIC = "The lab notebook is on the upper shelf."


async def test_s05_exam_due_and_corrected_reminder_survive_overnight_reopen(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    start = time.mktime((2026, 2, 1, 18, 0, 0, 0, 0, -1))
    wall = [start]
    localtime = time.localtime
    monkeypatch.setattr(time, "time", lambda: wall[0])
    monkeypatch.setattr(time, "localtime", lambda t=None: localtime(wall[0] if t is None else t))
    previews = []

    async def planner(ctx):
        if ctx.get("tool_results"):
            return _decision("silence")
        if ctx["text"] == EXAM:
            return _tools(_call(
                "exam", "idea", op="save", summary=IDEA, context_tags=["exam"],
                ttl_s=48 * 3600, reconsider_at=start + 12 * 3600,
            ))
        if ctx["text"] == REMIND:
            return _tools(_call(
                "keys", "remind", op="create", trigger_kind="visual", trigger_query="keys",
                message="Pack the keys.",
            ))
        if ctx["text"] == CORRECT:
            item, = ctx["standing_intents"]
            assert item["id"] == reminder_id and item["message"] == "Pack the keys."
            return _tools(_call(
                "edit", "remind", op="update", intent_id=item["id"],
                trigger_query="red keys", message="Pack the red keys.",
            ))
        if ctx["text"] == RECALL:
            return _tools(_call("find", "recall", op="search", scope="memory", query="notebook"))
        assert ctx["text"] == PROBE
        previews.append((ctx.get("ideas", []), ctx["standing_intents"]))
        return _decision("silence")

    def receipt(response, name, key=None):
        [row] = response.raise_for_status().json()["tool_results"]
        assert row["name"] == name and row["ok"], row
        if key is not None:
            assert row["data"][key] is True, row
        return row["data"]

    async def read(client, suffix, key):
        return (await client.get(f"{API}/{suffix}", headers=auth)).raise_for_status().json()[key]

    async with _durable_turn_session(tmp_path, auth, planner) as session:
        rt, client, ask, _, audio, *_ = session
        # A separate curated fact enters through the authenticated API; the
        # independent episode is a synthetic, explicitly seeded witness.
        result = await client.put(
            f"{API}/core-memory/favorite_game", headers=auth, json={"value": "chess"},
        )
        assert result.raise_for_status().json()["changed"]
        assert rt.memory.remember(
            ROBOT, "independent-notebook", TOPIC, kind="user_fact",
            source_robot=ROBOT, witnessed=True,
        )
        independent = rt.memory.get_episode(ROBOT, "independent-notebook")
        core = await read(client, "core-memory", "core_facts")
        idea = receipt(await ask("exam-turn", EXAM), "idea", "saved")
        exam_id = idea["idea_id"]
        initial_ideas = await read(client, "ideas", "ideas")
        [exam] = initial_ideas
        assert exam["id"] == exam_id and exam["summary"] == IDEA
        assert exam["reconsider_at"] == start + 12 * 3600
        assert exam["expires_at"] == start + 48 * 3600
        reminder = receipt(await ask("keys-turn", REMIND), "remind", "created")
        reminder_id = reminder["intent_id"]
        [original] = await read(client, "reminders", "reminders")
        assert original["id"] == reminder_id and original["revision"] == 1
        edited = receipt(await ask("correction-turn", CORRECT), "remind", "updated")
        assert edited["intent_id"] == reminder_id
        [corrected] = await read(client, "reminders", "reminders")
        assert corrected["id"] == reminder_id and corrected["revision"] == 2
        assert corrected["source_event_id"] == original["source_event_id"]
        assert corrected["trigger_query"] == "red keys"
        assert corrected["message"] == "Pack the red keys."
        assert corrected["state"] == "armed"
        # Six newer topical distractors exceed the five-card budget. Before
        # reconsideration is due, the same query favors their topical overlap.
        for i in range(6):
            wall[0] += 1
            response = await client.post(
                f"{API}/ideas", headers=auth,
                json={"summary": f"Desk notes about item {i}", "context_tags": ["desk"],
                      "ttl_s": 24 * 3600, "source_event_id": f"desk-note-{i}"},
            )
            response.raise_for_status()
        assert len(await read(client, "ideas", "ideas")) == 7
        assert (await ask("before-night", PROBE)).raise_for_status().json()["action"] == "silence"
        before, seen_reminders = previews[-1]
        assert len(before) == 5 and exam_id not in {item["id"] for item in before}
        assert seen_reminders[0]["id"] == reminder_id
        assert not audio

    # Advance wall time only. Same persisted DB, fresh complete app lifecycle,
    # same question and independent data; no synthetic model knowledge added.
    wall[0] = start + 13 * 3600
    async with _durable_turn_session(tmp_path, auth, planner) as session:
        rt, client, ask, _, audio, *_ = session
        observed = await read(client, "ideas", "ideas")
        assert len(observed) == 7
        assert next(item for item in observed if item["id"] == exam_id) == exam
        assert await read(client, "reminders", "reminders") == [corrected]
        assert await read(client, "core-memory", "core_facts") == core
        assert rt.memory.get_episode(ROBOT, "independent-notebook") == independent
        assert (await ask("after-night", PROBE)).raise_for_status().json()["action"] == "silence"
        after, seen_reminders = previews[-1]
        assert len(previews) == 2 and len(after) == 5
        assert after[0]["id"] == exam_id and after[0]["summary"] == IDEA
        [shown] = seen_reminders
        assert (shown["id"], shown["trigger_query"], shown["message"], shown["state"]) == (
            reminder_id, "red keys", "Pack the red keys.", "armed",
        )
        episodes = receipt(await ask("independent-recall", RECALL), "recall")["memory_recall"]
        note = next(row for row in episodes["episodes"] if row["event_id"] == independent.event_id)
        assert note["summary"] == TOPIC and note["witnessed"]
        assert await read(client, "reminders", "reminders") == [corrected] and not audio
        print("S05 overnight: 7 stored ideas; due exam rank 1/5, one corrected armed r2 reminder, "
              "independent curated fact and witnessed Recall preserved, no playback")

    # Independent life cycles: a later read must not present expired ideas,
    # while the durable request and unrelated facts remain.
    wall[0] = start + 49 * 3600
    async with _durable_turn_session(tmp_path, auth, planner) as session:
        rt, client, ask, _, audio, *_ = session
        assert await read(client, "ideas", "ideas") == []
        assert (await ask("after-expiry", PROBE)).raise_for_status().json()["action"] == "silence"
        assert previews[-1][0] == []
        assert await read(client, "reminders", "reminders") == [corrected]
        assert await read(client, "core-memory", "core_facts") == core
        assert rt.memory.get_episode(ROBOT, "independent-notebook") == independent and not audio
        print("S05 after 49 simulated hours: expired ideas hidden, same reminder/facts remain")
