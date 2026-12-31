"""Check past and current locations at the topical recall budget."""

import time

import pytest
from desk_robot.memory import MemoryStore


@pytest.mark.parametrize("budget", [2, 3])
@pytest.mark.parametrize(
    ("earlier", "repeat"),
    [
        ("The brass lantern was on the east shelf.", False),
        ("On the east shelf was the brass lantern.", False),
        ("The brass lantern was on the west shelf.", True),
    ],
    ids=["changed-shelf", "different-wording", "repeat"],
)
def test_lantern_location_history(tmp_path, earlier, repeat, budget):
    now = time.time()
    query = "Where was the brass lantern before and where is it now?"

    def recall(limit):
        # A successful search updates access history. Compare fresh stores.
        store = MemoryStore(tmp_path / str(limit), ["robot-01"])
        notes = (
            ("earlier", earlier, 3600),
            ("recent", "The brass lantern was on the west shelf.", 60),
            ("bulb", "The lantern needs a new bulb.", 86400),
            ("price", "A lantern costs twelve dollars.", 172800),
        )
        for event, summary, age in notes[:budget + 1]:
            store.remember(
                "robot-01", event, summary, kind="object", source_robot="robot-01",
                witnessed=True, confidence=0.9, observed_at=now - age,
            )
        assert not store.search("robot-01", "telescope", limit=limit)
        return [hit.event_id for hit in store.search("robot-01", query, limit=limit)]

    full = recall(budget + 1)
    distractors = {"bulb", "price"} if budget == 3 else {"bulb"}
    assert set(full) == {"recent", "earlier"} | distractors
    assert set(full[:2]) == {"recent", "earlier"}
    limited = recall(budget)
    assert len(limited) == budget
    if repeat:
        assert distractors <= set(limited)
        assert len({"recent", "earlier"} & set(limited)) == 1
    else:
        assert {"recent", "earlier"} <= set(limited)
