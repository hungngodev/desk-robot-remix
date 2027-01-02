"""New-write vs shown-project retirement while local Mac synthesis is outstanding."""

import asyncio
import base64
import json
import wave
from io import BytesIO

import httpx
import pytest
from desk_robot.mac_voice import MacVoice
from desk_robot.simulator import LocalVirtualSpeaker
from test_phase7_virtual_sessions import _set_env_tokens
from test_project_brain_tool_outcome import _authorized_project_session, _native_project_calls
from test_project_week import _opportunity

RID = "robot-01"
API = f"/v1/pet/{RID}"
INVITE = "Fancy a puzzle?"
QUESTION = "Could you say hello?"
ANSWER = "Hello there."


def wav(pcm):
    out = BytesIO()
    with wave.open(out, "wb") as data:
        data.setparams((1, 2, 16000, 0, "NONE", ""))
        data.writeframes(pcm)
    return out.getvalue()


@pytest.mark.parametrize("scope", ["linked-new", "linked-shown", "stale", "unrelated"])
async def test_pause_owns_only_linked_unfinished_invitation(tmp_path, monkeypatch, scope):
    token, _ = _set_env_tokens(monkeypatch)
    monkeypatch.delenv("DESK_ROBOT_SPEECH_TOKEN", raising=False)
    started, release, returned, cancelled = (asyncio.Event() for _ in range(4))
    clips = asyncio.Queue()
    invitations, synthesis = [], []
    invite_pcm = b"\x00\x10" * 320
    answer_pcm = b"\x00\x20" * 320

    def model(request):
        context = json.loads(json.loads(request.content)["messages"][-1]["content"])
        if context["role"] == "human":
            assert context["text"] == QUESTION
            return httpx.Response(200, json={"message": {"content": ANSWER}})
        shown = context.get("active_projects", [])
        invitations.append(shown)
        action = {"op": "promote_project", "title": "Puzzle"}
        if scope == "linked-shown":
            project, = shown
            action = {"op": "update_project", "project_id": project["id"],
                      "expected_revision": project["revision"], "next_experiment": "Try shapes."}
        else:
            assert shown == []
        action["on_success"] = {"action": "speak", "text": INVITE}
        return _native_project_calls([action])

    async def synth(request):
        text = json.loads(request.content)["input"]
        synthesis.append(text)
        if text == INVITE:
            started.set()
            try:
                await release.wait()
            except asyncio.CancelledError:
                cancelled.set()
                raise
            returned.set()
            return httpx.Response(200, content=wav(invite_pcm))
        assert text == ANSWER
        return httpx.Response(200, content=wav(answer_pcm))

    def send(command):
        if command["op"] == "play":
            clips.put_nowait(command)

    async with (
        _authorized_project_session(tmp_path, token, model) as (rt, post, _, projects),
        httpx.AsyncClient(transport=httpx.MockTransport(synth), trust_env=False) as backend,
    ):
        rt.conversation.speaker = speaker = LocalVirtualSpeaker(rt.settings, backend)
        voice = MacVoice(rt, send)
        voice.attach()
        epoch = rt.virtual_media.status(RID)["mic_epoch"]
        await voice.event({"event": "mic", "status": "listening", "epoch": epoch})
        if scope == "linked-shown":
            rt.memory.create_project(RID, "Puzzle")
        pending = asyncio.create_task(_opportunity(rt))
        incoming = None
        tts_entered = asyncio.create_task(started.wait())
        try:
            done, _ = await asyncio.wait(
                {pending, tts_entered}, return_when=asyncio.FIRST_COMPLETED, timeout=3,
            )
            if pending in done:
                await pending
            assert tts_entered in done and not pending.done()
            receipt = speaker.last_playback_receipt_for(RID)
            assert receipt.status == "admitted" and not receipt.confirmed
            assert clips.empty() and speaker.playback_key(RID) is None
            puzzle, = await projects()
            target = puzzle
            if scope == "unrelated":
                # Another real SQL project absent from the admitted model context.
                item = rt.memory.create_project(RID, "An independent drawing")
                target = next(row for row in await projects() if row["id"] == item.id)
            turn = rt.pet.turn_states[RID]
            before_gen, before_context = turn.generation, set(turn._initiative_projects)
            status = 200
            try:
                changed = await post(f"{API}/projects/{target['id']}", {
                    "expected_revision": target["revision"] + int(scope == "stale"),
                    "state": "paused",
                })
                assert changed["state"] == "paused"
                assert changed["revision"] == target["revision"] + 1
            except httpx.HTTPStatusError as error:
                status = error.response.status_code
                assert scope == "stale" and status == 409
            after_gen = turn.generation
            still_held = (
                rt.conversation.session_lock.locked() and not pending.done()
                and not returned.is_set() and not cancelled.is_set()
            )
            assert clips.empty() and speaker.playback_key(RID) is None
            release.set()
            incoming = asyncio.create_task(clips.get())
            done, _ = await asyncio.wait(
                {incoming, pending}, return_when=asyncio.FIRST_COMPLETED, timeout=3,
            )
            assert done
            handed = incoming in done
            if handed:
                clip = incoming.result()
                assert base64.b64decode(clip["pcm"]) == invite_pcm
                sent = speaker.last_playback_receipt_for(RID)
                assert sent.utterance_id == receipt.utterance_id
                assert sent.status == "transmitted" and not sent.confirmed
                assert not speaker.spoken
                await voice.event({"event": "ended", "id": clip["id"], "played": True})
            else:
                incoming.cancel()
                await asyncio.gather(incoming, return_exceptions=True)
            await asyncio.wait_for(pending, 3)
            final = speaker.last_playback_receipt_for(RID)
            assert final.utterance_id == receipt.utterance_id
            assert final.confirmed is handed
            assert clips.empty()
            rows = {row["id"]: row for row in await projects()}
            assert rows[target["id"]]["state"] == ("active" if scope == "stale" else "paused")

            # Separate fresh human turn AFTER observing the project-authority decision.
            # No early human onset can rescue the old invitation oracle.
            await voice.event({"event": "onset", "epoch": epoch, "phrase": 1, "text": "Could"})
            await voice.event({"event": "words", "epoch": epoch, "phrase": 1, "text": QUESTION})
            fresh = await asyncio.wait_for(clips.get(), 3)
            assert base64.b64decode(fresh["pcm"]) == answer_pcm
            fresh_receipt = speaker.last_playback_receipt_for(RID)
            assert fresh_receipt.utterance_id != receipt.utterance_id
            assert fresh_receipt.status == "transmitted" and not fresh_receipt.confirmed
            await voice.event({"event": "ended", "id": fresh["id"], "played": True})
            await asyncio.wait_for(voice.turn, 3)
            assert speaker.last_playback_confirmed_for(RID, utterance_id=fresh_receipt.utterance_id)
            assert synthesis == [INVITE, ANSWER] and clips.empty()
            words = [INVITE, ANSWER] if handed else [ANSWER]
            assert [row["text"] for row in speaker.spoken] == words
            assert not rt.coordinator.has_motion_authority(RID)
            print(
                "PROJECT_PAUSE", scope, "status", status, "shown", len(invitations[0]),
                "target_bound", target["id"] in before_context, "generation", before_gen, after_gen,
                "held_after_pause", still_held, "old_remote_return", returned.is_set(),
                "old_play", handed, "old_final", final.status, final.confirmed,
                "fresh_confirmed", True,
            )
            assert handed is (scope in {"stale", "unrelated"})
        finally:
            release.set()
            if incoming is not None and not incoming.done():
                incoming.cancel()
                await asyncio.gather(incoming, return_exceptions=True)
            if not tts_entered.done():
                tts_entered.cancel()
                await asyncio.gather(tts_entered, return_exceptions=True)
            if not pending.done():
                pending.cancel()
            await asyncio.gather(pending, return_exceptions=True)
            await voice.close()
