"""Regression controls for the weekly report's paired history comparison."""

import json

import pytest
from test_project_week import _without_sighting


@pytest.mark.parametrize(("hint", "eligible"), [
    ("Try again.", True),
    ("Try the blue key.", True),
    ("Try the infrared keyboard.", True),
    ("Try the red  key.", False),
    ("Try the red\nkey.", False),
    ("Try the red\u00a0key.", False),
])
def test_history_pair_isolates_the_sighting(hint, eligible):
    project = {
        "evidence_source": "initiative",
        "observation": {"label": "red key"},
        "next_experiment": hint,
    }
    content = json.dumps({"active_projects": [project]}, ensure_ascii=False)
    request = {"messages": [{}, {"content": content}]}

    pair = _without_sighting(request)

    assert request["messages"][1]["content"] == content
    if not eligible:
        assert pair is None
        return
    assert pair is not None
    label, masked = pair
    assert label == "red key"
    assert json.loads(masked["messages"][1]["content"]) == {
        "active_projects": [{"evidence_source": "initiative", "next_experiment": hint}]
    }
