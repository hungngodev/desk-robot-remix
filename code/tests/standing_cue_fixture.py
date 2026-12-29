"""Explicit synthetic witness for storage/matcher component tests.

The actual UI/sound/visual producer paths have separate integration coverage.
This fixture never bypasses the same-transaction source claim check.
"""

import asyncio
import time
import uuid

from desk_robot.memory import CameraProvenance, MemoryStore
from desk_robot.pet import PetController
from desk_robot.pet_brain import (
    StandingCue,
    match_and_deliver_standing_intents,
)
from desk_robot.sleep_clock import continuous_monotonic


def seed_witness(
    store: MemoryStore, robot_id: str, summary: str, *, cue_source: str | None = None,
) -> tuple[str, str]:
    event_id = f"fixture-{uuid.uuid4().hex}"
    stamp = time.time()
    assert store.remember_observation(
        robot_id, event_id, summary, kind="scene", cue_source=cue_source,
        discovery_subject=summary,
        observed_at=stamp, camera_provenance=CameraProvenance(stamp, stamp),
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
    stamp = time.time()
    observation = await asyncio.to_thread(
        pet.memory.remember_observation,
        robot_id, f"fixture-{uuid.uuid4().hex}", summary,
        kind="scene", cue_source=cue_source, discovery_subject=summary,
        observed_at=stamp, camera_provenance=CameraProvenance(stamp, stamp),
    )
    assert observation is not None
    cue = StandingCue(
        observation, summary.strip(), received, continuous, state.generation, lambda: True
    )
    return await match_and_deliver_standing_intents(pet, robot_id, cue, now=now)
