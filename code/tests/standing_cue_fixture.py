"""Explicit synthetic witness for storage/matcher component tests.

The actual UI/sound/visual producer paths have separate integration coverage.
This fixture never bypasses the same-transaction source claim check.
"""

import time
import uuid

from desk_robot.memory import MemoryStore
from desk_robot.pet import PetController
from desk_robot.pet_brain import (
    StandingCue,
    match_and_deliver_standing_intents,
    matching_standing_intents,
)
from desk_robot.sleep_clock import continuous_monotonic
from desk_robot.vision import SceneChange


def seed_witness(store: MemoryStore, robot_id: str, summary: str) -> tuple[str, str]:
    event_id = f"fixture-{uuid.uuid4().hex}"
    assert store.remember(
        robot_id,
        event_id,
        summary,
        kind="scene",
        source_robot=robot_id,
        witnessed=True,
    )
    return event_id, summary.strip()


async def match_stored_standing_cue(
    pet: PetController,
    robot_id: str,
    summary: str,
    *,
    cue_source: str | None = None,
    now: float | None = None,
) -> list[str]:
    # Component tests exercise the active matcher's exact SQLite state
    # without creating background observers or a physical source.
    state = pet.states[robot_id]
    state.enabled = True
    received, continuous = time.monotonic(), continuous_monotonic()
    event_id = await pet._store_observation(robot_id, SceneChange("scene", summary, 1.0))
    assert event_id is not None
    cue = StandingCue(
        event_id, summary.strip(), cue_source, received, continuous, state.generation, lambda: True
    )
    matched = matching_standing_intents(
        cue, pet.memory.list_standing_intents(robot_id, states=("armed",)),
    )
    return await match_and_deliver_standing_intents(pet, robot_id, cue, matched, now=now)
