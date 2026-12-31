"""Shared recognition of direct spoken requests on the Mac and the Xiaozhi server."""
from __future__ import annotations

import math
import re
from typing import NamedTuple

from .realtime_omni_protocol import MAX_PET_NAME_INPUT, pet_name_key

_TIMED_QUIET_WORD_ONES = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
    "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_TIMED_QUIET_WORD_TENS = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60,
}
_TIMED_QUIET_NUM_PAT = (
    r"(?:half\s+an?\s+(?P<half_unit>minute|hour)"
    r"|(?P<num>(?:\d+(?:\.\d+)?|a|an|zero|one|two|three|four|five|six|seven|eight|nine|"
    r"ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|"
    r"(?:twenty|thirty|forty|fifty|sixty)(?:[-\s]+(?:one|two|three|four|five|six|seven|"
    r"eight|nine))?))\s+(?P<unit>seconds?|secs?|minutes?|mins?|hours?|hrs?))"
)
_TIMED_QUIET_RE = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+)?"
    r"(?:be\s+quiet|stay\s+quiet|quiet|hush|shush|stop\s+talking|shut\s+up)"
    r"\s+for\s+(?P<duration>.+?)(?:[,\s]+please)?$",
    re.IGNORECASE,
)


def strip_spoken_address(
    text: str, *, robot_name: str, fleet_names: tuple[str, ...] = (),
) -> str | None:
    """Match the longest named pet, with or without a greeting."""
    body = " ".join(text.split())
    if not body or len(body) > 240:
        return None
    greeting = re.match(r"hey[,.!]?\s+", body, re.IGNORECASE)
    tail = body[greeting.end():] if greeting else body
    own = pet_name_key(robot_name)
    names = {pet_name_key(name) for name in fleet_names}
    names.add(own)
    for end in range(min(len(tail), MAX_PET_NAME_INPUT), 0, -1):
        if end < len(tail) and tail[end] not in " ,!.?:":
            continue
        key = pet_name_key(tail[:end])
        if key is None:
            continue
        if key == own or (greeting and key == "robot"):
            return tail[end:].lstrip(" ,!.:")
        if key in names:
            return None
    return None if greeting else body


def parse_timed_quiet_duration_s(
    text: str, *, robot_name: str, fleet_names: tuple[str, ...] = (),
) -> float | None:
    """Parse an explicit, unquoted, addressed timed-quiet duration in (0, 86400] s."""
    if not isinstance(text, str) or not text.strip() or "?" in text:
        return None
    if any(ch in text for ch in ('"', "“", "”", "‘", "’", "'")):
        return None
    collapsed = strip_spoken_address(text, robot_name=robot_name, fleet_names=fleet_names)
    if collapsed is None:
        return None
    body = collapsed.strip(" .,!")
    match = _TIMED_QUIET_RE.fullmatch(body)
    return parse_spoken_duration_s(match.group("duration")) if match else None


def parse_spoken_duration_s(text: str) -> float | None:
    """Shared bounded delay for timed Quiet and spoken reminders."""
    match = re.fullmatch(_TIMED_QUIET_NUM_PAT, text, re.IGNORECASE)
    if match is None:
        return None
    half_unit = match.group("half_unit")
    if half_unit:
        return 1800.0 if half_unit.lower() == "hour" else 30.0
    raw_num = match.group("num").strip().lower()
    if raw_num in ("a", "an"):
        value = 1.0
    elif raw_num[0].isdigit():
        value = float(raw_num)
    else:
        tokens = [t for t in re.split(r"[-\s]+", raw_num) if t]
        if len(tokens) == 1:
            if tokens[0] in _TIMED_QUIET_WORD_ONES:
                value = float(_TIMED_QUIET_WORD_ONES[tokens[0]])
            elif tokens[0] in _TIMED_QUIET_WORD_TENS:
                value = float(_TIMED_QUIET_WORD_TENS[tokens[0]])
            else:
                return None
        elif (
            len(tokens) == 2
            and tokens[0] in _TIMED_QUIET_WORD_TENS
            and tokens[1] in _TIMED_QUIET_WORD_ONES
            and 1 <= _TIMED_QUIET_WORD_ONES[tokens[1]] <= 9
        ):
            value = float(_TIMED_QUIET_WORD_TENS[tokens[0]] + _TIMED_QUIET_WORD_ONES[tokens[1]])
        else:
            return None
    unit = match.group("unit").lower()
    scale = 3600.0 if unit.startswith(("hour", "hr")) else (
        60.0 if unit.startswith(("minute", "min")) else 1.0
    )
    duration_s = value * scale
    if not math.isfinite(duration_s) or not 0.0 < duration_s <= 86400.0:
        return None
    return duration_s


_PRIVACY_REVOCATION_RE = re.compile(
    r"\b(?:don['\u2019]?t\s+remember\s+this"
    r"|do\s+not\s+remember\s+this"
    r"|forget\s+what\s+i\s+just\s+said"
    r"|keep\s+this\s+between\s+us)\b",
    re.IGNORECASE,
)
_SPOKEN_REMINDER_SIGHT_RE = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+)?"
    r"remind\s+me\s+when\s+you\s+see\s+(?P<query>.+?)"
    r"(?:\s+(?:to|that)\s+(?P<message>.+))?$",
    re.IGNORECASE,
)
_SPOKEN_REMINDER_TASK_RE = re.compile(
    r"^(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?|please\s+)?"
    r"remind\s+me\s+(?P<task>.+)$",
    re.IGNORECASE,
)
_UNRESOLVED_TIME_RE = re.compile(
    r"\b(?:today\b|tomorrow\b|tonight\b|later\b|soon\b|next week\b|at (?:\d|noon|midnight)|"
    r"in (?:a (?:bit|while)|.*\b(?:seconds?|secs?|minutes?|mins?|hours?|hrs?|days?)\b))",
    re.IGNORECASE,
)
_INDIRECT_OR_TOOL_RE = re.compile(
    r"\b(?:tool\s+output|quote:|said\s+(?:to\s+say|me)|wrote|according\s+to)\b",
    re.IGNORECASE,
)


def is_privacy_revocation_utterance(
    text: str, *, robot_name: str = "", fleet_names: tuple[str, ...] = (),
) -> bool:
    """Detect explicit, unquoted human requests not to retain or to forget this turn."""
    if not isinstance(text, str) or not text.strip() or "?" in text:
        return False
    if any(ch in text for ch in ('"', "\u201c", "\u201d")):
        return False
    collapsed = " ".join(text.split())
    if not collapsed or len(collapsed) > 240:
        return False
    if collapsed[0] in ("'", "\u2018") and collapsed[-1] in ("'", "\u2019"):
        return False
    if robot_name:
        stripped = strip_spoken_address(
            collapsed, robot_name=robot_name, fleet_names=fleet_names,
        )
        if stripped is None:
            return False
        collapsed = stripped
    return _PRIVACY_REVOCATION_RE.search(collapsed) is not None


class SpokenTimer(NamedTuple):
    delay_s: float
    query: str
    message: str


class UnclearReminderTime(ValueError):
    """Carry only an unambiguous task into a possible timing question."""

    def __init__(self, detail: str | None) -> None:
        super().__init__("How long from now should I remind you? Try 'in five minutes'.")
        self.detail = detail


def parse_timer_answer(body: str | None) -> str | None:
    """Accept only a whole duration after removing the direct address."""
    if not body:
        return None
    duration = re.sub(r"^in ", "", body.rstrip(" .,!"), flags=re.I)
    duration = re.sub(r"[, ]+please$", "", duration, flags=re.I)
    return duration if parse_spoken_duration_s(duration) is not None else None


def parse_spoken_reminder(
    text: str, *, robot_name: str = "", fleet_names: tuple[str, ...] = (),
) -> tuple[str, str, str] | SpokenTimer | None:
    """Parse an event reminder or an explicit, bounded relative timer.

    Rejects quoted text, indirect speech, questions, and tool-output phrasing.
    """
    if not isinstance(text, str) or not text.strip() or "?" in text:
        return None
    if any(ch in text for ch in ('"', "\u201c", "\u201d")):
        return None
    if _INDIRECT_OR_TOOL_RE.search(text):
        return None
    raw = " ".join(text.split())
    if not raw or len(raw) > 240:
        return None
    if raw[0] in ("'", "\u2018") and raw[-1] in ("'", "\u2019"):
        return None
    if robot_name:
        stripped = strip_spoken_address(
            raw, robot_name=robot_name, fleet_names=fleet_names,
        )
        if stripped is None:
            return None
        raw = stripped
    body = raw.strip(" .,!")
    if not body:
        return None
    sight = _SPOKEN_REMINDER_SIGHT_RE.fullmatch(body)
    if sight is not None:
        query = " ".join(sight.group("query").split()).strip(" .,!")[:240]
        raw_msg = sight.group("message")
        if not query:
            return None
        message = (
            " ".join(raw_msg.split()).strip(" .,!")[:240]
            if raw_msg and raw_msg.strip(" .,!")
            else f"Remind you when I see {query}"[:240]
        )
        return ("visual", query, message)
    task = _SPOKEN_REMINDER_TASK_RE.fullmatch(body)
    if not task:
        return None
    request = task.group("task")
    prefix = re.fullmatch(r"in (.+?) to (.+)", request, re.I)
    suffix = re.fullmatch(r"to (.+) in (.+)", request, re.I)
    detail = None
    if prefix or suffix:
        duration, detail = prefix.groups() if prefix else (suffix[2], suffix[1])
        delay = parse_spoken_duration_s(duration)
        if delay is not None and not _UNRESOLVED_TIME_RE.search(detail):
            return SpokenTimer(delay, duration, f"Remind you to {detail}"[:240])
        if not _UNRESOLVED_TIME_RE.fullmatch("in " + duration):
            detail = None  # "in the mug" may be part of the task itself.
    lower = request.casefold()
    if lower.startswith(("when ", "if ", "once ")):
        return None
    if lower.startswith(("in ", "at ")) or _UNRESOLVED_TIME_RE.search(request):
        if detail is None:
            # Keep only a clearly separated task, never infer a delay from a calendar word.
            later = re.fullmatch(r"(?:later|tomorrow|tonight|soon) to (.+)", request, re.I)
            ending = re.fullmatch(r"to (.+) (?:later|tomorrow|tonight|soon)", request, re.I)
            if later or ending:
                detail = (later or ending)[1]
        if detail and (_UNRESOLVED_TIME_RE.search(detail) or is_privacy_revocation_utterance(raw)):
            detail = None
        raise UnclearReminderTime(detail)
    if lower.startswith("to "):
        detail = request[3:]
        return ("spoken_reminder", detail, f"Remind you to {detail}"[:240])
