"""Fleet identity comparison keys, never aliases for wire routing IDs."""

import re

from .private_files import is_private_robot_id


def valid_unique_robot_ids(robot_ids: object) -> bool:
    """Require portable IDs with no collisions on case-insensitive storage."""
    if type(robot_ids) not in (list, tuple):
        return False
    # Validate a single snapshot, not multiple reads of a mutable list.
    ids = tuple(robot_ids)
    return (
        bool(ids)
        and all(is_private_robot_id(robot_id) for robot_id in ids)
        and len({robot_id.casefold() for robot_id in ids}) == len(ids)
    )


def device_identity_key(device_id: str) -> str:
    """Compare hardware IDs for collisions; retain literal IDs for routing."""
    if type(device_id) is not str:
        raise TypeError("Device ID must be a string")
    key = device_id.strip().casefold()
    if re.fullmatch(r"[0-9a-f]{12}|(?:[0-9a-f]{2}:){5}[0-9a-f]{2}|"
                    r"(?:[0-9a-f]{2}-){5}[0-9a-f]{2}", key):
        return key.replace(":", "").replace("-", "")
    return key
