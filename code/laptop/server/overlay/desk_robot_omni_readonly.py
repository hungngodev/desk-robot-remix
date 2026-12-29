"""Pure read-only route, validation, grounding, and turn-order helpers for native omni.

Kept flat alongside desk_robot_native_omni.py so install_overlay.py ships it into
the isolated pinned Xiaozhi server without adding Mac package dependencies.
"""
from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field

from desk_robot_voice_intents import (
    _AUX_SOURCE,
    _FUEL_MAX_AGE_S,
    _INTENT_RULES,
    RAW_AUX_MAX_AGE_S,
    _advice_only_request,
    _valid_intent_payload,
    _with_aux_availability,
    aux_apds_requested,
    aux_check_excluding_power,
    aux_pressure_only,
    elapsed_with_sleep,
    fuel_sample_fresh,
    join_look_questions,
    native_grounded_fact,
    requested_raw_aux_readings,
    strip_expired_fuel_from_fact,
    strip_own_address_prefix,
    tool_receipt_fuel_age_ms,
)

PLANNER_SOURCE = "existing_mac_ollama_readonly_route_selection"
READONLY_BATCH_MAX_AGE_S = 24.0


@dataclass(frozen=True)
class SampleDeadline:
    source_age_s: float
    started_mono: float
    started_cont: float | None
    max_age_s: float

    def fresh(self, now_mono: float, now_cont: float | None) -> bool:
        return fuel_sample_fresh(
            self.source_age_s, self.started_mono, self.started_cont,
            max_age_s=self.max_age_s, now_mono=now_mono, now_cont=now_cont,
        )


SampleEntry = tuple[dict, SampleDeadline]
_AMBIENT_FIELDS = frozenset({"sht41", "bmp280"})
_APDS_FIELDS = ("apds9960_proximity", "apds9960_gesture")

_VISUAL_FOLLOWUP_START = re.compile(
    r"^(?:and |but )?(?:what (?:about|colou?r|shape|size)|"
    r"where (?:is|are)|how many|is (?:the|that|this)|"
    r"are (?:the|those)|(?:the|that|this) "
    r"(?:other |first |second )?(?:one|ones))\b"
)
_VISUAL_FOLLOWUP_REF = re.compile(
    r"\b(?:one|ones|other|beside|next to|near|there|"
    r"that|this|that object|that item|the first|the second)\b"
)
_PLAN_OBSERVATIONAL = re.compile(
    r"\b(?:camera|vision|see|visible|desk|object|battery|power|"
    r"sensor|touch|temperature|humidity|pressure|proximity|"
    r"nfc|sht41|bmp280|readings|remember|recall|memory|pickup|grasp|"
    r"happened|look|notice|picture)\b"
)
_PLAN_INTERROGATIVE = re.compile(
    r"^(?:hey [a-z]+[, ]+)?(?:can|could|would|will|do|"
    r"what|how|where|which|is|are|did|have|has|please|"
    r"check|tell|show|describe|look)\b"
)
_PRESSURE_HINT = re.compile(r"\b(?:pressure|bmp280)\b", re.I)


def _visual_prefix(target: str) -> str:
    return f"Prior completed user visual question: {target}. Current visual follow-up: "


def unavailable_route_fact(source: str, route: str) -> dict:
    return {
        "source": source,
        "route": route,
        "available": False,
        "physical_action_verified": False,
    }


def voice_memory_disabled_fact() -> dict:
    return {
        "source": "private_opt_in_memory_disabled",
        "available": False,
        "reason": "voice_memory_disabled",
        "memory_searched": False,
        "physical_action_verified": False,
    }


def over_capacity_fact() -> dict:
    return {
        "source": "complete_tool_results_over_capacity",
        "complete_answer_available": False,
        "tool_measurements_included": False,
    }


class _WakeupQueue(asyncio.Queue):
    """Queue whose put_nowait signals waiters without polling queue.get()."""

    def __init__(self, maxsize: int = 0) -> None:
        super().__init__(maxsize=maxsize)
        self.wakeup = asyncio.Event()

    def put_nowait(self, item) -> None:
        super().put_nowait(item)
        self.wakeup.set()


@dataclass
class _TurnReads:
    """Speech order for one worker turn, independent of HTTP completion order."""

    voice: int | None = None
    next_clause: int = 0
    planned: dict[str, tuple[tuple, tuple[int, int]]] = field(default_factory=dict)
    outcomes: dict[tuple[int, int], dict | str] = field(default_factory=dict)
    last_look: tuple[tuple[int, int], dict | None] | None = None

    def visual_target(self, facts: list[dict], prior: str) -> str:
        if self.last_look is None:
            return ""
        position, payload = self.last_look
        question = payload.get("question") if isinstance(payload, dict) else None
        if not isinstance(question, str) or len(question) > 280:
            return ""
        result = self.outcomes.get(position)
        if not any(fact is result and fact.get("interpretation_not_proof") for fact in facts):
            return ""
        # A second follow-up names the original target, not a nested prompt.
        return prior if prior and question.startswith(_visual_prefix(prior)) else question

    def position(self, entry: tuple) -> tuple[int, int]:
        # A route can have several sibling questions. Each queued child
        # keeps its own clause position, even if its planner finished last.
        for slot, (child, position) in self.planned.items():
            if child is entry:
                del self.planned[slot]
                return position
        self.next_clause += 1
        return self.next_clause, 0

    def join_looks(self, first: tuple, second: tuple) -> tuple | None:
        # A planned look came from an earlier batch, even when the later
        # direct look entered the FIFO before its plan finished.
        child = self.planned.get("look")
        if child is not None and child[0] is second:
            first, second = second, first
        question = join_look_questions(first[1], second[1])
        if question is None:
            return None
        joined = ("look", question, *first[2:])
        if child is not None and child[0] is first:
            self.planned["look"] = joined, child[1]
        return joined

    def facts(self) -> list[dict]:
        # Only the requested route survives a rejected receipt. Never voice
        # a wholly rejected turn, even when its clauses arrived separately.
        if not any(isinstance(value, dict) for value in self.outcomes.values()):
            return []
        return [
            value if isinstance(value, dict)
            else unavailable_route_fact("mac_tool_execution_unavailable", value)
            for _, value in sorted(self.outcomes.items())
        ]


def readonly_batch_routes(
    *, memory_tools_enabled: bool, live_transcript_enabled: bool,
) -> tuple[set[str], set[str]]:
    allowed = {
        "status", "power-status", "aux-status",
        "latest-pickup", "voice-context",
    }
    if not (memory_tools_enabled and not live_transcript_enabled):
        allowed |= {"look", "interaction-context"}
    return allowed, allowed | {"plan-readonly"}


def format_tool_dialogue_context(
    dialogue_entries: Iterable[tuple[float, str, str, str]], now: float,
) -> str:
    """Only genuinely transmitted previous output from this session."""
    items = [
        (question, said, target)
        for timestamp, question, said, target in dialogue_entries
        if 0 <= now - timestamp <= 45
    ]
    dialogue = ""
    for question, said, target in reversed(items[-2:]):
        reply = (
            f"My earlier audio was sent (playback unverified): {said}"
            if said else "Audio was sent, but no matching spoken transcript was returned."
        )
        pair = f"Earlier user question (model ASR): {question}\n{reply}" if question else reply
        candidate = f"{pair}\n{dialogue}" if dialogue else pair
        if (target and not question) or len(candidate) > 490:
            # Never substitute an older question for an omitted visual one.
            return dialogue or reply
        dialogue = candidate
    return dialogue


def filter_fresh_facts_for_speech(
    facts: list[dict],
    sample_times: dict[int, SampleEntry],
    *,
    now_mono: float,
    now_cont: float | None,
    question: str,
    robot_name: str | None,
    fleet_names: tuple[str, ...],
) -> tuple[list[dict], list[SampleDeadline]]:
    """Project original timed readings for the actual admitted pet and question."""
    pressure_only = aux_pressure_only(
        question, robot_name=robot_name, fleet_names=fleet_names,
    )
    apds_requested = aux_apds_requested(
        question, robot_name=robot_name, fleet_names=fleet_names,
    )
    fresh_deadlines: list[SampleDeadline] = []
    filtered: list[dict] = []
    for fact in facts:
        sample = sample_times.get(id(fact))
        if sample is not None and sample[0] is fact:
            if sample[1].fresh(now_mono, now_cont):
                fresh_deadlines.append(sample[1])
            else:
                fact = strip_expired_fuel_from_fact(fact)
        sht = fact.get("sht41")
        if sht is not None:
            sample = sample_times.get(id(sht))
            if (not pressure_only and sample is not None and sample[0] is sht
                    and sample[1].fresh(now_mono, now_cont)):
                fresh_deadlines.append(sample[1])
            else:
                # A different valid AUX reading can remain available.
                fact = {key: value for key, value in fact.items() if key != "sht41"}
                _with_aux_availability(fact)
        bmp = fact.get("bmp280")
        if bmp is not None:
            sample = sample_times.get(id(bmp))
            fresh = sample is not None and sample[0] is bmp and sample[1].fresh(
                now_mono, now_cont,
            )
            if not fresh:
                fact["bmp280"] = {"available": False}
                _with_aux_availability(fact)
        if fact.get("source") == _AUX_SOURCE:
            # A later accepted same-route clause can add APDS after the
            # original read. Select only now, never renew either sample.
            for key in _APDS_FIELDS:
                if apds_requested:
                    fact.setdefault(key, {"available": False})
                else:
                    fact.pop(key, None)
        raw_keys = RAW_AUX_MAX_AGE_S.keys() & fact.keys()
        for key in raw_keys:
            reading = fact[key]
            sample = sample_times.get(id(reading))
            if (sample is None or sample[0] is not reading
                    or not sample[1].fresh(now_mono, now_cont)):
                fact[key] = {"available": False}
            elif key in _APDS_FIELDS:
                fresh_deadlines.append(sample[1])
        if raw_keys or fact.get("source") == _AUX_SOURCE:
            _with_aux_availability(fact)
        filtered.append(fact)
    return filtered, fresh_deadlines


def direct_ambient_fields(facts: list[dict]) -> frozenset[str]:
    """Do not also carry older ambient probes in the auxiliary scene text."""
    if any(
        fact.get("source") in {_AUX_SOURCE, "wroom_aux"} or fact.get("route") == "aux-status"
        for fact in facts
    ):
        return _AMBIENT_FIELDS
    return frozenset()


def validate_private_memory_revisions(facts: list[dict]) -> tuple[bool, int | None]:
    private_revisions = [
        fact.get("private_memory_generation")
        for fact in facts if isinstance(fact, dict)
        and fact.get("source") == "private_opt_in_memory_not_current_sight"
    ]
    if not private_revisions:
        return False, None
    if (
        any(type(value) is not int or not 0 <= value < 2**63 for value in private_revisions)
        or len(set(private_revisions)) != 1
    ):
        raise ValueError("Cannot validate private memory revision for tool speech")
    return True, private_revisions[0]


def visual_followup_question(
    transcript: object,
    *,
    robot_name: str | None,
    fleet_names: Sequence[str] | None,
    dialogue: Sequence[tuple[float, str, str, str]],
    now: float,
) -> str | None:
    if not dialogue:
        return None
    addressed_raw = (
        strip_own_address_prefix(
            transcript, robot_name=robot_name, fleet_names=fleet_names,
        )
        if isinstance(transcript, str) else None
    )
    simple = addressed_raw.casefold().strip(" ?!.,") if addressed_raw is not None else ""
    if (
        _VISUAL_FOLLOWUP_START.match(simple) is None
        or _VISUAL_FOLLOWUP_REF.search(simple) is None
    ):
        return None
    stamp, _, _, target = dialogue[-1]
    if target and 0 <= now - stamp <= 45:
        question = _visual_prefix(target) + (addressed_raw or transcript)
        if len(question) <= 280:
            return question
    return None


def should_plan_readonly(
    transcript: object, *, robot_name: str | None, fleet_names: Sequence[str] | None,
) -> bool:
    if (
        not isinstance(transcript, str)
        or not 3 <= len(transcript.strip()) <= 280
        or "\x00" in transcript
        or _advice_only_request(transcript, robot_name=robot_name, fleet_names=fleet_names)
    ):
        return False
    # Only ambiguous OBSERVATIONAL speech needs semantic selection.
    # Ordinary social talk and actuator requests never open another
    # planner call. The Mac model can only SELECT read-only routes.
    simple = transcript.casefold().strip()
    return (
        _PLAN_OBSERVATIONAL.search(simple) is not None
        and _PLAN_INTERROGATIVE.match(simple) is not None
    )


def check_batch_elapsed_s(
    started_mono: float,
    started_cont: float | None,
    *,
    now_mono: float,
    now_cont: float | None,
) -> float | None:
    if started_cont is None or now_cont is None:
        return None
    return elapsed_with_sleep(
        started_mono, started_cont, now_mono=now_mono, now_cont=now_cont,
    )


def is_provider_unavailable_result(
    route: str, result: object, robot: str, elapsed: float | None,
) -> bool:
    return (
        route == "look"
        and isinstance(result, dict)
        and result.get("robot_id") in (None, robot)
        and result.get("provider_unavailable") is True
        and elapsed is not None and elapsed < READONLY_BATCH_MAX_AGE_S
    )


def is_planner_error_result(
    route: str, result: object, robot: str, elapsed: float | None,
) -> bool:
    return (
        route == "plan-readonly"
        and isinstance(result, dict)
        and bool(result.get("error"))
        and not result.get("_desk_robot_turn_superseded")
        and result.get("robot_id") in (None, robot)
        and elapsed is not None and elapsed < READONLY_BATCH_MAX_AGE_S
    )


def is_trusted_readonly_result(result: object, robot: str, elapsed: float | None) -> bool:
    return (
        isinstance(result, dict)
        and result.get("robot_id") == robot
        and ("motor_authorized" not in result or result["motor_authorized"] is False)
        and ("charging_authorized" not in result or result["charging_authorized"] is False)
        and not result.get("error")
        and not result.get("_desk_robot_turn_superseded")
        and elapsed is not None and elapsed < READONLY_BATCH_MAX_AGE_S
    )


def validate_planned_tool_batch(
    result: dict,
    *,
    allowed: set[str],
    consent_gated_routes: frozenset[str],
    route: str,
) -> tuple[list[dict], list[str]] | None:
    intents = result.get("tools")
    if (
        not isinstance(intents, list) or len(intents) > 3
        or result.get("untrusted_model_selection") is not True
        or result.get("model_can_arm_motors") is not False
        or any(
            not isinstance(planned, dict)
            or not isinstance(planned.get("route"), str)
            or planned.get("route") not in allowed
            or not isinstance(planned.get("payload"), dict)
            or (
                planned["route"] == "voice-context"
                and not _valid_intent_payload(_INTENT_RULES["voice-context"], planned["payload"])
            )
            for planned in intents
        )
        or len({p["route"] for p in intents}) != len(intents)
    ):
        return None
    unavailable = result.get("unavailable_requested_routes")
    accepted = {item["route"] for item in intents}
    unavailable_routes = (
        unavailable
        if (
            route == "plan-readonly" and isinstance(unavailable, list)
            and 1 <= len(unavailable) <= len(consent_gated_routes)
            and all(
                isinstance(name, str) and name in consent_gated_routes and name not in accepted
                for name in unavailable
            )
            and len(set(unavailable)) == len(unavailable)
        )
        else []
    )
    return intents, unavailable_routes


def build_grounded_readonly_fact(
    route: str,
    result: dict,
    question: str,
    started_mono: float,
    started_cont: float | None,
) -> tuple[dict | None, list[SampleEntry]]:
    fact = native_grounded_fact(route, result)
    if fact is None:
        return None, []
    sample_entries: list[SampleEntry] = []
    if route == "aux-status" and aux_check_excluding_power(question):
        fact = strip_expired_fuel_from_fact(fact)
    fuel_age_ms = tool_receipt_fuel_age_ms(route, result)
    if fuel_age_ms is not None and (route != "aux-status" or "fuel_gauge" in fact):
        sample_entries.append((fact, SampleDeadline(
            fuel_age_ms / 1000.0, started_mono, started_cont, _FUEL_MAX_AGE_S,
        )))
    if route == "aux-status":
        sht = fact.get("sht41")
        if sht is not None:
            sample_entries.append((sht, SampleDeadline(
                sht["age_ms"] / 1000.0, started_mono, started_cont, 1.0,
            )))
        bmp = fact.get("bmp280")
        if bmp is not None:
            remaining = (2000 - result["bmp280"]["age_ms"]) / 1000
            sample_entries.append((bmp, SampleDeadline(0, started_mono, started_cont, remaining)))
        elif "bmp280" in result or _PRESSURE_HINT.search(question):
            fact["bmp280"] = {"available": False}
        fact.update(requested_raw_aux_readings(question, result))
        for key in RAW_AUX_MAX_AGE_S:
            reading = fact.get(key, {})
            if "source_age_ms" in reading:
                sample_entries.append(
                    (reading, SampleDeadline(
                        reading["source_age_ms"] / 1000, started_mono, started_cont,
                        RAW_AUX_MAX_AGE_S[key],
                    ))
                )
    return fact, sample_entries
