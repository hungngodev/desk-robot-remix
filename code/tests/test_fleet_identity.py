"""Identity comparison must not silently rewrite a fleet routing ID."""

import pytest
from desk_robot import fleet_identity as identity
from desk_robot.fleet_identity import device_identity_key, valid_unique_robot_ids


@pytest.mark.parametrize(
    "ids",
    [None, "robot-01", [], [""], [" "], [" robot-01"], ["robot-01\t"],
     ["robot-01", "robot-01"], ["robot-01", "ROBOT-01"], ["NUL"], [None]],
)
def test_invalid_robot_identity_sets(ids):
    assert not valid_unique_robot_ids(ids)


def test_distinct_robot_ids_preserve_literal_spelling():
    ids = ["Robot-01", "robot-02", "robot_01"]
    assert valid_unique_robot_ids(ids)
    assert ids == ["Robot-01", "robot-02", "robot_01"]


@pytest.mark.parametrize(
    "device", ["012345ABCDEF", "01:23:45:ab:cd:ef", "01-23-45-AB-CD-EF", " 012345abcdef "],
)
def test_mac_spellings_share_one_collision_key(device):
    assert device_identity_key(device) == "012345abcdef"


def test_opaque_device_keys_keep_separators_and_empty_mapping():
    assert device_identity_key(" Head-A ") == "head-a"
    assert device_identity_key("Head-A") != device_identity_key("HeadA")
    assert device_identity_key("") == ""


def test_robot_ids_validate_one_snapshot(monkeypatch):
    ids = ["robot-01", "robot-02"]
    original = identity.is_private_robot_id

    def mutate_after_check(value):
        result = original(value)
        if value == "robot-02":
            ids[0] = None
        return result

    monkeypatch.setattr(identity, "is_private_robot_id", mutate_after_check)
    assert valid_unique_robot_ids(ids)
    assert ids[0] is None


@pytest.mark.parametrize("device", [None, -1, float("nan"), float("inf"), b"head"])
def test_device_identity_rejects_non_text(device):
    with pytest.raises(TypeError, match="^Device ID must be a string$"):
        device_identity_key(device)


def test_identity_rejects_custom_container_and_string_types():
    class CustomList(list):
        pass

    class CustomString(str):
        pass

    assert not valid_unique_robot_ids(CustomList(["robot-01"]))
    assert not valid_unique_robot_ids([CustomString("robot-01")])
    with pytest.raises(TypeError, match="^Device ID must be a string$"):
        device_identity_key(CustomString("head"))


def test_tuple_robot_ids_remain_supported():
    assert valid_unique_robot_ids(("robot-01", "robot-02"))
