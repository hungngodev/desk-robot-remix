"""Manual scorer counterexamples, using the pinned Round 11 fixture.

Run with the integration checkout's locked dev environment:
    python scorer_counterexample.py --fixture PATH/TO/code/tests/test_project_week.py
The fixture must be the exact file from PR #2316 at 393c2ff05. This is a
boundary probe, not an acceptance test: some asserted results are known bad.
It does not launch inference, write memory, or access devices.
"""

import argparse
import asyncio
import hashlib
import sys
from pathlib import Path
from types import ModuleType

from desk_robot.pet_brain import _ProjectLook
from desk_robot.virtual_desk import HonestDeskVision, ground_desk_view
from desk_robot.virtual_media import VirtualFrame
from desk_robot.vision import Detection

FIXTURE_REVISION = "393c2ff0515dd1f2feb9473635515b2c0cb5fef9"
FIXTURE_SHA256 = "e23e0ac647bb58963dc74b33aaf10f983af6336c10f34734eb3455d4006f25b6"


def load_scorer(path):
    """Execute only the exact checked fixture bytes, not an arbitrary import."""
    path = path.resolve(strict=True)
    source = path.read_bytes()
    if hashlib.sha256(source).hexdigest() != FIXTURE_SHA256:
        raise ValueError(f"Fixture digest mismatch; expected file from {FIXTURE_REVISION}")

    # Resolve the fixture's sibling test and script imports from its checkout.
    sys.path[:0] = [str(path.parent), str(path.parent.parent / "scripts")]
    module = ModuleType("round11_pinned_project_week")
    module.__file__ = str(path)
    sys.modules[module.__name__] = module
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module._observation_trace


class SyntheticDetector(HonestDeskVision):
    """Supply controlled detector records, not fabricated camera evidence."""

    def __init__(self, records):
        self.records = records

    async def survey(self, jpeg):
        return self.records

    async def detect(self, jpeg, label):
        return self.records


def score(trace, view, project_label, selected, *, omit=False):
    look = {"name": "look", "ok": True, "data": {"captured": True, **view}}
    # Deliberately synthetic scorer mutation: this success receipt is NOT the
    # receipt returned by production when selection is missing or refused.
    save = {
        "name": "idea", "ok": True, "project_result": "project_created",
        "event": "evt", "data": {
            "project_id": "proj", "revision": 1, "observation_recorded": True,
        },
    }
    if not omit:
        save["selected_label"] = selected
    project = {
        "id": "proj", "title": "Colors", "observation_event_id": "evt",
        "observed_label": project_label, "source_event_id": "evt", "revision": 1,
        "last_verified_step": "",
    }
    try:
        return trace({}, [look, save], {}, [project])["stored_observations"][0][-1]
    except AssertionError:
        return "assertion"


async def run(trace):
    frame = VirtualFrame("robot-01", "virtual_desk", 1, 10., 320, 240, b"synthetic")
    red = Detection("red key", .92, (20., 30., 40., 50.), "red key")
    red2 = Detection("red key", .92, (90., 30., 110., 50.), "red key")
    blue = Detection("blue key", .92, (140., 30., 160., 50.), "blue key")
    cases = [
        ("unique survey", [red], "", "red key", "red key", (True, True, True)),
        ("two selectable", [red, blue], "", "red key", None, (True, True, True)),
        ("one selectable among duplicates", [red, red2, blue], "", "blue key", None,
         (True, True, True)),
        ("focused identical detection repeated", [red, red], "red key", "red key", "red key",
         ("assertion", "assertion", "assertion")),
    ]
    for title, records, focus, picked, expected_implicit, expected_scores in cases:
        view, subject = await ground_desk_view(SyntheticDetector(records), frame, focus)
        look = _ProjectLook(
            frozenset(), subject, 1, lambda: True, tuple(view.get("selectable_labels", ())),
        )
        # Real runtime selection contract: missing selection is refused even
        # when a multi-hit survey presents exactly one selectable subject.
        try:
            implicit = look.select(None).read()[0]
        except RuntimeError as exc:
            assert str(exc) == "project_observation_unavailable"
            implicit = None
        explicit = look.select(picked).read()[0]
        scores = (
            score(trace, view, picked, None, omit=True),
            score(trace, view, picked, None),
            score(trace, view, picked, picked),
        )
        print(
            title, view.get("visible_matches"), view.get("selectable_labels", []),
            "runtime implicit", implicit, "explicit", explicit,
            "scorer omitted/null/explicit", scores,
        )
        assert implicit == expected_implicit and explicit == picked
        assert scores == expected_scores
        if title == "two selectable":
            # Both explicit mismatch controls fail, but synthetic missing
            # selectors wrongly award credit to the swapped stored subject.
            assert score(trace, view, "blue key", "red key") is False
            assert score(trace, view, "red key", "blue key") is False
            assert score(trace, view, "blue key", None, omit=True) is True
            assert score(trace, view, "blue key", None) is True
            print("explicit mismatch blocked; omitted/null also credits swapped label")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, required=True, help="Exact pinned fixture path")
    args = parser.parse_args()
    asyncio.run(run(load_scorer(args.fixture)))


if __name__ == "__main__":
    main()
