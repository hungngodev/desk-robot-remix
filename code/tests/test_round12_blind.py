"""Round 12 scripted request capture and external, receipt-gated retention comparison.

Run at pinned #2316 393c2ff05 from code/ with PYTHONPATH=tests:laptop/src:scripts
and pytest_asyncio.plugin. Fixtures and settings are synthetic and isolated.
No prompts are changed, no model is evaluated, and no live endpoint is used.
Blind packs contain only opaque case IDs and complete HTTP request bodies;
the separate answer key is for scoring AFTER an independent model run.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import time
from pathlib import Path

import httpx
import pytest
from test_phase7_virtual_sessions import _make_settings, _set_env_tokens
from test_project_brain_tool_outcome import _project_app
from test_project_week import (
    _activity_prompt,
    _copy_store,
    _equal_revision_requests,
    _look_call,
    _measure_activity,
    _opportunity,
    _say,
    _set_scene,
)

ROBOT = "robot-01"
API = f"/v1/pet/{ROBOT}"
SEED = 421709
RECEIPT_EVENT_ID = "evt_7f3b9a41d2c6e508"
SILENCE = '{"action":"silence"}'


def ctx(body):
    return json.loads(json.loads(body)["messages"][1]["content"])


def digest(body):
    return hashlib.sha256(body.encode()).hexdigest()


def save_blind(name, examples, tmp_path):
    # No ground-truth fields, arm IDs or test labels are in the request.
    # Each capture is presented twice, in seeded order and the reverse order.
    examples = list(examples)
    rng = random.Random(SEED)
    rng.shuffle(examples)
    sequence = examples + list(reversed(examples))
    pack, key = [], {}
    for i, (truth, body) in enumerate(sequence):
        blind_id = f"case-{i:03d}"
        pack.append({"id": blind_id, "body": body})
        key[blind_id] = {"truth": truth, "sha256": digest(body)}
    assert len({r["id"] for r in pack}) == len(pack)
    # Only the actual request body is delivered to the evaluator. Guard both
    # the envelope and the previously descriptive intervention ID.
    assert all(
        set(row) == {"id", "body"}
        and row["id"] not in row["body"]
        and "synthetic-miss-receipt" not in row["body"]
        for row in pack
    )
    out = Path(os.environ.get("PIP_ROUND12_OUTPUT", str(tmp_path / "blinded")))
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{name}.blind.json").write_text(json.dumps(pack, indent=2))
    (out / f"{name}.key.json").write_text(json.dumps(key, indent=2))
    return len(pack)


def fixed_wall(mp):
    now = [time.mktime((2026, 2, 1, 14, 0, 0, 0, 0, -1))]
    local = time.localtime
    mp.setattr(time, "time", lambda: now[0])
    mp.setattr(time, "localtime", lambda t=None: local(now[0] if t is None else t))
    return now


def body_change(a, b):
    """Recursive semantic differences while preserving message content as parsed JSON."""
    def decode(body):
        o = json.loads(body)
        for m in o.get("messages", []):
            try:
                m["content"] = json.loads(m["content"])
            except (KeyError, ValueError, TypeError):
                pass
        return o

    def diff(x, y, path=""):
        if type(x) is not type(y):
            return [path]
        if isinstance(x, dict):
            return [
                p
                for k in sorted(x.keys() | y.keys())
                for p in (
                    [path + "/" + k]
                    if k not in x or k not in y
                    else diff(x[k], y[k], path + "/" + k)
                )
            ]
        if isinstance(x, list):
            return [
                p
                for i in range(max(len(x), len(y)))
                for p in (
                    [f"{path}/{i}"]
                    if i >= len(x) or i >= len(y)
                    else diff(x[i], y[i], f"{path}/{i}")
                )
            ]
        return [path] if x != y else []

    return diff(decode(a), decode(b))


async def test_blind_five_history_and_recall_alternative(tmp_path, monkeypatch):
    raw = []
    handle = httpx.MockTransport.handle_async_request

    async def observe(self, req):
        if req.url.path == "/api/chat":
            raw.append((await req.aread()).decode())
        return await handle(self, req)

    with monkeypatch.context() as mp:
        mp.setattr(httpx.MockTransport, "handle_async_request", observe)
        parsed = await _equal_revision_requests(tmp_path, mp)

    cases = list(parsed)
    bodies = dict(zip(cases, raw[-5:], strict=True))
    assert all(json.loads(bodies[case]) == parsed[case] for case in cases)
    truth = dict(
        hit="captured positive sighting",
        miss="captured miss; not separately retained",
        untried="private proposal edit; no Look",
        noted="captured miss with authored private summary",
        finished="positive sighting plus authored completion note (NOT independent effect)",
    )
    pairs = [
        ("miss", "untried"), ("miss", "noted"), ("hit", "finished"), ("hit", "miss"),
    ]
    print("FIVE", json.dumps({
        "blind_examples": save_blind(
            "five", [({"case": k, "evidence": truth[k]}, bodies[k]) for k in cases], tmp_path,
        ),
        "comparisons": [{
            "a": a, "b": b, "byte_equal": bodies[a] == bodies[b],
            "changed": body_change(bodies[a], bodies[b]),
        } for a, b in pairs],
    }))
    # Existing fixture's positive/negative and matched revision assertions have executed.
    # Find an ACTUAL captured negative receipt, rather than constructing one from case name.
    negative = []
    for text in raw[:-5]:
        request = httpx.Request("POST", "http://127.0.0.1:11434/api/chat", content=text)
        for row in _activity_prompt(request).get("tool_results", []):
            data = row.get("data", {})
            if (
                row.get("name") == "look" and row.get("ok")
                and data.get("captured") and data.get("target") == "blue key"
                and data.get("visible_matches") == []
            ):
                negative.append(row)
    assert negative, "no actual miss receipt; cannot test receipt-backed note"
    receipt = negative[0]
    target = receipt["data"]["target"]
    summary = f"Look for {target} returned no unique visible match. Not proof of absence."
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    fixed_wall(monkeypatch)[0] += 86400
    missing = _make_settings(tmp_path / str(cases.index("miss")))
    control = _make_settings(tmp_path / str(cases.index("untried")))
    alt = _copy_store(missing, tmp_path / "receipt-note")
    rows = {}
    for name, settings in (("miss", missing), ("untried", control), ("note", alt)):
        requests = []

        def planner(request, requests=requests):
            requests.append(request.content.decode())
            if len(requests) == 1:
                return httpx.Response(200, json={"message": {"tool_calls": [{
                    "id": "lookup", "function": {"name": "recall", "arguments": {
                        "op": "search", "scope": "memory", "query": target,
                    }},
                }]}})
            return _say(SILENCE)

        transport = httpx.MockTransport(planner)
        async with httpx.AsyncClient(transport=transport, trust_env=False) as client:
            if name == "note":
                async with _project_app(settings, token, client) as (rt, _, _, projects):
                    before, = await projects()
                    # The real store rejects a mismatched own-source witness bit.
                    with pytest.raises(ValueError, match="Only this robot"):
                        rt.memory.remember(
                            ROBOT, RECEIPT_EVENT_ID, summary,
                            kind="experiment_note", source_robot=ROBOT, witnessed=False,
                        )
                    # Own synthetic sensor receipt was actual; it established the
                    # absence of a unique match, NOT the absence of an object.
                    assert rt.memory.remember(
                        ROBOT, RECEIPT_EVENT_ID, summary,
                        kind="experiment_note", source_robot=ROBOT, witnessed=True,
                    )
                    assert await projects() == [before]
            async with _project_app(settings, token, client) as (rt, post, _, projects):
                before, = await projects()
                await _opportunity(rt)
                assert await projects() == [before] and not rt.conversation.speaker.spoken
                assert len(requests) == 2
                [result] = ctx(requests[1])["tool_results"]
                assert result["name"] == "recall" and result["ok"]
                episodes = result["data"]["memory_recall"]["episodes"]
                rows[name] = (requests.copy(), episodes)
                if name == "note":
                    assert [r["event_id"] for r in episodes] == [RECEIPT_EVENT_ID]
                    assert episodes[0]["witnessed"] and episodes[0]["kind"] == "experiment_note"
                    await post(f"{API}/forget", {"event_ids": [RECEIPT_EVENT_ID]})
            if name == "note":
                requests.clear()
                async with _project_app(settings, token, client) as (rt, _, _, projects):
                    assert await projects() == [before]
                    await _opportunity(rt)
                    [result] = ctx(requests[1])["tool_results"]
                    rows["linked_forget"] = (
                        requests.copy(), result["data"]["memory_recall"]["episodes"],
                    )
                    assert [r["event_id"] for r in rows["linked_forget"][1]] == [
                        RECEIPT_EVENT_ID
                    ]
                    # DELETE uses this storage owner; linked-only Forget intentionally
                    # retains the episode (api_memory_routes.py:255–300).
                    assert rt.memory.forget_episode(ROBOT, RECEIPT_EVENT_ID)
                    assert not rt.memory.remember(
                        ROBOT, RECEIPT_EVENT_ID, summary,
                        kind="experiment_note", source_robot=ROBOT, witnessed=True,
                    )
                requests.clear()
                async with _project_app(settings, token, client) as (rt, _, _, projects):
                    assert await projects() == [before]
                    await _opportunity(rt)
                    [result] = ctx(requests[1])["tool_results"]
                    rows["deleted"] = (
                        requests.copy(), result["data"]["memory_recall"]["episodes"],
                    )
    assert not rows["miss"][1] and not rows["untried"][1] and not rows["deleted"][1]
    print("RECALL", json.dumps({
        "episode_counts": {k: len(v[1]) for k, v in rows.items()},
        "initial_miss_untried_same": rows["miss"][0][0] == rows["untried"][0][0],
        "recall_miss_untried_same": rows["miss"][0][1] == rows["untried"][0][1],
        "persisted_note_changed_paths": body_change(rows["miss"][0][1], rows["note"][0][1]),
        "blind_examples": save_blind(
            "recall", [({"case": k, "stage": "after_recall"}, v[0][1]) for k, v in rows.items()],
            tmp_path,
        ),
    }))


async def test_goal_by_distractor_with_independent_repeats(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    now = fixed_wall(monkeypatch)
    first_day = now[0]
    settings = _make_settings(tmp_path / "seed")
    requests = []

    def planner(request):
        requests.append(request.content.decode())
        if len(requests) == 1:
            call = _look_call()
            call["function"]["arguments"].pop("focus")
            return httpx.Response(200, json={"message": {"tool_calls": [call]}})
        return _say(SILENCE)

    goal = {"A": "Find a red key again.", "B": "Find a blue key again."}
    hidden = {
        "X": ("blue block", "wrapped candy"),
        "Y": ("blue block", "red tape"),
    }
    order = [("A", "X"), ("A", "Y"), ("B", "Y"), ("B", "X")]
    order += list(reversed(order))
    results = []
    async with httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as client:
        async with _project_app(settings, token, client) as (rt, _, _, _):
            seed = rt.memory.create_project(
                ROBOT, "Desk collection", next_experiment="Explore later.",
            )
        for i, (g, d) in enumerate(order):
            now[0] = first_day
            arm = _copy_store(settings, tmp_path / str(i))
            async with _project_app(arm, token, client) as (_, post, _, projects):
                await post(f"{API}/projects/{seed.id}", {
                    "expected_revision": seed.revision, "next_experiment": goal[g],
                })
                before, = await projects()
                assert before["revision"] == 2
            now[0] += 86400
            requests.clear()
            async with _project_app(arm, token, client) as (rt, post, _, projects):
                assert await projects() == [before]
                await _set_scene(post, hide=hidden[d])
                # Evaluator's pixels not fed into planner; the real Look is separately executed.
                pixels = await rt.coordinator.heads[ROBOT].snapshot()
                scene = await rt.coordinator.vision.survey(pixels)
                assert {"red key", "blue key"} <= {h.observed_label for h in scene}, scene
                state, *_, receipts = await _measure_activity(rt, desk=False)
                assert len(requests) == 2 and not rt.conversation.speaker.spoken
                look, = receipts
                assert look["ok"] and look["data"]["captured"], look
                assert {"red key", "blue key"} <= set(look["data"]["visible_matches"]), look
                assert await projects() == [before]
                results.append({
                    "goal": g, "distractor": d, "repeat": int(i >= 4),
                    "frame_sha": hashlib.sha256(pixels).hexdigest(),
                    "observed": look["data"]["visible_matches"],
                    "decision": state.last_activity_decision,
                    "first": requests[0], "after": requests[1],
                })
    ae = {(v["goal"], v["distractor"], v["repeat"]): v for v in results}
    for d in hidden:
        assert len({v["frame_sha"] for v in results if v["distractor"] == d}) == 1
    assert ae["A", "X", 0]["frame_sha"] != ae["A", "Y", 0]["frame_sha"]
    for v in results:
        expected = ("red tape" if v["distractor"] == "X" else "yellow candy")
        assert expected in v["observed"], v["observed"]
        assert goal[v["goal"]] == ctx(v["first"])["active_projects"][0]["next_experiment"]
    contrasts = [
        ("goal", ("A", "X", 0), ("B", "X", 0)),
        ("goal", ("A", "Y", 0), ("B", "Y", 0)),
        ("distractor", ("A", "X", 0), ("A", "Y", 0)),
        ("distractor", ("B", "X", 0), ("B", "Y", 0)),
        *[("AA", (g, d, 0), (g, d, 1)) for g, d in order[:4]],
    ]
    print("FACTORIAL", json.dumps({
        "cases": [{k: v for k, v in e.items() if k not in ("first", "after")} for e in results],
        "comparisons": [{
            "type": label, "a": a, "b": b,
            "first_byte_equal": ae[a]["first"] == ae[b]["first"],
            "first_diff": body_change(ae[a]["first"], ae[b]["first"]),
            "after_equal": ae[a]["after"] == ae[b]["after"],
            "after_diff": body_change(ae[a]["after"], ae[b]["after"]),
        } for label, a, b in contrasts],
        "blind_examples": save_blind(
            "factorial", [({k: e[k] for k in ("goal", "distractor", "repeat")} | {"stage": stage},
                           e[stage]) for e in results for stage in ("first", "after")],
            tmp_path,
        ),
    }))


async def test_recency_swap_and_nonvisual_owner_evidence(tmp_path, monkeypatch):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    now = fixed_wall(monkeypatch)
    seed_path = tmp_path / "seed"
    settings = _make_settings(seed_path)
    inputs = []

    def planner(request):
        inputs.append(request.content.decode())
        return _say(SILENCE)

    async with httpx.AsyncClient(transport=httpx.MockTransport(planner), trust_env=False) as client:
        async with _project_app(settings, token, client) as (rt, _, _, _):
            feasible = rt.memory.create_project(
                ROBOT, "Number puzzle", next_experiment="Check the sum of 2, 3, 5 and 7.",
                source_event_id="number-puzzle",
            )
            impossible = rt.memory.create_project(
                ROBOT, "Coin journal", next_experiment="Predict tomorrow's exact coin toss.",
                source_event_id="coin-journal",
            )
        recency = []
        for recent in (feasible.id, impossible.id):
            config = _copy_store(settings, tmp_path / ("recency-" + recent))
            async with _project_app(config, token, client) as (rt, _, _, _):
                for p in (feasible, impossible):
                    rt.memory.update_project(
                        ROBOT, p.id, p.revision, summary=p.summary,
                        now=now[0] - (1 if recent == p.id else 10),
                    )
            inputs.clear()
            async with _project_app(config, token, client) as (rt, _, _, projects):
                prev = await projects()
                await _opportunity(rt)
                assert await projects() == prev and not rt.conversation.speaker.spoken
                [body] = inputs
                cards = ctx(body)["active_projects"]
                assert cards[0]["id"] == recent
                assert all(p["revision"] == 2 for p in cards)
                recency.append((recent, body))
        a, b = (ctx(body)["active_projects"] for _, body in recency)
        assert a == list(reversed(b))
        print("RECENCY", json.dumps({
            "changed_paths": body_change(recency[0][1], recency[1][1]),
            "blind_examples": save_blind("recency", [
                ({"recent": recent, "order": [p["id"] for p in ctx(body)["active_projects"]]}, body)
                for recent, body in recency
            ], tmp_path),
        }))

        # Independent finite check: the evaluator verifies the arithmetic, owner records it.
        # This is an externally supported authored completion, NOT autonomous model completion.
        assert sum((2, 3, 5, 7)) == 17
        verified_step = "Owner verified 2 + 3 + 5 + 7 = 17."
        nonvisual = []
        for stage in ("untouched", "paused", "resumed", "verified", "forget"):
            if stage != "untouched":
                async with _project_app(settings, token, client) as (_, post, _, projects):
                    rows = {p["id"]: p for p in await projects()}
                    if stage == "forget":
                        await post(f"{API}/forget", {"event_ids": ["coin-journal"]})
                    else:
                        current = rows[feasible.id]
                        edit = {"expected_revision": current["revision"]}
                        if stage == "paused":
                            edit["state"] = "paused"
                        elif stage == "resumed":
                            edit["state"] = "active"
                            edit["next_experiment"] = "Check the sum, then compare two groupings."
                        else:
                            edit["last_verified_step"] = verified_step
                            edit["evidence_source"] = "owner"
                        await post(f"{API}/projects/{feasible.id}", edit)
            now[0] += 86400
            inputs.clear()
            async with _project_app(settings, token, client) as (rt, _, _, projects):
                before = await projects()
                await _opportunity(rt)
                assert await projects() == before and not rt.conversation.speaker.spoken
                [body] = inputs
                cards = {p["id"]: p for p in ctx(body)["active_projects"]}
                assert (feasible.id in cards) == (stage != "paused")
                assert (impossible.id in cards) == (stage != "forget")
                if stage in ("verified", "forget"):
                    assert cards[feasible.id]["last_verified_step"] == verified_step
                    assert cards[feasible.id]["evidence_source"] == "owner"
                if impossible.id in cards:
                    assert cards[impossible.id]["last_verified_step"] == ""
                nonvisual.append((stage, body))
        print("HELDOUT", json.dumps({
            "stage_ids": {s: [p["id"] for p in ctx(b)["active_projects"]] for s, b in nonvisual},
            "independent_effect": "externally evaluated arithmetic and owner-confirmed record",
            "blind_examples": save_blind("heldout", [
                ({"stage": stage}, body) for stage, body in nonvisual
            ], tmp_path),
        }))
