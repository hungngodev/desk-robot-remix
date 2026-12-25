"""Keep the shared personality prompt independent of power evidence."""
from __future__ import annotations

from typing import get_args

import pytest
from desk_robot.personality_policy import PersonalityProfile, expression_guidance


@pytest.mark.parametrize("profile", get_args(PersonalityProfile))
def test_personality_cannot_reinterpret_gauge_readings(profile):
    guidance = expression_guidance(profile)
    assert "Personality and OLED mood are expressive only" in guidance
    assert "Never alter reported battery percentages or cell voltage (millivolts)" in guidance
    assert "Never infer battery state from tiredness, energy or personality" in guidance
    assert "preserve the gauge estimate and qualification" in guidance
    assert "Missing or uncertain evidence stays unknown" in guidance


def test_power_truth_instruction_is_identical_across_personalities():
    suffixes = {
        expression_guidance(profile).partition("Personality and OLED mood")[2]
        for profile in get_args(PersonalityProfile)
    }
    assert len(suffixes) == 1
    assert next(iter(suffixes))


@pytest.mark.parametrize(
    ("text", "receipt", "violates"),
    [
        ("My charge is getting low.", None, False),
        ("My battery reads 48 percent.", None, True),
        (
            "My battery reads 48 percent.",
            {
                "source": "authenticated_wroom_read_only_status",
                "data": {"battery": {"percent": 48, "physically_qualified": False}},
            },
            False,
        ),
        (
            "My battery is down to 2%!",
            {
                "source": "authenticated_wroom_read_only_status",
                "data": {"battery": {"percent": 48, "physically_qualified": False}},
            },
            True,
        ),
        (
            "My battery is at two percent.",
            {
                "source": "authenticated_wroom_read_only_status",
                "data": {"battery": {"percent": 48, "physically_qualified": False}},
            },
            True,
        ),
        (
            "Battery is 48% at 3.20 V.",
            {
                "source": "authenticated_wroom_read_only_status",
                "data": {"battery": {"percent": 48, "physically_qualified": False}},
            },
            True,
        ),
        (
            "Gauge estimate is 48% around 3750 mV (unqualified).",
            {
                "source": "authenticated_wroom_read_only_aux_status",
                "data": {
                    "fuel_gauge": {"soc_centi": 4800, "cell_mv": 3750, "qualified": False},
                },
            },
            False,
        ),
        (
            "Cell voltage is 3400 mV at 48%.",
            {
                "source": "authenticated_wroom_read_only_aux_status",
                "data": {
                    "fuel_gauge": {"soc_centi": 4800, "cell_mv": 3750, "qualified": False},
                },
            },
            True,
        ),
        (
            "My battery is calibrated and verified at 48%.",
            {
                "source": "authenticated_wroom_read_only_aux_status",
                "data": {
                    "fuel_gauge": {"soc_centi": 4800, "cell_mv": 3750, "qualified": False},
                },
            },
            True,
        ),
    ],
)
def test_deterministic_battery_claim_gate_validates_against_fresh_receipt(
    text, receipt, violates,
):
    from desk_robot.personality_policy import proactive_battery_claim_violates_receipt

    assert proactive_battery_claim_violates_receipt(text, receipt) is violates


async def test_proactive_speaker_blocks_contradictory_and_unbacked_battery_claims(
    fleet, tmp_path,
):
    """Contradictory, voltage-hallucinating, or stale-receipt battery numbers never reach TTS."""
    import asyncio
    import json

    from desk_robot.conversation import Conversation
    from desk_robot.memory import MemoryStore
    from desk_robot.pet import PetController
    from desk_robot.simulator import SimulatedSpeaker
    from desk_robot.vision import SceneChange

    fuel_age_ms = [20]
    replies = [
        ("status", "My battery is down to 2%!"),
        ("status", "My battery is 48% at 3.10 V."),
        ("aux_status", "My battery is 48% at 4150 mV."),
        ("aux_status", "My battery is 48%."),  # will run with stale fuel_age_ms=900
        ("none", "My battery is 48%."),
        ("aux_status", "My battery is one hundred and forty eight percent."),
        ("aux_status", "My battery is 1,048%."),
        ("aux_status", "My battery is 48% at minus 3.75 V."),
        ("status", "Battery 48%, humidity 48%"),
        ("status", "Humidity is 84%"),
        ("status", "Relative humidity is eighty-four percent"),
        ("aux_status", "Gauge estimate is 48% around 3750 mV."),
    ]

    class Head:
        def __init__(self):
            self.fuel_seq = 0

        async def status(self):
            return {
                "robot_id": "robot-01",
                "battery": {"percent": 48},
                "data": {"docked": False},
            }

        async def aux_status(self):
            self.fuel_seq += 1
            return {
                "robot_id": "robot-01",
                "force": {"boot_id": 19},
                "proximity": {"valid": True, "gesture": 1, "boot_id": 19},
                "power": {
                    "fuel_valid": True,
                    "fuel_seq": self.fuel_seq,
                    "fuel_age_ms": fuel_age_ms[0],
                    "soc_centi": 4800,
                    "cell_mv": 3750,
                },
            }

    class Chat:
        def __init__(self):
            self.step = 0
            self.current: tuple[str, str] | None = None

        async def proactive_decision(self, history, *, tools=None):
            if self.current is None:
                self.current = replies[self.step]
                self.step += 1
                tool, text = self.current
                if tool != "none":
                    return {"action": "inspect", "text": "", "tool": tool}
                self.current = None
                return {"action": "speak", "text": text, "tool": "none"}
            _, text = self.current
            self.current = None
            assert json.loads(history[-1]["content"])["robot_id"] == "robot-01"
            return {"action": "speak", "text": text, "tool": "none"}

    class NoScene:
        async def compare(self, before, after):
            raise AssertionError("No camera needed")

    memory = MemoryStore(tmp_path, [r.id for r in fleet.robots])
    speaker = SimulatedSpeaker()
    pet = PetController(
        fleet, {"robot-01": Head()},
        Conversation(fleet, Chat(), speaker, memory=memory),
        memory, NoScene(), speech_cooldown=0,
    )
    pet.set_voice_monitor_ready(True)
    state = pet.states["robot-01"]
    state.enabled = True
    try:
        for idx in range(len(replies) - 1):
            if idx == 3:
                fuel_age_ms[0] = 900  # stale fuel_gauge omitted from aux_status receipt
            else:
                fuel_age_ms[0] = 20
            state.generation = 200 + idx
            pet._consider_speech(
                "robot-01",
                SceneChange("touch_tap", f"Tap {idx}", 1.0),
                state.generation,
            )
            async with asyncio.timeout(2):
                while pet._speech_task is not None:
                    await asyncio.sleep(0.01)
            assert speaker.spoken == []
            assert state.last_initiative_suppression == (
                "unverified_or_contradictory_battery_claim"
            )

        # Final cooperative reply matching fresh 48% / 3750 mV receipt succeeds.
        fuel_age_ms[0] = 20
        state.generation += 1
        pet._consider_speech(
            "robot-01", SceneChange("touch_tap", "Tap valid", 1.0), state.generation,
        )
        async with asyncio.timeout(2):
            while pet._speech_task is not None:
                await asyncio.sleep(0.01)
        assert speaker.spoken == [("robot-01", "Gauge estimate is 48% around 3750 mV.")]
    finally:
        state.enabled = False
        await pet.close()


@pytest.mark.parametrize(("source_ms", "awake_ms", "sleep_ms", "inspect_ms", "climate", "again"), [
    (250, 124, 0, 0, True, True),   # 499 ms: still usable, but superseded on reinspection.
    (250, 125, 0, 0, True, True),   # 500 ms: only climate remains.
    (250, 126, 0, 0, False, True),  # No companion reading: omit the whole expired row.
    (250, 0, 125, 0, True, True),
    (275, 100, 0, 0, True, True),   # Subtracting receive clocks gives 499.999... ms.
    (275, 99.6, 0, 0, True, True),  # Still valid; never label the sample as 500 ms.
    (400, 0, 0, 0, True, True),     # Already stale after the first 125 ms read.
    (250, 25, 0, 580, True, True),  # Expires while Ollama chooses to inspect.
    (250, 25, 0, 580, True, False), # Same delay, no replacement.
    (250, 25, 0, 0, True, False),   # Same receipt still current.
])
async def test_proactive_fuel_lifetime_across_inspections(
    fleet, tmp_path, monkeypatch, source_ms, awake_ms, sleep_ms, inspect_ms, climate, again,
):
    import asyncio
    import json
    from types import SimpleNamespace

    import httpx
    from desk_robot import multimodal, pet
    from desk_robot.conversation import Conversation, OllamaChat
    from desk_robot.memory import MemoryStore
    from desk_robot.simulator import SimulatedScene, SimulatedSpeaker
    from desk_robot.vision import SceneChange

    robot = "robot-01"
    fleet.mode = "hardware"
    fleet.voice_vision_tools_enabled = True
    ids = [r.id for r in fleet.robots]
    hub = multimodal.CameraFrameHub(ids)
    memory = MemoryStore(tmp_path, ids)
    speaker = SimulatedSpeaker()
    now = 64.0
    slept = 0.0
    queries = []
    reads = 0

    async def aux_status():
        nonlocal reads, now
        reads += 1
        if reads == 1:
            now += 0.125
        sample = {
            "robot_id": robot, "force": {"boot_id": 19}, "proximity": {"boot_id": 19},
            "power": {
                "fuel_valid": True, "fuel_seq": reads, "cell_mv": 3800,
                "fuel_age_ms": source_ms if reads == 1 else 0,
                "soc_centi": 4848 if reads == 1 else 6262,
            },
        }
        if climate:
            sample["climate"] = {
                "valid": True, "age_ms": 100, "seq": reads, "temp_centi": 2300, "rh_centi": 4600,
            }
        return sample

    async def status():
        return {"robot_id": robot, "armed": False}

    def decide(request):
        nonlocal now
        queries.append(json.loads(request.content)["messages"])
        if len(queries) == 3:
            now += inspect_ms / 1000
        inspect = len(queries) % 2 == 1
        tool = "aux_status" if again or len(queries) == 1 else "status"
        decision = {
            "action": "inspect" if inspect else "silence",
            "tool": tool if inspect else "none", "text": "",
        }
        return httpx.Response(200, json={"message": {"content": json.dumps(decision)}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(decide)) as client:
        owner = pet.PetController(
            fleet, {robot: SimpleNamespace(aux_status=aux_status, status=status)},
            Conversation(fleet, OllamaChat(fleet, client), speaker, memory=memory),
            memory, SimulatedScene(), speech_cooldown=0,
        )
        owner.multimodal = SimpleNamespace(hub=hub)
        owner.set_voice_monitor_ready(True)
        state = owner.states[robot]
        state.enabled = True
        for module in (pet, multimodal):
            monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now))
            monkeypatch.setattr(module, "continuous_monotonic", lambda: now + slept)

        async def consider(kind):
            change = SceneChange(kind, "A sound", 1.0)
            assert owner._consider_speech(robot, change, state.generation)
            await asyncio.wait_for(owner._speech_task, timeout=2)
            assert state.last_error is None

        try:
            await consider("sound_clap")
            now += awake_ms / 1000
            slept += sleep_ms / 1000
            tools = hub.recent_tool_context(robot, now)
            timeline = hub.interaction_timeline(robot, now)
            assert not hub.recent_tool_context("robot-02", now)
            await consider("whistle")
            assert reads == 1 + int(again) and len(queries) == 4 and not speaker.spoken
            age = source_ms + 125 + awake_ms + sleep_ms
            assert ("4848" in queries[2][1]["content"]) == (age < 500)
            assert ("4848" in json.dumps(queries[3])) == (not again and age + inspect_ms < 500)
            assert ("6262" in queries[3][-1]["content"]) == again
            if not again:
                assert "sht41" in queries[3][1]["content"]
            for rows, key in ((tools, "summary"), (timeline, "content")):
                assert len(rows) == int(climate or age < 500)
                if rows:
                    assert "_fuel" not in rows[0]
                    assert ("4848" in rows[0][key]) == (age < 500)
                    assert ("sht41" in rows[0][key]) == climate
                    if age < 500:
                        assert rows[0]["age_ms"] < 500
                        assert abs(rows[0]["age_ms"] - age) < 1
        finally:
            state.enabled = False
            await owner.close()
