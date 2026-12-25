"""Cosmetic and optional initiative policy; never physical evidence or authority."""
from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Literal, get_args

from .sensor_event_contract import is_finite_number

PersonalityProfile = Literal["balanced", "calm", "curious", "dramatic"]

_POWER_TERM_RE = re.compile(
    r"\b(?:battery|batteries|charge|charged|charging|soc|cell|cells"
    r"|fuel|volt|volts|voltage|voltages|mv|millivolt|millivolts"
    r"|power|gauge|juice|recharge|recharging|drained|discharged)\b",
    re.IGNORECASE,
)
_POWER_PERCENT_SUFFIX_RE = re.compile(
    r"\s*(?:left|remaining|full|empty)\b",
    re.IGNORECASE,
)
_QUALIFIED_BATTERY_CLAIM_RE = re.compile(
    r"\b(?:calibrated|qualified|verified)\b",
    re.IGNORECASE,
)
_QUALIFICATION_NEGATION_RE = re.compile(
    r"\b(?:not|never|uncalibrated|unqualified|unverified|unconfirmed"
    r"|estimate|estimated|raw|approx|approximately)\b",
    re.IGNORECASE,
)
# Match the entire numeric token so signs, leading decimals and exponents
# cannot be discarded before comparing against physical evidence.
_DIGIT_NUM_PATTERN = (
    r"(?<![\w.])([+\-−]?(?:(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+\-]?\d+)?"
    r"|nan|inf(?:inity)?))"
)
_DIGIT_VOLTAGE_RE = re.compile(
    rf"{_DIGIT_NUM_PATTERN}\s*(mv|millivolts?|v|volts?)\b",
    re.IGNORECASE,
)
_HUMIDITY_LABEL = r"\b(?:rh|relative\s+humidity|humidity)\b"
_HUMIDITY_PREFIX_RE = re.compile(
    rf"{_HUMIDITY_LABEL}(?:\s+(?:level|reading))?(?:['’]s|\s+(?:is|reads|measures))?"
    r"\s*[:=]?\s*(?:currently\s+)?(?:at\s+)?(?:(?:about|around|roughly|approximately)\s+)?$",
    re.IGNORECASE,
)
_PERCENT_UNIT = rf"\s*(?:%|(?:percent|per\s+cent)\b)(\s*{_HUMIDITY_LABEL})?"
_DIGIT_PERCENT_RE = re.compile(
    rf"{_DIGIT_NUM_PATTERN}{_PERCENT_UNIT}",
    re.IGNORECASE,
)
_WORD_ONES: dict[str, int] = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
_WORD_TENS: dict[str, int] = {
    "twenty": 20, "thirty": 30, "forty": 40, "fifty": 50,
    "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90,
}
_WORD_NUM_PATTERN = (
    r"(?:one\s+hundred|hundred"
    r"|(?:twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety)"
    r"(?:[-\s]+(?:one|two|three|four|five|six|seven|eight|nine))?"
    r"|zero|one|two|three|four|five|six|seven|eight|nine|ten"
    r"|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen|eighteen|nineteen)"
)
_WORD_PERCENT_RE = re.compile(
    rf"\b({_WORD_NUM_PATTERN}){_PERCENT_UNIT}",
    re.IGNORECASE,
)
_WORD_VOLTAGE_RE = re.compile(
    rf"\b({_WORD_NUM_PATTERN})\s+(mv|millivolts?|volts?)\b",
    re.IGNORECASE,
)

# A valid-looking suffix is not a separate measurement. In normalized
# speech, "1,048%" is one number, but "model 1, 48%" starts a new clause.
_NUMBER_PREFIX_RE = re.compile(
    r"(?:[+\-−]|\b(?:minus|negative|plus|positive|point|decimal)) ?$"
    r"|\d[, /'’]$"
    rf"|\b(?:{_WORD_NUM_PATTERN}|thousand|million|billion)(?:[- ]and)?[- ]$",
    re.IGNORECASE,
)


def _claim_number(match: re.Match[str]) -> tuple[float | None, int]:
    """Keep the start of malformed numbers so their sensor label is not lost."""
    start = match.start(1)
    prefix = _NUMBER_PREFIX_RE.search(match.string, max(0, start - 32), start)
    if prefix:
        return None, prefix.start()
    return _parse_claim_number(match.group(1)), start


def _parse_claim_number(phrase: str) -> float | None:
    if not phrase[0].isalpha():
        value = float(phrase.replace("−", "-"))
        return value if math.isfinite(value) else None
    tokens = [part for part in re.split(r"[-\s]+", phrase.strip().lower()) if part]
    if tokens in (["hundred"], ["one", "hundred"]):
        return 100.0
    if len(tokens) == 1:
        if tokens[0] in _WORD_ONES:
            return float(_WORD_ONES[tokens[0]])
        if tokens[0] in _WORD_TENS:
            return float(_WORD_TENS[tokens[0]])
        return None
    if len(tokens) == 2 and tokens[0] in _WORD_TENS and tokens[1] in _WORD_ONES:
        ones = _WORD_ONES[tokens[1]]
        if 1 <= ones <= 9:
            return float(_WORD_TENS[tokens[0]] + ones)
    return None


def _validate_profile(profile: object) -> None:
    if type(profile) is not str or profile not in get_args(PersonalityProfile):
        raise ValueError("Invalid personality profile")


def passive_interval(profile: PersonalityProfile, base: float) -> float:
    """Profiles may extend, but never shorten, the fleet speech floor."""
    _validate_profile(profile)
    if not is_finite_number(base) or not 0 <= base <= 3600:
        raise ValueError("Invalid personality base cooldown")
    return base * {"balanced": 1.0, "calm": 1.5, "curious": 1.0, "dramatic": 1.25}[profile]


def fleet_speech_elapsed(
    now: float, last: float, *, prior_elapsed: float = 0.0,
) -> float | None:
    """Return elapsed seconds, +inf for no prior speech, or None for invalid time."""
    if not is_finite_number(now) or not is_finite_number(prior_elapsed) or prior_elapsed < 0:
        return None
    if type(last) is float and last == -math.inf:
        return math.inf if prior_elapsed == 0.0 else float(prior_elapsed)
    if not is_finite_number(last):
        return None
    elapsed = now - last
    if not is_finite_number(elapsed) or elapsed < 0:
        return None
    return elapsed + float(prior_elapsed)


def profile_waits_beyond_fleet_floor(
    profile: PersonalityProfile,
    *,
    elapsed: float | None,
    base: float,
    wait_elapsed: float | None = None,
) -> bool:
    """Defer invalid clocks; bound extra profile wait across peer speech resets."""
    interval = passive_interval(profile, base)
    if type(elapsed) is float and elapsed == math.inf:  # No-prior-speech sentinel.
        return False
    if not is_finite_number(elapsed) or elapsed < 0:
        return True
    if not (base <= elapsed < interval):
        return False
    if wait_elapsed is None:
        return True
    if not is_finite_number(wait_elapsed) or wait_elapsed < 0:
        return True
    return wait_elapsed < interval


def _validated_receipt_power_bounds(
    receipt: Mapping[str, object] | None,
) -> tuple[float | None, int | None, float | None]:
    if not isinstance(receipt, Mapping):
        return None, None, None
    if receipt.get("source") not in (
        "authenticated_wroom_read_only_status",
        "authenticated_wroom_read_only_aux_status",
    ):
        return None, None, None
    data = receipt.get("data")
    if not isinstance(data, Mapping):
        return None, None, None
    expected_pct: float | None = None
    expected_mv: int | None = None
    expected_rh: float | None = None
    battery = data.get("battery")
    if isinstance(battery, Mapping):
        pct = battery.get("percent")
        if is_finite_number(pct) and 0 <= float(pct) <= 100:
            expected_pct = float(pct)
    fuel = data.get("fuel_gauge")
    if isinstance(fuel, Mapping):
        soc = fuel.get("soc_centi")
        cell_mv = fuel.get("cell_mv")
        if type(soc) is int and 0 <= soc <= 10000:
            expected_pct = soc / 100.0
        if type(cell_mv) is int and 2500 <= cell_mv <= 4500:
            expected_mv = cell_mv
    sht41 = data.get("sht41")
    if isinstance(sht41, Mapping):
        rh = sht41.get("rh_centi")
        if type(rh) is int and 0 <= rh <= 10000:
            expected_rh = rh / 100.0
    return expected_pct, expected_mv, expected_rh


def proactive_battery_claim_violates_receipt(
    text: str, receipt: Mapping[str, object] | None,
) -> bool:
    """Require fresh evidence for power and humidity, not unrelated percentages."""
    return speech_claim_violates_receipt(text, receipt, require_all_percentages=False)


def speech_claim_violates_receipt(
    text: str, receipt: Mapping[str, object] | None, *, require_all_percentages: bool,
) -> bool:
    if not isinstance(text, str):
        return True
    normalized = " ".join(text.split())
    if not normalized:
        return False
    expected_pct, expected_mv, expected_rh = _validated_receipt_power_bounds(receipt)
    has_power_term = bool(_POWER_TERM_RE.search(normalized))
    if (
        has_power_term
        and _QUALIFIED_BATTERY_CLAIM_RE.search(normalized)
        and not _QUALIFICATION_NEGATION_RE.search(normalized)
    ):
        return True

    voltage_claims: list[tuple[float, str]] = []
    for pattern in (_DIGIT_VOLTAGE_RE, _WORD_VOLTAGE_RE):
        for match in pattern.finditer(normalized):
            value, _ = _claim_number(match)
            if value is None:
                return True
            voltage_claims.append((value, match.group(2).lower()))
    for val, unit in voltage_claims:
        if expected_mv is None:
            return True
        if unit.startswith("m"):
            if abs(val - expected_mv) > 0.5:
                return True
        elif abs(val * 1000.0 - expected_mv) > 10.0:
            return True

    for pattern in (_DIGIT_PERCENT_RE, _WORD_PERCENT_RE):
        for match in pattern.finditer(normalized):
            value, start = _claim_number(match)
            humidity = match.group(2) or _HUMIDITY_PREFIX_RE.search(
                normalized, max(0, start - 96), start,
            )
            if not (
                humidity or require_all_percentages or has_power_term or voltage_claims
                or _POWER_PERCENT_SUFFIX_RE.match(normalized, match.end())
            ):
                continue
            expected = expected_rh if humidity else expected_pct
            if value is None or not 0 <= value <= 100:
                return True
            if expected is None or abs(value - expected) > 0.55:
                return True
    return False


_ACTION_CLAUSE_SPLIT_RE = re.compile(r"[.!?;,]+")
_ACTION_GUARD_RE = re.compile(
    r"\b(?:not|never|no|won't|will\s+not|cannot|can't|couldn't|wouldn't|shouldn't"
    r"|don't|didn't|isn't|aren't|wasn't|weren't|before|without|instead\s+of"
    r"|unable\s+to|waiting\s+(?:to|for|before|near)|ready\s+to|trying\s+to"
    r"|want\s+to|plan(?:ning)?\s+to|hoping\s+to|might|may|could|would|should"
    r"|paused|stopped|queued|running|failed|cancelled|if)\b",
    re.IGNORECASE,
)
_UNVERIFIED_ACTION_PROGRESSIVE_RE = re.compile(
    r"(?:^\s*|\b(?:i'?m|i\s+am|we'?re|we\s+are)\s+"
    r"(?:(?:currently|now|carefully|slowly|quietly|gently|just)\s+)?)"
    r"(?:stepping|walking|rolling|driving|backing|turning|rotating|moving|steering"
    r"|scooting|creeping|navigating|approaching|returning|docking|undocking"
    r"|grabbing|gripping|grasping|picking\s+up|lifting|lowering|putting\s+down"
    r"|setting\s+down|placing|dropping|carrying|holding|reaching|pushing|pulling)\b",
    re.IGNORECASE,
)
_UNVERIFIED_ACTION_COMPLETED_RE = re.compile(
    r"(?:\b(?:i|we)\s+(?:just|already|successfully)?\s*"
    r"|^\s*just\s+)"
    r"(?:stepped|walked|rolled|drove|backed|turned|rotated|moved|navigated"
    r"|arrived|reached|docked|undocked|grabbed|gripped|grasped|picked\s+up"
    r"|lifted|lowered|put\s+down|set\s+down|placed|dropped|carried)\b",
    re.IGNORECASE,
)


def proactive_unverified_action_claim(
    text: str, *, has_verified_motion_receipt: bool = False,
) -> bool:
    """Reject first-person ongoing/completed physical-action claims without a verified receipt."""
    if has_verified_motion_receipt:
        return False
    if not isinstance(text, str):
        return True
    normalized = " ".join(text.split())
    if not normalized:
        return False
    for clause in _ACTION_CLAUSE_SPLIT_RE.split(normalized):
        chunk = clause.strip()
        if not chunk:
            continue
        match = (
            _UNVERIFIED_ACTION_PROGRESSIVE_RE.search(chunk)
            or _UNVERIFIED_ACTION_COMPLETED_RE.search(chunk)
        )
        if match is None:
            continue
        if _ACTION_GUARD_RE.search(chunk[:match.start()]):
            continue
        return True
    return False


def expression_guidance(profile: PersonalityProfile) -> str:
    _validate_profile(profile)
    style = {
        "balanced": "Follow your configured persona naturally.",
        "calm": "Prefer measured, understated expression and patient silence.",
        "curious": "Prefer gentle curiosity and relevant questions when useful.",
        "dramatic": "Use playful theatrical expression without exaggerating facts.",
    }[profile]
    return (
        f"{style} Personality and OLED mood are expressive only. "
        "Never alter reported battery percentages or cell voltage (millivolts), "
        "ToF ranges, safety faults, stop acknowledgments, or tool results "
        "to match a mood. Never infer battery state from tiredness, energy "
        "or personality; preserve the gauge estimate and qualification. "
        "Missing or uncertain evidence stays unknown; safety always takes priority."
    )
