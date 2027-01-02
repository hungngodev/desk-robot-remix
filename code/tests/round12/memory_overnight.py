"""S05 joined idea ranking, corrected durable reminder, and independent local facts."""
import time
from dataclasses import asdict

from desk_robot import cli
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
RATED_EVENT = "rated-action"
RATED_TEXT = "Give me one brief study suggestion."
RATED_REPLY = "Review one statistics exercise at a time."
MIXED = "helpful, but badly timed"
CHARACTER = "Steady, curious chess companion."


PRIVATE_TEXT = "A newer private note: turquoise rehearsal 624."
PRIVATE_EVENT = "newer-private-interaction"


async def _selected_review(rt, client, ask, auth, tool_auth, rated_outcome):
    """The actual reviewed row is selected after a real later private turn."""
    newest = await ask(PRIVATE_EVENT, PRIVATE_TEXT)
    result, = newest.raise_for_status().json()["tool_results"]
    assert result["ok"] and result["name"] == "idea" and result["data"]["saved"]
    private_ideas = (await client.get(f"{API}/ideas", headers=auth)).raise_for_status().json()
    assert any(item["summary"] == PRIVATE_TEXT and item["source_event_id"] == PRIVATE_EVENT
               for item in private_ideas["ideas"])
    owner_outcomes = (await client.get(f"{API}/outcomes", headers=auth)).raise_for_status().json()
    newer_outcomes = [row for row in owner_outcomes["outcomes"] if row["event_id"] == PRIVATE_EVENT]
    assert newer_outcomes and all(row["created_at"] > rated_outcome.created_at
                                  for row in newer_outcomes)

    # The selection is made after the newer event, by exact stored outcome ID.
    chosen = (await client.post(f"{API}/review-selection", headers=auth, json={
        "outcome_id": rated_outcome.id, "remote_inference": False,
    })).raise_for_status().json()
    assert chosen["read_only"] and not chosen["fictional_only"]
    assert chosen["outcome_id"] == rated_outcome.id
    path = f"/v1/review/{chosen['selection_id']}"
    selected = await client.get(path, headers=tool_auth)
    data = selected.raise_for_status().json()
    assert data["read_only"] and not data["fictional_only"]
    assert data["robot_id"] == ROBOT and data["outcome"] == asdict(rated_outcome)
    assert PRIVATE_TEXT not in selected.text and PRIVATE_EVENT not in selected.text
    assert all(row["id"] not in selected.text for row in newer_outcomes)
    assert data["settings_at_turn"]["revision"] == rated_outcome.revision
    assert (await client.get(path, headers=tool_auth, params={
        "outcome_id": newer_outcomes[0]["id"],
    })).status_code == 403
    for suffix in ("context", "outcomes", "memories"):
        assert (await client.get(f"{API}/{suffix}", headers=tool_auth)).status_code == 403

    # The existing CLI preview constructs, but does not apply, a revision-bound
    # proposal. No product review-inference or mutation endpoint is invented.
    profile = (await client.get(f"{API}/profile", headers=auth)).raise_for_status().json()
    old = data["settings_at_turn"]
    preference = "Offer study suggestions at a convenient pause."
    assert preference not in old["preferences"]
    assert profile["revision"] == data["current_settings_revision"] == old["revision"]
    args = cli._build_parser().parse_args([
        "pet", "edit", ROBOT, "--expected-revision", str(data["current_settings_revision"]),
        "--character", old["character"],
        *[part for pref in [*old["preferences"], preference] for part in ("--preference", pref)],
        "--note", "Scoped review suggestion", "--dry-run",
    ])
    preview = await cli._request_pet(client, args)
    assert preview == {
        "robot_id": ROBOT, "dry_run": True,
        "proposal": {
            "expected_revision": profile["revision"], "character": old["character"],
            "preferences": [*old["preferences"], preference],
            "note": "Scoped review suggestion",
        },
    }
    assert (await client.post(path, headers=tool_auth, json=preview["proposal"])).status_code == 405
    blocked = await client.post(f"{API}/behavior", headers=tool_auth, json=preview["proposal"])
    assert blocked.status_code == 403
    unchanged = (await client.get(f"{API}/profile", headers=auth)).raise_for_status().json()
    assert unchanged == profile
    assert rt.memory.get_outcome(ROBOT, rated_outcome.id) == rated_outcome
    same = (await client.get(path, headers=tool_auth)).raise_for_status().json()
    assert same == data
    print("S05 selected review", rated_outcome.id, "revision", old["revision"],
          "newer private marker absent, actual CLI proposal preview only")


async def test_s05_exam_due_and_corrected_reminder_survive_overnight_reopen(tmp_path, monkeypatch):
    token, tool_token = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    auth = {"Authorization": f"Bearer {token}"}
    tool_auth = {"Authorization": f"Bearer {tool_token}"}
    start = time.mktime((2026, 2, 1, 18, 0, 0, 0, 0, -1))
    wall = [start]
    localtime = time.localtime
    monkeypatch.setattr(time, "time", lambda: wall[0])
    monkeypatch.setattr(time, "localtime", lambda t=None: localtime(wall[0] if t is None else t))
    previews = []
    habit_previews = []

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
        if ctx["text"] == RATED_TEXT:
            return _decision("speak", RATED_REPLY)
        if ctx["text"] == PRIVATE_TEXT:
            return _tools(_call(
                "private", "idea", op="save", summary=PRIVATE_TEXT, context_tags=["private"],
                ttl_s=600,
            ))
        assert ctx["text"] == PROBE
        previews.append((ctx.get("ideas", []), ctx["standing_intents"]))
        habit_previews.append(ctx.get("habits", []))
        return _decision("silence")

    def receipt(response, name, key=None):
        [row] = response.raise_for_status().json()["tool_results"]
        assert row["name"] == name and row["ok"], row
        if key is not None:
            assert row["data"][key] is True, row
        return row["data"]

    async def read(client, suffix, key):
        return (await client.get(f"{API}/{suffix}", headers=auth)).raise_for_status().json()[key]

    async def profile(client):
        return (await client.get(f"{API}/profile", headers=auth)).raise_for_status().json()

    def feedback_habit(habits):
        [habit] = [row for row in habits if row["key"] == "feedback_signal"]
        return habit["value"]

    signal = {"signal": "timing_negative", "topic": "positive", "event_id": RATED_EVENT}
    profile_keys = ("character", "preferences", "revision")

    async with _durable_turn_session(tmp_path, auth, planner) as session:
        rt, client, ask, _, audio, _, commands = session
        assert (await profile(client))["revision"] == 0
        saved_profile = (await client.post(f"{API}/behavior", headers=auth, json={
            "expected_revision": 0, "character": CHARACTER,
            "preferences": ["Keep suggestions concise."],
        })).raise_for_status().json()
        assert saved_profile["revision"] == 1 and saved_profile["character"] == CHARACTER
        profile_before = {key: saved_profile[key] for key in profile_keys}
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

        # Actual directed reply and local playback confirmation, not a seeded outcome.
        rated = (await ask(RATED_EVENT, RATED_TEXT)).raise_for_status().json()
        assert rated["event_id"] == RATED_EVENT and rated["text"] == RATED_REPLY
        assert rated["action"] == "speak" and not rated["motor_authorized"]
        assert audio == [RATED_REPLY] and len([row for row in commands if row["op"] == "play"]) == 1
        outcomes = rt.memory.list_outcomes(ROBOT)
        [unrated] = [row for row in outcomes if row.event_id == RATED_EVENT]
        assert unrated.chosen_action == "speak" and unrated.outcome == "spoken_confirmed"
        assert unrated.revision == profile_before["revision"] and unrated.feedback is None
        outcome_id = unrated.id
        feedback = (await client.post(f"{API}/feedback", headers=auth, json={
            "event_id": RATED_EVENT, "outcome_id": outcome_id, "feedback": MIXED,
        })).raise_for_status().json()
        assert feedback["updated"] == 1 and feedback["outcome_id"] == outcome_id
        assert not feedback["rules_mutated"] and not feedback["motor_authorized"]
        rated_outcome = rt.memory.get_outcome(ROBOT, outcome_id)
        assert rated_outcome.feedback == MIXED
        assert [row for row in rt.memory.list_outcomes(ROBOT) if row.id != outcome_id] == [
            row for row in outcomes if row.id != outcome_id
        ]
        rated_profile = await profile(client)
        assert feedback_habit(rated_profile["learned_habits"]) == signal
        assert {key: rated_profile[key] for key in profile_keys} == profile_before
        learned = rated_profile["learned_habits"]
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
        assert feedback_habit(habit_previews[-1]) == signal
        assert audio == [RATED_REPLY]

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
        assert rt.memory.get_outcome(ROBOT, outcome_id) == rated_outcome
        before_reset = await profile(client)
        assert {key: before_reset[key] for key in profile_keys} == profile_before
        assert before_reset["learned_habits"] == learned
        assert feedback_habit(habit_previews[-1]) == signal

        await _selected_review(rt, client, ask, auth, tool_auth, rated_outcome)
        reset = (await client.post(f"{API}/habits/reset", headers=auth)).raise_for_status().json()
        assert reset["character_preserved"] and not reset["motor_authorized"]
        assert reset["removed"] == len(learned) and reset["removed"] >= 1
        after_reset = await profile(client)
        assert after_reset["learned_habits"] == []
        assert {key: after_reset[key] for key in profile_keys} == profile_before
        assert rt.memory.get_outcome(ROBOT, outcome_id) == rated_outcome
        after_reset_turn = (await ask("after-habit-reset", PROBE)).raise_for_status().json()
        assert after_reset_turn["action"] == "silence"
        assert habit_previews[-1] == []
        assert await read(client, "reminders", "reminders") == [corrected]
        assert await read(client, "core-memory", "core_facts") == core
        print("S05 overnight: 7 stored ideas; due exam rank 1/5, one corrected armed r2 reminder, "
              "independent facts preserved; rated outcome", outcome_id, signal,
              "habits reset", reset["removed"], "character", after_reset["character"])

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
        final_profile = await profile(client)
        assert {key: final_profile[key] for key in profile_keys} == profile_before
        assert final_profile["learned_habits"] == [] and habit_previews[-1] == []
        assert rt.memory.get_outcome(ROBOT, outcome_id) == rated_outcome
        print("S05 after 49 simulated hours: expired ideas hidden, same reminder/facts remain, "
              "character preserved and reset persisted")
