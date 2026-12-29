"""One inspect receipt's later sibling cannot extend its fuel sample lifetime."""

import time
from types import SimpleNamespace

import desk_robot.pet as pet_module
import desk_robot.pet_brain as brain_module
import desk_robot.virtual_media as media_module
import httpx
import pytest
from desk_robot.api import create_app
from desk_robot.proactive_brain import BrainDecision, ToolCall
from desk_robot.runtime import Runtime
from desk_robot.simulator import SimulatedSpeaker


@pytest.mark.parametrize(
    ("gap", "initial_fuel", "initial_climate", "read_again", "old_current", "slow_context"),
    [
        (0.296875, True, True, True, True, False),   # 484.375 ms total
        (0.3125, True, True, True, False, False),    # exactly 500 ms
        (0.34375, True, True, True, False, False),   # expires during Mac sleep
        (0.34375, True, False, True, False, False),  # fuel-only becomes unavailable
        (0.34375, False, True, True, False, False),  # never had fuel
        (0.34375, True, True, False, False, False),  # no replacement
        (0.34375, True, True, True, False, True),    # expires during context assembly
        (0.921875, True, True, True, False, False), # RH 984.375ms, fuel expired
        (0.9375, True, True, True, False, False),   # exact climate cutoff
        (0.953125, False, True, False, False, True), # climate-only expires in context assembly
    ],
)
async def test_directed_model_reentry_projects_fuel_from_each_receipt(
    fleet, tokens, monkeypatch, gap, initial_fuel, initial_climate, read_again, old_current,
    slow_context,
):
    clock = SimpleNamespace(awake=400.0, continuous=1000.0)
    monkeypatch.setattr(
        pet_module, "time", SimpleNamespace(monotonic=lambda: clock.awake, time=time.time),
    )
    monkeypatch.setattr(pet_module, "continuous_monotonic", lambda: clock.continuous)
    monkeypatch.setattr(brain_module, "time", pet_module.time)
    monkeypatch.setattr(media_module, "time", pet_module.time)
    monkeypatch.setattr(brain_module, "continuous_monotonic", lambda: clock.continuous)
    robot = fleet.robots[0].id
    requests, reads = [], []
    answer = (
        "My battery reads 66 percent." if read_again
        else "I saw the keys earlier, but cannot confirm where they are now."
    )

    async def aux_status():
        seq = len(reads) + 1
        reads.append(seq)
        if seq == 1:
            # The initial sample already spent 125 ms at its source and 62.5 ms in transport.
            clock.awake += 0.0625
            clock.continuous += 0.0625
        return {
            "robot_id": robot,
            "force": {"boot_id": 7},
            "proximity": {"boot_id": 7},
            "power": {
                "fuel_valid": initial_fuel or seq > 1,
                "fuel_seq": seq, "fuel_age_ms": 125,
                "soc_centi": 5200 if seq == 1 else 6600, "cell_mv": 3720,
            },
            "climate": {
                "valid": initial_climate or seq > 1,
                "seq": seq, "age_ms": 0, "temp_centi": 2150, "rh_centi": 4650,
            },
        }

    class Planner:
        async def decide(self, context, tools, *, turn_generation=0):
            requests.append(context)
            if len(requests) == 1:
                call = ToolCall("first-aux", "inspect", {"target": "aux_status"})
                return BrainDecision(
                    action="tool", tool_calls=(call,), turn_generation=turn_generation,
                )
            if len(requests) == 2:
                if not slow_context:
                    clock.continuous += gap  # Awake clock did not advance during suspend.
                look = ToolCall("look", "look", {"question": "Can you see the keys?"})
                fresh = ToolCall("second-aux", "inspect", {"target": "aux_status"})
                return BrainDecision(
                    action="tool", tool_calls=(look, fresh) if read_again else (look,),
                    turn_generation=turn_generation,
                )
            assert not tools
            return BrainDecision(action="speak", text=answer, turn_generation=turn_generation)

    if slow_context:
        load_ideas = brain_module._load_local_active_ideas

        def load_after_delay(*args, **kwargs):
            if len(requests) == 2:
                clock.awake += gap
                clock.continuous += gap
            return load_ideas(*args, **kwargs)

        monkeypatch.setattr(brain_module, "_load_local_active_ideas", load_after_delay)

    speaker = SimulatedSpeaker()
    runtime = Runtime(fleet, chat=Planner(), speaker=speaker)
    head = runtime.coordinator.heads[robot]
    monkeypatch.setattr(head, "aux_status", aux_status, raising=False)
    app = create_app(fleet, runtime)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost", trust_env=False,
        headers={"Authorization": "Bearer " + tokens[fleet.coordinator_token_env]},
    ) as client:
        result = await client.post(
            f"/v1/pet/{robot}/turn", json={"text": "Check your battery and look at the desk."},
        )

    assert result.status_code == 200, result.text
    assert result.json()["motor_authorized"] is False
    assert result.json()["text"] == answer
    assert speaker.spoken == [(robot, answer)]
    assert reads == ([1, 2] if read_again else [1])
    original = requests[1]["tool_results"][0]["data"]
    assert original["source"] == "virtual_read_only_aux_status"
    if initial_fuel:
        assert original["fuel_age_s"] == 0.1875
        assert original["data"]["fuel_gauge"]["soc_centi"] == 5200

    received = {entry["call_id"]: entry["data"] for entry in requests[-1]["tool_results"]}
    old = received["first-aux"]
    assert old["source"] == original["source"]
    assert ("fuel_age_s" in old) is old_current
    assert ("fuel_gauge" in old.get("data", {})) is old_current
    assert old["verified_charging"] is False
    climate_current = initial_climate and (0.0625 + gap < 1.0)
    assert ("climate_age_s" in old) is climate_current
    assert ("sht41" in old.get("data", {})) is climate_current
    if initial_climate:
        assert original["climate_age_s"] == 0.0625
    if climate_current:
        assert old["data"]["sht41"] == original["data"]["sht41"]
    if not old_current and not climate_current:
        assert old["available"] is False and old["reason"] == "no_fresh_optional_evidence"
    look = received["look"]
    assert look["received_at"] == clock.awake - (gap if slow_context else 0)
    assert look["captured"] is True and look["verified_motion"] is False
    if read_again:
        fresh = received["second-aux"]
        assert fresh["source"] == "virtual_read_only_aux_status"
        assert fresh["fuel_age_s"] == 0.125
        assert fresh["climate_age_s"] == 0.0
        assert fresh["data"]["fuel_gauge"]["soc_centi"] == 6600
    if initial_fuel:
        # The prompt-only projection does not rewrite the original acquisition record.
        assert result.json()["tool_results"][0]["data"] == original
