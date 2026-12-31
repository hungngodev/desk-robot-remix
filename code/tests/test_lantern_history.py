"""Can a two-result search retain both sides of a location change?"""

import time

import pytest
from desk_robot.memory import MemoryStore


@pytest.mark.parametrize(
    ("earlier", "expected"),
    [
        ("The brass lantern was on the east shelf.", {"recent", "earlier"}),
        ("I put the brass lantern beside the window.", {"recent", "earlier"}),
        ("The brass lantern was on the west shelf.", {"recent", "bulb"}),
    ],
    ids=["changed-shelf", "different-wording", "repeat"],
)
def test_lantern_location_history(tmp_path, earlier, expected):
    store = MemoryStore(tmp_path, ["robot-01"])
    now = time.time()
    for event, summary, age in (
        ("earlier", earlier, 3600),
        ("recent", "The brass lantern was on the west shelf.", 60),
        ("bulb", "The lantern needs a new bulb.", 86400),
    ):
        store.remember(
            "robot-01", event, summary, kind="object", source_robot="robot-01",
            witnessed=True, confidence=0.9, observed_at=now - age,
        )

    query = "Where was the brass lantern before and where is it now?"
    full = store.search("robot-01", query, limit=3)
    assert {hit.event_id for hit in full} == {"recent", "earlier", "bulb"}
    assert {hit.event_id for hit in full[:2]} == {"recent", "earlier"}
    assert not store.search("robot-01", "telescope", limit=2)
    limited = store.search("robot-01", query, limit=2)
    assert {hit.event_id for hit in limited} == expected
