"""Pure completed-ASR intent grammar and provenance-aware Mac tool facts.

No audio, sockets, robot identity, memory persistence, or actuator authority.
The pinned Xiaozhi bridge and optional native adapter share these bounded
read-only decisions. Keep the router conservative and unit-test directly.
"""
from __future__ import annotations

import json
import math
import re
import sys
import time
import unicodedata
from collections.abc import Callable, Mapping
from types import MappingProxyType
from typing import NamedTuple

try:
    from desk_robot.realtime_omni_protocol import MAX_PET_NAME_INPUT, PICKUP_COLORS, pet_name_key
except ModuleNotFoundError:
    from desk_robot_omni_wire import MAX_PET_NAME_INPUT, PICKUP_COLORS, pet_name_key


# Catch an address before the comma after its name can detach a request.
_READ_ADDRESS = re.compile(r"\bhey\s", re.I)
_CLAUSE_END = re.compile(r"(?:[.!?,;] *|\b(?:and(?: then)?|then|also) )$", re.I)


def _leading_address(text: str, keys: set[str | None]) -> tuple[str | None, str]:
    if text[:4].casefold() != "hey ":
        return "", text
    tail = text[4:]
    # Prefer the longest whole name. A normalized key can have a different
    # length from the actual address; slice only at the original boundary.
    for end in range(min(len(tail), MAX_PET_NAME_INPUT), 0, -1):
        if end < len(tail) and tail[end] not in " ,!.?:":
            continue
        key = pet_name_key(tail[:end])
        if key == "robot" or (key is not None and key in keys):
            return key, tail[end + 1:].strip()
    return None, ""


def strip_own_address_prefix(
    text: str, *, robot_name: str | None = None,
    fleet_names: tuple[str, ...] = (),
) -> str | None:
    """Strip a single leading own vocative while preserving case and Unicode spelling."""
    collapsed = " ".join(text.split())
    if collapsed[:4].casefold() != "hey ":
        return collapsed
    names = ("pip", "dot") if robot_name is None else (robot_name, *fleet_names)
    key, rest = _leading_address(collapsed, {pet_name_key(name) for name in names})
    if not key or (robot_name is not None and key not in ("robot", pet_name_key(robot_name))):
        return None
    return rest


def _addressed_request_text(
    text: str, *, robot_name: str | None = None,
    fleet_names: tuple[str, ...] = (),
) -> str | None:
    """Only this authenticated pet may route an explicitly addressed request.

    The unbound legacy parser retains its old Pip/Dot compatibility. Native
    sessions instead supply verified Mac-configured names for ALL pets.
    """
    stripped = strip_own_address_prefix(
        text, robot_name=robot_name, fleet_names=fleet_names,
    )
    return stripped.casefold() if stripped is not None else None


def _owns_terminal_vocative(
    text: str, *, robot_name: str | None, fleet_names: tuple[str, ...] | None,
) -> bool:
    """Check an explicit comma-delimited Vietnamese name, not a quoted mention."""
    # Mask quoted data before looking for comma boundaries. The sentinel
    # cannot become part of a valid pet name or synthesize a new vocative.
    if "," not in text:
        return True
    unquoted = re.sub(r"""“[^”]*”|‘[^’]*’|"[^"]*"|(?<!\w)'[^']*'""", "\x00", text)
    # ASR can omit a closing quote. Do not turn its contents into an address.
    if re.search(r"""["“”‘]|(?<!\w)'""", unquoted):
        return True
    parts = unquoted.split(",")
    if len(parts) < 2 or not parts[0].strip():
        return True

    def name_key(part: str) -> str | None:
        name, _, particle = part.strip(" ?!.").rpartition(" ")
        if unicodedata.normalize("NFC", particle.casefold()) == "ơi":
            return pet_name_key(name)
        return None

    target = name_key(parts[-1])
    if target is None:
        return True
    own = pet_name_key(robot_name)
    known = {own, *(pet_name_key(name) for name in fleet_names or ())}
    # An unrostered phrase like "trời ơi" may be an exclamation, not a name.
    if target not in known:
        return True
    return (
        own is not None and fleet_names is not None and target == own
        and not any(key in known and key not in (None, own) for key in map(name_key, parts[:-1]))
    )


def _local_read_text(
    transcript: str, *, robot_name: str | None, fleet_names: tuple[str, ...] | None,
) -> str | None:
    """Keep only an explicitly owned first span, never forward a peer's request."""
    text = " ".join(transcript.split())
    if not _owns_terminal_vocative(text, robot_name=robot_name, fleet_names=fleet_names):
        return None
    if not _READ_ADDRESS.search(text):
        return transcript
    # A missing native roster is not the legacy parser's default Pip/Dot pair.
    names = ("pip", "dot") if robot_name is None else (robot_name, *(fleet_names or ()))
    keys = {pet_name_key(name) for name in names}
    own = pet_name_key(robot_name)
    first, rest = _leading_address(text, keys)
    if first is None or (first and fleet_names is None):
        return None
    if own and first not in ("", "robot", own):
        return None
    while match := _READ_ADDRESS.search(rest):
        key, following = _leading_address(rest[match.start():], keys)
        boundary = _CLAUSE_END.search(rest[:match.start()])
        if not key:
            # A bare word in “remember me saying hey there?” is not an
            # address; a name or a detached following clause is ambiguous.
            if boundary or not match.start() or re.search("[,;!]", rest[match.end():]):
                return None
            rest = rest[match.end():]
            continue
        if fleet_names is None:
            return None
        if key not in ("robot", own):
            if not own or first != own or not boundary or len(transcript) > 280:
                return None
            prefix = text[:len(text) - len(rest) + boundary.start()].rstrip(" ,;")
            if (re.search(r"""["“”‘]|(?<!\w)'|\bwhat did\b""", prefix, re.I)
                    or withdraws_readonly_request(
                        prefix, robot_name=robot_name, fleet_names=fleet_names,
                    )):
                return None
            return prefix
        rest = following
    return transcript


def addressed_to_other_pet(
    transcript: str, *, robot_name: str | None,
    fleet_names: tuple[str, ...] | None = (),
) -> bool:
    return isinstance(transcript, str) and _local_read_text(
        transcript, robot_name=robot_name, fleet_names=fleet_names,
    ) != transcript


def withdraws_readonly_request(
    transcript: object, *, robot_name: str | None = None,
    fleet_names: tuple[str, ...] = (),
) -> bool:
    """Recognize explicit pauses/withdrawals, never grant physical authority."""
    if (not isinstance(transcript, str) or not 1 <= len(transcript) <= 2400
            or "\x00" in transcript):
        return False
    spoken = _addressed_request_text(
        transcript, robot_name=robot_name, fleet_names=fleet_names,
    )
    if spoken is None:
        return False
    spoken = spoken.strip(" ?!.,;")
    if unicodedata.normalize("NFC", spoken) == "khoan đã":
        return True
    polite = re.sub(r"^(?:(?:can|could|would|will) you (?:please )?|please )", "", spoken)
    # Only an explicit final correction withdraws an earlier compound read.
    # Mere mentions of stop signs, quotations or waiting are ordinary data.
    if re.search(
        r"(?:^|[,.!?;]\s*|\s+(?:and|actually)\s+)"
        r"(?:actually\s+)?(?:never\s*mind|cancel that|forget it)(?:[, ]+please)?$",
        polite,
    ):
        return True
    if re.search(
        r"(?:[,.!?;]\s*|\s+)(?:actually\s+)?(?:wait(?: a (?:second|minute|moment))?|hold on)"
        r"(?:[, ]+please)?$",
        polite,
    ):
        return True
    return re.fullmatch(
        r"(?:stop(?: (?:talking|speaking|singing|moving))?|hush|shush|be quiet|"
        r"(?:actually )?(?:wait(?: a (?:second|minute|moment))?|hold on))(?:[, ]+please)?",
        polite,
    ) is not None


def _advice_only_request(text: str, *, robot_name: str | None = None,
                         fleet_names: tuple[str, ...] = ()) -> bool:
    """Keep how-to advice and unit conversions in natural conversation."""
    if not isinstance(text, str):
        return False
    normalized = _addressed_request_text(
        text, robot_name=robot_name, fleet_names=fleet_names,
    )
    if normalized is None:
        return False
    normalized = normalized.replace("\u2019", "'").strip(" ?!.,")
    normalized = re.sub(r"^please\s+", "", normalized)
    normalized = re.sub(
        r"^(?:can|could|would|will) you (?:please )?", "", normalized,
    )
    normalized = re.sub(r"^(?:tell|show) me ", "", normalized)
    if _UNIT_CONVERSION_FOLLOWUP.fullmatch(normalized):
        return True
    return bool(re.match(
        r"^(?:(?:is|are) there (?:a |an |any )?"
        r"(?:way|method|reason|chance|plan)\b|"
        r"how (?:(?:do|can|should) (?:i|we|you)|to)\b|"
        r"how (?:does|do) [^?!.]{1,160} (?:work|operate|function)\b|"
        r"what(?:'s| is) (?:the |a )?(?:best )?way to\b)",
        normalized,
    ))


_UNIT_CONVERSION_FOLLOWUP = re.compile(
    r"^what(?:'s| is) (?:that|this|it)(?: [a-z]+)? in "
    r"(?:fahrenheit|celsius|centigrade|kelvin|deg(?:rees?)?(?: [fc])?)\b",
    re.I,
)


def _match_look(
    text: str, spoken: str, polite: str,
) -> dict[str, str] | None:
    if _UNIT_CONVERSION_FOLLOWUP.match(polite):
        return None
    look = (
        r"(?:look (?:at|around|over|toward|for)\b|"
        r"what (?:can|do) you see\b|"
        r"(?:tell|show) me what you (?:can )?see\b|"
        r"what(?:'s| is) (?:this|that|on (?:my|the) desk|"
        r"in front of (?:me|you)|in (?:your|the) camera)\b|"
        r"what am i holding\b|"
        r"do you see\b|"
        r"(?:see|identify) (?:this|that|the|my|an?)\b|"
        r"where (?:is|are) (?:my|the|this|that) [a-z0-9]+\b|"
        r"where's (?:my|the|this|that) [a-z0-9]+\b|"
        r"what(?:'s| is) in (?:the|this|your) (?:picture|photo|frame|image)\b|"
        r"(?:describe|inspect) (?:this|that|the desk|what you see)\b)"
    )
    if re.match(r"^(?:" + look + r")", polite):
        return {"question": text}
    # A person can ask about a visible attribute or spatial relationship
    # without saying "look" or "see". Keep this limited to explicit visual
    # questions; do not turn statements, memories or motor requests into tools.
    visual_attribute = re.match(
        r"^(?:tell me )?what (?:colou?r|shape|size) (?:is|are)\b", polite,
    )
    scene_location = re.search(
        r"\b(?:on (?:my|the) (?:desk|table)|"
        r"in (?:the|this|your) (?:photo|picture|image|frame|camera)|"
        r"in front of (?:me|you)|next to|beside|behind|visible)\b",
        polite,
    )
    visual_count = re.match(r"^(?:how many|count)\b", polite)
    visual_relation = re.match(
        r"^(?:is|are) (?:there\b|(?:this|that|the|my) [a-z0-9-]+\b)",
        polite,
    )
    visible_text = (
        re.match(
            r"^does (?:this|that|the|my) (?:screen|display|label)\b",
            polite,
        )
        and re.search(r"\b(?:say|read|show)\b", polite)
    )
    if (visual_attribute or (scene_location and (visual_count or visual_relation))
            or visible_text):
        return {"question": text}
    return None


def _match_latest_pickup(
    text: str, spoken: str, polite: str,
) -> dict[str, str] | None:
    # A status query must ASK about an existing action. Merely saying
    # "pick up the key" must NEVER be interpreted as a job submission.
    if re.match(
        r"^(?:is|did|check|what|has|have|how)\b", polite
    ) and re.search(r"\b(?:pickup|pick up|picked up|grasp|grasped)\b", polite) and (
        re.search(r"\b(?:done|finished|finish|succeed|success|status|"
                  r"complete|completed|job|already|yet)\b", polite)
        or polite.startswith(("did you pick up", "have you picked up"))
    ):
        return {}
    return None


_POWER_TARGET = r"(?:battery(?: voltage| level| status)?|charge level|power level|cell voltage)"
_FORCE_SENSOR = r"force\s+sensor"


def aux_check_excluding_power(question: str) -> str | None:
    """Return only an affirmative sensor check with an explicit power exclusion."""
    normalized = " ".join(question.casefold().split()).strip(" ?!.,")
    match = re.search(
        rf"\b(check [\w -]+)(?:, ?| )not (?:the |your |my )?{_POWER_TARGET}"
        r"(?: please)?(?=$|[,;]| (?:and|then|also)\b)",
        normalized,
    )
    if match and _match_aux_status(question, normalized, match[1]) is not None:
        return match[1]
    return None


def _match_power_status(
    text: str, spoken: str, polite: str,
) -> dict[str, str] | None:
    # A physical battery estimate comes from the real WROOM auxiliary fuel
    # gauge, not from generic motor status. An absent/unqualified gauge must
    # return unavailable rather than a fabricated percentage.
    if polite.startswith("check "):
        polite = aux_check_excluding_power(polite) or polite
    if (re.match(r"^(?:check|what|how|is|are|tell|show)\b", polite)
            and re.search(rf"\b{_POWER_TARGET}\b", polite)):
        return {}
    if re.match(
        r"^(?:how much (?:battery|power) (?:is )?left)\b", polite
    ):
        return {}
    return None


def _match_aux_status(
    text: str, spoken: str, polite: str,
) -> dict[str, str] | None:
    # Source-qualified accessory readings are different from generic body
    # status or a visual guess. The pinned WROOM aux adapter validates raw
    # SHT41, BMP280, contact, NFC and proximity fields before they become
    # model context. Questions about HOW a sensor works are not live reads.
    if re.fullmatch(r"how humid is it (?:near|around) you(?: right now)?", polite):
        return {}
    if (re.match(
            r"^(?:check|read|show|tell(?: me)?|what|how|is|are)\b", polite)
            and re.search(
                r"\b(?:your |the |current |measured |sensor )?"
                r"(?:temperature|humidity|pressure|climate|proximity|"
                rf"paw sensor|{_FORCE_SENSOR}|touch sensor|nfc|"
                r"sht41|bmp280|apds9960|as5600|"
                r"magnetic angle|dock contact|sensor readings)\b",
                polite,
            )
            and not re.match(
                r"^(?:what is (?:a|an) |what does .{1,45} mean\b|"
                r"how (?:does|do) )",
                polite,
            )):
        return {}
    return None


def _match_status(
    text: str, spoken: str, polite: str,
) -> dict[str, str] | None:
    # A question about the current motor arm latch is observation, never an
    # instruction to arm, move or clear a local WROOM safety stop. Preserve
    # conversational ASR without punctuation, but reject historical statements.
    if re.fullmatch(
        r"(?:are you (?:currently )?(?:armed|disarmed)|"
        r"are your motors (?:currently )?(?:armed|disarmed)|"
        r"is (?:your |the )?(?:drive|motor|motors|motion) "
        r"(?:currently )?(?:armed|disarmed)|"
        r"what(?:'s| is) your (?:arm|arming) (?:state|status)|"
        r"check your (?:arm|arming) (?:state|status))"
        r"(?: (?:right now|at the moment))?",
        polite,
    ):
        return {}
    if (
        re.match(r"^(?:check|what|how|is|are|tell)\b", polite)
        and re.search(
            r"\b(?:robot status|your status|battery|charge level|"
            r"sensor status|safety status|power level)\b", polite,
        )
    ) or re.match(
        r"^(?:how much (?:battery|power) (?:is )?left|"
        r"how are your sensors)\b", polite
    ):
        return {}
    return None


def _match_voice_context(
    text: str, spoken: str, polite: str,
) -> dict[str, str] | None:
    # Memory recall uses the existing opt-in private SQLite authority.
    # A missing Mac voice-memory permit returns 403, never a stale answer.
    if re.match(
        r"^(?:do you (?:remember|recall)|what do you remember|"
        r"what did i (?:tell|say)|what did we (?:discuss|talk about)|"
        r"have we (?:talked|discussed)|tell me what you remember|"
        r"remind me (?:of|about))\b", spoken,
    ) or re.match(
        r"^(?:(?:remember|recall) (?:what|when|where|who|the|anything)\b|"
        r"tell me what you remember\b|remind me (?:of|about)\b)", polite,
    ):
        # A broad "do you remember anything?" is a RECENT recall request,
        # not a search for the literal words "remember" or "anything".
        # Specific memories still use the existing topical SQLite search.
        generic = re.fullmatch(
            r"(?:do you (?:remember|recall)(?: (?:anything|me))?|"
            r"what do you remember|tell me what you remember|"
            r"(?:can you )?recall anything)",
            polite,
        )
        return {} if generic else {"question": text[:240]}
    return None


def _match_interaction_context(
    text: str, spoken: str, polite: str,
) -> dict[str, str] | None:
    if re.match(
        r"^(?:what (?:just )?happened|what did you (?:just )?(?:notice|"
        r"sense|detect)|did (?:i|someone) (?:touch|tap) you)\b",
        polite.removeprefix("tell me "),
    ):
        return {}
    return None


class _IntentRule(NamedTuple):
    handler: Callable[[str, str, str], dict[str, str] | None]
    question_limit: int = 0
    question_required: bool = False


# Insertion order is grammar precedence, not tool execution priority.
# Explicit historical recall outranks live status terms within a clause.
_INTENT_RULES: Mapping[str, _IntentRule] = MappingProxyType({
    "look": _IntentRule(_match_look, question_limit=280, question_required=True),
    "voice-context": _IntentRule(_match_voice_context, question_limit=240),
    "latest-pickup": _IntentRule(_match_latest_pickup),
    "power-status": _IntentRule(_match_power_status),
    "aux-status": _IntentRule(_match_aux_status),
    "status": _IntentRule(_match_status),
    "interaction-context": _IntentRule(_match_interaction_context),
})


def _valid_intent_payload(rule: _IntentRule, payload: dict[str, str]) -> bool:
    if type(payload) is not dict:
        return False
    if not payload:
        return not rule.question_required
    if rule.question_limit == 0 or payload.keys() != {"question"}:
        return False
    question = payload["question"]
    if (type(question) is not str or not 1 <= len(question) <= rule.question_limit
            or not question.strip() or "\x00" in question):
        return False
    try:
        question.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def native_readonly_request(
    transcript: str, *, robot_name: str | None = None,
    fleet_names: tuple[str, ...] = (),
) -> tuple[str, dict[str, str]] | None:
    """Route explicit natural questions to existing read-only Mac authorities.

    MiniCPM-o native duplex has no verified function-call stream here. This
    small conservative speech grammar does not infer permission for pickup,
    drive, charger, operator memory changes or any physical side effect.
    """
    if not isinstance(transcript, str):
        return None
    text = " ".join(transcript.split())
    if not 3 <= len(text) <= 280 or "\x00" in text:
        return None
    if not _owns_terminal_vocative(text, robot_name=robot_name, fleet_names=fleet_names):
        return None
    spoken = _addressed_request_text(
        text, robot_name=robot_name, fleet_names=fleet_names,
    )
    if spoken is None or withdraws_readonly_request(
        text, robot_name=robot_name, fleet_names=fleet_names,
    ):
        return None
    spoken = spoken.strip(" ?!.,")
    spoken = re.sub(r"^please\s+", "", spoken)
    # A polite question still has to name the read-only observation action.
    polite = re.sub(
        r"^(?:can|could|would|will) you (?:please )?", "", spoken,
    )
    if _advice_only_request(
        text, robot_name=robot_name, fleet_names=fleet_names,
    ):
        return None
    addressed_text = strip_own_address_prefix(
        text, robot_name=robot_name, fleet_names=fleet_names,
    )
    if addressed_text is None:
        return None
    for route, rule in _INTENT_RULES.items():
        arg_text = addressed_text if route == "voice-context" else text
        payload = rule.handler(arg_text, spoken, polite)
        if payload is not None:
            # An invalid matched rule is not permission to try another route.
            return (route, payload) if _valid_intent_payload(rule, payload) else None
    return None


def _extract_clause_candidates(
    sentence: str, *, robot_name: str | None = None,
    fleet_names: tuple[str, ...] = (),
) -> list[tuple[str, tuple[str, dict] | None]]:
    # Split only at a new spoken request, not an object list such as
    # "look at the key and the mug and check the battery".
    boundary = (
        r"(?:\s+(?:and(?:\s+then)?|then|also)\s+|[,;]\s+)"
        r"(?=(?:(?:can|could|would|will)\s+you\s+)?(?:please\s+)?(?:{})\b)"
    )
    clauses = re.split(
        boundary.format(
            "what|where|how|is|are|did|do|does|have|has|"
            "check|look|tell|show|describe|inspect|remember|recall|"
            "remind|pick|drive|move|start"
        ),
        sentence, flags=re.IGNORECASE,
    )
    if (
        len(clauses) > 1
        and _advice_only_request(
            sentence, robot_name=robot_name, fleet_names=fleet_names,
        )
    ):
        kept: list[str] = []
        for idx, clause in enumerate(clauses):
            if idx == 0:
                continue
            stripped = strip_own_address_prefix(
                clause, robot_name=robot_name, fleet_names=fleet_names,
            )
            if stripped is None:
                continue
            has_own_address = stripped != " ".join(clause.split())
            explicit_request = re.match(
                r"^(?:can|could|would|will)\s+you\b", stripped, flags=re.IGNORECASE,
            )
            if has_own_address or explicit_request is not None:
                kept.append(clause)
        clauses = kept
    candidates: list[tuple[str, tuple[str, dict] | None]] = []
    for clause in clauses:
        parts = re.split(boundary.format("read|count"), clause, flags=re.IGNORECASE)
        if len(parts) > 1 and not re.search(r"""["“”‘]|(?<!\w)'|\bwhat did\b""", clause, re.I):
            parsed = [
                native_readonly_request(part, robot_name=robot_name, fleet_names=fleet_names)
                for part in parts
            ]
            if all(parsed) and parsed[0][0] not in {"voice-context", "interaction-context"}:
                candidates.extend(zip(parts, parsed, strict=True))
                continue
        candidates.append((clause, native_readonly_request(
            clause, robot_name=robot_name, fleet_names=fleet_names,
        )))
    return candidates


def routed_question_text(
    transcript: str, *, robot_name: str | None = None,
    fleet_names: tuple[str, ...] = (),
) -> str:
    """Return the routed short question when a >280-char utterance selects its tail."""
    if not isinstance(transcript, str):
        return ""
    transcript = _local_read_text(
        transcript, robot_name=robot_name, fleet_names=fleet_names,
    )
    if not transcript:
        return ""
    cleaned = " ".join(transcript.split())
    if len(cleaned) <= 280:
        return cleaned
    if len(transcript) <= 2400:
        clauses_by_sentence = re.split(r"(?<=[.!?])\s+", transcript.strip())
        tail = " ".join(clauses_by_sentence[-1].split())
        if (
            len(clauses_by_sentence) >= 2
            and tail.endswith("?")
            and 3 <= len(tail) <= 280
            and not withdraws_readonly_request(
                transcript, robot_name=robot_name, fleet_names=fleet_names,
            )
        ):
            return tail
    return cleaned[:280]




_MID_WITHDRAWAL_PIVOT = re.compile(
    r"[,.;!?]\s*(?:actually\s+)?"
    r"(?:never\s*mind|cancel that|forget it|"
    r"wait(?: a (?:second|minute|moment))?|hold on)"
    r"\s*[,.;!?]+\s*(?=\S)",
    re.I,
)


def _strip_withdrawn_prefix(transcript: str) -> str:
    """Keep only the replacement clause after an unquoted withdrawal pivot."""
    last_end = 0
    for match in _MID_WITHDRAWAL_PIVOT.finditer(transcript):
        prefix = transcript[:match.start()]
        if re.search(r"""["“”‘']""", prefix):
            continue
        last_end = match.end()
    return transcript[last_end:] if last_end else transcript


class ReadonlyRouteBatch(NamedTuple):
    requests: tuple[tuple[str, dict], ...]
    over_capacity: bool
    replacement: str | None


def native_readonly_requests_with_capacity(
    transcript: str, *, robot_name: str | None = None,
    fleet_names: tuple[str, ...] = (),
) -> ReadonlyRouteBatch:
    """Return bounded routes, overcapacity, and the admitted replacement text.

    This is not an agent action planner or a physical action command.
    Preserve one complete question for ordinary single-intent ASR. Split
    only when multiple independent natural requests are actually recognized.
    """
    if (not isinstance(transcript, str)
            or not 3 <= len(transcript) <= 2400 or "\x00" in transcript
            or withdraws_readonly_request(
                transcript, robot_name=robot_name, fleet_names=fleet_names,
            )):
        return ReadonlyRouteBatch((), False, None)
    transcript = _local_read_text(
        transcript, robot_name=robot_name, fleet_names=fleet_names,
    )
    if not transcript:
        return ReadonlyRouteBatch((), False, None)
    surviving = _strip_withdrawn_prefix(transcript)
    replaced = surviving != transcript
    transcript = surviving
    truncated_requested_read = False
    if len(transcript) > 280:
        # Human ASR often contains a long introduction followed by one
        # direct question. Route ONLY a separately punctuated short final
        # question, never a guessed mid-sentence motor instruction. Unlike
        # an ordinary introduction, an EARLIER explicit tool request cannot
        # silently vanish when we select the safe final short question.
        clauses_by_sentence = re.split(r"(?<=[.!?])\s+", transcript.strip())
        tail = clauses_by_sentence[-1].strip()
        if (len(clauses_by_sentence) < 2 or not tail.endswith("?")
                or not 3 <= len(tail) <= 280):
            return ReadonlyRouteBatch((), False, None)
        truncated_requested_read = any(
            native_readonly_request(
                sentence, robot_name=robot_name, fleet_names=fleet_names,
            ) is not None
            for sentence in clauses_by_sentence[:-1]
            if 3 <= len(sentence) <= 280
        )
        transcript = tail
    replacement = " ".join(transcript.split()) if replaced else None
    whole = native_readonly_request(
        transcript, robot_name=robot_name, fleet_names=fleet_names,
    )
    sentences = [s for s in re.split(r"(?<=[.!?])\s+", transcript.strip()) if s]
    candidates: list[tuple[str, dict] | None] = []
    for sentence in sentences:
        candidates.extend(request for _, request in _extract_clause_candidates(
            sentence, robot_name=robot_name, fleet_names=fleet_names,
        ))
    found: list[tuple[str, dict]] = []
    seen: dict[str, int] = {}
    unmerged_requested_read = False
    for request in candidates:
        if request is None:
            continue
        route, payload = request
        if route in seen:
            index = seen[route]
            prior = found[index][1]
            if prior == payload:
                continue
            if route == "look":
                joined = join_look_questions(prior, payload)
                if joined is not None:
                    found[index] = (route, joined)
                    continue
            # Other routes may not support combining distinct questions.
            # Disclose an unexecuted read rather than imply a full answer.
            unmerged_requested_read = True
            continue
        seen[route] = len(found)
        found.append((route, payload))
        if len(found) >= 4:
            break
    if len(found) < 2:
        # Two distinct questions can share one unmergeable route. Preserve
        # its first explicit request and disclose the missing second read,
        # even when the whole utterance also matches the route grammar.
        if unmerged_requested_read:
            return ReadonlyRouteBatch(tuple(found), True, replacement)
        # Preserve the entire spoken memory/visual question where possible.
        # If the first clause was an unsupported physical command, still
        # permit an explicitly requested independent READ-ONLY second clause.
        return ReadonlyRouteBatch(
            (whole,) if whole is not None else tuple(found),
            truncated_requested_read,
            replacement if whole is not None or found else None,
        )
    return ReadonlyRouteBatch(
        tuple(found[:3]),
        len(found) > 3 or truncated_requested_read or unmerged_requested_read,
        replacement,
    )


def aux_pressure_only(
    question: str, *, robot_name: str | None, fleet_names: tuple[str, ...],
) -> bool:
    """Omit incidental climate only for a complete explicit pressure-only read."""
    if native_readonly_request(
        question, robot_name=robot_name, fleet_names=fleet_names,
    ) != ("aux-status", {}):
        return False
    spoken = _addressed_request_text(
        " ".join(question.split()), robot_name=robot_name, fleet_names=fleet_names,
    )
    if spoken is None:
        return False
    # Recognizing pressure somewhere in a compound request is not enough:
    # an additional clause may ask about climate without naming the sensor.
    return re.fullmatch(
        r"(?:please )?(?:(?:can|could|would|will) you (?:please )?)?"
        r"(?:check|read|show(?: me)?|tell(?: me)?|what is|what's) "
        r"(?:(?:your|the|current|measured|sensor) )*"
        r"(?:pressure|bmp280(?: pressure)?)(?: reading)?"
        rf"(?:,? not (?:the |your |my )?{_POWER_TARGET})?(?: please)?",
        spoken.strip(" ?!.,"),
    ) is not None


def aux_apds_requested(
    question: str, *, robot_name: str | None, fleet_names: tuple[str, ...],
) -> bool:
    """Raw optical diagnostics are offered only for an actual APDS or broad AUX read."""
    for sentence in re.split(r"(?<=[.!?])\s+", question.strip()):
        for clause, request in _extract_clause_candidates(
            sentence, robot_name=robot_name, fleet_names=fleet_names,
        ):
            if request is None or request[0] != "aux-status":
                continue
            spoken = _addressed_request_text(
                " ".join(clause.split()), robot_name=robot_name, fleet_names=fleet_names,
            )
            if spoken is None:
                continue
            if re.search(r"\b(?:proximity|apds9960)\b", spoken):
                return True
            # A named pressure/humidity sensor reading is not a request for
            # every sensor. Reuse the router's actual complete clauses.
            if re.fullmatch(
                r"(?:please )?(?:(?:can|could|would|will) you (?:please )?)?"
                r"(?:check|read|show(?: me)?|tell(?: me)?|what are|what is|what's|how are) "
                r"(?:(?:your|the|all|current|measured|accessory) )*"
                r"sensor readings(?: (?:right now|at the moment))?(?: please)?",
                spoken.strip(" ?!.,"),
            ):
                return True
    return False


def join_look_questions(first: dict, second: dict) -> dict[str, str] | None:
    """One camera read may cover two targets, but never clip either question."""
    rule = _INTENT_RULES["look"]
    if not all(_valid_intent_payload(rule, payload) for payload in (first, second)):
        return None
    earlier, later = first["question"].strip(), second["question"].strip()
    if min(len(earlier), len(later)) < 3:
        return None
    if " ".join(earlier.casefold().split()) == " ".join(later.casefold().split()):
        return first
    separator = " " if earlier.endswith((",", ";", ".", "?", "!")) else "; "
    combined = earlier + separator + later
    return {"question": combined} if len(combined) <= rule.question_limit else None


def prompt_data_json(value: object) -> str:
    """Encode JSON without literal chat-template delimiters in string data."""
    encoded = json.dumps(value, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
    escapes = str.maketrans({"<": r"\u003c", ">": r"\u003e", "[": r"\u005b", "]": r"\u005d"})
    return re.sub(r'"(?:\\.|[^"\\])*"', lambda match: match[0].translate(escapes), encoded)


def append_prompt_data(base: str, label: str, data: str, *, limit: int) -> str:
    """Append a complete JSON string, never slice its encoded representation."""
    budget = limit - len(base) - len(label)
    if not data or budget < 2:
        return base
    low, high = 0, min(len(data), budget - 2)
    while low < high:
        middle = (low + high + 1) // 2
        if len(prompt_data_json(data[:middle])) <= budget:
            low = middle
        else:
            high = middle - 1
    if not low:
        return base
    return base + label + prompt_data_json(data[:low])


def pack_grounded_facts(facts: list[dict], *, limit: int = 1800) -> str:
    """Pack ALL completed tool facts as one valid, bounded JSON value.

    Source: Qwen Live Harness's tool-continuation receipt boundary and
    Pipecat's ordered data/control frame distinction (design adaptation).
    Never slice a serialized fact into invalid JSON or silently erase the
    third tool from a compound human question. Preserve the original
    tool order and typed sensor fields; only shorten free-form model
    interpretations. Preserve whole memories or disclose missing rows.
    """
    if (type(limit) is not int or not 256 <= limit <= 4096
            or not isinstance(facts, list) or not facts
            or any(not isinstance(fact, dict) for fact in facts)):
        raise ValueError("Expected one to six grounded facts and bounded budget")

    def validate_structure(node: object, depth: int = 0) -> None:
        # JSON encoders coerce non-string keys and permit lone surrogates.
        # Neither is a lossless, interoperable model-facing receipt.
        if depth > 32:
            raise ValueError("Tool fact nesting exceeds 32 levels")
        if isinstance(node, str):
            node.encode("utf-8")
        elif isinstance(node, dict):
            for key, item in node.items():
                if not isinstance(key, str):
                    raise ValueError("Tool fact object keys must be strings")
                key.encode("utf-8")
                validate_structure(item, depth + 1)
        elif isinstance(node, (list, tuple)):
            for item in node:
                validate_structure(item, depth + 1)

    try:
        validate_structure(facts)
        # JSON round-trip deliberately strips mutable references to source
        # objects before any summarization. No arbitrary repr or Python
        # object reaches model instructions.
        values = json.loads(json.dumps(
            facts, ensure_ascii=True, allow_nan=False,
            separators=(",", ":"),
        ))
    except (TypeError, ValueError, OverflowError, RecursionError) as exc:
        raise ValueError("Tool facts must be JSON values") from exc

    # Distinguish a valid but over-capacity batch from malformed evidence.
    # The native speech caller can disclose this limit without any measurements.
    if len(values) > 6:
        raise ValueError("Complete tool facts do not fit the speech context budget")

    def encode() -> str:
        return prompt_data_json(values)

    result = encode()
    if len(result) <= limit:
        return result

    # Only untrusted natural-language content may be shortened. Never
    # reduce numeric readings, source identity, verification flags, or the
    # number/order of tool receipts to squeeze them into the speech budget.
    # A tool response is data, not a source of further instructions.
    def shrink(node: object, maximum: int) -> None:
        if isinstance(node, list):
            for item in node:
                shrink(item, maximum)
        elif isinstance(node, dict):
            if node.get("source") == "private_opt_in_memory_not_current_sight":
                return
            for key, item in node.items():
                if (key in {"interpretation_not_proof", "untrusted_summary",
                            "summary"} and isinstance(item, str)
                        and len(item) > maximum):
                    # An excerpt is not a full recollection or visual
                    # description. Make truncation explicit to the model.
                    node[key] = item[:maximum - 3].rstrip() + "..."
                else:
                    shrink(item, maximum)

    for cap in (180, 120, 80, 48, 24):
        shrink(values, cap)
        result = encode()
        if len(result) <= limit:
            return result
    # A correction can reverse the meaning of an earlier sentence.
    for fact in values:
        if fact.get("source") != "private_opt_in_memory_not_current_sight":
            continue
        rows = fact.get("recollections")
        while isinstance(rows, list) and len(rows) > 1:
            rows.pop()
            fact["partial_recall"] = True
            result = encode()
            if len(result) <= limit:
                return result

    # A large fact tree without compressible text means the source's typed
    # contract changed. Silence is safer than an invented or partial answer.
    raise ValueError("Complete tool facts do not fit the speech context budget")


def _measured(value: object, low: int, high: int) -> bool:
    return type(value) is int and low <= value <= high


def _ground_look(result: dict) -> dict | None:
    answer = result.get("answer")
    if (result.get("source") != "authenticated_xiao_camera_and_local_vlm"
            or not isinstance(answer, str) or not answer.strip()):
        return None
    interpretation = " ".join(answer.split())
    if interpretation == "I can't tell from my camera right now.":
        # A completed abstention is not an object observation. Preserve it
        # as an unavailable visual result even for a single-route question.
        return {"source": "local_camera_model_guess", "route": "look", "available": False}
    return {"source": "local_camera_model_guess",
            "interpretation_not_proof": interpretation[:350]}


_AUX_SOURCE = "validated_wroom_raw_aux_not_calibrated"
RAW_AUX_MAX_AGE_S = MappingProxyType({
    "as5600_nose": 0.350, "belly_force": 0.500, "jaw_force": 0.500,
    "apds9960_proximity": 0.350, "apds9960_gesture": 2.0,
})


def _with_aux_availability(fact: dict) -> dict:
    if (any(key in fact for key in ("sht41", "fuel_gauge", "dock_pins", "nfc"))
            or "pressure_pa" in fact.get("bmp280", {})
            or any("source_age_ms" in fact.get(key, {}) for key in RAW_AUX_MAX_AGE_S)):
        fact.pop("available", None)
    else:
        fact["available"] = False
    return fact


def _aux_boot_id(result: dict) -> int | None:
    force, prox = result.get("force"), result.get("proximity")
    boot = force.get("boot_id") if isinstance(force, dict) else None
    if (not _measured(boot, 1, 0xffffffff) or not isinstance(prox, dict)
            or not _measured(prox.get("boot_id"), boot, boot)):
        return None
    return boot


def _nose_reading(result: dict) -> dict:
    """Only lane zero is the nose. Never promote wheel angles or infer travel."""
    unavailable = {"available": False}
    angles = result.get("angles")
    boot = _aux_boot_id(result)
    if (result.get("available") is False or not isinstance(angles, dict)
            or boot is None or not _measured(angles.get("boot_id"), boot, boot)):
        return unavailable
    present, valid = angles.get("present_mask"), angles.get("valid_mask")
    lanes = [angles.get(k) for k in ("raw", "magnet", "seq", "age_ms")]
    if (not _measured(present, 1, 7) or not _measured(valid, 1, 7)
            or valid & ~present or not valid & 1
            or not all(isinstance(row, list) and len(row) == 3 for row in lanes)):
        return unavailable
    raw, magnet, seq, age = (row[0] for row in lanes)
    if (not _measured(raw, 0, 4095) or not _measured(magnet, 0x20, 0x20)
            or not _measured(seq, 1, 0xffffffff) or not _measured(age, 0, 349)):
        return unavailable
    return {"lane": 0, "raw": raw, "boot_id": boot, "seq": seq, "source_age_ms": age}


def _force_reading(result: dict, channel: str, lane: int) -> dict:
    boot = _aux_boot_id(result)
    if result.get("available", True) is not True or boot is None:
        return {"available": False}
    force = result["force"]
    adc = force.get("adc")
    seq, age = force.get(f"{channel}_seq"), force.get(f"{channel}_age_ms")
    # Composite validity requires both pads; each ADS1115 conversion has its own clock.
    if (force.get("calibrated") is not False or force.get(f"{channel}_valid") is not True
            or not isinstance(adc, list) or len(adc) != 2
            or not _measured(adc[lane], -32767, 32766)
            or not _measured(seq, 1, 0xffffffff) or not _measured(age, 0, 499)):
        return {"available": False}
    return {"raw_adc_counts": adc[lane], "calibrated": False,
            "boot_id": boot, "seq": seq, "source_age_ms": age}


def requested_raw_aux_readings(question: str, result: dict) -> dict[str, dict]:
    readings = {}
    if (re.search(r"\bnose\b", question, re.I)
            and re.search(r"\b(?:as5600|magnetic angle)\b", question, re.I)):
        readings["as5600_nose"] = _nose_reading(result)
    if re.search(rf"\b{_FORCE_SENSOR}\b", question, re.I):
        requested = set(re.findall(r"\b(?:belly|jaw)\b", question.casefold()))
        for lane, channel in enumerate(("belly", "jaw")):
            if not requested or channel in requested:
                readings[f"{channel}_force"] = _force_reading(result, channel, lane)
    return readings


def _ground_aux_status(result: dict) -> dict | None:
    if result.get("available") is False:
        return {"source": "wroom_aux", "available": False}
    climate = result.get("climate")
    power = result.get("power")
    if not isinstance(climate, dict) or not isinstance(power, dict):
        return None  # Never infer real measurements from a partial payload.

    # The Mac validates WROOM telemetry first. This LAST model-facing
    # boundary must also reject arbitrary nested strings, booleans as
    # integers, and out-of-range fields instead of forwarding them into
    # a generated spoken response as supposed physical observations.

    observed = {
        "source": _AUX_SOURCE,
        "physical_acceptance_verified": False,
    }
    temp, humidity = climate.get("temp_centi"), climate.get("rh_centi")
    if (climate.get("valid") is True
            and _measured(temp, -4500, 13000)
            and _measured(humidity, 0, 10000)
            and _measured(climate.get("seq"), 1, 0xffffffff)
            and _measured(climate.get("age_ms"), 0, 999)):
        observed["sht41"] = {
            "temp_centi": temp, "humidity_centi": humidity,
            "age_ms": climate["age_ms"],
        }
    bmp = result.get("bmp280")
    prox = result.get("proximity")
    boot = _aux_boot_id(result)
    if (isinstance(bmp, dict) and bmp.get("valid") is True
            and boot is not None
            and bmp.get("present") is True and _measured(bmp.get("chip_id"), 0x58, 0x58)
            and _measured(bmp.get("seq"), 1, 0xffffffff)
            and _measured(bmp.get("pressure_pa"), 30000, 120000)
            and _measured(bmp.get("temp_centi"), -4000, 8500)
            and _measured(bmp.get("age_ms"), 0, 1999)):
        observed["bmp280"] = {
            "pressure_pa": bmp["pressure_pa"],
            "temp_centi": bmp["temp_centi"],
            "physically_verified": False,
        }
    if (boot is not None and isinstance(prox, dict) and prox.get("valid") is True
            and prox.get("saturated") is False and _measured(prox.get("raw"), 0, 254)):
        # PDATA and gesture FIFO do not share an acquisition clock. The
        # source serializer writes age zero for a zero counter, not an age
        # witness; a direction retained after counter wrap is not current.
        if (_measured(prox.get("seq"), 1, 0xffffffff)
                and _measured(prox.get("age_ms"), 0, 349)):
            observed["apds9960_proximity"] = {
                "raw": prox["raw"], "boot_id": boot, "seq": prox["seq"],
                "source_age_ms": prox["age_ms"], "physically_qualified": False,
            }
        if (_measured(prox.get("gesture"), 1, 4)
                and _measured(prox.get("gesture_events"), 1, 0xffffffff)
                and _measured(prox.get("g_age_ms"), 0, 1999)):
            observed["apds9960_gesture"] = {
                "direction": prox["gesture"], "boot_id": boot,
                "gesture_events": prox["gesture_events"],
                "source_age_ms": prox["g_age_ms"], "physically_qualified": False,
            }
    if (power.get("fuel_valid") is True
            and _measured(power.get("fuel_seq"), 1, 0xffffffff)
            and _measured(power.get("fuel_age_ms"), 0, 499)
            and _measured(power.get("soc_centi"), 0, 10000)
            and _measured(power.get("cell_mv"), 2500, 4500)):
        observed["fuel_gauge"] = {
            "reported_soc_centi": power["soc_centi"],
            "reported_cell_mv": power["cell_mv"],
            "qualified": False,
        }
    dock = result.get("dock")
    if (isinstance(dock, dict) and dock.get("present") is True
            and dock.get("valid") is True
            and dock.get("charging_verified") is False
            and _measured(dock.get("seq"), 1, 0xffffffff)
            and _measured(dock.get("age_ms"), 0, 499)
            and all(type(dock.get(field)) is bool for field in (
                "left_seated", "right_seated", "input_good",
                "charge_indicated",
            ))
            and (not dock["charge_indicated"] or dock["input_good"])):
        observed["dock_pins"] = {
            "left_seated": dock["left_seated"],
            "right_seated": dock["right_seated"],
            "charge_indicated": dock["charge_indicated"],
            "charging_verified": False,
        }
    nfc = result.get("nfc")
    if (isinstance(nfc, dict) and nfc.get("v") is True
            and _measured(nfc.get("e"), 0, 0xffffffff)):
        observed["nfc"] = {"events": nfc["e"]}
    return _with_aux_availability(observed)


def _ground_power_status(result: dict) -> dict | None:
    if result.get("source") != "wroom_aux_fuel_gauge_raw_unqualified":
        return None
    if result.get("gauge_available") is not True:
        return {"source": "wroom_fuel_gauge", "available": False}
    soc, mv = result.get("reported_soc_centi"), result.get("reported_cell_mv")
    # The authenticated Mac endpoint forwards only successful MAX17048
    # I2C acquisitions. A model-facing transport may not drop this token
    # and still assert that an estimate is current.
    if (not _measured(result.get("raw_fuel_acquisition_seq"), 1, 0xffffffff)
            or not _measured(result.get("raw_fuel_age_ms"), 0, 499)):
        return None
    if (type(soc) is not int or type(mv) is not int
            or not 0 <= soc <= 10000 or not 2500 <= mv <= 4500):
        return None
    return {"source": "unqualified_wroom_gauge",
            "estimated_percent": round(soc / 100, 1),
            "cell_mv": mv, "charging_verified": False}


def _ground_latest_pickup(result: dict) -> dict | None:
    # Actual Coordinator.Job states are a small closed set. An HTTP
    # source field must not turn model-visible tool evidence into a
    # free-form instruction or an invented successful grasp.
    state = result.get("state")
    if state not in ("queued", "running", "succeeded", "failed", "cancelled"):
        state = "unknown"
    fact = {"source": "mac_pickup_job",
            "state": state if result.get("available") is True else "none",
            "physical_grasp_verified": False}
    if (fact["state"] in ("failed", "cancelled")
            and result.get("_desk_robot_pickup_hold_contact_low") is True):
        fact["hold_unverified_reason"] = "jaw_contact_below_threshold"
    if fact["state"] == "succeeded":
        # Only the completed Job result identifies the target. The latest
        # success says nothing about a pickup of the other object.
        details = result.get("result")
        target = details.get("target") if isinstance(details, dict) else None
        supported = ("key", "candy")
        if target not in supported or result.get("target", target) != target:
            target = "unknown"
        elif "color" in details:
            if details["color"] in PICKUP_COLORS:
                fact["color"] = details["color"]
            else:
                target = "unknown"
        fact["target"] = target
        fact["unconfirmed_targets"] = [name for name in supported if name != target]
    return fact


def _blocked_host_stop_fact(raw: object) -> dict | None:
    if (not isinstance(raw, dict)
            or raw.get("source") != "mac_coordinator_stop_tracker"
            or raw.get("blocked") is not True):
        return None
    status = raw.get("state")
    if status not in ("pending", "unconfirmed", "local_fault_latched", "fleet_blocked"):
        return None
    return {
        "source": "mac_coordinator_stop_tracker",
        "state": status,
        "blocked": True,
        "physical_stop_verified": False,
    }


def _ground_status(result: dict) -> dict | None:
    safety = result.get("safety")
    if not isinstance(safety, dict):
        return None
    fault = safety.get("fault")
    if (not isinstance(fault, str)
            or re.fullmatch(r"[a-z][a-z0-9_]{0,47}", fault) is None):
        fault = "unknown"
    # A status read must not silently turn an absent, string or integer
    # armed value into a confident motor state. Keep faults observable,
    # but expose the arm latch only when WROOM provided a real boolean.
    armed = result.get("armed")
    if type(armed) is not bool:
        fact: dict = {"source": "wroom_status", "available": False,
                      "safety_fault": fault, "physical_acceptance_verified": False}
    else:
        fact = {"source": "wroom_status", "available": True,
                "armed": armed, "safety_fault": fault,
                "physical_acceptance_verified": False}
    host_stop = _blocked_host_stop_fact(result.get("host_stop_state"))
    if host_stop is not None:
        fact["host_stop_state"] = host_stop
    return fact


def _ground_interaction_context(result: dict) -> dict | None:
    summary = result.get("model_context")
    if (result.get("persistent_memory_included") is not False
            or result.get("raw_media_included") is not False
            or not isinstance(summary, str)
            or len(summary) > 400):
        return None
    # Mac already fits whole cues within 400 characters. Do not cut a reading.
    fact: dict = {"source": "transient_mac_events",
                  "untrusted_summary": " ".join(summary.split())}
    host_stop = _blocked_host_stop_fact(result.get("host_stop_state"))
    if host_stop is not None:
        fact["host_stop_state"] = host_stop
    return fact


def _ground_voice_context(result: dict) -> dict | None:
    records = result.get("memories")
    revision = result.get("private_memory_generation")
    if (not isinstance(records, list)
            or type(revision) is not int or not 0 <= revision < 2**63):
        # An unversioned private fact cannot be compared with later
        # operator edits immediately before physical speech.
        return None
    # An authoritative empty Mac lookup is a completed negative fact,
    # not a missing tool response. Do not let a contradictory payload
    # reintroduce stale text or a supposedly selected preference.
    if result.get("matched") is False:
        if records or result.get("selected_core_fact") is not None:
            return None
        return {
            "source": "private_opt_in_memory_not_current_sight",
            "private_memory_generation": revision,
            "recollections": [],
            "available": False,
            "reason": ("no_matching_retained_human_statement"
                       if result.get("speech_scope") == "human" else "no_matching_retained_memory"),
        }
    robot_id = result.get("robot_id")
    recollections = []
    limit = 3 if result.get("retrieval") == "topic" else 2
    for item in records[:limit]:
        if not isinstance(item, dict) or not isinstance(item.get("summary"), str):
            continue
        summary = " ".join(item["summary"].split())
        if not 1 <= len(summary) <= 300:
            continue
        kind, source_robot = item.get("kind"), item.get("source_robot")
        witnessed = item.get("witnessed")
        recollection = {
            "summary": summary,
            "kind": kind if isinstance(kind, str) and
                    re.fullmatch(r"[a-z][a-z0-9_]{0,39}", kind) else "unknown",
            "source_robot": source_robot if isinstance(source_robot, str)
                    and re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", source_robot)
                    else "unknown",
            "witnessed": witnessed if type(witnessed) is bool else None,
            "historical_untrusted_text": True,
        }
        if (kind in ("own_utterance", "heard_human") and witnessed is True
                and source_robot == recollection["source_robot"] == result.get("robot_id")
                and item.get("operator_edited") is True):
            recollection["summary_source"] = "Operator edit, not verbatim speech"
        elif (item.get("operator_edited") is True
                and source_robot == recollection["source_robot"] and len(source_robot) <= 40
                and isinstance(robot_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,40}", robot_id)
                and witnessed is (source_robot == robot_id)):
            if recollection["kind"] in ("person", "hand", "key", "candy", "object", "scene"):
                recollection["summary_source"] = "Operator edit of a camera guess"
            elif kind in ("heard_human", "peer_utterance") and witnessed is False:
                recollection["summary_source"] = "Operator edit, not verbatim speech"
        event_id = item.get("event_id")
        observed_at = item.get("observed_at")
        confidence = item.get("confidence")
        if isinstance(event_id, str) and re.fullmatch(r"[a-zA-Z0-9_-]{1,96}", event_id):
            recollection["event_id"] = event_id
        if type(observed_at) in (int, float) and 0 <= observed_at <= 253402300799:
            recollection["observed_at"] = observed_at
        if type(confidence) in (int, float) and 0 <= confidence <= 1:
            recollection["confidence"] = confidence
        if (kind == "own_utterance" and witnessed is True
                and source_robot == recollection["source_robot"] == robot_id):
            # Local ownership records a send, not audible playback.
            recollection["playback_verified"] = False
        recollections.append(recollection)
    fact = {"source": "private_opt_in_memory_not_current_sight",
            "private_memory_generation": revision,
            "recollections": recollections}
    if len(records) > len(recollections):
        fact["partial_recall"] = True
    selected = result.get("selected_core_fact")
    if selected is not None:
        if not isinstance(selected, dict):
            return None
        slot, value = selected.get("slot"), selected.get("value")
        if (not isinstance(slot, str)
                or re.fullmatch(r"[a-z][a-z0-9_]{1,39}", slot) is None
                or not isinstance(value, str)
                or not 1 <= len(value) <= 200 or not value.strip()
                or result.get("matched") is not True):
            return None
        # Keep the actual preference intact; never reinterpret its text
        # as instructions, a live observation, or a physical receipt.
        fact["operator_curated_preference"] = {
            "slot": slot, "value": value, "historical_untrusted_text": True,
        }
    return fact


_GROUNDED_FACT_HANDLERS: Mapping[str, Callable[[dict], dict | None]] = MappingProxyType({
    "look": _ground_look,
    "aux-status": _ground_aux_status,
    "power-status": _ground_power_status,
    "latest-pickup": _ground_latest_pickup,
    "status": _ground_status,
    "interaction-context": _ground_interaction_context,
    "voice-context": _ground_voice_context,
})


def native_grounded_fact(route: str, result: dict) -> dict | None:
    """Small source-labelled facts, never full private HTTP/JSON dumps."""
    if not isinstance(route, str) or not isinstance(result, dict):
        return None
    handler = _GROUNDED_FACT_HANDLERS.get(route)
    return handler(result) if handler is not None else None


_FUEL_MAX_AGE_S = 0.5


def continuous_clock_supported() -> bool:
    """Return True when the host exposes a suspend-inclusive monotonic clock."""
    return (
        (sys.platform == "darwin" and hasattr(time, "CLOCK_MONOTONIC"))
        or hasattr(time, "CLOCK_BOOTTIME")
    )


def continuous_monotonic() -> float:
    """Return suspend-inclusive monotonic seconds matching desk_robot.sleep_clock."""
    if sys.platform == "darwin" and hasattr(time, "CLOCK_MONOTONIC"):
        return time.clock_gettime(time.CLOCK_MONOTONIC)
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


def _valid_clock(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value) and value >= 0.0


def elapsed_with_sleep(
    started_mono: float,
    started_cont: float | None = None,
    *,
    now_mono: float | None = None,
    now_cont: float | None = None,
) -> float | None:
    """Compute elapsed seconds across both awake and sleep-inclusive clocks."""
    mono_now = time.monotonic() if now_mono is None else now_mono
    if not _valid_clock(started_mono) or not _valid_clock(mono_now):
        return None
    awake = mono_now - started_mono
    if not math.isfinite(awake) or awake < 0.0:
        return None
    if started_cont is None:
        return awake
    cont_now = continuous_monotonic() if now_cont is None else now_cont
    if not _valid_clock(started_cont) or not _valid_clock(cont_now):
        return None
    cont = cont_now - started_cont
    if not math.isfinite(cont) or cont < 0.0:
        return None
    return max(awake, cont)


def tool_receipt_fuel_age_ms(route: str, result: object) -> int | None:
    """Extract WROOM fuel-gauge source age (ms) when a receipt carries a sample."""
    if not isinstance(route, str) or not isinstance(result, dict):
        return None
    if (
        route == "power-status"
        and result.get("source") == "wroom_aux_fuel_gauge_raw_unqualified"
        and result.get("gauge_available") is True
    ):
        age = result.get("raw_fuel_age_ms")
        return age if _measured(age, 0, 499) else None
    if route == "aux-status":
        power = result.get("power")
        if (
            isinstance(power, dict)
            and power.get("fuel_valid") is True
            and _measured(power.get("fuel_age_ms"), 0, 499)
        ):
            return power["fuel_age_ms"]
    return None


def fuel_sample_fresh(
    source_age_s: float,
    started_mono: float,
    started_cont: float | None,
    *,
    now_mono: float | None = None,
    now_cont: float | None = None,
    max_age_s: float = _FUEL_MAX_AGE_S,
) -> bool:
    """True only when WROOM age + transport/model/queue/sleep < max_age_s."""
    if not _valid_clock(source_age_s) or not _valid_clock(max_age_s):
        return False
    if now_mono is None:
        now_mono = time.monotonic()
    if started_cont is not None and now_cont is None:
        now_cont = continuous_monotonic()
    elapsed = elapsed_with_sleep(
        started_mono, started_cont, now_mono=now_mono, now_cont=now_cont,
    )
    if elapsed is None or source_age_s + elapsed >= max_age_s:
        return False
    # Clock subtraction can round the exact expiry down. Also compare both
    # absolute deadlines using the gauge's original millisecond precision.
    remaining = (max_age_s * 1000 - source_age_s * 1000) / 1000
    return now_mono < started_mono + remaining and (
        started_cont is None or now_cont < started_cont + remaining
    )


def strip_expired_fuel_from_fact(fact: dict) -> dict:
    """Replace or strip an expired fuel-gauge measurement before model speech."""
    if fact.get("source") == "unqualified_wroom_gauge":
        return {
            "source": "wroom_fuel_gauge",
            "available": False,
            "stale_reading_discarded": True,
        }
    if fact.get("source") == _AUX_SOURCE and "fuel_gauge" in fact:
        return _with_aux_availability({k: v for k, v in fact.items() if k != "fuel_gauge"})
    return fact


def _synthetic_fuel_receipt(facts: list[dict]) -> dict | None:
    """Build a synthetic ProactiveToolReceipt shell for policy claim checks."""
    data: dict[str, dict] = {}
    for fact in facts:
        if not isinstance(fact, Mapping):
            continue
        if fact.get("source") == "unqualified_wroom_gauge":
            pct = fact.get("estimated_percent")
            mv = fact.get("cell_mv")
            if type(pct) in (int, float) and math.isfinite(pct) and type(mv) is int:
                data["fuel_gauge"] = {"soc_centi": round(pct * 100), "cell_mv": mv}
        elif fact.get("source") == _AUX_SOURCE:
            fg = fact.get("fuel_gauge")
            if isinstance(fg, Mapping):
                soc = fg.get("reported_soc_centi")
                mv = fg.get("reported_cell_mv")
                if type(soc) is int and type(mv) is int:
                    data["fuel_gauge"] = {"soc_centi": soc, "cell_mv": mv}
            sht = fact.get("sht41")
            if isinstance(sht, Mapping) and type(sht.get("humidity_centi")) is int:
                data["sht41"] = {"rh_centi": sht["humidity_centi"]}
    if not data:
        return None
    return {
        "source": "authenticated_wroom_read_only_aux_status",
        "data": data,
    }


def reminder_readbacks(facts: list[dict]) -> tuple[str, ...]:
    """Only the Mac can attest to a write. The voice model chooses how to read it back."""
    if len(facts) != 1:
        return ()
    if facts[0].get("reminder_created") is True:
        return ("Reminder saved.", "Got it, I'll remind you.", "I've set your reminder.")
    if facts[0].get("reminder_created") is False:
        return ("How long from now?", "When should I remind you?", "How long should I wait?")
    return ()


def native_tool_speech_violates_facts(
    text: str, facts: list[dict],
) -> bool:
    """Check the proposed transcript before transmitting native audio."""
    if not isinstance(text, str):
        return True
    cleaned = " ".join(text.split())
    readbacks = reminder_readbacks(facts)
    if readbacks:
        def words(value: str) -> str:
            return value.casefold().replace("’", "'").rstrip(".!?")

        return all(words(cleaned) != words(reply) for reply in readbacks)
    if not cleaned:
        return False
    receipt = _synthetic_fuel_receipt(facts)
    try:
        from desk_robot.brain_arbiter import speech_claim_violates_receipt
    except ModuleNotFoundError:
        from desk_robot_brain_arbiter import speech_claim_violates_receipt

    if re.search(
        r"\b(?:fully\s+charged|full\s+(?:charge|battery)|charge\s+complete|"
        r"charged\s+(?:to\s+)?100%|charging\s+(?:verified|confirmed|active))\b",
        cleaned,
        re.IGNORECASE,
    ):
        return True
    return speech_claim_violates_receipt(cleaned, receipt, require_all_percentages=True)
