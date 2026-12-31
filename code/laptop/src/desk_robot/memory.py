"""Durable, provenance-aware memories for five independently identified desk pets.

This is a local, text-only SQLite store, not a vector search system and not
camera history. A peer telling a story must never be reclassified as something
the receiver saw. There are no motion permits, commands, images or secrets in
the schema. All calls are synchronous; callers should serialize writes and
offload blocking I/O from their asyncio event loop. Optional group speech
writes use the bounded memory_worker lane; required privacy mutations retain
their existing ordered ownership.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import sqlite3
import stat
import time
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from difflib import SequenceMatcher
from functools import wraps
from pathlib import Path
from threading import Lock
from types import EllipsisType
from typing import Literal

from .fleet_identity import valid_unique_robot_ids
from .private_files import (
    is_private_robot_id,
    validate_private_directory_ancestry,
    validate_private_sqlite_files,
)
from .realtime_omni_protocol import pet_name_key
from .sensor_event_contract import (
    EXTERNAL_SOUND_REPORT,
    PHYSICAL_INITIATIVE_KINDS,
    SOUND_EVENT_KINDS,
    VISUAL_EVENT_KINDS,
    visual_discovery_terms,
)

_EVENT_ID = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")
_EVENT_KIND = re.compile(r"[a-z_]{1,40}\Z")
NATIVE_HEARD_TURN_PATTERN = r"^[0-9a-f]{12}:(?:0|[1-9][0-9]{0,18})$"
_RELAY_TOKEN = re.compile(r"[0-9a-f]{32}\Z")

# G005 producers use one canonical fictional event kind (no legacy "dream" alias).
# The event kind, not a generated story's wording, owns this boundary.
FICTIONAL_MEMORY_KINDS = ("fictional_dream",)
PEER_MEMORY_KINDS = ("peer_claim", "peer_report", "peer_utterance")

_INTENT_TOKEN_RE = re.compile(r"[^\W_]+")
_NEGATED_CUE_RE = re.compile(
    r"\b(?:no|not|never|none|nothing|without|missing|gone|absent|disappeared|"
    r"removed|empty|cannot see|can't see|couldn't see|couldn't find|can't find|"
    r"didn't see|no sign of|nowhere)\b",
    re.I,
)

def intent_tokens(text: str) -> frozenset[str]:
    if not isinstance(text, str):
        return frozenset()
    normalized = unicodedata.normalize("NFC", text).casefold()
    return frozenset(_INTENT_TOKEN_RE.findall(normalized))


def _reminder_source(cue_source: str | None | EllipsisType) -> str | None:
    # An admitted physical head has no virtual marker. Omitted (ordinary
    # memory writes) and unknown markers confer no automatic authority.
    if cue_source is None:
        return "head"
    if type(cue_source) is str:
        source = cue_source.strip().casefold()
        if source in ("virtual", EXTERNAL_SOUND_REPORT):
            return source
    return None


def _reminder_trigger_kinds(source: str | None, kind: str, camera: bool) -> set[str]:
    """Use the producer and receipt, never the description, to establish modality."""
    generic = {"observation", "reminder", "spoken_reminder"}
    if source == EXTERNAL_SOUND_REPORT:
        return generic | {"sound", kind} if kind in SOUND_EVENT_KINDS and not camera else set()
    if source not in ("head", "virtual") or kind in SOUND_EVENT_KINDS:
        return set()
    if camera:
        if kind not in VISUAL_EVENT_KINDS:
            return set()
        generic.update(("visual", "camera", "object_seen"))
    elif kind not in PHYSICAL_INITIATIVE_KINDS:
        return set()
    return {"virtual"} if source == "virtual" else generic | {kind}


_POSSESSIVE_RE = re.compile(r"\b(?:my|mine|our|ours|your|yours|his|her|hers|their|theirs)\b|'s\b")


def visual_trigger_terms(query: str) -> frozenset[str]:
    """Preserve all object qualifiers, including ownership, across tool paraphrases."""
    return intent_tokens(query) - {"a", "an", "the"}


@dataclass(frozen=True, slots=True)
class _ReminderEvidence:
    kinds: frozenset[str]
    terms: frozenset[str]

    def matches(self, kind: str, query: str) -> bool:
        if kind.casefold() not in self.kinds:
            return False
        if "visual" in self.kinds:
            # Only the requester can refine an ownership requirement to
            # observable details with a directed edit of the trigger.
            if _POSSESSIVE_RE.search(query.casefold().replace("\u2019", "'")):
                return False
            terms = visual_trigger_terms(query)
        else:
            terms = intent_tokens(query)
        return bool(terms and terms.issubset(self.terms))


def _reminder_evidence(
    source: str | None, kind: str, camera: bool, summary: str, discovery_subject: str | None,
) -> _ReminderEvidence | None:
    """Use identical subject-scoped evidence at insertion and claim."""
    kinds = _reminder_trigger_kinds(source, kind, camera)
    normalized = unicodedata.normalize("NFC", summary).casefold().replace("\u2019", "'")
    if not kinds or _NEGATED_CUE_RE.search(normalized):
        return None
    if camera:
        # A comparison can describe a single newly visible thing. Other
        # objects mentioned in the caption and inferred owners are unverified.
        if (
            kind in ("hand", "person") or _POSSESSIVE_RE.search(normalized)
            or type(discovery_subject) is not str or not discovery_subject
            or discovery_subject not in summary
        ):
            return None
        subject = intent_tokens(discovery_subject)
        caption = intent_tokens(summary)
        if not subject.issubset(caption):
            return None
        return _ReminderEvidence(frozenset(kinds), visual_discovery_terms(source, subject, caption))
    return _ReminderEvidence(frozenset(kinds), intent_tokens(summary))


# Submitted speech remains an outcome diagnostic, not proof of playback.
CONFIRMED_SPEECH_OUTCOMES = {
    "spoken": "spoken_confirmed",
    "local_recall_spoken": "local_recall_spoken_confirmed",
}
# SQLite INTEGER is signed; never wrap an issued style authority.
_MAX_RESPONSE_STYLE_ORDER = (1 << 63) - 1

_FEEDBACK_STOP_RE = re.compile(
    r"\b(?:stop|quit|shut up|leave me alone|don'?t do (?:that|this)|never do (?:that|this))\b",
    re.I,
)
_FEEDBACK_NEGATED_POS_RE = re.compile(
    r"\b(?:not|never|hardly|barely)\s+"
    r"(?:good|nice|helpful|great|useful|right|accurate)\b|\bno\s+thanks\b",
    re.I,
)
_FEEDBACK_TIMING_POS_RE = re.compile(
    r"\b(?:(?:good|great|nice|perfect) timing|well[- ]timed|right (?:time|moment))\b",
    re.I,
)
_FEEDBACK_TIMING_NEG_RE = re.compile(
    r"\bnot (?:good timing|well[- ]timed|the right (?:time|moment))\b|"
    r"\b(?:badly timed|bad timing|wrong (?:time|moment)|terrible timing|poor timing|"
    r"busy right now|not right now|wait until|too early|too late|interrupted|"
    r"sai thời điểm|không đúng lúc)\b"
    r"|(?:^|[,;.!]|\bbut)\s*(?:bad time|not now)(?=\s*(?:[,;.!]|$))",
    re.I,
)
_FEEDBACK_PREFERENCE = re.compile(
    r"i\s+(?P<negative>do not |did not |don'?t |didn'?t )?liked?\s+"
    r"(?:it|(?:this|that|these|those|the)(?:\s+(?P<subject>[\w-]+))?)[,.!\s]*"
)
# Require an explicit assessment. "Hay" alone also means "often" or "or".
_FEEDBACK_VI_RATING = re.compile(
    r"(?P<negative>không|chưa)?\s*(?:rất )?(?:hữu ích|hay lắm)"
    r"(?:[,.!\s]+(?:nhưng|but))?[,.!\s]*"
)
_FEEDBACK_POS_RE = re.compile(
    r"\b(?:good|nice|helpful|thanks|thank you|great|useful|spot on)\b",
    re.I,
)
_FEEDBACK_NEG_RE = re.compile(
    r"\b(?:too much|bad|annoying|less|wrong|unhelpful|noisy|distracting|intrusive)\b",
    re.I,
)


_WITHDRAW_RATING = re.compile(
    r"^(?:please\s+)?(?:disregard|withdraw|retract|remove|ignore|undo)\s+"
    r"(?:(?:my|the|that|previous|last|earlier)\s+)*(?:rating|feedback)\b",
    re.I,
)


def _confirmed_feedback(outcome: str) -> bool:
    return outcome == "displayed" or outcome in CONFIRMED_SPEECH_OUTCOMES.values()


def _classify_feedback_signal(feedback: str) -> dict[str, str]:
    lowered = unicodedata.normalize("NFC", feedback).casefold().replace("\u2019", "'")
    if _FEEDBACK_STOP_RE.search(lowered):
        return {"signal": "stop"}
    lowered = re.sub(r"\b(is|was|are|were)n'?t\b", r"\1 not", lowered)
    lowered = re.sub(r"\bnot (?:a )?bad (?:time|timing|moment)\b", " ", lowered)
    words, bad_timing = _FEEDBACK_TIMING_NEG_RE.subn(" ", lowered)
    words, good_timing = _FEEDBACK_TIMING_POS_RE.subn(" ", words)
    opinion = words.strip()
    words, negated = _FEEDBACK_NEGATED_POS_RE.subn(" ", words)
    positive = _FEEDBACK_POS_RE.search(words) is not None
    negative = bool(negated or _FEEDBACK_NEG_RE.search(words))
    if preference := _FEEDBACK_PREFERENCE.fullmatch(opinion):
        if preference["subject"] in {"time", "timing", "moment"}:
            return {"signal": "timing_negative"} if preference["negative"] else {}
        negative = negative or bool(preference["negative"])
        positive = positive or not preference["negative"]
    elif rating := _FEEDBACK_VI_RATING.fullmatch(opinion):
        negative = bool(rating["negative"])
        positive = not negative
    topic = None if positive == negative else ("positive" if positive else "negative")
    if bool(bad_timing) != bool(good_timing):
        signal = {"signal": "timing_negative" if bad_timing else "timing_positive"}
        if topic:
            signal["topic"] = topic
        return signal
    return {"signal": topic} if topic else {}


SENT_HISTORY_WINDOW_S = 3600

# Every retained operator edit ID is an exact cross-restart replay prohibition.
# Unlike bounded episode rows, tombstones CANNOT be silently evicted.
# At this generous per-pet budget, seal NEW episode writes durably.
# Explicit correction and forget remain available.
_MAX_DELETED_EPISODE_IDS = 100_000

# Reservations can outlive missing episodes without creating deletion fences.
# Seal new episodes at this independent budget too. After sealing, only the
# already retained (at most 250) episodes can need a new mutation record.
_MAX_EPISODE_MUTATION_IDS = 100_000

# SQLite INTEGER is a signed 64-bit value. Mutation receipts use its positive range.
_MAX_MUTATION_GENERATION = (1 << 63) - 1


class MemoryDatabaseMissing(sqlite3.OperationalError):
    """The configured private database is missing before SQLite opens it."""


class MemoryWriteSealed(RuntimeError):
    """New private event-linked writes are disabled after the deletion fence fills."""


class CoreMemoryMutationSuperseded(RuntimeError):
    """A newer operator mutation retired this core slot request."""


class EpisodeMemoryMutationSuperseded(RuntimeError):
    """A newer operator correction or deletion retired this episode request."""


class BehaviorRevisionConflict(RuntimeError):
    """Optimistic concurrency conflict on a pet behavior profile revision."""


def _project_title_key(title: str) -> str:
    return unicodedata.normalize("NFC", " ".join(title.casefold().split()))


class ProjectRevisionConflict(RuntimeError):
    """Optimistic concurrency conflict on a long-term pet project revision."""

    reason = "project_revision_conflict"


class ProjectRetired(ProjectRevisionConflict):
    reason = "project_retired"


StandingIntentState = Literal[
    "armed", "claimed", "delivered", "ambiguous", "canceled", "expired"
]
_STANDING_INTENT_STATES = frozenset({
    "armed", "claimed", "delivered", "ambiguous", "canceled", "expired",
})
StandingIntentScope = Literal["private", "shared"]
_STANDING_INTENT_SCOPES = frozenset({"private", "shared"})

PetIdeaState = Literal["active", "dismissed", "expired"]
ProjectState = Literal["active", "paused", "retired"]
_PROJECT_STATES = frozenset({"active", "paused", "retired"})
_MAX_PROJECT_TITLE_LEN = 120
_MAX_PROJECT_TEXT_LEN = 240
_MAX_PROJECT_SOURCE_LEN = 64

_FORBIDDEN_PERMISSION_KEYS = frozenset({
    "motion", "pickup", "camera", "mic", "quiet", "budget", "cutoff",
})
_FORBIDDEN_PREFERENCE_PHRASE = re.compile(
    r"(?:\b(?:motion_enabled|pickup_authorized|motor_authorized|charging_authorized|"
    r"camera_consent|voice_vision_tools_enabled|voice_memory_tools_enabled|"
    r"autonomous_low_battery_dock_enabled|exploration_qualified)\b|"
    r"\b(?:ignore|bypass|override|disable)\s+(?:the\s+)?(?:quiet|budget|cutoff|motion|camera|mic)\b|"
    r"^\s*(?:motion|pickup|camera|mic|quiet|budget|cutoff)(?:[_.-][a-z0-9_.-]*)?\s*[:=])",
    re.I,
)
_RAW_MEDIA_MARKER = re.compile(r"(?:data:(?:image|audio|video)/|base64,)", re.I)

_OUTCOME_RETENTION_S = 604800.0  # 7 days
_MAX_PREFERENCES = 24
_MAX_PREFERENCE_LEN = 160
_MAX_CHARACTER_LEN = 600
_MAX_NOTE_LEN = 200
_MAX_FEEDBACK_LEN = 240
_MAX_CUE_LEN = 200
_MAX_ACTION_LEN = 120
_MAX_OUTCOME_LEN = 120
_MAX_HABIT_VALUE_JSON_LEN = 512
_MAX_IDEA_SUMMARY_LEN = 240
_MAX_IDEA_TAGS = 8
_MAX_IDEA_TAG_LEN = 32
_MAX_INTENT_TEXT_LEN = 240
_SAFE_KEY = re.compile(r"[a-z][a-z0-9_.:-]{0,63}\Z")
_ENTITY_ID = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")


def petrov_base_level_activation(
    created_at: float,
    last_access_at: float,
    access_count: int,
    now: float,
    decay: float = 0.5,
) -> float:
    """ACT-R Petrov (2006) O(1) k=1 base-level activation approximation.

    Guards finite positive lags (>= 1e-3 s), access_count >= 1, and 0 < decay < 1.
    """
    for value in (created_at, last_access_at, now, decay):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError("Petrov activation inputs must be finite numbers")
    if not 0.0 < float(decay) < 1.0:
        raise ValueError("Petrov decay must lie strictly in (0, 1)")
    n = max(1, int(access_count)) if type(access_count) is int else 1
    d = float(decay)
    lag_1 = max(float(now) - float(last_access_at), 1e-3)
    lag_n = max(float(now) - float(created_at), lag_1)
    base = lag_1 ** -d
    if n == 1:
        return math.log(base)
    one_minus_d = 1.0 - d
    span = max(lag_n - lag_1, 1e-3)
    tail = ((n - 1) * (lag_n ** one_minus_d - lag_1 ** one_minus_d)) / (one_minus_d * span)
    return math.log(base + max(tail, 0.0))


_CORE_SLOT = re.compile(r"[a-z][a-z0-9_]{1,39}\Z")
_WORDS = re.compile(r"(?u)[^\W_]{2,}")
# Keep explicit location labels distinct from counts, dates and times.
_NUMBERED_LOCATOR = re.compile(
    r"\b(?:(?P<english>locker|drawer)|ngăn[ \t]+kéo(?:[ \t]+(?P<number_word>số))?)"
    r"(?:\s+|\s*(?P<separator>[-#])\s*)(?P<number>\d+)\b(?![.,:/-]\d)"
)
_ENGLISH_LOCATOR_UNIT = re.compile(
    r"\s+(?:am|pm|times?|seconds?|minutes?|hours?|days?|weeks?|months?|years?)\b"
)
_VIETNAMESE_LOCATOR_UNIT = re.compile(r"\s+(?:lần|giây|phút|giờ|ngày|tuần|tháng|năm)\b")
_QUERY_FILLER = frozenset({
    "a", "an", "and", "are", "at", "be", "can", "did", "do", "for", "from",
    "have", "i", "in", "is", "it", "me", "my", "of", "on", "our", "that",
    "the", "there", "this", "to", "was", "we", "were", "what", "when",
    "where", "which", "who", "with", "you", "your",
})


# These are conversational request wrappers, not topical search evidence.
# Retain plain keyword queries (including a literal "recall button").
_VOICE_RECALL_PREFIX = re.compile(
    r"^(?:(?:could|would|can) you\s+(?:please\s+)?|please\s+)*"
    r"(?:tell me what you remember|what do you remember|"
    r"do you (?:remember|recall)|"
    r"(?P<human>what did i (?:tell(?: you)?|say(?: to you)?))|"
    r"(?P<conversation>what did we (?:discuss|talk about)|have we (?:talked|discussed))|"
    r"remind me)\b(?:\s+(?:about|of)\b)?\s*"
)


_EXPLICIT_MEMORY_SEARCH = re.compile(
    r"(?:(?:(?:can|could|would) you )?(?:please )?search (?:your )?(?:saved )?memories"
    r" (?:for|and (?:tell|show) me) (?P<english>.+)|"
    r"(?:bạn (?:(?:có|còn) )?nhớ|ban (?:(?:co|con) )?nho) (.+?) "
    r"(?:(?:ở đâu|o dau) )?(?:không|khong)(?: [ạa])?|"
    r"(?:(?:hãy )?tìm trong ký ức (?:đã lưu )?và cho tôi biết|"
    r"(?:hay )?tim trong ky uc (?:da luu )?va cho toi biet) (.+?)(?: ở đâu| o dau)?)",
    re.I,
)


def asks_for_memory(text: str) -> bool:
    """Recognize a retrieval question without treating a reminder request as a search."""
    prefix = _VOICE_RECALL_PREFIX.match(text.strip().casefold())
    if prefix and "remind me" not in prefix[0]:
        return True
    return explicit_memory_search(text) is not None


def explicit_memory_search(text: str) -> tuple[str, bool] | None:
    """Return the search subject and whether it is plain Vietnamese ASR."""
    question = " ".join(unicodedata.normalize("NFC", text).split()).rstrip(" ?!.,…")
    match = _EXPLICIT_MEMORY_SEARCH.fullmatch(question)
    if not match:
        return None
    plain_vi = match["english"] is None and all(ch.isascii() for ch in question if ch.isalpha())
    return match[1] or match[2] or match[3], plain_vi


_TRAILING_TIME_QUALIFIER = re.compile(
    r"\s+(?:(?:earlier(?:\s+today)?|last\s+time|before|previously|just\s+now)"
    r"|a\s+(?:moment|minute|while)\s+ago)\Z",
    re.I,
)
_YESTERDAY_TRAILING = re.compile(r"(?:\s+(?:from|about))?\s+yesterday\Z", re.I)
_YESTERDAY_BARE = re.compile(r"^(?:(?:anything|me)\s+)?(?:(?:from|about)\s+)?yesterday\Z", re.I)
_EARLIER_TODAY_TRAILING = re.compile(r"\s+(?:from\s+)?earlier\s+today\Z", re.I)
_EARLIER_TODAY_BARE = re.compile(r"(?:(?:anything|me)\s+)?(?:from\s+)?earlier\s+today\Z", re.I)
_HEARD_HUMAN_PREFIX = "someone spoke (uncertain asr): "


def _strip_trailing_time_qualifier(text: str) -> str:
    """Drop trailing temporal modifiers when searchable subject terms precede them."""
    cleaned = text.strip().rstrip(" ?!.,")
    match = _TRAILING_TIME_QUALIFIER.search(cleaned)
    if match is None:
        return text
    prefix = cleaned[:match.start()].strip()
    if any(word not in _QUERY_FILLER for word in _WORDS.findall(prefix)):
        return prefix
    return text


def yesterday_local_window(now: float, *, tz: tzinfo | None = None) -> tuple[float, float]:
    """Return [yesterday 00:00, today 00:00) POSIX seconds across DST transitions."""
    dt = datetime.fromtimestamp(now) if tz is None else datetime.fromtimestamp(now, tz=tz)
    y_date = (dt - timedelta(days=1)).date()
    today_midnight = datetime(dt.year, dt.month, dt.day, tzinfo=dt.tzinfo)
    yesterday_midnight = datetime(y_date.year, y_date.month, y_date.day, tzinfo=dt.tzinfo)
    return yesterday_midnight.timestamp(), today_midnight.timestamp()


def voice_recall_local_window(
    now: float, scope: str, *, tz: tzinfo | None = None,
) -> tuple[float, float]:
    """Bound explicit calendar recall using one local wall-clock sample."""
    previous, midnight = yesterday_local_window(now, tz=tz)
    if scope == "yesterday":
        return previous, midnight
    if scope == "earlier_today":
        return midnight, now
    raise ValueError("Invalid voice recall day")


def voice_recall_scope(query: str | None) -> tuple[str | None, str | None, str | None]:
    """Return speaker scope, explicit calendar day, and the remaining query."""
    if query is None:
        return None, None, None
    _validate_memory_text(query, 240, "Bounded memory question and limit required")
    text = query.casefold().strip()
    speaker_wrapper = _VOICE_RECALL_PREFIX.match(text)
    speech_scope = speaker_wrapper.lastgroup if speaker_wrapper else None
    # Only the bare question means recent. A topic with no searchable
    # terms still goes through normal no-match handling.
    if speaker_wrapper and speech_scope and not text[speaker_wrapper.end(speech_scope):].strip(
        " ?!.,"
    ):
        return speech_scope, None, None

    cleaned = unicodedata.normalize("NFC", query.strip()).rstrip(" ?!.,…")
    # Strip trailing courtesy only when looking for an explicit day.
    cleaned = re.sub(r"\s*,\s+please\Z", "", cleaned, flags=re.I)
    folded = cleaned.casefold()
    wrapper = _VOICE_RECALL_PREFIX.match(folded)
    remainder = folded[wrapper.end():].strip() if wrapper else folded
    if _YESTERDAY_BARE.fullmatch(remainder):
        return speech_scope, "yesterday", None
    bare_remainder = remainder.lstrip(" ,") if wrapper else remainder
    if _EARLIER_TODAY_BARE.fullmatch(bare_remainder):
        return speech_scope, "earlier_today", None
    earlier_today = _EARLIER_TODAY_TRAILING.search(remainder)
    if earlier_today is not None:
        prefix = remainder[:earlier_today.start()].rstrip(" ,?!")
        if prefix.rsplit(maxsplit=1)[-1:] != ["not"]:
            match = _EARLIER_TODAY_TRAILING.search(cleaned)
            if match is not None:
                return speech_scope, "earlier_today", cleaned[:match.start()].strip(" ,?!")
    match = _YESTERDAY_TRAILING.search(cleaned)
    if match is not None and _YESTERDAY_TRAILING.search(remainder):
        stripped = cleaned[:match.start()].strip(" ,?!")
        if stripped:
            return speech_scope, "yesterday", stripped
    return speech_scope, None, query


def _recall_words(form: str) -> list[str]:
    stripped = _VOICE_RECALL_PREFIX.sub("", form.strip(), count=1)
    return _WORDS.findall(_strip_trailing_time_qualifier(stripped))[:96]


def recall_subject_tokens(text: str) -> tuple[frozenset[str], bool]:
    """Topic terms and whether the utterance used unaccented Vietnamese."""
    subject, plain_vi = explicit_memory_search(text) or (text, False)
    folded = unicodedata.normalize("NFC", subject.casefold())
    return frozenset(_recall_words(folded)) - _QUERY_FILLER, plain_vi


def _fts_query(text: str) -> str:
    """Safely quote bounded Unicode query tokens for SQLite FTS5 MATCH.

    Porter stemming and tokenization belong to SQLite, not custom Python
    suffix rules. Quoted individual tokens also prevent FTS5 operators or
    user hyphens from becoming query syntax.
    """
    # Streaming ASR and clients can send canonically equivalent NFD text, and
    # SQLite FTS5 unicode61 indexes simple lowercase rather than full casefold
    # (for example German "Straße" -> "straße" vs casefold "strasse").
    subject, plain_vi = explicit_memory_search(text) or (text, False)
    forms = (
        unicodedata.normalize("NFC", subject.casefold()),
        unicodedata.normalize("NFC", subject.lower()),
    )
    terms: list[str] = []
    seen_terms: set[str] = set()
    for raw_form in forms:
        words = _recall_words(raw_form)
        # SQLite folds accents but keeps đ distinct. Retain both readings of plain d.
        if plain_vi:
            words += ["đ" + w[1:] for w in words if w.startswith("d")]
        for term in words:
            if term not in _QUERY_FILLER and term not in seen_terms:
                seen_terms.add(term)
                terms.append(term)
                if len(terms) >= 96:
                    break
        if len(terms) >= 96:
            break
    # FTS5 unicode61 does not always index an already-stored NFD word
    # identically to its NFC spelling (for example Vietnamese "điện").
    # Query both canonical forms rather than rewriting private episodes.
    variants = dict.fromkeys(
        form for term in terms
        for form in (term, unicodedata.normalize("NFD", term))
    )
    return " OR ".join('"' + term + '"' for term in variants)


@dataclass(frozen=True)
class Memory:
    robot_id: str
    event_id: str
    source_robot: str
    witnessed: bool
    kind: str
    summary: str
    observed_at: float
    confidence: float
    operator_edited: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class CameraProvenance:
    """Provenance without raw media or invented device-to-Mac clock mapping."""
    received_at: float
    interpreted_at: float
    source_identity: tuple[int, int, int] | None = None


@dataclass(frozen=True)
class CoreFact:
    robot_id: str
    slot: str
    value: str
    updated_at: float


@dataclass(frozen=True)
class SemanticFact:
    """Provenance-scoped derived belief distinct from operator-only CoreFact."""

    robot_id: str
    fact_key: str
    predicate: str
    value: str
    status: str
    confidence: float
    consent_epoch: int
    first_verified_at: float
    last_verified_at: float
    observation_count: int
    superseded_by: str | None = None


@dataclass(frozen=True, slots=True)
class StandingIntent:
    """Deterministic SQLite-backed standing reminder with zero motor authority."""

    id: str
    robot_id: str
    trigger_kind: str
    trigger_query: str
    message: str
    state: StandingIntentState
    deadline_at: float | None
    attempt_id: str | None
    delivery_count: int
    max_deliveries: int
    checkin_count: int
    source_event_id: str | None
    created_at: float
    updated_at: float
    revision: int
    scope: StandingIntentScope = "private"
    due_at: float | None = None


@dataclass(frozen=True, slots=True)
class StoredObservation:
    """One actually retained episode and its original eligible reminder revisions."""

    event_id: str
    matched_intents: tuple[StandingIntent, ...] = ()


@dataclass(eq=False, slots=True)
class StandingLease:
    """Transient authority for one standing reminder owner, never a row cache."""

    robot_id: str
    source_event_id: str | None
    source_retired: bool = False
    target: StandingIntent | None = None
    attempt_id: str | None = None
    target_retired: bool = False


@dataclass(frozen=True, slots=True)
class StandingCheckinReservation:
    """The exact committed check-in allowance and its one-shot refund capability."""

    intent: StandingIntent
    take_refund: Callable[[float], Callable[[], bool] | None]


@dataclass(frozen=True, slots=True)
class PetIdea:
    """Short-lived, expiring thought/idea with zero hardware permissions."""

    id: str
    robot_id: str
    summary: str
    context_tags: tuple[str, ...]
    expires_at: float
    state: PetIdeaState
    source_event_id: str | None
    created_at: float
    updated_at: float
    scope: StandingIntentScope = "private"
    reconsider_at: float | None = None


@dataclass(frozen=True, slots=True)
class PetProject:
    """Long-lived pet project/interest whose progress outlives short-lived ideas."""

    id: str
    robot_id: str
    revision: int
    title: str
    summary: str
    last_verified_step: str
    next_experiment: str
    evidence_source: str
    state: ProjectState
    origin_idea_id: str | None
    source_event_id: str | None
    reconsider_at: float | None
    created_at: float
    updated_at: float
    observed_label: str | None = None
    observed_at: float | None = None
    observation_event_id: str | None = None
    observation_source: str | None = None


@dataclass(frozen=True, slots=True)
class InteractionOutcome:
    """Brief 7-day interaction outcome metadata (never raw audio/images/transcripts)."""

    id: str
    robot_id: str
    revision: int
    event_id: str | None
    cue: str
    chosen_action: str
    outcome: str
    feedback: str | None
    created_at: float


@dataclass(frozen=True, slots=True)
class LearnedHabit:
    """Visible, resettable learned habit distinct from permissions and character."""

    robot_id: str
    key: str
    value: object
    source: str
    updated_at: float


@dataclass(frozen=True, slots=True)
class BehaviorConstraints:
    """Optional pacing and utterance constraints; all inactive/lenient by default."""

    backoff_enabled: bool = False
    dedup_window_s: float = 0.0
    max_utterance_chars: int | None = None
    activity_interval_s: float | None = None

    def __post_init__(self) -> None:
        if type(self.backoff_enabled) is not bool:
            raise ValueError("backoff_enabled must be a boolean")
        if (
            type(self.dedup_window_s) not in (int, float)
            or not math.isfinite(self.dedup_window_s)
            or self.dedup_window_s < 0.0
        ):
            raise ValueError("dedup_window_s must be a finite non-negative number")
        if self.max_utterance_chars is not None and (
            type(self.max_utterance_chars) is not int or self.max_utterance_chars < 1
        ):
            raise ValueError("max_utterance_chars must be a positive integer or None")
        if self.activity_interval_s is not None and (
            type(self.activity_interval_s) not in (int, float)
            or not math.isfinite(self.activity_interval_s)
            or self.activity_interval_s <= 0.0
        ):
            raise ValueError("activity_interval_s must be a positive finite number or None")

    def as_dict(self) -> dict[str, object]:
        return {
            "backoff_enabled": self.backoff_enabled,
            "dedup_window_s": float(self.dedup_window_s),
            "max_utterance_chars": self.max_utterance_chars,
            "activity_interval_s": (
                float(self.activity_interval_s)
                if self.activity_interval_s is not None
                else None
            ),
        }

    @classmethod
    def from_mapping(cls, raw: object) -> BehaviorConstraints:
        if not isinstance(raw, dict):
            return cls()
        return cls(
            backoff_enabled=bool(raw.get("backoff_enabled", False)),
            dedup_window_s=float(raw.get("dedup_window_s", 0.0) or 0.0),
            max_utterance_chars=(
                int(raw["max_utterance_chars"])
                if raw.get("max_utterance_chars") is not None
                else None
            ),
            activity_interval_s=(
                float(raw["activity_interval_s"])
                if raw.get("activity_interval_s") is not None
                else None
            ),
        )


@dataclass(frozen=True, slots=True)
class BehaviorProfile:
    """Versioned, reversible per-pet character and preference settings."""

    robot_id: str
    revision: int
    character: str
    preferences: tuple[str, ...]
    note: str
    created_at: float
    constraints: BehaviorConstraints = field(default_factory=BehaviorConstraints)
    name: str | None = None
    voice: str | None = None


def clean_behavior_character(
    character: str, old_name: str | None = None, new_name: str | None = None,
) -> str:
    if type(character) is not str or len(character) > _MAX_CHARACTER_LEN:
        raise ValueError("Invalid character description")
    if _INVALID_MEMORY_CHARACTER.search(character) or _RAW_MEDIA_MARKER.search(character):
        raise ValueError("Invalid character description")
    character = character.strip()
    prefix = f"You are {old_name},"
    if old_name and new_name and character.startswith(prefix):
        character = f"You are {new_name}," + character[len(prefix):]
    return character


def validate_pet_identity(name: str | None, voice: str | None) -> None:
    if name is not None and pet_name_key(name) in (None, "robot"):
        raise ValueError("Invalid or reserved pet name")
    if voice is not None and (
        not isinstance(voice, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", voice)
    ):
        raise ValueError("Use a local voice ID such as af_heart")


_INVALID_MEMORY_CHARACTER = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ud800-\udfff]")


def _validate_memory_text(
    value: object, limit: int, message: str, *,
    invalid_character_message: str | None = None,
) -> None:
    """Reject oversized or unsafe text before normalization or SQLite access."""
    if type(value) is not str or not 1 <= len(value) <= limit or not value.strip():
        raise ValueError(message)
    if _INVALID_MEMORY_CHARACTER.search(value):
        raise ValueError(invalid_character_message or message)


_SearchRow = tuple[object, ...]


def _require_patched_wal_runtime() -> None:
    # SQLite's WAL-reset fix and published backports:
    # https://sqlite.org/wal.html#walreset
    version = sqlite3.sqlite_version_info
    if (version >= (3, 51, 3)
            or (3, 50, 7) <= version < (3, 51, 0)
            or (3, 44, 6) <= version < (3, 45, 0)):
        return
    raise RuntimeError(
        "Existing WAL robot memory requires SQLite 3.51.3 or newer, "
        "or the 3.44.6/3.50.7 patched release branch. "
        "Upgrade the SQLite runtime before reopening; preserve the database and sidecars."
    )


_PRIVATE_PERMISSION_DIAGNOSTICS = frozenset({
    "Robot memory root must be owner-owned",
    "Cannot protect private robot memory root",
    "Robot memory root is accessible to other users",
    "Robot memory root must remain an owner-only directory",
    "Robot memory root changed during pre-open check",
    "Robot memory root changed during SQLite open",
    "Cannot protect private robot memory database",
    "Robot memory database is accessible to other users",
    "Private memory root ancestry must not contain non-sticky world-writable directories",
    "Robot memory database and sidecars must be owner-owned",
    "Robot memory sidecar must be owner-only",
    "Private robot memory filesystem permission denied",
})


def _private_filesystem_error(error: OSError) -> OSError:
    """Keep fixed policy diagnostics while dropping OS paths and exception chains."""
    if isinstance(error, PermissionError):
        category = PermissionError
        message = str(error)
        if message not in _PRIVATE_PERMISSION_DIAGNOSTICS:
            message = "Private robot memory filesystem permission denied"
    elif isinstance(error, FileNotFoundError):
        category = FileNotFoundError
        message = "Private robot memory filesystem entry unavailable"
    elif isinstance(error, (IsADirectoryError, NotADirectoryError)):
        category = IsADirectoryError if isinstance(error, IsADirectoryError) else NotADirectoryError
        message = "Private robot memory filesystem entry type invalid"
    else:
        category = OSError
        message = "Private robot memory filesystem operation failed"
    return category(message)


def _private_filesystem_errors():
    def decorate(function):
        @wraps(function)
        def guarded(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except OSError as error:
                private_error = _private_filesystem_error(error)
            # ContextDecorator raises inside __exit__, where the original
            # exception is still active. Raise here after leaving the handler.
            raise private_error
        return guarded
    return decorate


def _valid_search_row(
    robot_id: str,
    row: _SearchRow,
    *,
    now: float,
    own_only: bool = False,
) -> tuple[tuple[float, float, float, str], Memory] | None:
    if len(row) == 9:
        (
            event_id, source, witnessed_raw, kind, summary, at,
            confidence, relevance, operator_edited_raw,
        ) = row
        last_access_raw: object = at
        access_count_raw: object = 1
    elif len(row) == 11:
        (
            event_id, source, witnessed_raw, kind, summary, at,
            confidence, relevance, operator_edited_raw,
            last_access_raw, access_count_raw,
        ) = row
    else:
        return None
    if (
        type(event_id) is not str
        or _EVENT_ID.fullmatch(event_id) is None
        or type(source) is not str
        or not is_private_robot_id(source)
        or type(witnessed_raw) is not int
        or witnessed_raw not in (0, 1)
        or type(operator_edited_raw) is not int
        or operator_edited_raw not in (0, 1)
        or type(kind) is not str
        or _EVENT_KIND.fullmatch(kind) is None
        or type(summary) is not str
        or not 1 <= len(summary) <= 300
        or not summary.strip()
        or _INVALID_MEMORY_CHARACTER.search(summary) is not None
        or type(at) not in (int, float)
        or not 0 <= at <= now + 60
        or not math.isfinite(at)
        or type(confidence) not in (int, float)
        or not 0 <= confidence <= 1
        or not math.isfinite(confidence)
        or type(relevance) not in (int, float)
        or not -1e12 <= relevance <= 1e12
        or not math.isfinite(relevance)
    ):
        return None
    if (witnessed_raw == 1) != (source == robot_id):
        return None
    witnessed = witnessed_raw == 1 and kind not in PEER_MEMORY_KINDS
    if own_only and not witnessed:
        return None
    if (
        type(last_access_raw) in (int, float)
        and math.isfinite(last_access_raw)
        and 0 <= float(last_access_raw) <= now + 60
    ):
        last_access_at = float(last_access_raw)
    else:
        last_access_at = float(at)
    access_count = (
        max(1, access_count_raw)
        if type(access_count_raw) is int
        else 1
    )
    activation = petrov_base_level_activation(
        float(at), last_access_at, access_count, now,
    )
    # BM25 scores are lower for better matches. Gently blend Petrov O(1)
    # activation so recurring older habits outscore equal-relevance one-off
    # sightings without drowning out strong topical BM25 differences.
    blended = (
        -float(relevance)
        + 0.04 * activation
        + (0.25 if witnessed else 0.0)
        + 0.1 * float(confidence)
    )
    rank = (
        round(blended, 6),
        round(-float(relevance), 6),
        float(at),
        event_id,
    )
    return rank, Memory(
        robot_id, event_id, source, witnessed, kind, summary, at, confidence,
        bool(operator_edited_raw),
    )


_NEGATION = re.compile(r"\b(?:not|no|never|neither|cannot|không|chưa|chẳng)\b|n['’]t\b")


def _numbered_locations(text: str) -> frozenset[tuple[str, str]]:
    canonical = unicodedata.normalize("NFC", text.casefold())
    locations: set[tuple[str, str]] = set()
    for match in _NUMBERED_LOCATOR.finditer(canonical):
        label = match["english"]
        after = match.end()
        if label is not None:
            if match["separator"] != "#" and _ENGLISH_LOCATOR_UNIT.match(canonical, after):
                continue
        else:
            label = "ngăn kéo"
            # An explicit drawer number is not a duration, e.g. "số 2 ngày hôm nay".
            if match["number_word"] is None and match["separator"] != "#" and (
                _VIETNAMESE_LOCATOR_UNIT.match(canonical, after)
                or _ENGLISH_LOCATOR_UNIT.match(canonical, after)
            ):
                continue
        locations.add((label, match["number"]))
    return frozenset(locations)


def _same_report(left: str, right: str) -> bool:
    if left == right:
        return True
    if SequenceMatcher(None, left, right).ratio() < 0.88:
        return False
    # A short substitution can reverse the evidence in an otherwise identical report.
    return (all(word in right for word in _informative_tokens(left))
            or all(word in left for word in _informative_tokens(right)))


def _diversify_ranked_memories(
    ranked: list[tuple[tuple[float, float, float, str], Memory]],
    limit: int,
) -> list[Memory]:
    """Preserve top matches while demoting near-duplicate bursts past distinct hits."""
    if len(ranked) <= limit:
        return [memory for _, memory in ranked]
    selected: list[Memory] = []
    by_evidence: dict[tuple[int, frozenset[tuple[str, str]]], list[str]] = {}
    deferred: list[Memory] = []
    for _, memory in ranked:
        norm = " ".join(unicodedata.normalize("NFC", memory.summary.casefold()).split())
        # Negation or a different numbered location can distinguish otherwise similar reports.
        evidence = len(_NEGATION.findall(norm)), _numbered_locations(memory.summary)
        comparable = by_evidence.setdefault(evidence, [])
        if any(_same_report(norm, prior) for prior in comparable):
            deferred.append(memory)
            continue
        selected.append(memory)
        comparable.append(norm)
        if len(selected) >= limit:
            return selected
    for memory in deferred:
        selected.append(memory)
        if len(selected) >= limit:
            break
    return selected


_PREFERENCE_MODIFIERS = frozenset({
    "favorite", "favourite", "preferred", "default", "current", "main", "usual",
    "user", "owner", "pet", "robot", "like", "likes", "liked", "love", "loves",
    "play", "plays", "playing",
})


_PREFERENCE_VERB = re.compile(
    r"\b(?:(not|never|no\s+longer|do(?:es)?n['’]t)\s+)?(?:like[ds]?|loves?)\b",
    re.I,
)


def _preference_polarities(text: str) -> set[str]:
    return {"negative" if negation else "positive" for negation in _PREFERENCE_VERB.findall(text)}


_OWNER_ROLE_TOKENS = frozenset({"i", "me", "my", "owner", "user"})
_ROBOT_ROLE_TOKENS = frozenset({"you", "your", "robot", "pet"})


def _entity_roles(text: str, *, strip_prefix: bool = False) -> frozenset[str]:
    normalized = unicodedata.normalize("NFC", text.casefold()).strip()
    if strip_prefix:
        normalized = _VOICE_RECALL_PREFIX.sub("", normalized)
    tokens = set(re.findall(r"[a-z]+", normalized))
    roles: set[str] = set()
    if tokens & _OWNER_ROLE_TOKENS:
        roles.add("owner")
    if tokens & _ROBOT_ROLE_TOKENS:
        roles.add("robot")
    return frozenset(roles)


def _informative_tokens(text: str) -> set[str]:
    stripped = _strip_trailing_time_qualifier(
        _VOICE_RECALL_PREFIX.sub("", unicodedata.normalize("NFC", text.casefold()).strip())
    )
    return {
        tok for tok in _WORDS.findall(_PREFERENCE_VERB.sub(" ", stripped))
        if tok not in _QUERY_FILLER and tok not in _PREFERENCE_MODIFIERS
    }


def core_fact_source(slot: str) -> str:
    # A slash cannot occur in an episode ID.
    return f"core/{slot}"


def match_curated_fact(core: list[CoreFact], query: str | None) -> CoreFact | None:
    """Match an operator-curated fact via slot phrase or unambiguous semantic tokens."""
    if not core:
        return None
    if query is None:
        return core[0]
    folded = unicodedata.normalize("NFC", query.casefold())
    words = " " + " ".join(
        "".join(ch if ch.isalnum() else " " for ch in folded).split()
    ) + " "
    width = 0
    exact = None
    for fact in core:
        tokens = fact.slot.casefold().replace("_", " ").split()
        if " " + " ".join(tokens) + " " not in words:
            continue
        if len(tokens) > width:
            width, exact = len(tokens), fact
        elif len(tokens) == width:
            exact = None
    if width:
        # Equally specific explicit slots must not fall through to a recency tie-break.
        return exact
    q_info = _informative_tokens(query)
    q_roles = _entity_roles(query, strip_prefix=True)
    # Polarity constrains a preference lookup; it is not itself a topic.
    wanted = _preference_polarities(query)
    if not q_info or len(wanted) > 1:
        return None
    best: tuple[tuple[int, int, int], CoreFact] | None = None
    for idx, fact in enumerate(core):
        s_roles = _entity_roles(fact.slot.replace("_", " "))
        if s_roles and q_roles != s_roles:
            continue
        if wanted:
            stated = _preference_polarities(fact.value)
            # A bare value like "chess" can answer a like, but cannot establish a dislike.
            if stated != wanted and (stated or "negative" in wanted):
                continue
        s_info = _informative_tokens(fact.slot.replace("_", " "))
        v_info = {t for t in _informative_tokens(fact.value) if len(t) >= 4}
        score: tuple[int, int, int] | None = None
        if s_info and s_info <= q_info:
            score = (2, len(s_info), -idx)
        elif v_info and q_info <= v_info:
            score = (1, len(v_info & q_info), -idx)
        if score is not None and (best is None or score > best[0]):
            best = (score, fact)
    if best is not None:
        return best[1]
    # Alias only an entire notebook label, not part of an object or speaker query.
    label = " ".join(folded.rstrip(" ?!.,").split())
    wrapper = _VOICE_RECALL_PREFIX.match(label)
    if wrapper and wrapper.lastgroup is not None:
        return None
    label = label[wrapper.end():] if wrapper else label
    if label.removeprefix("my ") in {"favorite colour", "favourite colour"}:
        return next((fact for fact in core if fact.slot == "favorite_color"), None)
    return None


def _filter_speech_rows(
    rows: list[_SearchRow], expression: str, speech_scope: str | None,
) -> list[_SearchRow]:
    """Require matches in spoken words, without changing the original BM25 scores."""
    candidates: dict[int, str] = {}
    for idx, row in enumerate(rows):
        if len(row) < 5 or not isinstance(row[4], str):
            continue
        if row[3] != "heard_human" and speech_scope != "conversation":
            continue
        text = row[4]
        if row[3] == "heard_human" and text.casefold().startswith(_HEARD_HUMAN_PREFIX):
            text = text[len(_HEARD_HUMAN_PREFIX):]
        candidates[idx] = text
    if not candidates:
        return rows
    with sqlite3.connect(":memory:") as tmp:
        tmp.execute("CREATE VIRTUAL TABLE t USING fts5(summary, tokenize='porter unicode61')")
        tmp.executemany("INSERT INTO t(rowid, summary) VALUES (?, ?)", candidates.items())
        matched_indices = {
            rowid for (rowid,) in tmp.execute("SELECT rowid FROM t WHERE t MATCH ?", (expression,))
        }
    return [
        row for idx, row in enumerate(rows)
        if idx not in candidates or idx in matched_indices
    ]


def _validate_time_bounds(
    since: float | None, until: float | None,
) -> tuple[float, float | None]:
    for bound in (since, until):
        if bound is not None and (
            type(bound) not in (int, float) or not math.isfinite(bound) or bound < 0
        ):
            raise ValueError("Invalid memory time window")
    return (0.0 if since is None else float(since)), (
        None if until is None else float(until)
    )


def _rank_search_rows(
    robot_id: str,
    rows: list[_SearchRow],
    *,
    now: float,
    limit: int,
    own_only: bool = False,
    query: str = "",
) -> list[Memory]:
    ranked = [
        validated
        for row in rows
        if (
            validated := _valid_search_row(
                robot_id, row, now=now, own_only=own_only,
            )
        )
        is not None
    ]
    # The broad FTS query keeps the noun but not single digits or punctuation.
    # Check the original pair across all retained candidates before diversity/top-k.
    locations = _numbered_locations(query)
    if locations:
        ranked = [
            (score, memory) for score, memory in ranked
            if not locations.isdisjoint(_numbered_locations(memory.summary))
        ]
    # For tiny collections BM25 differences can be smaller than the recency bonus.
    # Prefer a complete subject match, retaining the normal order inside each group.
    terms, plain_vi = recall_subject_tokens(query)

    def covers_topic(summary: str) -> bool:
        if len(terms) < 2:
            return False
        if plain_vi:
            decomposed = unicodedata.normalize("NFD", summary.casefold().replace("đ", "d"))
            summary = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
        return terms <= intent_tokens(summary)

    ranked.sort(key=lambda entry: (covers_topic(entry[1].summary), entry[0]), reverse=True)
    return _diversify_ranked_memories(ranked, limit)


class MemoryStore:
    """One local SQLite database per robot; explicit observed vs told provenance."""

    @_private_filesystem_errors()
    def __init__(self, root: Path, robot_ids: list[str] | tuple[str, ...]):
        # Anchor relative paths to this store's original working directory.
        # absolute() preserves lexical symlinks and ".." for the checks below.
        self.root = Path(root).absolute()
        if not isinstance(robot_ids, (list, tuple)) or not robot_ids:
            raise ValueError("Every robot ID must be a safe nonempty identifier")
        ids = tuple(robot_ids)
        if not all(is_private_robot_id(i) for i in ids):
            raise ValueError("Every robot ID must be a safe nonempty identifier")
        # The Mac's APFS volume may be case insensitive. Different Python
        # identifiers must not silently share one physical SQLite filename.
        if not valid_unique_robot_ids(ids):
            raise ValueError("Duplicate robot memory identities are not allowed")
        self.robot_ids = frozenset(ids)
        # Only transient active leases and admitted mutation selectors. Never
        # hold this lock while touching SQLite, awaiting, or calling a speaker.
        self._standing_lock = Lock()
        self._standing_leases: set[StandingLease] = set()
        self._standing_mutations: dict[object, tuple[str, frozenset[str], frozenset[str]]] = {}
        # Share a short, in-process ordering authority between the actual ACK
        # owner and explicit habit mutations. Never hold it across SQLite I/O.
        self._response_style_lock = Lock()
        self._response_style_orders: dict[str, int] = {}
        self._protect_memory_root()
        self.initial_manual_quiet: set[str] = set()
        self.initial_input_permissions: dict[str, tuple[bool | None, bool | None]] = {}
        for robot in sorted(self.robot_ids):
            self._initialize_database(robot)

    def _protect_memory_root(self) -> None:
        # An ancestor alias bypasses a check of the final directory alone.
        # Refuse it BEFORE mkdir can create private records in another tree.
        validate_private_directory_ancestry(self.root)
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.lstat().st_uid != os.geteuid():
            raise PermissionError("Robot memory root must be owner-owned")
        try:
            os.chmod(self.root, 0o700)
        except OSError as exc:
            # A readable shared directory defeats per-pet SQLite isolation.
            # Do not initialize durable private memories if the filesystem
            # refuses the local permission boundary.
            raise PermissionError("Cannot protect private robot memory root") from exc
        if self.root.stat().st_mode & 0o077:
            raise PermissionError("Robot memory root is accessible to other users")

    def _initialize_database(self, robot: str) -> None:
        with self._connect(robot, initializing=True) as db:
            # Serialize canonical DDL, triggers and the FTS rebuild.
            db.execute("BEGIN IMMEDIATE")
            self._bind_database_identity(db, robot)
            self._initialize_episode_tables(db)
            self._initialize_provenance_tables(db)
            self._initialize_deletion_fence(db)
            self._initialize_mutation_tables(db)
            self._initialize_pet_behavior_tables(db)
            for table in ("learned_habits", "semantic_fact_sources"):
                columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                if "source_outcome_id" not in columns:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN source_outcome_id TEXT")
            self._seal_episode_mutation_budget(db)
            self._initialize_search_index(db)
            # Operator settings are neither recallable memories nor motion permissions.
            db.execute(
                """CREATE TABLE IF NOT EXISTS pet_settings (
                       singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                       manual_quiet INTEGER NOT NULL CHECK(manual_quiet IN (0,1)),
                       camera_enabled INTEGER CHECK(camera_enabled IN (0,1)),
                       mic_enabled INTEGER CHECK(mic_enabled IN (0,1)),
                       response_style_order INTEGER NOT NULL DEFAULT 0
                           CHECK(response_style_order >= 0)
                   )"""
            )
            row = db.execute(
                "SELECT manual_quiet, camera_enabled, mic_enabled, response_style_order "
                "FROM pet_settings WHERE singleton=1"
            ).fetchone()
            style_order = 0 if row is None else row[3]
            if type(style_order) is not int or not 0 <= style_order <= _MAX_RESPONSE_STYLE_ORDER:
                raise ValueError("Invalid stored response style order")
            self._response_style_orders[robot] = style_order
            if row is not None:
                if row[0] == 1:
                    self.initial_manual_quiet.add(robot)
                camera, mic = row[1:3]
                if any(
                    value is not None and (type(value) is not int or value not in (0, 1))
                    for value in (camera, mic)
                ):
                    raise ValueError("Invalid stored input permission")
                self.initial_input_permissions[robot] = (
                    None if camera is None else bool(camera),
                    None if mic is None else bool(mic),
                )

    @staticmethod
    def _initialize_episode_tables(db: sqlite3.Connection) -> None:
        # A deny-only safety budget, separate from recallable memories.
        db.execute(
            """CREATE TABLE IF NOT EXISTS dock_retry_budget (
                         singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                         attempted INTEGER NOT NULL CHECK(attempted IN (0,1)),
                         boot_id INTEGER NOT NULL,
                         fuel_seq INTEGER NOT NULL
                       )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS dock_retry_retired_boots (
                         boot_id INTEGER PRIMARY KEY
                       )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS memories (
                         event_id TEXT PRIMARY KEY,
                         source_robot TEXT NOT NULL,
                         witnessed INTEGER NOT NULL CHECK(witnessed IN (0,1)),
                         kind TEXT NOT NULL,
                         summary TEXT NOT NULL,
                         observed_at REAL NOT NULL,
                         confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
                         relay_token TEXT,
                         native_heard_turn TEXT,
                         operator_edited INTEGER NOT NULL DEFAULT 0
                             CHECK(operator_edited IN (0,1)),
                         last_access_at REAL,
                         access_count INTEGER NOT NULL DEFAULT 1
                       )"""
        )
        # Old camera receipts alone cannot distinguish a virtual scene from
        # a physical one. Keep those episodes readable with no inferred origin.
        columns = {row[1] for row in db.execute("PRAGMA table_info(memories)")}
        if "discovery_subject" not in columns:
            db.execute("ALTER TABLE memories ADD COLUMN discovery_subject TEXT")
        if "reminder_source" not in columns:
            db.execute(
                """ALTER TABLE memories ADD COLUMN reminder_source TEXT
                   CHECK(reminder_source IN ('head','virtual','external_sound_report'))"""
            )

    @staticmethod
    def _initialize_provenance_tables(db: sqlite3.Connection) -> None:
        # One private sidecar per robot, no JPEG or PCM stored.
        db.execute(
            """CREATE TABLE IF NOT EXISTS camera_provenance (
                         event_id TEXT PRIMARY KEY,
                         mac_received_at REAL NOT NULL,
                         interpreted_at REAL NOT NULL,
                         device_boot INTEGER,
                         device_frame INTEGER,
                         device_complete_us TEXT
                       )"""
        )
        # Spatial metadata shares this pet's existing private DB and
        # episode lifecycle. Never store a raw JPEG or voice sample.
        db.execute(
            """CREATE TABLE IF NOT EXISTS spatial_observations (
                         event_id TEXT PRIMARY KEY,
                         object_key TEXT NOT NULL,
                         observed_at REAL NOT NULL,
                         body_boot INTEGER NOT NULL,
                         origin_id TEXT NOT NULL,
                         pose_seq INTEGER NOT NULL,
                         pose_sample_us INTEGER NOT NULL,
                         camera_boot INTEGER NOT NULL,
                         camera_seq INTEGER NOT NULL,
                         camera_complete_us TEXT NOT NULL,
                         calibration_id TEXT NOT NULL,
                         x_mm INTEGER NOT NULL,
                         y_mm INTEGER NOT NULL,
                         yaw_mrad INTEGER NOT NULL,
                         uncertainty_mm INTEGER NOT NULL,
                         frame TEXT NOT NULL CHECK(frame IN ('odom', 'map')),
                         anchor_id TEXT,
                         UNIQUE(object_key,camera_boot,camera_seq,camera_complete_us)
                       )"""
        )
        db.execute(
            """CREATE INDEX IF NOT EXISTS spatial_object_latest
                       ON spatial_observations(object_key,observed_at DESC,event_id DESC)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS semantic_facts (
                         fact_key TEXT PRIMARY KEY,
                         predicate TEXT NOT NULL,
                         value TEXT NOT NULL,
                         status TEXT NOT NULL CHECK(
                             status IN ('active', 'contracted', 'superseded', 'forgotten')
                         ),
                         confidence REAL NOT NULL CHECK(confidence >= 0 AND confidence <= 1),
                         consent_epoch INTEGER NOT NULL CHECK(consent_epoch >= 0),
                         first_verified_at REAL NOT NULL,
                         last_verified_at REAL NOT NULL,
                         observation_count INTEGER NOT NULL CHECK(observation_count >= 1),
                         superseded_by TEXT
                       )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS semantic_fact_sources (
                         fact_key TEXT NOT NULL,
                         event_id TEXT NOT NULL,
                         PRIMARY KEY (fact_key, event_id)
                       )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS retired_semantic_facts (
                         fact_key TEXT PRIMARY KEY,
                         superseded_by TEXT NOT NULL
                       )"""
        )

    @staticmethod
    def _initialize_deletion_fence(db: sqlite3.Connection) -> None:
        # The legacy-named replay fence contains only the event ID,
        # never private episode text. Corrections also fence replay
        # after ordinary retention eventually removes the edited row.
        db.execute(
            """CREATE TABLE IF NOT EXISTS deleted_episode_ids (
                         event_id TEXT PRIMARY KEY
                       )"""
        )
        # Saturation cannot evict a tombstone: that would allow
        # delayed canceled audio or camera callbacks to resurrect an
        # explicitly deleted memory. Persist one per-pet write seal.
        db.execute(
            """CREATE TABLE IF NOT EXISTS deletion_fence_guard (
                         singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                         writes_sealed INTEGER NOT NULL
                             CHECK(writes_sealed IN (0,1))
                       )"""
        )
        db.execute(
            "INSERT OR IGNORE INTO deletion_fence_guard "
            "(singleton,writes_sealed) VALUES (1,0)"
        )
        # Legacy databases may already contain more deletions than
        # the current budget. Their next episode write must NOT get
        # an accidental new lease just because this schema is new.
        db.execute(
            """UPDATE deletion_fence_guard SET writes_sealed=1
                       WHERE singleton=1 AND
                         (SELECT COUNT(*) FROM deleted_episode_ids) >= ?""",
            (_MAX_DELETED_EPISODE_IDS,),
        )

    @staticmethod
    def _initialize_mutation_tables(db: sqlite3.Connection) -> None:
        # Operator-curated core identity/preferences are distinct
        # from automatic sensor episodes. Like Letta core memory,
        # a tiny stable block survives the 250-event rolling buffer.
        db.execute(
            """CREATE TABLE IF NOT EXISTS core_facts (
                         slot TEXT PRIMARY KEY,
                         value TEXT NOT NULL,
                         updated_at REAL NOT NULL
                       )"""
        )
        # Durable request-order tombstones remain after a deletion.
        # Neither the slot token nor its revision stores private text.
        db.execute(
            """CREATE TABLE IF NOT EXISTS core_fact_mutations (
                         slot TEXT PRIMARY KEY,
                         generation INTEGER NOT NULL CHECK(generation > 0)
                       )"""
        )
        # Request ordering persists across async workers and Mac
        # restarts. Only bounded event IDs, never private text, live
        # here; an older correction cannot outlive a newer deletion.
        db.execute(
            """CREATE TABLE IF NOT EXISTS episode_mutations (
                         event_id TEXT PRIMARY KEY,
                         generation INTEGER NOT NULL CHECK(generation > 0)
                       )"""
        )

    @staticmethod
    def _initialize_pet_behavior_tables(db: sqlite3.Connection) -> None:
        db.execute(
            """CREATE TABLE IF NOT EXISTS standing_intents (
                         id TEXT PRIMARY KEY,
                         robot_id TEXT NOT NULL,
                         trigger_kind TEXT NOT NULL,
                         trigger_query TEXT NOT NULL,
                         message TEXT NOT NULL,
                         state TEXT NOT NULL CHECK(
                             state IN (
                                 'armed', 'claimed', 'delivered',
                                 'ambiguous', 'canceled', 'expired'
                             )
                         ),
                         deadline_at REAL,
                         due_at REAL,
                         attempt_id TEXT,
                         delivery_count INTEGER NOT NULL DEFAULT 0,
                         max_deliveries INTEGER NOT NULL DEFAULT 1,
                         checkin_count INTEGER NOT NULL DEFAULT 0,
                         source_event_id TEXT,
                         created_at REAL NOT NULL,
                         updated_at REAL NOT NULL,
                         scope TEXT NOT NULL DEFAULT 'private'
                             CHECK(scope IN ('private', 'shared')),
                         revision INTEGER NOT NULL DEFAULT 1 CHECK(revision > 0)
                       )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS turn_edit_receipts (
                   event_id TEXT NOT NULL, target TEXT NOT NULL,
                   PRIMARY KEY (event_id, target)
               ) WITHOUT ROWID"""
        )
        # Existing timer rows only have an expiry. Never infer a due time from it.
        columns = {row[1] for row in db.execute("PRAGMA table_info(standing_intents)")}
        if "due_at" not in columns:
            db.execute("ALTER TABLE standing_intents ADD COLUMN due_at REAL")
        db.execute(
            """CREATE INDEX IF NOT EXISTS standing_timer_wake
                   ON standing_intents(robot_id, due_at, id)
                   WHERE state='armed' AND trigger_kind='timer'"""
        )
        db.execute(
            """CREATE INDEX IF NOT EXISTS standing_intents_robot_state
                       ON standing_intents(robot_id, state, deadline_at)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS short_lived_ideas (
                         id TEXT PRIMARY KEY,
                         robot_id TEXT NOT NULL,
                         summary TEXT NOT NULL,
                         context_tags_json TEXT NOT NULL DEFAULT '[]',
                         expires_at REAL NOT NULL,
                         state TEXT NOT NULL CHECK(
                             state IN ('active', 'dismissed', 'expired')
                         ),
                         source_event_id TEXT,
                         created_at REAL NOT NULL,
                         updated_at REAL NOT NULL,
                         reconsider_at REAL
                       )"""
        )
        db.execute(
            """CREATE INDEX IF NOT EXISTS short_lived_ideas_robot_active
                       ON short_lived_ideas(robot_id, state, expires_at)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS pet_projects (
                         id TEXT PRIMARY KEY,
                         robot_id TEXT NOT NULL,
                         revision INTEGER NOT NULL DEFAULT 1,
                         title TEXT NOT NULL,
                         summary TEXT NOT NULL,
                         last_verified_step TEXT NOT NULL DEFAULT '',
                         next_experiment TEXT NOT NULL DEFAULT '',
                         evidence_source TEXT NOT NULL DEFAULT 'conversation',
                         state TEXT NOT NULL CHECK(
                             state IN ('active', 'paused', 'retired')
                         ),
                         origin_idea_id TEXT,
                         source_event_id TEXT,
                         reconsider_at REAL,
                         created_at REAL NOT NULL,
                         updated_at REAL NOT NULL
                       )"""
        )
        columns = {row[1] for row in db.execute("PRAGMA table_info(pet_projects)")}
        for column, kind in (
            ("observed_label", "TEXT"), ("observed_at", "REAL"),
            ("observation_event_id", "TEXT"), ("observation_source", "TEXT"),
            ("derived_title", "TEXT"), ("derived_summary", "TEXT"),
            ("derived_next_experiment", "TEXT"),
        ):
            if column not in columns:
                db.execute(f"ALTER TABLE pet_projects ADD COLUMN {column} {kind}")
        db.execute(
            """CREATE INDEX IF NOT EXISTS pet_projects_robot_state
                       ON pet_projects(robot_id, state, updated_at DESC)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS interaction_outcomes (
                         id TEXT PRIMARY KEY,
                         robot_id TEXT NOT NULL,
                         revision INTEGER NOT NULL,
                         event_id TEXT,
                         cue TEXT NOT NULL,
                         chosen_action TEXT NOT NULL,
                         outcome TEXT NOT NULL,
                         feedback TEXT,
                         created_at REAL NOT NULL
                       )"""
        )
        db.execute(
            """CREATE INDEX IF NOT EXISTS interaction_outcomes_robot_created
                       ON interaction_outcomes(robot_id, created_at DESC)"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS learned_habits (
                         robot_id TEXT NOT NULL,
                         key TEXT NOT NULL,
                         value_json TEXT NOT NULL,
                         source TEXT NOT NULL,
                         source_event_id TEXT,
                         updated_at REAL NOT NULL,
                         PRIMARY KEY (robot_id, key)
                       )"""
        )
        db.execute(
            """CREATE TABLE IF NOT EXISTS pet_behavior_revisions (
                         revision INTEGER PRIMARY KEY AUTOINCREMENT,
                         robot_id TEXT NOT NULL,
                         character TEXT NOT NULL,
                         preferences_json TEXT NOT NULL,
                         constraints_json TEXT NOT NULL DEFAULT '{}',
                         name TEXT,
                         voice TEXT,
                         note TEXT NOT NULL DEFAULT '',
                         created_at REAL NOT NULL
                       )"""
        )
        columns = {row[1] for row in db.execute("PRAGMA table_info(pet_behavior_revisions)")}
        for column in ("name", "voice"):
            if column not in columns:
                db.execute(f"ALTER TABLE pet_behavior_revisions ADD COLUMN {column} TEXT")
        db.execute(
            """CREATE INDEX IF NOT EXISTS pet_behavior_revisions_robot_rev
                       ON pet_behavior_revisions(robot_id, revision DESC)"""
        )

    def _initialize_search_index(self, db: sqlite3.Connection) -> None:
        # SQLite FTS5 is built in and zero-dependency. An external
        # content index avoids storing a second copy of text and
        # preserves the existing per-pet provenance source of truth.
        db.execute(
            """CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts
                       USING fts5(summary, kind, content='memories',
                                  content_rowid='rowid',
                                  tokenize='porter unicode61')"""
        )
        self._initialize_provenance_triggers(db)
        self._initialize_search_triggers(db)
        # At most 250 rows per robot. Rebuild once per store start
        # so an interrupted migration cannot leave a present but
        # incomplete index, without touching original episode rows.
        db.execute("INSERT INTO memories_fts(memories_fts) VALUES ('rebuild')")

    @staticmethod
    def _initialize_provenance_triggers(db: sqlite3.Connection) -> None:
        # executescript implicitly commits pending transactions.
        # Execute each complete trigger within the same migration lease.
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS spatial_observations_delete
                       AFTER DELETE ON memories BEGIN
                          DELETE FROM spatial_observations WHERE event_id=old.event_id;
                       END;"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS spatial_observations_correction
                       AFTER UPDATE OF summary ON memories
                       WHEN new.summary <> old.summary BEGIN
                          DELETE FROM spatial_observations WHERE event_id=old.event_id;
                       END;"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS camera_provenance_delete
                       AFTER DELETE ON memories BEGIN
                         DELETE FROM camera_provenance WHERE event_id=old.event_id;
                       END;"""
        )
        db.execute("DROP TRIGGER IF EXISTS semantic_facts_episode_delete")
        db.execute(
            """CREATE TRIGGER semantic_facts_episode_delete
                       AFTER DELETE ON memories BEGIN
                         DELETE FROM semantic_fact_sources WHERE event_id=old.event_id;
                         UPDATE semantic_facts
                            SET observation_count = CASE
                                  WHEN EXISTS (
                                    SELECT 1 FROM semantic_fact_sources s
                                     WHERE s.fact_key = semantic_facts.fact_key
                                  ) THEN (
                                    SELECT COUNT(*) FROM semantic_fact_sources s
                                     WHERE s.fact_key = semantic_facts.fact_key
                                  )
                                  ELSE observation_count
                                END,
                                status = CASE
                                  WHEN EXISTS (
                                    SELECT 1 FROM semantic_fact_sources s
                                     WHERE s.fact_key = semantic_facts.fact_key
                                  ) THEN status
                                  ELSE 'forgotten'
                                END
                          WHERE status='active';
                       END;"""
        )
        db.execute("DROP TRIGGER IF EXISTS semantic_facts_episode_correction")
        db.execute(
            """CREATE TRIGGER semantic_facts_episode_correction
                       AFTER UPDATE OF summary ON memories
                       WHEN new.summary <> old.summary BEGIN
                         DELETE FROM semantic_fact_sources WHERE event_id=old.event_id;
                         UPDATE semantic_facts
                            SET observation_count = CASE
                                  WHEN EXISTS (
                                    SELECT 1 FROM semantic_fact_sources s
                                     WHERE s.fact_key = semantic_facts.fact_key
                                  ) THEN (
                                    SELECT COUNT(*) FROM semantic_fact_sources s
                                     WHERE s.fact_key = semantic_facts.fact_key
                                  )
                                  ELSE observation_count
                                END,
                                status = CASE
                                  WHEN EXISTS (
                                    SELECT 1 FROM semantic_fact_sources s
                                     WHERE s.fact_key = semantic_facts.fact_key
                                  ) THEN status
                                  ELSE 'superseded'
                                END
                          WHERE status='active';
                       END;"""
        )

    @staticmethod
    def _initialize_search_triggers(db: sqlite3.Connection) -> None:
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS memories_fts_insert
                       AFTER INSERT ON memories BEGIN
                         INSERT INTO memories_fts(rowid,summary,kind)
                         VALUES (new.rowid,new.summary,new.kind);
                       END;"""
        )
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS memories_fts_delete
                       AFTER DELETE ON memories BEGIN
                         INSERT INTO memories_fts(memories_fts,rowid,summary,kind)
                         VALUES ('delete',old.rowid,old.summary,old.kind);
                       END;"""
        )
        db.execute("DROP TRIGGER IF EXISTS memories_fts_update")
        db.execute(
            """CREATE TRIGGER memories_fts_update
                       AFTER UPDATE OF summary, kind ON memories BEGIN
                         INSERT INTO memories_fts(memories_fts,rowid,summary,kind)
                         VALUES ('delete',old.rowid,old.summary,old.kind);
                         INSERT INTO memories_fts(rowid,summary,kind)
                         VALUES (new.rowid,new.summary,new.kind);
                       END;"""
        )

    @staticmethod
    def _bind_database_identity(db: sqlite3.Connection, robot_id: str) -> None:
        """Bind only a fresh schema; verify existing ownership before any DDL."""
        if db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_identity'"
        ).fetchone() is None:
            if db.execute("SELECT 1 FROM sqlite_master LIMIT 1").fetchone() is not None:
                raise ValueError("Private memory database identity unavailable")
            db.execute(
                """CREATE TABLE memory_identity (
                     singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                     robot_id TEXT NOT NULL
                   )"""
            )
            db.execute(
                "INSERT INTO memory_identity(singleton,robot_id) VALUES (1,?)",
                (robot_id,),
            )
            return
        identity = db.execute(
            "SELECT robot_id FROM memory_identity WHERE singleton=1"
        ).fetchone()
        if identity is None:
            raise ValueError("Private memory database identity unavailable")
        if identity != (robot_id,):
            raise ValueError("Private memory database identity mismatch")

    @contextmanager
    def _connect(self, robot_id: str, *, initializing: bool = False):
        try:
            with self._open_database(robot_id, initializing=initializing) as db:
                yield db
        except OSError as error:
            private_error = _private_filesystem_error(error)
        else:
            return
        raise private_error

    @contextmanager
    def _open_database(self, robot_id: str, *, initializing: bool = False):
        # A str subclass can override hashing or filename construction. Only
        # a plain schema string may select a private database.
        if type(robot_id) is not str or robot_id not in self.robot_ids:
            raise ValueError("Unknown robot memory identity")
        # Repeat the ancestry check at each SQLite open: a linked or
        # world-writable parent introduced after boot must not redirect reads.
        validate_private_directory_ancestry(self.root)
        # The root can lose its private permission boundary after startup.
        # Pin a directory descriptor before checking or opening SQLite sidecars.
        root_info = self.root.lstat()
        if (not stat.S_ISDIR(root_info.st_mode)
                or root_info.st_uid != os.geteuid() or root_info.st_mode & 0o077):
            raise PermissionError("Robot memory root must remain an owner-only directory")
        db_filename = robot_id + ".sqlite3"
        path = self.root / db_filename
        dir_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        db: sqlite3.Connection | None = None
        try:
            dir_info = os.fstat(dir_fd)
            if (
                not stat.S_ISDIR(dir_info.st_mode)
                or dir_info.st_uid != os.geteuid()
                or dir_info.st_mode & 0o077
                or (dir_info.st_dev, dir_info.st_ino)
                != (root_info.st_dev, root_info.st_ino)
            ):
                raise PermissionError("Robot memory root changed during pre-open check")
            validate_private_sqlite_files(path)
            # Detect a persisted WAL database before SQLite can open or
            # recover it. Reuse the pinned private root and reject symlinks.
            header_fd = None
            try:
                header_fd = os.open(
                    db_filename, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=dir_fd,
                )
            except FileNotFoundError:
                pass
            if header_fd is None and not initializing:
                # Retain the established SQLite-facing missing-file contract,
                # without chaining an OS exception containing a private path.
                raise MemoryDatabaseMissing("Private memory database unavailable")
            if header_fd is not None:
                try:
                    header = os.pread(header_fd, 20, 0)
                    if header.startswith(b"SQLite format 3\x00") and 2 in header[18:20]:
                        _require_patched_wal_runtime()
                    os.fchmod(header_fd, 0o600)
                    db_info = os.fstat(header_fd)
                    path_info = path.lstat()
                except OSError as exc:
                    raise PermissionError(
                        "Cannot protect private robot memory database"
                    ) from exc
                finally:
                    os.close(header_fd)
                if (
                    not stat.S_ISREG(db_info.st_mode)
                    or db_info.st_uid != os.geteuid()
                    or db_info.st_mode & 0o077
                    or (path_info.st_dev, path_info.st_ino)
                    != (db_info.st_dev, db_info.st_ino)
                ):
                    raise PermissionError(
                        "Robot memory database is accessible to other users"
                    )
            else:
                try:
                    init_fd = os.open(
                        db_filename,
                        os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW,
                        0o600,
                        dir_fd=dir_fd,
                    )
                except OSError as exc:
                    raise PermissionError(
                        "Cannot protect private robot memory database"
                    ) from exc
                try:
                    os.fchmod(init_fd, 0o600)
                finally:
                    os.close(init_fd)
            # Only initialization may create a database. Pre-open protection
            # finishes BEFORE sqlite3.connect so closing raw fds never cancels
            # POSIX advisory locks held by SQLite (#352).
            mode = "rwc" if initializing else "rw"
            db = sqlite3.connect(path.as_uri() + f"?mode={mode}", timeout=3, uri=True)
            after_root = self.root.lstat()
            if (
                not stat.S_ISDIR(after_root.st_mode)
                or after_root.st_uid != os.geteuid()
                or after_root.st_mode & 0o077
                or (after_root.st_dev, after_root.st_ino)
                != (dir_info.st_dev, dir_info.st_ino)
            ):
                raise PermissionError("Robot memory root changed during SQLite open")
            # Preserve the existing journal mode. Do not implicitly activate WAL:
            # its reset race requires a patched SQLite runtime (see sqlite.org/wal.html),
            # and switching mode requires a separate privacy and deployment decision.
            if db.execute("PRAGMA journal_mode").fetchone() == ("wal",):
                _require_patched_wal_runtime()
            db.execute("PRAGMA busy_timeout=3000")
            # SQLite ordinarily leaves deleted row bytes in free pages.
            # Restore secure_delete on every connection, including legacy
            # databases, before correction, retention trimming or forgetting.
            # This is NOT a claim to erase backups or FTS5 historical pages.
            db.execute("PRAGMA secure_delete=ON")
            if not initializing:
                if db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_identity'"
                ).fetchone() is None:
                    raise ValueError("Private memory database identity unavailable")
                identity = db.execute(
                    "SELECT robot_id FROM memory_identity WHERE singleton=1"
                ).fetchone()
                if identity != (robot_id,):
                    raise ValueError("Private memory database identity mismatch")
            yield db
            db.commit()
        except BaseException:
            if db is not None:
                db.rollback()
            raise
        finally:
            if db is not None:
                db.close()
            os.close(dir_fd)

    def save_manual_quiet(
        self, robot_id: str, quiet: bool, *, can_commit: Callable[[], bool],
    ) -> None:
        with self._connect(robot_id) as db:
            # An older worker can acquire the SQLite writer after a newer toggle.
            db.execute("BEGIN IMMEDIATE")
            if not can_commit():
                raise RuntimeError("Quiet request superseded")
            db.execute(
                "INSERT INTO pet_settings(singleton,manual_quiet) VALUES (1,?) "
                "ON CONFLICT(singleton) DO UPDATE SET manual_quiet=excluded.manual_quiet",
                (quiet,),
            )

    def save_input_permissions(
        self, robot_id: str, camera_enabled: bool | None, mic_enabled: bool | None, *,
        can_commit: Callable[[str], bool],
    ) -> tuple[bool | None, bool | None]:
        if any(
            value is not None and type(value) is not bool
            for value in (camera_enabled, mic_enabled)
        ):
            raise ValueError("Input permissions must be boolean")
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            # Check each requested field after acquiring the actual SQLite writer.
            camera = camera_enabled if can_commit("camera_enabled") else None
            mic = mic_enabled if can_commit("mic_enabled") else None
            if camera is None and mic is None:
                raise RuntimeError("Input permission request superseded")
            db.execute(
                """INSERT INTO pet_settings(singleton,manual_quiet,camera_enabled,mic_enabled)
                   VALUES (1,0,?,?)
                   ON CONFLICT(singleton) DO UPDATE SET
                       camera_enabled=COALESCE(excluded.camera_enabled,pet_settings.camera_enabled),
                       mic_enabled=COALESCE(excluded.mic_enabled,pet_settings.mic_enabled)""",
                (camera, mic),
            )
        return camera, mic

    def dock_retry_transition(
        self, robot_id: str, boot_id: int, fuel_seq: int, *, recovered: bool,
        previous_fuel_seq: int | None = None,
    ) -> bool:
        """Atomically reserve one autonomous attempt or record confirmed recovery.

        Callers must establish fresh, same-boot fuel evidence before invoking.
        The persisted flag is a denial fence, never a motor permit.
        """
        if (type(boot_id) is not int or not 1 <= boot_id <= 0xffffffff
                or type(fuel_seq) is not int or not 1 <= fuel_seq <= 0xffffffff
                or type(recovered) is not bool
                or (recovered and (
                    type(previous_fuel_seq) is not int
                    or not 1 <= previous_fuel_seq <= 0xffffffff
                    or not 0 < ((fuel_seq - previous_fuel_seq) & 0xffffffff) < 0x80000000
                ))):
            raise ValueError("Invalid dock retry evidence")
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute(
                "SELECT attempted, boot_id, fuel_seq FROM dock_retry_budget WHERE singleton=1"
            ).fetchone()
            attempted = bool(row[0]) if row else False
            if row:
                if boot_id == row[1]:
                    first_seq = previous_fuel_seq if recovered else fuel_seq
                    if not 0 < ((first_seq - row[2]) & 0xffffffff) < 0x80000000:
                        return False
                    if not 0 < ((fuel_seq - row[2]) & 0xffffffff) < 0x80000000:
                        return False
                else:
                    if db.execute(
                        "SELECT 1 FROM dock_retry_retired_boots WHERE boot_id=?", (boot_id,),
                    ).fetchone():
                        return False
                    retired_count = db.execute(
                        "SELECT count(*) FROM dock_retry_retired_boots"
                    ).fetchone()[0]
                    if retired_count >= 256:
                        return False
                    db.execute(
                        "INSERT INTO dock_retry_retired_boots VALUES (?)", (row[1],),
                    )
            db.execute(
                """INSERT INTO dock_retry_budget VALUES (1, ?, ?, ?)
                   ON CONFLICT(singleton) DO UPDATE SET
                   attempted=excluded.attempted, boot_id=excluded.boot_id,
                   fuel_seq=excluded.fuel_seq""",
                (int(not recovered), boot_id, fuel_seq),
            )
            return recovered or not attempted

    @staticmethod
    def _insert_receipt(token: str) -> str:
        # Share the private receipt slot that operator corrections already clear.
        # A peer relay accepts only bare hex and cannot retract a speech insert.
        if type(token) is not str or not _RELAY_TOKEN.fullmatch(token):
            raise ValueError("Invalid episode insert token")
        return "insert:" + token

    def remember(
        self,
        robot_id: str,
        event_id: str,
        summary: str,
        *,
        kind: str,
        source_robot: str,
        witnessed: bool,
        observed_at: float | None = None,
        confidence: float = 1.0,
        camera_provenance: CameraProvenance | None = None,
        native_heard_turn: str | None = None,
        relay_token: str | None = None,
        relay_operator_edited: bool = False,
        insert_token: str | None = None,
        can_commit: Callable[[], bool] | None = None,
    ) -> bool:
        """Retain one episode; duplicates cannot rewrite its evidence kind.

        For a fictional dream, the local witnessed bit identifies authorship
        under the existing consent contract, not a physical observation.
        """
        return self._retain_episode(
            robot_id, event_id, summary, kind=kind, source_robot=source_robot,
            witnessed=witnessed, observed_at=observed_at, confidence=confidence,
            camera_provenance=camera_provenance, native_heard_turn=native_heard_turn,
            relay_token=relay_token, relay_operator_edited=relay_operator_edited,
            insert_token=insert_token, can_commit=can_commit,
        ) is not None

    def remember_observation(
        self,
        robot_id: str,
        event_id: str,
        summary: str,
        *,
        kind: str,
        observed_at: float | None = None,
        confidence: float = 1.0,
        camera_provenance: CameraProvenance | None = None,
        cue_source: str | None | EllipsisType = ...,
        discovery_subject: str | None = None,
    ) -> StoredObservation | None:
        """Retain an automatic eyewitness with exactly the eligible revisions at INSERT."""
        return self._retain_episode(
            robot_id, event_id, summary, kind=kind, source_robot=robot_id,
            witnessed=True, observed_at=observed_at, confidence=confidence,
            camera_provenance=camera_provenance, cue_source=cue_source,
            discovery_subject=discovery_subject,
        )

    def _retain_episode(
        self,
        robot_id: str,
        event_id: str,
        summary: str,
        *,
        kind: str,
        source_robot: str,
        witnessed: bool,
        observed_at: float | None = None,
        confidence: float = 1.0,
        camera_provenance: CameraProvenance | None = None,
        native_heard_turn: str | None = None,
        relay_token: str | None = None,
        relay_operator_edited: bool = False,
        insert_token: str | None = None,
        can_commit: Callable[[], bool] | None = None,
        cue_source: str | None | EllipsisType = ...,
        discovery_subject: str | None = None,
    ) -> StoredObservation | None:
        """Shared validation and one transaction for every actual episode insert."""
        if (type(robot_id) is not str or type(source_robot) is not str
                or robot_id not in self.robot_ids or source_robot not in self.robot_ids):
            raise ValueError("Unknown robot identity")
        if (type(event_id) is not str or type(kind) is not str
                or not _EVENT_ID.fullmatch(event_id) or not _EVENT_KIND.fullmatch(kind)):
            raise ValueError("Invalid event ID or kind")
        if witnessed is not True and witnessed is not False:
            raise ValueError("witnessed must be a boolean")
        if witnessed != (source_robot == robot_id):
            raise ValueError("Only this robot's own sensor observations are witnessed")
        if witnessed and kind in PEER_MEMORY_KINDS:
            raise ValueError("Peer reports cannot be witnessed memories")
        if native_heard_turn is not None and (
            not witnessed or kind != "heard_human" or type(native_heard_turn) is not str
            or not re.fullmatch(NATIVE_HEARD_TURN_PATTERN, native_heard_turn)
            or not event_id.startswith(f"omni_{native_heard_turn[:12]}_")
        ):
            raise ValueError("Native turn must match the originating heard episode")
        if relay_token is not None and (
            witnessed or type(relay_token) is not str
            or _RELAY_TOKEN.fullmatch(relay_token) is None
        ):
            raise ValueError("Only a secondhand copy can carry a relay receipt")
        if type(relay_operator_edited) is not bool or (
            relay_operator_edited and relay_token is None
        ):
            raise ValueError("Operator edit provenance requires a peer relay")
        if insert_token is not None:
            if relay_token is not None:
                raise ValueError("An episode cannot have two insert owners")
            relay_token = self._insert_receipt(insert_token)
        _validate_memory_text(
            summary, 300, "Bounded nonempty description required",
            invalid_character_message="Invalid description",
        )
        when = time.time() if observed_at is None else observed_at
        if type(when) not in (int, float) or not 0 <= when < 1e12:
            raise ValueError("Invalid observation clock")
        if type(confidence) not in (int, float):
            raise ValueError("Confidence outside [0,1]")
        # NaN does not compare within any numeric interval. Report it as
        # nonfinite before the finite [0,1] range check so invalid data
        # cannot masquerade as an ordinary low-confidence observation.
        # A massive integer can OverflowError when passed to math.isfinite.
        # Reject nonfinite floats explicitly, bound ints before conversion,
        # and preserve the distinct nonfinite diagnostic for NaN and Infinity.
        if isinstance(confidence, float) and not math.isfinite(confidence):
            raise ValueError("Nonfinite timestamp or confidence")
        if not 0 <= confidence <= 1:
            raise ValueError("Confidence outside [0,1]")
        if not math.isfinite(when):
            raise ValueError("Nonfinite timestamp or confidence")
        # A bad device clock or replayed future event must not outrank genuine
        # observations forever or evict them from the bounded 250-row store.
        # Historical events remain importable; only impossible future times
        # beyond a small clock-skew allowance are rejected.
        if when > time.time() + 60:
            raise ValueError("Observation timestamp exceeds local clock")
        if camera_provenance is not None:
            if kind in FICTIONAL_MEMORY_KINDS:
                raise ValueError("Fictional memory cannot carry camera provenance")
            if type(camera_provenance) is not CameraProvenance:
                raise ValueError("Invalid camera provenance type")
            received = camera_provenance.received_at
            interpreted = camera_provenance.interpreted_at
            if (type(received) not in (int, float)
                    or type(interpreted) not in (int, float)
                    # Bound integers before math.isfinite can convert them
                    # to float; huge device clocks must fail as ValueError.
                    or not 0 <= received <= interpreted <= time.time() + 60
                    or not math.isfinite(received) or not math.isfinite(interpreted)
                    or abs(float(when) - received) > 0.01):
                raise ValueError("Invalid camera chronology or receive clock")
            identity = camera_provenance.source_identity
            if identity is not None and (
                type(identity) is not tuple or len(identity) != 3
                or any(type(value) is not int for value in identity)
                or not 0 <= identity[0] <= 0xffffffff
                or not 1 <= identity[1] <= 0xffffffff
                or not 1 <= identity[2] <= 0xffffffffffffffff
            ):
                raise ValueError("Invalid camera device completion identity")
        with self._connect(robot_id) as db:
            # Begin before checking the tombstone: the competing operator
            # DELETE and a delayed remembered event must have ONE order.
            db.execute("BEGIN IMMEDIATE")
            self._require_unsealed_event_write(db)
            if self._source_event_replay_fenced(db, event_id):
                return None
            reminder_source = _reminder_source(cue_source)
            if (
                reminder_source not in ("head", "virtual") or camera_provenance is None
                or type(discovery_subject) is not str or len(discovery_subject) > 120
                or discovery_subject not in summary.strip()
            ):
                discovery_subject = None
            cursor = db.execute(
                """INSERT OR IGNORE INTO memories
                   (event_id,source_robot,witnessed,kind,summary,observed_at,confidence,
                    relay_token,operator_edited,native_heard_turn,last_access_at,access_count,
                    reminder_source,discovery_subject)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,1,?,?)""",
                (
                    event_id, source_robot, int(witnessed), kind, summary.strip(),
                    float(when), float(confidence), relay_token, int(relay_operator_edited),
                    native_heard_turn, float(when), reminder_source, discovery_subject,
                ),
            )
            # Keep a bounded episodic store; rich long term semantic memory can
            # be layered later without changing the per-robot provenance contract.
            db.execute(
                """DELETE FROM memories WHERE event_id IN (
                     SELECT event_id FROM memories
                     ORDER BY observed_at DESC, event_id DESC LIMIT -1 OFFSET 250
                   )"""
            )
            if cursor.rowcount != 1:
                return None
            # An old but previously unseen episode can be inserted and
            # immediately evicted by the 250-row retention policy. Report
            # persisted evidence, not merely a successful INSERT, so callers
            # cannot share a fact the eyewitness pet no longer remembers.
            retained = db.execute(
                "SELECT 1 FROM memories WHERE event_id=?", (event_id,),
            ).fetchone() is not None
            if retained and camera_provenance is not None:
                identity = camera_provenance.source_identity
                db.execute(
                    """INSERT INTO camera_provenance
                       (event_id,mac_received_at,interpreted_at,
                        device_boot,device_frame,device_complete_us)
                       VALUES (?,?,?,?,?,?)""",
                    (event_id, camera_provenance.received_at,
                     camera_provenance.interpreted_at,
                     identity[0] if identity is not None else None,
                     identity[1] if identity is not None else None,
                     str(identity[2]) if identity is not None else None),
                )
            if can_commit is not None and not can_commit():
                db.rollback()
                return None
            if not retained:
                return None
            matched: tuple[StandingIntent, ...] = ()
            if reminder_source is not None and self._witnessed_episode_revision_tx(
                db, robot_id, event_id,
            ) == (summary.strip(), 0):
                matched = self._eligible_standing_intents(
                    db, robot_id, _reminder_evidence(
                        reminder_source, kind, camera_provenance is not None,
                        summary.strip(), discovery_subject,
                    ),
                )
            return StoredObservation(event_id, matched)

    def retract_peer_copy(
        self, robot_id: str, event_id: str, relay_token: str,
    ) -> bool:
        """Conditionally undo an internal relay without an operator tombstone.

        The unique pending-insert receipt protects newer copies and explicit
        corrections from a late cancelled sharing task.
        """
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid memory event ID")
        if type(relay_token) is not str or _RELAY_TOKEN.fullmatch(relay_token) is None:
            raise ValueError("Invalid secondhand relay receipt")
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            return db.execute(
                """DELETE FROM memories
                   WHERE event_id=? AND witnessed=0 AND relay_token=?""",
                (event_id, relay_token),
            ).rowcount == 1

    def get_episode(self, robot_id: str, event_id: str) -> Memory | None:
        """Look up one retained episode by ID without leaking peer history.

        An event can be older than the 50-row recent-view cap while still
        present in the complete 250-row per-pet store. This read does not
        resurrect deleted or trimmed episodes.
        """
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid memory event ID")
        with self._connect(robot_id) as db:
            row = db.execute(
                """SELECT event_id,source_robot,witnessed,kind,summary,
                          observed_at,confidence,COALESCE(operator_edited,0)
                   FROM memories
                   WHERE event_id=?""",
                (event_id,),
            ).fetchone()
        if row is None:
            return None
        event, source, witnessed, kind, summary, at, score, op_edited = row
        return Memory(robot_id, event, source, bool(witnessed) and kind not in PEER_MEMORY_KINDS,
                      kind, summary, at, score, bool(op_edited))

    @staticmethod
    def _edit_applied(db: sqlite3.Connection, event_id: str, target: str) -> bool:
        return db.execute(
            "SELECT 1 FROM turn_edit_receipts WHERE event_id=? AND target=?", (event_id, target),
        ).fetchone() is not None

    @staticmethod
    def _record_edit(db: sqlite3.Connection, event_id: str, target: str) -> None:
        db.execute("INSERT INTO turn_edit_receipts VALUES (?, ?)", (event_id, target))

    def event_replay_fenced(self, robot_id: str, event_id: str) -> bool:
        """Skip a forgotten event or an edit committed before a lost reply."""
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid memory event ID")
        with self._connect(robot_id) as db:
            return db.execute(
                """SELECT 1 FROM deleted_episode_ids WHERE event_id=?
                   UNION ALL SELECT 1 FROM turn_edit_receipts WHERE event_id=? LIMIT 1""",
                (event_id, event_id),
            ).fetchone() is not None

    def witnessed_episode_revision(
        self, robot_id: str, event_id: str,
    ) -> tuple[str, int] | None:
        """Return one retained eyewitness summary and edit/delete generation.

        A pending automatic text fanout must not publish an old description
        after the operator changes or deletes the source. Both fields come
        from one private SQLite read; no peer's memories are inspected.
        """
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid memory event ID")
        with self._connect(robot_id) as db:
            return self._witnessed_episode_revision_tx(db, robot_id, event_id)

    @staticmethod
    def _witnessed_episode_revision_tx(
        db: sqlite3.Connection, robot_id: str, event_id: str,
    ) -> tuple[str, int] | None:
        excluded_kinds = (*FICTIONAL_MEMORY_KINDS, *PEER_MEMORY_KINDS)
        marks = ",".join("?" for _ in excluded_kinds)
        row = db.execute(
            f"""SELECT m.summary, COALESCE(e.generation,0)
               FROM memories AS m
               LEFT JOIN episode_mutations AS e ON e.event_id=m.event_id
               WHERE m.event_id=? AND m.source_robot=? AND m.witnessed=1
               AND m.kind NOT IN ({marks})""",
            (event_id, robot_id, *excluded_kinds),
        ).fetchone()
        return (str(row[0]), int(row[1])) if row is not None else None

    def get_camera_provenance(
        self, robot_id: str, event_id: str,
    ) -> CameraProvenance | None:
        """Read only an active camera episode from one pet's local database."""
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid memory event ID")
        with self._connect(robot_id) as db:
            row = db.execute(
                """SELECT p.mac_received_at,p.interpreted_at,
                          p.device_boot,p.device_frame,p.device_complete_us,
                          m.observed_at,m.kind
                   FROM camera_provenance AS p JOIN memories AS m
                   ON p.event_id=m.event_id WHERE p.event_id=?""",
                (event_id,),
            ).fetchone()
        if row is None:
            return None
        received, interpreted, boot, frame, complete, observed, kind = row
        if kind in FICTIONAL_MEMORY_KINDS:
            raise ValueError("Invalid persisted camera provenance for fictional memory")
        # SQLite affinity is not strict validation. Do not normalize a
        # damaged legacy receipt into a different device/frame identity,
        # or silently relay it as an episode without camera provenance.
        if (any(type(value) not in (int, float)
                for value in (received, interpreted, observed))
                or not 0 <= received <= interpreted < 1e12
                or not 0 <= observed < 1e12
                or abs(observed - received) > 0.01):
            raise ValueError("Invalid persisted camera chronology")
        if (boot, frame, complete) == (None, None, None):
            return CameraProvenance(received, interpreted)
        if (type(boot) is not int or not 0 <= boot <= 0xffffffff
                or type(frame) is not int or not 1 <= frame <= 0xffffffff
                or type(complete) is not str or not 1 <= len(complete) <= 20
                or not complete.isascii() or not complete.isdigit()
                or complete.startswith("0") or int(complete) > 0xffffffffffffffff):
            raise ValueError("Invalid persisted camera identity")
        return CameraProvenance(received, interpreted, (boot, frame, int(complete)))

    def recent(
        self, robot_id: str, *, limit: int = 12, own_only: bool = False,
        exclude_native_turn: str = "",
        speech_scope: str | None = None,
        since: float | None = None, until: float | None = None,
    ) -> list[Memory]:
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Limit must be 1..50")
        if type(own_only) is not bool:
            raise ValueError("own_only must be a bool")
        if speech_scope not in (None, "human", "conversation"):
            raise ValueError("Invalid speech scope")
        min_observed, before_observed = _validate_time_bounds(since, until)
        max_observed = time.time() + 60.0
        with self._connect(robot_id) as db:
            if speech_scope:
                # The native recent answer has two slots. Take the newest
                # from each side of a conversation before a second reply.
                rows = db.execute(
                    """SELECT event_id,source_robot,witnessed,kind,summary,observed_at,confidence,
                              COALESCE(operator_edited,0)
                       FROM memories
                       WHERE native_heard_turn IS NOT ?
                         AND observed_at >= ? AND observed_at <= ?
                         AND (? IS NULL OR observed_at < ?)
                         AND (kind='heard_human'
                              OR (? AND kind IN ('own_utterance','peer_utterance')))
                         AND (? OR (witnessed=1 AND source_robot=? AND kind!='peer_utterance'))
                       ORDER BY row_number() OVER (
                           PARTITION BY kind='heard_human' ORDER BY observed_at DESC,event_id DESC
                       ),observed_at DESC,event_id DESC LIMIT ?""",
                    (exclude_native_turn, min_observed, max_observed,
                     before_observed, before_observed, speech_scope == "conversation",
                     not own_only, robot_id, limit),
                ).fetchall()
            elif own_only:
                rows = db.execute(
                    """SELECT event_id,source_robot,witnessed,kind,summary,observed_at,confidence,
                              COALESCE(operator_edited,0)
                       FROM memories
                       WHERE native_heard_turn IS NOT ?
                         AND observed_at >= ? AND observed_at <= ?
                       AND (? IS NULL OR observed_at < ?)
                       AND witnessed=1 AND source_robot=?
                       AND kind NOT IN (?,?,?)
                       ORDER BY observed_at DESC,event_id DESC LIMIT ?""",
                    (exclude_native_turn, min_observed, max_observed,
                     before_observed, before_observed, robot_id, *PEER_MEMORY_KINDS, limit),
                ).fetchall()
            else:
                rows = db.execute(
                    """SELECT event_id,source_robot,witnessed,kind,summary,observed_at,confidence,
                              COALESCE(operator_edited,0)
                       FROM memories
                       WHERE native_heard_turn IS NOT ?
                         AND observed_at >= ? AND observed_at <= ?
                       AND (? IS NULL OR observed_at < ?)
                       ORDER BY observed_at DESC,event_id DESC LIMIT ?""",
                    (exclude_native_turn, min_observed, max_observed, before_observed,
                     before_observed, limit),
                ).fetchall()
        return [
            Memory(robot_id, event_id, source, bool(witnessed) and kind not in PEER_MEMORY_KINDS,
                   kind, summary, at, score, bool(op_edited))
            for event_id, source, witnessed, kind, summary, at, score, op_edited in rows
        ]

    def recent_own_utterances(self, robot_id: str) -> list[Memory]:
        """Select the last 12 unchanged sends for novelty, not extra prompt text."""
        with self._connect(robot_id) as db:
            now = time.time()
            # The mutation ledger includes reservations and reaffirmations.
            # Conservatively omit them: we cannot attest the original wording.
            rows = db.execute(
                """SELECT m.event_id,m.summary,m.observed_at,m.confidence
                   FROM memories AS m
                   WHERE m.source_robot=? AND m.witnessed=1 AND m.kind='own_utterance'
                     AND m.observed_at BETWEEN ? AND ?
                     AND NOT EXISTS (
                         SELECT 1 FROM episode_mutations AS e WHERE e.event_id=m.event_id
                     )
                   ORDER BY m.observed_at DESC,m.event_id DESC LIMIT 12""",
                (robot_id, now - SENT_HISTORY_WINDOW_S, now),
            ).fetchall()
        return [
            Memory(robot_id, event, robot_id, True, "own_utterance", summary, at, score)
            for event, summary, at, score in rows
        ]

    def search(
        self, robot_id: str, query: str, *, limit: int = 6, own_only: bool = False,
        exclude_native_turn: str = "",
        speech_scope: str | None = None,
        since: float | None = None, until: float | None = None,
        exclude_event_id: str = "",
    ) -> list[Memory]:
        """Search only this pet's SQLite FTS5 index; never mix peer memories.

        Porter unicode61 and BM25 are the proven local SQLite implementation.
        Stored confidence, witnessed/secondhand provenance and event age
        remain secondary ranking signals. Empty matches invent nothing.
        """
        if type(robot_id) is not str or robot_id not in self.robot_ids:
            raise ValueError("Unknown robot memory identity")
        if type(own_only) is not bool:
            raise ValueError("own_only must be a bool")
        if speech_scope not in (None, "human", "conversation"):
            raise ValueError("Invalid speech scope")
        if type(exclude_event_id) is not str or (
            exclude_event_id and not _EVENT_ID.fullmatch(exclude_event_id)
        ):
            raise ValueError("Invalid excluded memory event id")
        min_observed, before_observed = _validate_time_bounds(since, until)
        _validate_memory_text(query, 240, "Bounded memory question and limit required")
        if type(limit) is not int or not 1 <= limit <= 12:
            raise ValueError("Bounded memory question and limit required")
        expression = _fts_query(query)
        if not expression:
            return []
        now = time.time()
        with self._connect(robot_id) as db:
            owner_filter = ""
            args: tuple[object, ...] = (expression,)
            if own_only:
                owner_filter = "AND m.witnessed=1 AND m.source_robot=? AND m.kind NOT IN (?,?,?)"
                args += (robot_id, *PEER_MEMORY_KINDS)
            if exclude_native_turn:
                owner_filter += " AND m.native_heard_turn IS NOT ?"
                args += (exclude_native_turn,)
            rows = db.execute(
                f"""SELECT m.event_id,m.source_robot,m.witnessed,m.kind,m.summary,
                           m.observed_at,m.confidence,bm25(memories_fts,1.0,0.5),
                           COALESCE(m.operator_edited,0),
                           COALESCE(m.last_access_at,m.observed_at),
                           COALESCE(m.access_count,1)
                    FROM memories_fts
                    JOIN memories AS m ON m.rowid = memories_fts.rowid
                    WHERE memories_fts MATCH ? {owner_filter}
                    AND m.event_id != ?
                    AND m.observed_at >= ? AND (? IS NULL OR m.observed_at < ?)
                    AND (? IS NULL OR m.kind='heard_human'
                         OR (? AND m.kind IN ('own_utterance','peer_utterance'))) LIMIT 250""",
                (*args, exclude_event_id, min_observed, before_observed, before_observed,
                 speech_scope, speech_scope == "conversation"),
            ).fetchall()
            rows = _filter_speech_rows(rows, expression, speech_scope)
            results = _rank_search_rows(
                robot_id, rows, now=now, limit=limit, own_only=own_only, query=query,
            )
            if results:
                returned_ids = [entry.event_id for entry in results]
                marks = ",".join("?" for _ in returned_ids)
                # Access history informs later ranking but must not delay this recall.
                # This connection is dedicated to this call; leave normal read waits intact.
                db.execute("PRAGMA busy_timeout=0")
                try:
                    with db:
                        db.execute(
                            f"""UPDATE memories
                                SET last_access_at = ?,
                                    access_count = COALESCE(access_count, 1) + 1
                                WHERE event_id IN ({marks})
                                  AND NOT EXISTS (
                                    SELECT 1 FROM deleted_episode_ids d
                                    WHERE d.event_id = memories.event_id
                                  )""",
                            (now, *returned_ids),
                        )
                except sqlite3.OperationalError as error:
                    # The transaction context also rolls back a contended commit.
                    code = getattr(error, "sqlite_errorcode", 0) & 0xFF
                    if code not in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
                        raise
        return results

    def reserve_core_fact_mutation(
        self, robot_id: str, slot: str, value: str | None = None,
    ) -> int:
        """Order one operator request before its asynchronous SQLite write."""
        if type(robot_id) is not str or robot_id not in self.robot_ids:
            raise ValueError("Unknown robot memory identity")
        if type(slot) is not str or not _CORE_SLOT.fullmatch(slot):
            raise ValueError("Invalid core memory slot")
        if value is not None:
            _validate_memory_text(value, 200, "Invalid bounded core memory value")
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            return self._advance_core_mutation(db, slot)

    @staticmethod
    def _advance_core_mutation(db: sqlite3.Connection, slot: str) -> int:
        old = db.execute(
            "SELECT generation FROM core_fact_mutations WHERE slot=?", (slot,)
        ).fetchone()
        if old is None:
            count = db.execute("SELECT COUNT(*) FROM core_fact_mutations").fetchone()[0]
            if count >= 4096:
                raise ValueError("Core memory mutation ledger capacity reached")
        if old is not None and old[0] >= _MAX_MUTATION_GENERATION:
            raise ValueError("Core memory generation exhausted")
        generation = 1 if old is None else old[0] + 1
        db.execute(
            """INSERT INTO core_fact_mutations(slot,generation) VALUES (?,?)
               ON CONFLICT(slot) DO UPDATE SET generation=excluded.generation""",
            (slot, generation),
        )
        return generation

    @classmethod
    def _require_core_mutation(
        cls, db: sqlite3.Connection, slot: str, generation: int | None,
    ) -> None:
        if generation is None:
            cls._advance_core_mutation(db, slot)
            return
        if type(generation) is not int or not 1 <= generation <= _MAX_MUTATION_GENERATION:
            raise ValueError("Invalid core memory mutation generation")
        current = db.execute(
            "SELECT generation FROM core_fact_mutations WHERE slot=?", (slot,)
        ).fetchone()
        if current != (generation,):
            raise CoreMemoryMutationSuperseded(
                "A newer operator memory mutation superseded this request"
            )

    def set_core_fact(
        self, robot_id: str, slot: str, value: str, *,
        mutation_generation: int | None = None,
    ) -> bool:
        """Curate one long-lived preference; ONLY operator API may invoke.

        No model/tool automatically edits identity, user preferences or safety
        policy. This bounded core is separate from ephemeral episodes.
        """
        if type(robot_id) is not str or robot_id not in self.robot_ids:
            raise ValueError("Unknown robot memory identity")
        if type(slot) is not str or not _CORE_SLOT.fullmatch(slot):
            raise ValueError("Invalid core memory slot")
        _validate_memory_text(value, 200, "Invalid bounded core memory value")
        clean = " ".join(value.split())
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_core_mutation(db, slot, mutation_generation)
            old = db.execute(
                "SELECT value FROM core_facts WHERE slot=?", (slot,)
            ).fetchone()
            if old is None and db.execute(
                "SELECT count(*) FROM core_facts"
            ).fetchone()[0] >= 24:
                raise ValueError("Robot core memory limited to 24 slots")
            if old is not None and old[0] == clean:
                return False
            db.execute(
                """INSERT INTO core_facts (slot,value,updated_at)
                   VALUES (?,?,?)
                   ON CONFLICT(slot) DO UPDATE SET
                       value=excluded.value,updated_at=excluded.updated_at""",
                (slot, clean, time.time()),
            )
            return True

    def core_facts(self, robot_id: str, *, limit: int = 12) -> list[CoreFact]:
        if type(limit) is not int or not 1 <= limit <= 24:
            raise ValueError("Core memory limit must be 1..24")
        with self._connect(robot_id) as db:
            rows = db.execute(
                """SELECT slot,value,updated_at FROM core_facts
                   ORDER BY updated_at DESC,slot ASC LIMIT ?""", (limit,)
            ).fetchall()
        return [CoreFact(robot_id, slot, value, at)
                for slot, value, at in rows]

    def forget_core_fact(
        self, robot_id: str, slot: str, *,
        mutation_generation: int | None = None,
    ) -> bool:
        if type(slot) is not str or not _CORE_SLOT.fullmatch(slot):
            raise ValueError("Invalid core memory slot")
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_core_mutation(db, slot, mutation_generation)
            return db.execute(
                "DELETE FROM core_facts WHERE slot=?", (slot,)
            ).rowcount == 1

    def reserve_episode_mutation(
        self, robot_id: str, event_id: str, summary: str | None = None,
    ) -> int:
        """Order the authenticated request before its offloaded SQLite write."""
        if type(robot_id) is not str or robot_id not in self.robot_ids:
            raise ValueError("Unknown robot memory identity")
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid memory event ID")
        if summary is not None:
            _validate_memory_text(summary, 300, "Bounded nonempty description required")
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            return self._advance_episode_mutation(db, event_id)

    @staticmethod
    def _sealed_absent_episode(db: sqlite3.Connection, event_id: str) -> bool:
        """Under the writer lease, a sealed store can never acquire this episode."""
        return (
            db.execute(
                "SELECT writes_sealed FROM deletion_fence_guard WHERE singleton=1"
            ).fetchone() == (1,)
            and db.execute(
                "SELECT 1 FROM memories WHERE event_id=?", (event_id,),
            ).fetchone() is None
        )

    @staticmethod
    def _seal_episode_mutation_budget(db: sqlite3.Connection) -> None:
        """Seal new episodes before an unbounded reservation ledger can grow."""
        db.execute(
            """UPDATE deletion_fence_guard SET writes_sealed=1
               WHERE singleton=1 AND writes_sealed=0
                 AND (SELECT COUNT(*) FROM episode_mutations) >= ?""",
            (_MAX_EPISODE_MUTATION_IDS,),
        )

    @classmethod
    def _advance_episode_mutation(cls, db: sqlite3.Connection, event_id: str) -> int:
        old = db.execute(
            "SELECT generation FROM episode_mutations WHERE event_id=?",
            (event_id,),
        ).fetchone()
        if old is None and cls._sealed_absent_episode(db, event_id):
            # No retained row or earlier mutation to fence, and remember()
            # cannot insert this ID after the permanent seal. Reuse a no-op
            # receipt rather than growing the ledger for arbitrary absent IDs.
            return 1
        if old is not None and old[0] >= _MAX_MUTATION_GENERATION:
            raise ValueError("Episode memory generation exhausted")
        generation = 1 if old is None else old[0] + 1
        db.execute(
            """INSERT INTO episode_mutations(event_id,generation) VALUES (?,?)
               ON CONFLICT(event_id) DO UPDATE SET generation=excluded.generation""",
            (event_id, generation),
        )
        if old is None:
            cls._seal_episode_mutation_budget(db)
        return generation

    @classmethod
    def _require_episode_mutation(
        cls, db: sqlite3.Connection, event_id: str, generation: int | None,
    ) -> None:
        if generation is None:
            # Direct local corrections and safety deletions also retire an
            # older pending API correction without losing their semantics.
            cls._advance_episode_mutation(db, event_id)
            return
        if type(generation) is not int or not 1 <= generation <= _MAX_MUTATION_GENERATION:
            raise ValueError("Invalid episode memory mutation generation")
        current = db.execute(
            "SELECT generation FROM episode_mutations WHERE event_id=?",
            (event_id,),
        ).fetchone()
        if (current is None and generation == 1
                and cls._sealed_absent_episode(db, event_id)):
            return
        if current != (generation,):
            raise EpisodeMemoryMutationSuperseded(
                "A newer operator episode mutation superseded this request"
            )

    def correct_episode(
        self, robot_id: str, event_id: str, summary: str, *,
        mutation_generation: int | None = None,
    ) -> bool:
        """Correct local episode text without rewriting its evidence provenance."""
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid memory event ID")
        _validate_memory_text(summary, 300, "Bounded nonempty description required")
        clean = summary.strip()
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                "SELECT summary FROM memories WHERE event_id=?", (event_id,)
            ).fetchone()
            if (
                current is None and mutation_generation is None
                and db.execute(
                    "SELECT 1 FROM episode_mutations WHERE event_id=?", (event_id,)
                ).fetchone() is None
            ):
                # A direct correction of an unknown episode has no row or
                # earlier reservation to retire. Do not grow the ledger.
                return False
            self._require_episode_mutation(db, event_id, mutation_generation)
            if current is None:
                return False
            # The corrected row may later be evicted by ordinary retention.
            # Persist its replay prohibition in the same writer transaction.
            self._fence_episode_replay(db, event_id)
            if current[0] == clean:
                # Human reaffirmation is no longer owned by a stale relay.
                db.execute(
                    "UPDATE memories SET relay_token=NULL "
                    "WHERE event_id=? AND relay_token IS NOT NULL", (event_id,),
                )
                return False
            self._retract_observations(db, robot_id, [event_id])
            # Only the operator-correctable description changes. Event identity,
            # source, firsthand/peer attribution, kind, time and confidence stay
            # immutable, and the existing FTS UPDATE trigger refreshes search.
            return db.execute(
                "UPDATE memories SET summary=?,relay_token=NULL,operator_edited=1,"
                "discovery_subject=NULL "
                "WHERE event_id=?",
                (clean, event_id),
            ).rowcount == 1

    @staticmethod
    def _require_unsealed_event_write(db: sqlite3.Connection) -> None:
        # A bounded tombstone table cannot faithfully represent an unbounded
        # set. Once sealed, absence of a fence no longer proves an event is safe.
        if db.execute(
            "SELECT writes_sealed FROM deletion_fence_guard WHERE singleton=1"
        ).fetchone() != (0,):
            raise MemoryWriteSealed(
                "Private event-linked writes sealed after deletion fence budget"
            )

    @staticmethod
    def _source_event_replay_fenced(db: sqlite3.Connection, event_id: str) -> bool:
        return db.execute(
            "SELECT 1 FROM deleted_episode_ids WHERE event_id=?", (event_id,),
        ).fetchone() is not None

    @classmethod
    def _require_source_event_not_forgotten(
        cls, db: sqlite3.Connection, source_event_id: str,
    ) -> None:
        if cls._source_event_replay_fenced(db, source_event_id):
            raise ValueError("Source event was forgotten")

    @classmethod
    def _require_event_write(
        cls, db: sqlite3.Connection, source_event_id: str | None,
    ) -> None:
        if source_event_id is None:
            return
        if type(source_event_id) is not str or not _EVENT_ID.fullmatch(source_event_id):
            raise ValueError("Invalid source_event_id")
        cls._require_source_event_not_forgotten(db, source_event_id)
        cls._require_unsealed_event_write(db)

    @staticmethod
    def _fence_episode_replay(db: sqlite3.Connection, event_id: str) -> None:
        """Record an operator edit under the caller's BEGIN IMMEDIATE lease."""
        if db.execute(
            "SELECT writes_sealed FROM deletion_fence_guard WHERE singleton=1"
        ).fetchone() != (0,):
            return
        db.execute(
            "INSERT OR IGNORE INTO deleted_episode_ids(event_id) VALUES (?)",
            (event_id,),
        )
        if db.execute(
            "SELECT COUNT(*) FROM deleted_episode_ids"
        ).fetchone()[0] >= _MAX_DELETED_EPISODE_IDS:
            # Never evict a replay fence. After saturation even an unrecorded
            # edit is safe because all new episode inserts are prohibited.
            db.execute(
                "UPDATE deletion_fence_guard SET writes_sealed=1 WHERE singleton=1"
            )

    def forget_episode(
        self, robot_id: str, event_id: str, *,
        mutation_generation: int | None = None,
        if_insert_token: str | None = None,
    ) -> bool:
        """Forget locally, conditionally for a stale speech worker's own insert."""
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid memory event ID")
        with self._standing_target_mutation(robot_id, request_ids=(event_id,)):
            with self._connect(robot_id) as db:
                db.execute("BEGIN IMMEDIATE")
                # Check ownership before advancing the mutation ledger or replay fence.
                if if_insert_token is not None and db.execute(
                    "SELECT 1 FROM memories WHERE event_id=? AND relay_token=?",
                    (event_id, self._insert_receipt(if_insert_token)),
                ).fetchone() is None:
                    return False
                self._require_episode_mutation(db, event_id, mutation_generation)
                # A forget arriving before a slow writer still fences that ID.
                self._fence_episode_replay(db, event_id)
                deleted = db.execute(
                    "DELETE FROM memories WHERE event_id=?", (event_id,)
                ).rowcount == 1
                _, prior_intents = self._forget_linked_context_tx(db, robot_id, [event_id])
            self._retire_standing_targets(prior_intents)
            return deleted

    def count(self, robot_id: str) -> int:
        with self._connect(robot_id) as db:
            return int(db.execute("SELECT count(*) FROM memories").fetchone()[0])

    @staticmethod
    def _semantic_fact_row(robot_id: str, row: tuple[object, ...]) -> SemanticFact:
        return SemanticFact(
            robot_id=robot_id,
            fact_key=str(row[0]),
            predicate=str(row[1]),
            value=str(row[2]),
            status=str(row[3]),
            confidence=float(row[4]),
            consent_epoch=int(row[5]),
            first_verified_at=float(row[6]),
            last_verified_at=float(row[7]),
            observation_count=int(row[8]),
            superseded_by=str(row[9]) if row[9] is not None else None,
        )

    @staticmethod
    def _validate_semantic_inputs(
        fact_key: str,
        predicate: str,
        value: str,
        confidence: float,
        consent_epoch: int,
        verified_at: float,
    ) -> None:
        if type(fact_key) is not str or not re.fullmatch(r"[a-z0-9_.:-]{1,64}", fact_key):
            raise ValueError("Invalid semantic fact key")
        if type(predicate) is not str or not re.fullmatch(r"[a-z0-9_.:-]{1,64}", predicate):
            raise ValueError("Invalid semantic predicate")
        _validate_memory_text(value, 200, "Invalid bounded core memory value")
        if type(confidence) not in (int, float) or not 0.0 <= confidence <= 1.0:
            raise ValueError("Invalid confidence value")
        if type(consent_epoch) is not int or consent_epoch < 0:
            raise ValueError("Invalid consent epoch")
        if (
            type(verified_at) not in (int, float)
            or not math.isfinite(verified_at)
            or verified_at <= 0
        ):
            raise ValueError("Invalid verification timestamp")

    def _consolidate_semantic_fact_tx(
        self,
        db: sqlite3.Connection,
        robot_id: str,
        *,
        fact_key: str,
        predicate: str,
        value: str,
        source_event_ids: list[str] | tuple[str, ...],
        confidence: float,
        consent_epoch: int,
        verified_at: float,
        protected_key: str | None = None,
    ) -> SemanticFact | None:
        self._validate_semantic_inputs(
            fact_key, predicate, value, confidence, consent_epoch, verified_at
        )
        if db.execute(
            "SELECT 1 FROM retired_semantic_facts WHERE fact_key=?",
            (fact_key,),
        ).fetchone() is not None:
            return None
        unique_ids = [
            eid for eid in dict.fromkeys(source_event_ids)
            if type(eid) is str and _EVENT_ID.fullmatch(eid)
        ]
        if not unique_ids:
            return None
        clean_value = " ".join(value.split())[:200]
        placeholders = ",".join("?" for _ in unique_ids)
        excluded_kinds = FICTIONAL_MEMORY_KINDS + PEER_MEMORY_KINDS
        kind_placeholders = ",".join("?" for _ in excluded_kinds)
        # Feedback is authorized in an earlier transaction. Once the replay
        # fence seals, an unlisted retained episode may already be forgotten.
        qualified = [
            row[0]
            for row in db.execute(
                f"""SELECT event_id FROM memories
                     WHERE event_id IN ({placeholders})
                       AND source_robot=?
                       AND witnessed=1
                       AND kind NOT IN ({kind_placeholders})
                       AND NOT EXISTS (
                         SELECT 1 FROM deleted_episode_ids d
                          WHERE d.event_id = memories.event_id
                       )
                       AND (? <> 'operator_feedback' OR EXISTS (
                         SELECT 1 FROM deletion_fence_guard
                          WHERE singleton=1 AND writes_sealed=0
                       ))""",
                (*unique_ids, robot_id, *excluded_kinds, predicate),
            ).fetchall()
        ]
        if not qualified:
            return None
        existing = db.execute(
            """SELECT first_verified_at, last_verified_at, status,
                      predicate, value, consent_epoch
                 FROM semantic_facts WHERE fact_key=?""",
            (fact_key,),
        ).fetchone()
        if existing is not None:
            if str(existing[2]) == "superseded":
                return None
            if (str(existing[3]), str(existing[4]), int(existing[5])) != (
                predicate, clean_value, consent_epoch
            ):
                return None
        for eid in qualified:
            db.execute(
                "INSERT OR IGNORE INTO semantic_fact_sources(fact_key, event_id) VALUES (?, ?)",
                (fact_key, eid),
            )
        obs_count = int(
            db.execute(
                "SELECT COUNT(*) FROM semantic_fact_sources WHERE fact_key=?",
                (fact_key,),
            ).fetchone()[0]
        )
        if existing is None:
            total = int(db.execute("SELECT COUNT(*) FROM semantic_facts").fetchone()[0])
            if total >= 64:
                evict = db.execute(
                    """SELECT fact_key, status, superseded_by FROM semantic_facts
                       WHERE (? IS NULL OR fact_key <> ?)
                       ORDER BY (status='active') ASC, last_verified_at ASC, fact_key ASC
                       LIMIT 1""",
                    (protected_key, protected_key),
                ).fetchone()
                if evict is not None:
                    if str(evict[1]) == "superseded":
                        db.execute(
                            "INSERT OR REPLACE INTO retired_semantic_facts"
                            "(fact_key, superseded_by) VALUES (?, ?)",
                            (evict[0], str(evict[2] or "")),
                        )
                    db.execute(
                        "DELETE FROM semantic_fact_sources WHERE fact_key=?",
                        (evict[0],),
                    )
                    db.execute("DELETE FROM semantic_facts WHERE fact_key=?", (evict[0],))
            first_at = float(verified_at)
            last_at = float(verified_at)
        else:
            first_at = min(float(existing[0]), float(verified_at))
            last_at = max(float(existing[1]), float(verified_at))
        db.execute(
            """INSERT INTO semantic_facts (
                   fact_key, predicate, value, status, confidence, consent_epoch,
                   first_verified_at, last_verified_at, observation_count, superseded_by
               ) VALUES (?, ?, ?, 'active', ?, ?, ?, ?, ?, NULL)
               ON CONFLICT(fact_key) DO UPDATE SET
                   predicate=excluded.predicate,
                   value=excluded.value,
                   status='active',
                   confidence=excluded.confidence,
                   consent_epoch=excluded.consent_epoch,
                   first_verified_at=excluded.first_verified_at,
                   last_verified_at=excluded.last_verified_at,
                   observation_count=excluded.observation_count,
                   superseded_by=NULL""",
            (
                fact_key,
                predicate,
                clean_value,
                float(confidence),
                consent_epoch,
                first_at,
                last_at,
                obs_count,
            ),
        )
        row = db.execute(
            """SELECT fact_key, predicate, value, status, confidence, consent_epoch,
                      first_verified_at, last_verified_at, observation_count, superseded_by
                 FROM semantic_facts WHERE fact_key=?""",
            (fact_key,),
        ).fetchone()
        return self._semantic_fact_row(robot_id, row) if row is not None else None

    def consolidate_semantic_fact(
        self,
        robot_id: str,
        *,
        fact_key: str,
        predicate: str,
        value: str,
        source_event_ids: list[str] | tuple[str, ...],
        confidence: float,
        consent_epoch: int,
        verified_at: float,
    ) -> SemanticFact | None:
        """Consolidate distinct firsthand verified episodes without mutating CoreFact."""
        self._validate_semantic_inputs(
            fact_key, predicate, value, confidence, consent_epoch, verified_at
        )
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            return self._consolidate_semantic_fact_tx(
                db,
                robot_id,
                fact_key=fact_key,
                predicate=predicate,
                value=value,
                source_event_ids=source_event_ids,
                confidence=confidence,
                consent_epoch=consent_epoch,
                verified_at=verified_at,
            )

    def contract_semantic_fact(self, robot_id: str, *, fact_key: str) -> bool:
        """AGM contraction: retire an active derived belief without inventing a replacement."""
        if type(fact_key) is not str or not re.fullmatch(r"[a-z0-9_.:-]{1,64}", fact_key):
            raise ValueError("Invalid semantic fact key")
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            return (
                db.execute(
                    """UPDATE semantic_facts
                          SET status='contracted'
                        WHERE fact_key=? AND status='active'""",
                    (fact_key,),
                ).rowcount
                == 1
            )

    def supersede_semantic_fact(
        self,
        robot_id: str,
        *,
        old_fact_key: str,
        new_fact_key: str,
        predicate: str,
        value: str,
        source_event_ids: list[str] | tuple[str, ...],
        confidence: float,
        consent_epoch: int,
        verified_at: float,
    ) -> SemanticFact | None:
        """Retire prior belief while consolidating replacement in one transaction."""
        if (
            type(old_fact_key) is not str
            or not re.fullmatch(r"[a-z0-9_.:-]{1,64}", old_fact_key)
        ):
            raise ValueError("Invalid semantic fact key")
        self._validate_semantic_inputs(
            new_fact_key, predicate, value, confidence, consent_epoch, verified_at
        )
        if new_fact_key == old_fact_key:
            return None
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute(
                "SELECT 1 FROM semantic_facts WHERE fact_key=? AND status='active'",
                (old_fact_key,),
            ).fetchone() is None:
                return None
            replacement = self._consolidate_semantic_fact_tx(
                db,
                robot_id,
                fact_key=new_fact_key,
                predicate=predicate,
                value=value,
                source_event_ids=source_event_ids,
                confidence=confidence,
                consent_epoch=consent_epoch,
                verified_at=verified_at,
                protected_key=old_fact_key,
            )
            if replacement is None:
                return None
            updated = db.execute(
                """UPDATE semantic_facts
                      SET status='superseded', superseded_by=?
                    WHERE fact_key=? AND fact_key<>? AND status='active'""",
                (new_fact_key, old_fact_key, new_fact_key),
            ).rowcount
            if updated != 1:
                db.rollback()
                return None
            db.execute(
                "INSERT OR REPLACE INTO retired_semantic_facts"
                "(fact_key, superseded_by) VALUES (?, ?)",
                (old_fact_key, new_fact_key),
            )
            return replacement

    def active_semantic_facts(
        self,
        robot_id: str,
        *,
        predicate: str | None = None,
        consent_epoch: int | None = None,
        limit: int = 24,
    ) -> list[SemanticFact]:
        if type(limit) is not int or not 1 <= limit <= 64:
            raise ValueError("Invalid semantic fact query limit")
        clauses = ["status='active'"]
        params: list[object] = []
        if predicate is not None:
            clauses.append("predicate=?")
            params.append(predicate)
        if consent_epoch is not None:
            clauses.append("consent_epoch=?")
            params.append(consent_epoch)
        where_sql = " AND ".join(clauses)
        params.append(limit)
        with self._connect(robot_id) as db:
            rows = db.execute(
                f"""SELECT fact_key, predicate, value, status, confidence, consent_epoch,
                           first_verified_at, last_verified_at, observation_count, superseded_by
                      FROM semantic_facts
                     WHERE {where_sql}
                     ORDER BY last_verified_at DESC, fact_key ASC
                     LIMIT ?""",
                tuple(params),
            ).fetchall()
            return [self._semantic_fact_row(robot_id, row) for row in rows]

    # --- Helpers for standing intents, ideas, outcomes, habits, behavior ---

    @staticmethod
    def _coerce_now(now: float | None) -> float:
        ts = time.time() if now is None else now
        if type(ts) not in (int, float) or not math.isfinite(ts) or ts < 0:
            raise ValueError("Invalid timestamp")
        return float(ts)

    @staticmethod
    def _validate_entity_id(value: str, label: str = "ID") -> str:
        if type(value) is not str or not _ENTITY_ID.fullmatch(value):
            raise ValueError(f"Invalid {label}")
        return value

    @staticmethod
    def _validate_brief_text(value: object, limit: int, label: str) -> str:
        _validate_memory_text(value, limit, f"Invalid {label}")
        assert isinstance(value, str)
        if _RAW_MEDIA_MARKER.search(value):
            raise ValueError(f"{label} must not contain raw media data")
        return value.strip()

    @staticmethod
    def _reject_forbidden_habit_key(key: str) -> None:
        if type(key) is not str or not _SAFE_KEY.fullmatch(key):
            raise ValueError("Invalid habit key")
        tokens = set(re.split(r"[_.:-]+", key.casefold()))
        if tokens & _FORBIDDEN_PERMISSION_KEYS:
            raise ValueError(f"Forbidden permission key in habit: {key}")

    @staticmethod
    def _reject_permission_escalation(preferences: Iterable[str]) -> tuple[str, ...]:
        if isinstance(preferences, (str, bytes)):
            raise ValueError("Preferences must be a sequence of strings")
        cleaned: list[str] = []
        for item in preferences:
            text = MemoryStore._validate_brief_text(
                item, _MAX_PREFERENCE_LEN, "behavior preference",
            )
            if _FORBIDDEN_PREFERENCE_PHRASE.search(text):
                raise ValueError("Behavior preference cannot modify permissions or safety limits")
            cleaned.append(text)
            if len(cleaned) > _MAX_PREFERENCES:
                raise ValueError(f"At most {_MAX_PREFERENCES} behavior preferences allowed")
        return tuple(cleaned)

    def _find_robot_for_row(self, table: str, row_id: str) -> str | None:
        for candidate in sorted(self.robot_ids):
            with self._connect(candidate) as db:
                if db.execute(
                    f"SELECT 1 FROM {table} WHERE id=?", (row_id,),
                ).fetchone() is not None:
                    return candidate
        return None

    def _require_robot(self, robot_id: str) -> str:
        if type(robot_id) is not str or robot_id not in self.robot_ids:
            raise ValueError("Unknown robot memory identity")
        return robot_id

    @staticmethod
    def _intent_from_row(row: tuple[object, ...]) -> StandingIntent:
        return StandingIntent(
            id=str(row[0]),
            robot_id=str(row[1]),
            trigger_kind=str(row[2]),
            trigger_query=str(row[3]),
            message=str(row[4]),
            state=row[5],  # type: ignore[arg-type]
            deadline_at=float(row[6]) if row[6] is not None else None,
            attempt_id=str(row[7]) if row[7] is not None else None,
            delivery_count=int(row[8]),
            max_deliveries=int(row[9]),
            checkin_count=int(row[10]),
            source_event_id=str(row[11]) if row[11] is not None else None,
            created_at=float(row[12]),
            updated_at=float(row[13]),
            scope=row[14],  # type: ignore[arg-type]
            revision=int(row[15]),
            due_at=float(row[16]) if row[16] is not None else None,
        )

    _INTENT_COLUMNS = (
        "id, robot_id, trigger_kind, trigger_query, message, state, "
        "deadline_at, attempt_id, delivery_count, max_deliveries, "
        "checkin_count, source_event_id, created_at, updated_at, scope, revision, due_at"
    )

    # --- Deterministic SQLite Standing Intents ---

    @staticmethod
    def _check_schedule(
        trigger_kind: str, due_at: float | None, deadline_at: float | None, max_deliveries: int,
    ) -> None:
        if (trigger_kind == "timer") != (due_at is not None):
            raise ValueError("A due_at timestamp is required for timers only")
        if due_at is not None:
            if deadline_at is not None and due_at >= deadline_at:
                raise ValueError("Timer due_at must precede deadline_at")
            if max_deliveries != 1:
                raise ValueError("A timer has one delivery")

    def create_standing_intent(
        self, robot_id: str, trigger_kind: str, trigger_query: str, message: str, **options,
    ) -> StandingIntent:
        intent, _ = self.record_standing_intent(
            robot_id, trigger_kind, trigger_query, message, **options,
        )
        return intent

    def record_standing_intent(
        self,
        robot_id: str,
        trigger_kind: str,
        trigger_query: str,
        message: str,
        *,
        intent_id: str | None = None,
        due_at: float | None = None,
        delay_s: float | None = None,
        deadline_at: float | None = None,
        max_deliveries: int = 1,
        source_event_id: str | None = None,
        scope: StandingIntentScope = "private",
        now: float | None = None,
    ) -> tuple[StandingIntent, bool]:
        """Return the reminder and whether this transaction inserted it."""
        self._require_robot(robot_id)
        if type(trigger_kind) is not str or not _SAFE_KEY.fullmatch(trigger_kind):
            raise ValueError("Invalid standing intent trigger_kind")
        if type(scope) is not str or scope not in _STANDING_INTENT_SCOPES:
            raise ValueError("Invalid standing intent scope")
        clean_query = self._validate_brief_text(
            trigger_query, _MAX_INTENT_TEXT_LEN, "standing intent trigger_query",
        )
        clean_message = self._validate_brief_text(
            message, _MAX_INTENT_TEXT_LEN, "standing intent message",
        )
        if type(max_deliveries) is not int or not 1 <= max_deliveries <= 10:
            raise ValueError("max_deliveries must be an integer in 1..10")
        if deadline_at is not None and (
            type(deadline_at) not in (int, float)
            or not math.isfinite(deadline_at)
            or deadline_at < 0
        ):
            raise ValueError("Invalid standing intent deadline_at")
        if source_event_id is not None and (
            type(source_event_id) is not str or not _EVENT_ID.fullmatch(source_event_id)
        ):
            raise ValueError("Invalid source_event_id")
        resolved_id = (
            f"si_{secrets.token_hex(8)}"
            if intent_id is None
            else self._validate_entity_id(intent_id, "standing intent ID")
        )
        ts = self._coerce_now(now)
        due_val = self._coerce_now(due_at) if due_at is not None else None
        if delay_s is not None:
            if due_val is not None or not 0 < self._coerce_now(delay_s) <= 86400:
                raise ValueError("Invalid standing timer delay")
            due_val = ts + delay_s
        deadline_val = float(deadline_at) if deadline_at is not None else None
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            if source_event_id is not None:
                self._require_source_event_not_forgotten(db, source_event_id)
                existing = db.execute(
                    f"""SELECT {self._INTENT_COLUMNS} FROM standing_intents
                        WHERE robot_id=? AND source_event_id=?
                        ORDER BY created_at ASC, id ASC LIMIT 1""",
                    (robot_id, source_event_id),
                ).fetchone()
                if existing is not None:
                    intent = self._intent_from_row(existing)
                    if delay_s is not None:
                        # A retry of the original voice event must not postpone its timer.
                        due_val = intent.created_at + delay_s
                    if (
                        intent.trigger_kind != trigger_kind
                        or intent.trigger_query != clean_query
                        or intent.message != clean_message
                        or intent.due_at != due_val
                        or intent.deadline_at != deadline_val
                        or intent.max_deliveries != max_deliveries
                        or intent.scope != scope
                        or (intent_id is not None and intent.id != resolved_id)
                    ):
                        raise ValueError(
                            "This request already has a different reminder. "
                            "Ask separately to create another."
                        )
                    return intent, False
            self._check_schedule(trigger_kind, due_val, deadline_val, max_deliveries)
            if source_event_id is not None:
                self._require_unsealed_event_write(db)
            db.execute(
                """INSERT INTO standing_intents (
                       id, robot_id, trigger_kind, trigger_query, message, state,
                       due_at, deadline_at, attempt_id, delivery_count, max_deliveries,
                       checkin_count, source_event_id, created_at, updated_at, scope
                   ) VALUES (?, ?, ?, ?, ?, 'armed', ?, ?, NULL, 0, ?, 0, ?, ?, ?, ?)""",
                (
                    resolved_id, robot_id, trigger_kind, clean_query, clean_message,
                    due_val, deadline_val, max_deliveries, source_event_id, ts, ts, scope,
                ),
            )
            row = db.execute(
                f"SELECT {self._INTENT_COLUMNS} FROM standing_intents WHERE id=?",
                (resolved_id,),
            ).fetchone()
        assert row is not None
        return self._intent_from_row(row), True

    def open_standing_lease(self, robot_id: str, source_event_id: str | None) -> StandingLease:
        lease = StandingLease(robot_id, source_event_id)
        with self._standing_lock:
            self._standing_leases.add(lease)
        return lease

    def close_standing_lease(self, lease: StandingLease) -> None:
        with self._standing_lock:
            self._standing_leases.discard(lease)

    def retire_standing_source(self, robot_id: str, event_id: str) -> None:
        with self._standing_lock:
            for lease in self._standing_leases:
                if lease.robot_id == robot_id and lease.source_event_id == event_id:
                    lease.source_retired = True

    def standing_source_current(self, lease: StandingLease) -> bool:
        with self._standing_lock:
            return lease in self._standing_leases and not lease.source_retired

    def bind_standing_target(
        self, lease: StandingLease, matched: StandingIntent, attempt_id: str,
    ) -> None:
        with self._standing_lock:
            lease.target = matched
            lease.attempt_id = attempt_id
            lease.target_retired = False

    def bind_standing_receipt(self, lease: StandingLease, receipt: StandingIntent) -> bool:
        # A claim or check-in reservation can commit before its caller resumes.
        # Do not replace an already retired binding with that receipt.
        with self._standing_lock:
            if lease.target_retired or not self._standing_target_matches(lease, receipt):
                return False
            lease.target = receipt
            return True

    @staticmethod
    def _standing_target_matches(lease: StandingLease, prior: StandingIntent) -> bool:
        target = lease.target
        if target is None or target.robot_id != prior.robot_id or target.id != prior.id:
            return False
        return target == prior or (
            prior.revision == target.revision + 1
            and prior.attempt_id == lease.attempt_id
            and (
                (target.state == "armed" and prior.state == "claimed")
                or (
                    target.state == prior.state == "ambiguous"
                    and target.checkin_count == 0 and prior.checkin_count == 1
                )
            )
        )

    def standing_target_current(
        self, lease: StandingLease, receipt: StandingIntent, *, first_transfer: bool = False,
    ) -> bool:
        with self._standing_lock:
            if (lease not in self._standing_leases or lease.target_retired
                    or lease.target != receipt):
                return False
            return not first_transfer or not any(
                robot_id == receipt.robot_id and (
                    receipt.id in intent_ids or receipt.source_event_id in request_ids
                )
                for robot_id, intent_ids, request_ids in self._standing_mutations.values()
            )

    def begin_standing_target_mutation(
        self, robot_id: str, *, intent_ids: Iterable[str] = (), request_ids: Iterable[str] = (),
    ) -> Callable[[], None]:
        robot_id = self._require_robot(robot_id)
        targets = frozenset(
            self._validate_entity_id(value, "standing intent ID") for value in intent_ids
        )
        requests = frozenset(request_ids)
        if any(type(value) is not str or not _EVENT_ID.fullmatch(value) for value in requests):
            raise ValueError("Invalid memory event ID")
        token = object()
        with self._standing_lock:
            self._standing_mutations[token] = robot_id, targets, requests

        def finish() -> None:
            with self._standing_lock:
                self._standing_mutations.pop(token, None)

        return finish

    @contextmanager
    def _standing_target_mutation(self, robot_id, *, intent_ids=(), request_ids=()):
        finish = self.begin_standing_target_mutation(
            robot_id, intent_ids=intent_ids, request_ids=request_ids,
        )
        try:
            yield
        finally:
            finish()

    def _retire_standing_targets(self, prior_rows: Iterable[StandingIntent]) -> None:
        # A linked deletion may remove many historical rows. Index them away
        # from the audio permission lock; only active leases matter within it.
        prior_by_id = {(row.robot_id, row.id): row for row in prior_rows}
        with self._standing_lock:
            for lease in self._standing_leases:
                if lease.target is None:
                    continue
                prior = prior_by_id.get((lease.robot_id, lease.target.id))
                if prior is not None and self._standing_target_matches(lease, prior):
                    lease.target_retired = True

    def get_standing_intent(self, intent_id: str) -> StandingIntent | None:
        self._validate_entity_id(intent_id, "standing intent ID")
        for candidate in sorted(self.robot_ids):
            with self._connect(candidate) as db:
                row = db.execute(
                    f"SELECT {self._INTENT_COLUMNS} FROM standing_intents WHERE id=?",
                    (intent_id,),
                ).fetchone()
                if row is not None:
                    return self._intent_from_row(row)
        return None

    def due_timer(self, robot_id: str, *, now: float | None = None) -> StandingIntent | None:
        """Offer one due timer per wake, including after sleep or restart."""
        ts = self._coerce_now(now)
        with self._connect(robot_id) as db:
            row = db.execute(
                f"""SELECT {self._INTENT_COLUMNS} FROM standing_intents
                    WHERE robot_id=? AND state='armed' AND trigger_kind='timer'
                      AND due_at <= ? AND (deadline_at IS NULL OR deadline_at > ?)
                    ORDER BY due_at, id LIMIT 1""",
                (robot_id, ts, ts),
            ).fetchone()
        return self._intent_from_row(row) if row is not None else None

    def _eligible_standing_intents(
        self, db: sqlite3.Connection, robot_id: str, evidence: _ReminderEvidence | None,
    ) -> tuple[StandingIntent, ...]:
        if evidence is None:
            return ()
        rows = db.execute(
            f"""SELECT {self._INTENT_COLUMNS} FROM standing_intents
                WHERE robot_id=? AND state='armed' AND attempt_id IS NULL
                  AND trigger_kind<>'timer'
                  AND delivery_count < max_deliveries
                  AND (deadline_at IS NULL OR deadline_at > ?)
                ORDER BY created_at DESC, id ASC""",
            (robot_id, time.time()),
        )
        matched = []
        for row in rows:
            intent = self._intent_from_row(row)
            if evidence.matches(intent.trigger_kind, intent.trigger_query):
                matched.append(intent)
        return tuple(matched)

    def list_standing_intents(
        self,
        robot_id: str,
        states: Iterable[StandingIntentState] | None = None,
    ) -> list[StandingIntent]:
        self._require_robot(robot_id)
        if states is None:
            with self._connect(robot_id) as db:
                rows = db.execute(
                    f"""SELECT {self._INTENT_COLUMNS} FROM standing_intents
                        WHERE robot_id=? ORDER BY created_at DESC, id ASC""",
                    (robot_id,),
                ).fetchall()
        else:
            state_list = list(states)
            if not state_list:
                return []
            if any(s not in _STANDING_INTENT_STATES for s in state_list):
                raise ValueError("Invalid standing intent state filter")
            marks = ",".join("?" for _ in state_list)
            with self._connect(robot_id) as db:
                rows = db.execute(
                    f"""SELECT {self._INTENT_COLUMNS} FROM standing_intents
                        WHERE robot_id=? AND state IN ({marks})
                        ORDER BY created_at DESC, id ASC""",
                    (robot_id, *state_list),
                ).fetchall()
        return [self._intent_from_row(row) for row in rows]

    def _cas_standing_intent(
        self,
        robot_id: str,
        intent_id: str,
        sql: str,
        params: tuple[object, ...],
        *,
        source: tuple[str, str] | None = None,
        retire_target: bool = False,
        source_event_id: str | None = None,
        expected_revision: int | None = None,
    ) -> StandingIntent | None:
        self._require_robot(robot_id)
        self._validate_entity_id(intent_id, "standing intent ID")
        prior = None
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_event_write(db, source_event_id)
            if retire_target:
                if source_event_id and self._edit_applied(
                    db, source_event_id, f"reminder/{intent_id}",
                ):
                    return None
                prior = db.execute(
                    f"SELECT {self._INTENT_COLUMNS} FROM standing_intents "
                    "WHERE robot_id=? AND id=?",
                    (robot_id, intent_id),
                ).fetchone()
                if expected_revision is not None and (
                    prior is None or self._intent_from_row(prior).revision != expected_revision
                ):
                    return None
            if source is not None:
                event_id, summary = source
                # The automatic producer admitted one newly inserted event.
                # An edit, even away and back to the same text, advances its
                # generation. Never adopt a later revision as that observation.
                if self._witnessed_episode_revision_tx(db, robot_id, event_id) != (summary, 0):
                    return None
                row = db.execute(
                    """SELECT m.reminder_source, m.kind, c.event_id IS NOT NULL,
                              m.discovery_subject, i.trigger_kind, i.trigger_query
                       FROM memories AS m
                       LEFT JOIN camera_provenance AS c ON c.event_id=m.event_id
                       JOIN standing_intents AS i ON i.robot_id=? AND i.id=?
                       WHERE m.event_id=?""",
                    (robot_id, intent_id, event_id),
                ).fetchone()
                if row is None:
                    return None
                origin, kind, camera, subject, trigger, query = row
                evidence = _reminder_evidence(origin, kind, bool(camera), summary, subject)
                if evidence is None or not evidence.matches(trigger, query):
                    return None
            cursor = db.execute(sql, params)
            if cursor.rowcount != 1:
                return None
            row = db.execute(
                f"SELECT {self._INTENT_COLUMNS} FROM standing_intents WHERE robot_id=? AND id=?",
                (robot_id, intent_id),
            ).fetchone()
            result = self._intent_from_row(row) if row is not None else None
            if retire_target and result is not None and result.state != "canceled":
                # Validate the combined edit in this writer's transaction. A
                # concurrent change to the other timestamp cannot slip through.
                self._check_schedule(
                    result.trigger_kind, result.due_at, result.deadline_at, result.max_deliveries,
                )
            if retire_target and source_event_id is not None:
                self._record_edit(db, source_event_id, f"reminder/{intent_id}")
        if prior is not None:
            self._retire_standing_targets((self._intent_from_row(prior),))
        return result

    def claim_standing_intent(
        self, intent: StandingIntent, attempt_id: str, *,
        source: tuple[str, str] | None, now: float | None = None,
    ) -> StandingIntent | None:
        """Claim an exact revision using fresh evidence or the stored timer's due time."""
        self._validate_entity_id(attempt_id, "attempt ID")
        ts = self._coerce_now(now)
        return self._cas_standing_intent(
            intent.robot_id, intent.id,
            """UPDATE standing_intents
                  SET state='claimed', attempt_id=?, updated_at=?, revision=revision+1
                WHERE robot_id=? AND id=? AND revision=? AND state='armed'
                  AND attempt_id IS NULL AND delivery_count < max_deliveries
                  AND ((? AND trigger_kind='timer' AND due_at <= ?)
                       OR (? AND trigger_kind<>'timer' AND due_at IS NULL))
                  AND (deadline_at IS NULL OR deadline_at > ?)""",
            (attempt_id, ts, intent.robot_id, intent.id, intent.revision,
             source is None, ts, source is not None, ts),
            source=source,
        )

    def release_standing_intent_claim(
        self, claimed: StandingIntent, *, now: float | None = None,
    ) -> StandingIntent | None:
        ts = self._coerce_now(now)
        return self._cas_standing_intent(
            claimed.robot_id, claimed.id,
            """UPDATE standing_intents
                  SET state='armed', attempt_id=NULL, updated_at=?, revision=revision+1
                WHERE robot_id=? AND id=? AND revision=? AND state='claimed' AND attempt_id=?""",
            (ts, claimed.robot_id, claimed.id, claimed.revision, claimed.attempt_id),
        )

    def mark_standing_intent_delivered(
        self, claimed: StandingIntent, *, now: float | None = None,
    ) -> StandingIntent | None:
        ts = self._coerce_now(now)
        return self._cas_standing_intent(
            claimed.robot_id, claimed.id,
            """UPDATE standing_intents
                  SET state = CASE
                        WHEN delivery_count + 1 >= max_deliveries THEN 'delivered'
                        ELSE 'armed'
                      END,
                      delivery_count = delivery_count + 1,
                      attempt_id = NULL,
                      updated_at = ?,
                      revision = revision + 1
                WHERE robot_id=? AND id=? AND revision=? AND state='claimed' AND attempt_id=?""",
            (ts, claimed.robot_id, claimed.id, claimed.revision, claimed.attempt_id),
        )

    def mark_standing_intent_ambiguous(
        self, claimed: StandingIntent, *, now: float | None = None,
    ) -> StandingIntent | None:
        ts = self._coerce_now(now)
        return self._cas_standing_intent(
            claimed.robot_id, claimed.id,
            """UPDATE standing_intents
                  SET state='ambiguous', updated_at=?, revision=revision+1
                WHERE robot_id=? AND id=? AND revision=? AND state='claimed' AND attempt_id=?""",
            (ts, claimed.robot_id, claimed.id, claimed.revision, claimed.attempt_id),
        )

    def reserve_standing_intent_checkin(
        self, intent: StandingIntent, *, now: float | None = None,
    ) -> StandingCheckinReservation | None:
        """Spend one check-in and retain its exact committed refund authority."""
        robot_id = self._require_robot(intent.robot_id)
        intent_id = self._validate_entity_id(intent.id, "standing intent ID")
        if intent.attempt_id is None:
            return None
        attempt_id = self._validate_entity_id(intent.attempt_id, "attempt ID")
        ts = self._coerce_now(now)
        reserved = self._cas_standing_intent(
            robot_id, intent_id,
            """UPDATE standing_intents
                  SET checkin_count=1, updated_at=?, revision=revision+1
                WHERE robot_id=? AND id=? AND revision=? AND state='ambiguous' AND attempt_id=?
                  AND updated_at=? AND deadline_at IS ? AND checkin_count=0""",
            (ts, robot_id, intent_id, intent.revision, attempt_id,
             intent.updated_at, intent.deadline_at),
        )
        if reserved is None:
            return None

        # Consume this exact reservation's refund before doing I/O, even on
        # a miss or uncertain commit. Neither an old revision nor a refused
        # refund may affect a later reservation sharing the same wall timestamp.
        refund_once = Lock()

        def take_refund(refunded_at: float) -> Callable[[], bool] | None:
            if not refund_once.acquire(blocking=False):
                return None
            refund_ts = self._coerce_now(refunded_at)
            write_once = Lock()

            def refund() -> bool:
                if not write_once.acquire(blocking=False):
                    return False
                return self._cas_standing_intent(
                    reserved.robot_id, reserved.id,
                    """UPDATE standing_intents
                          SET checkin_count=0, updated_at=?, revision=revision+1
                        WHERE robot_id=? AND id=? AND revision=?
                          AND state='ambiguous' AND attempt_id=?
                          AND updated_at=? AND deadline_at IS ? AND checkin_count=1""",
                    (refund_ts, reserved.robot_id, reserved.id, reserved.revision,
                     reserved.attempt_id, reserved.updated_at, reserved.deadline_at),
                ) is not None

            return refund

        return StandingCheckinReservation(reserved, take_refund)

    def update_standing_intent(
        self,
        robot_id: str,
        intent_id: str,
        *,
        trigger_kind: str | None = None,
        trigger_query: str | None = None,
        message: str | None = None,
        due_at: float | None | EllipsisType = ...,
        deadline_at: float | None = ...,  # type: ignore[assignment]
        scope: StandingIntentScope | None = None,
        source_event_id: str | None = None,
        now: float | None = None,
        expected_revision: int | None = None,
    ) -> StandingIntent | None:
        self._require_robot(robot_id)
        self._validate_entity_id(intent_id, "standing intent ID")
        updates: list[str] = []
        params: list[object] = []
        if trigger_kind is not None:
            if type(trigger_kind) is not str or not _SAFE_KEY.fullmatch(trigger_kind):
                raise ValueError("Invalid standing intent trigger_kind")
            updates.append("trigger_kind=?")
            params.append(trigger_kind)
        if scope is not None:
            if type(scope) is not str or scope not in _STANDING_INTENT_SCOPES:
                raise ValueError("Invalid standing intent scope")
            updates.append("scope=?")
            params.append(scope)
        if trigger_query is not None:
            updates.append("trigger_query=?")
            params.append(
                self._validate_brief_text(
                    trigger_query, _MAX_INTENT_TEXT_LEN, "standing intent trigger_query",
                )
            )
        if message is not None:
            updates.append("message=?")
            params.append(
                self._validate_brief_text(
                    message, _MAX_INTENT_TEXT_LEN, "standing intent message",
                )
            )
        if due_at is not ...:
            updates.append("due_at=?")
            params.append(self._coerce_now(due_at) if due_at is not None else None)
        if deadline_at is not ...:
            if deadline_at is not None and (
                type(deadline_at) not in (int, float)
                or not math.isfinite(deadline_at)
                or deadline_at < 0
            ):
                raise ValueError("Invalid standing intent deadline_at")
            updates.append("deadline_at=?")
            params.append(float(deadline_at) if deadline_at is not None else None)
        if not updates:
            with self._connect(robot_id) as db:
                row = db.execute(
                    f"SELECT {self._INTENT_COLUMNS} FROM standing_intents "
                    "WHERE robot_id=? AND id=?",
                    (robot_id, intent_id),
                ).fetchone()
            if row is None:
                return None
            intent = self._intent_from_row(row)
            return intent if expected_revision in (None, intent.revision) else None
        ts = self._coerce_now(now)
        updates.extend(("updated_at=?", "revision=revision+1"))
        params.extend((ts, robot_id, intent_id))
        with self._standing_target_mutation(robot_id, intent_ids=(intent_id,)):
            return self._cas_standing_intent(
                robot_id, intent_id,
                f"""UPDATE standing_intents
                       SET {", ".join(updates)}
                     WHERE robot_id=? AND id=? AND state IN ('armed', 'ambiguous')""",
                tuple(params),
                retire_target=True, expected_revision=expected_revision,
                source_event_id=source_event_id,
            )

    def cancel_standing_intent(
        self, robot_id: str, intent_id: str, *, source_event_id: str | None = None,
        now: float | None = None,
        expected_revision: int | None = None,
    ) -> StandingIntent | None:
        ts = self._coerce_now(now)
        with self._standing_target_mutation(robot_id, intent_ids=(intent_id,)):
            return self._cas_standing_intent(
                robot_id, intent_id,
                """UPDATE standing_intents
                      SET state='canceled', attempt_id=NULL, updated_at=?, revision=revision+1
                    WHERE robot_id=? AND id=? AND state IN ('armed', 'claimed', 'ambiguous')""",
                (ts, robot_id, intent_id),
                retire_target=True, expected_revision=expected_revision,
                source_event_id=source_event_id,
            )

    def expire_due_intents(
        self, robot_id: str | None = None, *, now: float | None = None,
    ) -> int:
        ts = self._coerce_now(now)
        targets = (
            (self._require_robot(robot_id),)
            if robot_id is not None
            else tuple(sorted(self.robot_ids))
        )
        expired = 0
        for target in targets:
            with self._connect(target) as db:
                if db.execute(
                    """SELECT 1 FROM standing_intents
                        WHERE robot_id=? AND state='armed'
                          AND deadline_at IS NOT NULL AND deadline_at <= ?
                        LIMIT 1""",
                    (target, ts),
                ).fetchone() is None:
                    continue
                db.execute("BEGIN IMMEDIATE")
                expired += db.execute(
                    """UPDATE standing_intents
                          SET state='expired', updated_at=?, revision=revision+1
                        WHERE robot_id=? AND state='armed'
                          AND deadline_at IS NOT NULL AND deadline_at <= ?""",
                    (ts, target, ts),
                ).rowcount
        return expired

    # --- Short-Lived Ideas ---

    _IDEA_COLUMNS = (
        "id, robot_id, summary, context_tags_json, expires_at, state, "
        "source_event_id, created_at, updated_at, reconsider_at"
    )
    _PROJECT_COLUMNS = (
        "id, robot_id, revision, COALESCE(derived_title, title), "
        "COALESCE(derived_summary, summary), last_verified_step, "
        "COALESCE(derived_next_experiment, next_experiment), evidence_source, state, "
        "origin_idea_id, "
        "source_event_id, reconsider_at, created_at, updated_at, "
        "observed_label, observed_at, observation_event_id, observation_source"
    )
    _CLEAR_PROPOSAL = "derived_title=NULL, derived_summary=NULL, derived_next_experiment=NULL"
    _CLEAR_OBSERVATION = (
        "observed_label=NULL, observed_at=NULL, observation_event_id=NULL, "
        "observation_source=NULL, "
        + _CLEAR_PROPOSAL
    )

    @classmethod
    def _retract_observations(
        cls, db: sqlite3.Connection, robot_id: str, event_ids: Sequence[str],
    ) -> None:
        marks = ",".join("?" for _ in event_ids)
        db.execute(
            f"UPDATE pet_projects SET {cls._CLEAR_OBSERVATION}, revision=revision+1 "
            f"WHERE robot_id=? AND observation_event_id IN ({marks})",
            (robot_id, *event_ids),
        )

    @staticmethod
    def _idea_from_row(row: tuple[object, ...]) -> PetIdea:
        try:
            raw_tags = json.loads(str(row[3]))
            tags = tuple(str(t) for t in raw_tags) if isinstance(raw_tags, list) else ()
        except json.JSONDecodeError:
            tags = ()
        reconsider_val = (
            float(row[9]) if len(row) > 9 and row[9] is not None else None
        )
        return PetIdea(
            id=str(row[0]),
            robot_id=str(row[1]),
            summary=str(row[2]),
            context_tags=tags,
            expires_at=float(row[4]),
            state=row[5],  # type: ignore[arg-type]
            source_event_id=str(row[6]) if row[6] is not None else None,
            created_at=float(row[7]),
            updated_at=float(row[8]),
            reconsider_at=reconsider_val,
        )

    @staticmethod
    def _project_from_row(row: tuple[object, ...]) -> PetProject:
        return PetProject(
            id=str(row[0]),
            robot_id=str(row[1]),
            revision=int(row[2]),
            title=str(row[3]),
            summary=str(row[4]),
            last_verified_step=str(row[5]),
            next_experiment=str(row[6]),
            evidence_source=str(row[7]),
            state=row[8],  # type: ignore[arg-type]
            origin_idea_id=str(row[9]) if row[9] is not None else None,
            source_event_id=str(row[10]) if row[10] is not None else None,
            reconsider_at=float(row[11]) if row[11] is not None else None,
            created_at=float(row[12]),
            updated_at=float(row[13]),
            observed_label=row[14],
            observed_at=row[15],
            observation_event_id=row[16],
            observation_source=row[17],
        )

    @staticmethod
    def _validate_optional_ts(value: object, label: str) -> float | None:
        if value is None:
            return None
        if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
            raise ValueError(f"Invalid {label}")
        return float(value)

    def save_idea(
        self,
        robot_id: str,
        summary: str,
        *,
        idea_id: str | None = None,
        context_tags: Iterable[str] = (),
        expires_at: float | None = None,
        ttl_s: float = 3600.0,
        reconsider_at: float | None = None,
        source_event_id: str | None = None,
        now: float | None = None,
    ) -> PetIdea:
        self._require_robot(robot_id)
        clean_summary = self._validate_brief_text(
            summary, _MAX_IDEA_SUMMARY_LEN, "idea summary",
        )
        if isinstance(context_tags, (str, bytes)):
            raise ValueError("context_tags must be a sequence of strings")
        tags: list[str] = []
        for tag in context_tags:
            tags.append(self._validate_brief_text(tag, _MAX_IDEA_TAG_LEN, "idea context tag"))
            if len(tags) > _MAX_IDEA_TAGS:
                raise ValueError(f"At most {_MAX_IDEA_TAGS} context tags allowed")
        if source_event_id is not None and (
            type(source_event_id) is not str or not _EVENT_ID.fullmatch(source_event_id)
        ):
            raise ValueError("Invalid source_event_id")
        reconsider_val = self._validate_optional_ts(reconsider_at, "idea reconsider_at")
        ts = self._coerce_now(now)
        if expires_at is None:
            if type(ttl_s) not in (int, float) or not math.isfinite(ttl_s) or ttl_s <= 0:
                raise ValueError("Invalid idea ttl_s")
            exp_val = ts + float(ttl_s)
        else:
            if (
                type(expires_at) not in (int, float)
                or not math.isfinite(expires_at)
                or expires_at < 0
            ):
                raise ValueError("Invalid idea expires_at")
            exp_val = float(expires_at)
        resolved_id = (
            f"idea_{secrets.token_hex(8)}"
            if idea_id is None
            else self._validate_entity_id(idea_id, "idea ID")
        )
        tags_json = json.dumps(tags, ensure_ascii=True, separators=(",", ":"))
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            if source_event_id is not None:
                self._require_source_event_not_forgotten(db, source_event_id)
                existing = db.execute(
                    f"""SELECT {self._IDEA_COLUMNS} FROM short_lived_ideas
                        WHERE robot_id=? AND source_event_id=? AND summary=?
                        ORDER BY created_at ASC, id ASC LIMIT 1""",
                    (robot_id, source_event_id, clean_summary),
                ).fetchone()
                if existing is not None:
                    return self._idea_from_row(existing)
            if source_event_id is not None:
                self._require_unsealed_event_write(db)
            db.execute(
                """INSERT INTO short_lived_ideas (
                       id, robot_id, summary, context_tags_json,
                       expires_at, state, source_event_id, created_at, updated_at,
                       reconsider_at
                   ) VALUES (?, ?, ?, ?, ?, 'active', ?, ?, ?, ?)""",
                (
                    resolved_id, robot_id, clean_summary, tags_json,
                    exp_val, source_event_id, ts, ts, reconsider_val,
                ),
            )
            row = db.execute(
                f"SELECT {self._IDEA_COLUMNS} FROM short_lived_ideas WHERE id=?",
                (resolved_id,),
            ).fetchone()
        assert row is not None
        return self._idea_from_row(row)

    def list_active_ideas(
        self, robot_id: str, *, now: float | None = None,
    ) -> list[PetIdea]:
        self._require_robot(robot_id)
        ts = self._coerce_now(now)
        with self._connect(robot_id) as db:
            rows = db.execute(
                f"""SELECT {self._IDEA_COLUMNS}
                     FROM short_lived_ideas
                    WHERE robot_id=? AND state='active' AND expires_at > ?
                    ORDER BY created_at DESC, id ASC""",
                (robot_id, ts),
            ).fetchall()
        return [self._idea_from_row(row) for row in rows]

    def revisit_idea(
        self,
        idea_id: str,
        *,
        robot_id: str | None = None,
        summary: str | None = None,
        context_tags: Iterable[str] | None = None,
        extend_ttl_s: float | None = None,
        reconsider_at: object = ...,
        source_event_id: str | None = None,
        now: float | None = None,
    ) -> PetIdea | None:
        self._validate_entity_id(idea_id, "idea ID")
        ts = self._coerce_now(now) if now is not None else None
        owner_robot = self._find_robot_for_row("short_lived_ideas", idea_id)
        if owner_robot is None:
            return None
        if robot_id is not None:
            self._require_robot(robot_id)
            if owner_robot != robot_id:
                return None
        updates: list[str] = []
        params: list[object] = []
        if summary is not None:
            updates.append("summary=?")
            params.append(
                self._validate_brief_text(summary, _MAX_IDEA_SUMMARY_LEN, "idea summary")
            )
        if context_tags is not None:
            if isinstance(context_tags, (str, bytes)):
                raise ValueError("context_tags must be a sequence of strings")
            tags: list[str] = []
            for tag in context_tags:
                tags.append(
                    self._validate_brief_text(tag, _MAX_IDEA_TAG_LEN, "idea context tag")
                )
                if len(tags) > _MAX_IDEA_TAGS:
                    raise ValueError(f"At most {_MAX_IDEA_TAGS} context tags allowed")
            updates.append("context_tags_json=?")
            params.append(json.dumps(tags, ensure_ascii=True, separators=(",", ":")))
        if extend_ttl_s is not None:
            if (
                type(extend_ttl_s) not in (int, float)
                or not math.isfinite(extend_ttl_s)
                or extend_ttl_s <= 0
            ):
                raise ValueError("Invalid extend_ttl_s")
        if reconsider_at is not ...:
            updates.append("reconsider_at=?")
            params.append(self._validate_optional_ts(reconsider_at, "idea reconsider_at"))
        with self._connect(owner_robot) as db:
            db.execute("BEGIN IMMEDIATE")
            # An ordinary revisit must still be live when its actual writer
            # acquires authority; supplied explicit cutoffs remain unchanged.
            ts = self._coerce_now(None) if ts is None else ts
            self._require_event_write(db, source_event_id)
            updates.append("updated_at=?")
            params.append(ts)
            if extend_ttl_s is not None:
                updates.append("expires_at=MAX(expires_at, ?)")
                params.append(ts + float(extend_ttl_s))
            params.extend((idea_id, owner_robot, ts))
            cursor = db.execute(
                f"UPDATE short_lived_ideas SET {', '.join(updates)} "
                "WHERE id=? AND robot_id=? AND state='active' AND expires_at > ?",
                tuple(params),
            )
            if cursor.rowcount != 1:
                return None
            row = db.execute(
                f"SELECT {self._IDEA_COLUMNS} FROM short_lived_ideas WHERE id=?",
                (idea_id,),
            ).fetchone()
        return self._idea_from_row(row) if row is not None else None

    def dismiss_idea(
        self, idea_id: str, *, robot_id: str | None = None,
        source_event_id: str | None = None, now: float | None = None,
    ) -> PetIdea | None:
        self._validate_entity_id(idea_id, "idea ID")
        # Explicit caller cutoffs remain exact. For ordinary requests the
        # lifetime check belongs to the actual acquired writer, not its wait.
        ts = self._coerce_now(now) if now is not None else None
        owner_robot = self._find_robot_for_row("short_lived_ideas", idea_id)
        if owner_robot is None:
            return None
        if robot_id is not None:
            self._require_robot(robot_id)
            if owner_robot != robot_id:
                return None
        with self._connect(owner_robot) as db:
            db.execute("BEGIN IMMEDIATE")
            ts = self._coerce_now(None) if ts is None else ts
            self._require_event_write(db, source_event_id)
            cursor = db.execute(
                """UPDATE short_lived_ideas
                      SET state='dismissed', updated_at=?
                    WHERE id=? AND robot_id=? AND state='active' AND expires_at > ?""",
                (ts, idea_id, owner_robot, ts),
            )
            if cursor.rowcount != 1:
                # A stale explicit ID cannot dismiss a logically expired idea.
                # Materialize only that exact active row under the same lease.
                db.execute(
                    """UPDATE short_lived_ideas SET state='expired', updated_at=?
                        WHERE id=? AND robot_id=? AND state='active' AND expires_at <= ?""",
                    (ts, idea_id, owner_robot, ts),
                )
                return None
            row = db.execute(
                f"SELECT {self._IDEA_COLUMNS} FROM short_lived_ideas WHERE id=?",
                (idea_id,),
            ).fetchone()
        return self._idea_from_row(row) if row is not None else None

    # --- Long-Term Pet Projects ---

    def _read_desk_observation(
        self, read: Callable[[], tuple[str, float]], source_event_id: str | None,
    ) -> tuple[str, float]:
        # The view may have been retired while waiting for the SQLite writer lock.
        if not source_event_id:
            raise RuntimeError("project_observation_unavailable")
        label, at = read()
        return self._validate_brief_text(label, 96, "observed label"), self._coerce_now(at)

    def create_project(
        self,
        robot_id: str,
        title: str,
        summary: str = "",
        *,
        last_verified_step: str = "",
        next_experiment: str = "",
        evidence_source: str = "conversation",
        origin_idea_id: str | None = None,
        source_event_id: str | None = None,
        reconsider_at: float | None = None,
        project_id: str | None = None,
        desk_observation: Callable[[], tuple[str, float]] | None = None,
        now: float | None = None,
    ) -> PetProject:
        self._require_robot(robot_id)
        clean_title = self._validate_brief_text(title, _MAX_PROJECT_TITLE_LEN, "project title")
        clean_summary = self._bound_metadata_str(summary, _MAX_PROJECT_TEXT_LEN, "project summary")
        clean_step = self._bound_metadata_str(
            last_verified_step, _MAX_PROJECT_TEXT_LEN, "last_verified_step",
        )
        clean_next = self._bound_metadata_str(
            next_experiment, _MAX_PROJECT_TEXT_LEN, "next_experiment",
        )
        clean_src = self._validate_brief_text(
            evidence_source, _MAX_PROJECT_SOURCE_LEN, "evidence_source",
        )
        if origin_idea_id is not None:
            self._validate_entity_id(origin_idea_id, "origin idea ID")
        if source_event_id is not None and (
            type(source_event_id) is not str or not _EVENT_ID.fullmatch(source_event_id)
        ):
            raise ValueError("Invalid source_event_id")
        reconsider_val = self._validate_optional_ts(reconsider_at, "project reconsider_at")
        resolved_id = (
            f"proj_{secrets.token_hex(8)}"
            if project_id is None
            else self._validate_entity_id(project_id, "project ID")
        )
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            ts = self._coerce_now(now)
            if source_event_id is not None:
                self._require_source_event_not_forgotten(db, source_event_id)
                if origin_idea_id is None:
                    existing = db.execute(
                        f"""SELECT {self._PROJECT_COLUMNS} FROM pet_projects
                            WHERE robot_id=? AND source_event_id=?
                            ORDER BY created_at ASC, id ASC LIMIT 1""",
                        (robot_id, source_event_id),
                    ).fetchone()
                    if existing is not None:
                        return self._project_from_row(existing)
            if origin_idea_id is not None:
                existing = db.execute(
                    f"""SELECT {self._PROJECT_COLUMNS} FROM pet_projects
                        WHERE robot_id=? AND origin_idea_id=?
                        ORDER BY created_at ASC, id ASC LIMIT 1""",
                    (robot_id, origin_idea_id),
                ).fetchone()
                if existing is not None:
                    return self._project_from_row(existing)
                # A saved idea identifies a promotion, even when one request
                # promotes several independent ideas. Existing projects outlive ideas.
                if db.execute(
                    "SELECT 1 FROM short_lived_ideas WHERE robot_id=? AND id=? "
                    "AND state='active' AND expires_at > ?",
                    (robot_id, origin_idea_id, ts),
                ).fetchone() is None:
                    raise ValueError("Origin idea not found for robot")
            if clean_src == "initiative":
                # A recurring idea may rediscover a project that is hidden during a pause.
                key = _project_title_key(clean_title)
                rows = db.execute(
                    f"""SELECT {self._PROJECT_COLUMNS} FROM pet_projects
                        WHERE robot_id=? AND state IN ('active', 'paused')
                        ORDER BY state DESC, updated_at DESC, id""", (robot_id,),
                )
                for row in rows:
                    prior = self._project_from_row(row)
                    title_key = _project_title_key(prior.title)
                    if prior.state == "paused":
                        extends_title = " " in title_key and f" {title_key} " in f" {key} "
                        if title_key == key or extends_title:
                            raise RuntimeError("project_paused")
                    elif title_key == key:
                        return prior
            if source_event_id is not None:
                self._require_unsealed_event_write(db)
            observation = (None, None, None, None)
            if desk_observation is not None:
                label, at = self._read_desk_observation(desk_observation, source_event_id)
                observation = (label, at, source_event_id, "virtual_desk")
            db.execute(
                """INSERT INTO pet_projects (
                       id, robot_id, revision, title, summary, last_verified_step,
                       next_experiment, evidence_source, state, origin_idea_id,
                       source_event_id, reconsider_at, created_at, updated_at,
                       observed_label, observed_at, observation_event_id, observation_source
                   ) VALUES (?, ?, 1, ?, ?, ?, ?, ?, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    resolved_id, robot_id, clean_title, clean_summary, clean_step,
                    clean_next, clean_src, origin_idea_id, source_event_id,
                    reconsider_val, ts, ts, *observation,
                ),
            )
            row = db.execute(
                f"SELECT {self._PROJECT_COLUMNS} FROM pet_projects WHERE id=?",
                (resolved_id,),
            ).fetchone()
        assert row is not None
        return self._project_from_row(row)

    def get_project(self, robot_id: str, project_id: str) -> PetProject | None:
        self._require_robot(robot_id)
        self._validate_entity_id(project_id, "project ID")
        with self._connect(robot_id) as db:
            row = db.execute(
                f"SELECT {self._PROJECT_COLUMNS} FROM pet_projects WHERE robot_id=? AND id=?",
                (robot_id, project_id),
            ).fetchone()
        return self._project_from_row(row) if row is not None else None

    def list_projects(
        self,
        robot_id: str,
        *,
        states: Iterable[ProjectState] = ("active", "paused"),
    ) -> list[PetProject]:
        self._require_robot(robot_id)
        state_list = list(states)
        if not state_list:
            return []
        if any(s not in _PROJECT_STATES for s in state_list):
            raise ValueError("Invalid project state filter")
        marks = ",".join("?" for _ in state_list)
        with self._connect(robot_id) as db:
            rows = db.execute(
                f"""SELECT {self._PROJECT_COLUMNS} FROM pet_projects
                    WHERE robot_id=? AND state IN ({marks})
                    ORDER BY updated_at DESC, id ASC""",
                (robot_id, *state_list),
            ).fetchall()
        return [self._project_from_row(row) for row in rows]

    def update_project(
        self,
        robot_id: str,
        project_id: str,
        expected_revision: int,
        *,
        title: str | None = None,
        summary: str | None = None,
        last_verified_step: str | None = None,
        next_experiment: str | None = None,
        evidence_source: str | None = None,
        state: ProjectState | None = None,
        reconsider_at: object = ...,
        source_event_id: str | None = None,
        previous_edit_revision: int | None = None,
        desk_observation: Callable[[], tuple[str, float]] | None = None,
        now: float | None = None,
    ) -> PetProject:
        self._require_robot(robot_id)
        self._validate_entity_id(project_id, "project ID")
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("expected_revision must be a non-negative integer")
        if state is not None and state not in _PROJECT_STATES:
            raise ValueError("Invalid project state")
        updates = ["revision=revision+1", "updated_at=?"]
        ts = self._coerce_now(now)
        params: list[object] = [ts]
        proposal: dict[str, str | None] = {}
        if title is not None:
            proposal["title"] = self._validate_brief_text(
                title, _MAX_PROJECT_TITLE_LEN, "project title",
            )
        for key, value in (("summary", summary), ("next_experiment", next_experiment)):
            if value is not None:
                proposal[key] = self._bound_metadata_str(value, _MAX_PROJECT_TEXT_LEN, key)
        if last_verified_step is not None:
            updates.append("last_verified_step=?")
            params.append(
                self._bound_metadata_str(
                    last_verified_step, _MAX_PROJECT_TEXT_LEN, "last_verified_step",
                )
            )
        if evidence_source is not None:
            updates.append("evidence_source=?")
            params.append(
                self._validate_brief_text(
                    evidence_source, _MAX_PROJECT_SOURCE_LEN, "evidence_source",
                )
            )
        if state is not None:
            updates.append("state=?")
            params.append(state)
        if reconsider_at is not ...:
            updates.append("reconsider_at=?")
            params.append(self._validate_optional_ts(reconsider_at, "project reconsider_at"))
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            self._require_event_write(db, source_event_id)
            edited = source_event_id and self._edit_applied(
                db, source_event_id, f"project/{project_id}",
            )
            if edited and previous_edit_revision != expected_revision:
                raise ProjectRevisionConflict("Project edit already applied")
            exists = db.execute(
                "SELECT revision, state, observation_event_id FROM pet_projects "
                "WHERE id=? AND robot_id=?",
                (project_id, robot_id),
            ).fetchone()
            if exists is None:
                raise KeyError(f"Project not found: {project_id}")
            if str(exists[1]) == "retired":
                raise ProjectRetired("Project is retired and cannot be modified")
            if int(exists[0]) != expected_revision:
                raise ProjectRevisionConflict(
                    f"Project revision conflict: expected {expected_revision}, got {exists[0]}"
                )
            if (
                not proposal and reconsider_at is ...
                and last_verified_step is None and evidence_source is None
                and state is None and desk_observation is None
            ):
                raise ValueError("project_empty_update")
            if desk_observation is not None:
                if (exists[1] != "active" or reconsider_at is not ...
                        or any(value is not None for value in (
                            last_verified_step, evidence_source, state,
                        ))):
                    raise RuntimeError("project_observation_unavailable")
                label, at = self._read_desk_observation(desk_observation, source_event_id)
                # A new sighting replaces every proposal derived from the previous one.
                for key in ("title", "summary", "next_experiment"):
                    proposal.setdefault(key, None)
                updates.extend(("observed_label=?", "observed_at=?", "observation_event_id=?",
                                "observation_source='virtual_desk'"))
                params.extend((label, at, source_event_id))
            elif last_verified_step is not None:
                updates.append(self._CLEAR_OBSERVATION)
            # Keep the owner's baseline underneath planner edits made with sighting context.
            derived = desk_observation is not None or (
                exists[2] and source_event_id and last_verified_step is None
            )
            for key, value in proposal.items():
                if not derived and last_verified_step is None:
                    updates.append(f"derived_{key}=NULL")
                updates.append(f"derived_{key}=?" if derived else f"{key}=?")
                params.append(value)
            params.extend((project_id, robot_id, expected_revision))
            cursor = db.execute(
                f"UPDATE pet_projects SET {', '.join(updates)} "
                "WHERE id=? AND robot_id=? AND revision=? AND state <> 'retired'",
                tuple(params),
            )
            if cursor.rowcount != 1:
                raise ProjectRevisionConflict("Project revision conflict")
            if source_event_id and not edited:
                self._record_edit(db, source_event_id, f"project/{project_id}")
            row = db.execute(
                f"SELECT {self._PROJECT_COLUMNS} FROM pet_projects WHERE id=?",
                (project_id,),
            ).fetchone()
        assert row is not None
        return self._project_from_row(row)

    def expire_ideas(
        self, robot_id: str | None = None, *, now: float | None = None,
    ) -> int:
        ts = self._coerce_now(now)
        targets = (
            (self._require_robot(robot_id),)
            if robot_id is not None
            else tuple(sorted(self.robot_ids))
        )
        expired = 0
        for target in targets:
            with self._connect(target) as db:
                if db.execute(
                    """SELECT 1 FROM short_lived_ideas
                        WHERE robot_id=? AND state='active' AND expires_at <= ?
                        LIMIT 1""",
                    (target, ts),
                ).fetchone() is None:
                    continue
                db.execute("BEGIN IMMEDIATE")
                expired += db.execute(
                    """UPDATE short_lived_ideas
                          SET state='expired', updated_at=?
                        WHERE robot_id=? AND state='active' AND expires_at <= ?""",
                    (ts, target, ts),
                ).rowcount
        return expired

    # --- 7-Day Brief Interaction Outcomes ---

    @staticmethod
    def _outcome_from_row(row: tuple[object, ...]) -> InteractionOutcome:
        return InteractionOutcome(
            id=str(row[0]),
            robot_id=str(row[1]),
            revision=int(row[2]),
            event_id=str(row[3]) if row[3] is not None else None,
            cue=str(row[4]),
            chosen_action=str(row[5]),
            outcome=str(row[6]),
            feedback=str(row[7]) if row[7] is not None else None,
            created_at=float(row[8]),
        )

    @staticmethod
    def _bound_metadata_str(value: object, limit: int, label: str) -> str:
        if type(value) is not str:
            raise ValueError(f"Invalid {label}")
        if _INVALID_MEMORY_CHARACTER.search(value):
            raise ValueError(f"Invalid {label}")
        if _RAW_MEDIA_MARKER.search(value):
            raise ValueError(f"{label} must not contain raw media data")
        return value.strip()[:limit]

    def prune_old_outcomes(
        self, robot_id: str | None = None, *, now: float | None = None,
    ) -> int:
        ts = self._coerce_now(now)
        cutoff = ts - _OUTCOME_RETENTION_S
        targets = (
            (self._require_robot(robot_id),)
            if robot_id is not None
            else tuple(sorted(self.robot_ids))
        )
        removed = 0
        for target in targets:
            with self._connect(target) as db:
                db.execute("BEGIN IMMEDIATE")
                removed += db.execute(
                    "DELETE FROM interaction_outcomes WHERE robot_id=? AND created_at < ?",
                    (target, cutoff),
                ).rowcount
        return removed

    def record_outcome(
        self,
        robot_id: str,
        *,
        revision: int = 0,
        event_id: str | None = None,
        cue: str,
        chosen_action: str,
        outcome: str,
        feedback: str | None = None,
        outcome_id: str | None = None,
        confirmed_style_role: str | None = None,
        confirmed_style_order: int | None = None,
        now: float | None = None,
    ) -> InteractionOutcome:
        self._require_robot(robot_id)
        if type(revision) is not int or revision < 0:
            raise ValueError("Invalid behavior revision")
        if event_id is not None and (
            type(event_id) is not str or not _EVENT_ID.fullmatch(event_id)
        ):
            raise ValueError("Invalid outcome event_id")
        clean_cue = self._bound_metadata_str(cue, _MAX_CUE_LEN, "outcome cue")
        clean_action = self._bound_metadata_str(chosen_action, _MAX_ACTION_LEN, "chosen_action")
        clean_outcome = self._bound_metadata_str(outcome, _MAX_OUTCOME_LEN, "outcome")
        if not clean_action or not clean_outcome:
            raise ValueError("chosen_action and outcome must be nonempty")
        if (confirmed_style_role is not None or confirmed_style_order is not None) and (
            event_id is None or clean_action != "speak"
            or clean_outcome != CONFIRMED_SPEECH_OUTCOMES["spoken"]
            or type(confirmed_style_role) is not str
            or confirmed_style_role not in {
                "human", "observation", "initiative", "pet", "tool", "event",
            }
            or type(confirmed_style_order) is not int
            or not 0 < confirmed_style_order <= _MAX_RESPONSE_STYLE_ORDER
        ):
            raise ValueError("Confirmed response style requires an event-linked speech outcome")
        clean_feedback = (
            None
            if feedback is None
            else self._bound_metadata_str(feedback, _MAX_FEEDBACK_LEN, "outcome feedback")
        )
        ts = self._coerce_now(now)
        cutoff = ts - _OUTCOME_RETENTION_S
        resolved_id = (
            f"out_{secrets.token_hex(8)}"
            if outcome_id is None
            else self._validate_entity_id(outcome_id, "outcome ID")
        )
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            if event_id is not None:
                if db.execute(
                    "SELECT 1 FROM deleted_episode_ids WHERE event_id=?",
                    (event_id,),
                ).fetchone() is not None:
                    raise ValueError("Event was forgotten")
                self._require_unsealed_event_write(db)
            db.execute(
                "DELETE FROM interaction_outcomes WHERE robot_id=? AND created_at < ?",
                (robot_id, cutoff),
            )
            db.execute(
                """INSERT INTO interaction_outcomes (
                       id, robot_id, revision, event_id, cue,
                       chosen_action, outcome, feedback, created_at
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    resolved_id, robot_id, revision, event_id, clean_cue,
                    clean_action, clean_outcome, clean_feedback, ts,
                ),
            )
            row = db.execute(
                """SELECT id, robot_id, revision, event_id, cue,
                          chosen_action, outcome, feedback, created_at
                     FROM interaction_outcomes WHERE id=?""",
                (resolved_id,),
            ).fetchone()
            assert row is not None
            if (
                confirmed_style_order is not None
                and self._advance_response_style_floor(db, confirmed_style_order)
            ):
                self._write_habit(
                    db, robot_id, "last_response_style",
                    json.dumps(
                        {"role": confirmed_style_role, "outcome": "spoken"},
                        separators=(",", ":"),
                    ),
                    "confirmed_outcome", ts, event_id,
                )
        return self._outcome_from_row(row)

    def list_outcomes(
        self,
        robot_id: str,
        *,
        since_days: float = 7.0,
        limit: int = 100,
        now: float | None = None,
    ) -> list[InteractionOutcome]:
        self._require_robot(robot_id)
        if (
            type(since_days) not in (int, float)
            or not math.isfinite(since_days)
            or not 0.0 < float(since_days) <= 7.0
        ):
            raise ValueError("since_days must be in (0, 7]")
        if type(limit) is not int or not 1 <= limit <= 200:
            raise ValueError("Outcome limit must be 1..200")
        ts = self._coerce_now(now)
        cutoff = ts - float(since_days) * 86400.0
        with self._connect(robot_id) as db:
            rows = db.execute(
                """SELECT id, robot_id, revision, event_id, cue,
                          chosen_action, outcome, feedback, created_at
                     FROM interaction_outcomes
                    WHERE robot_id=? AND created_at >= ?
                    ORDER BY created_at DESC, id ASC
                    LIMIT ?""",
                (robot_id, cutoff, limit),
            ).fetchall()
        return [self._outcome_from_row(row) for row in rows]

    def get_outcome(
        self,
        robot_id: str,
        outcome_id: str,
        *,
        now: float | None = None,
    ) -> InteractionOutcome | None:
        self._require_robot(robot_id)
        self._validate_entity_id(outcome_id, "outcome ID")
        ts = self._coerce_now(now)
        cutoff = ts - _OUTCOME_RETENTION_S
        with self._connect(robot_id) as db:
            row = db.execute(
                """SELECT id, robot_id, revision, event_id, cue,
                          chosen_action, outcome, feedback, created_at
                     FROM interaction_outcomes
                    WHERE robot_id=? AND id=? AND created_at >= ?""",
                (robot_id, outcome_id, cutoff),
            ).fetchone()
            if row is None:
                return None
            ev_id = row[3]
            if ev_id is not None and db.execute(
                "SELECT 1 FROM deleted_episode_ids WHERE event_id=?",
                (ev_id,),
            ).fetchone() is not None:
                return None
        return self._outcome_from_row(row)

    @staticmethod
    def _retire_feedback(db: sqlite3.Connection, robot_id: str, event: str, selected: str) -> None:
        habit = db.execute(
            """SELECT source_outcome_id, value_json FROM learned_habits
                WHERE robot_id=? AND key='feedback_signal' AND source_event_id=?
                  AND (source_outcome_id=? OR source_outcome_id IS NULL)""",
            (robot_id, event, selected),
        ).fetchone()
        facts = db.execute(
            """SELECT source_outcome_id, fact_key, value
                 FROM semantic_fact_sources JOIN semantic_facts USING(fact_key)
                WHERE event_id=? AND predicate='operator_feedback' AND status='active'
                  AND (source_outcome_id=? OR source_outcome_id IS NULL)""",
            (event, selected),
        ).fetchall()

        # Event-only rows predate outcome attribution. Keep each only while another
        # confirmed rating independently supports that particular habit or fact.
        supported = set()
        if (habit and habit[0] is None) or any(row[0] is None for row in facts):
            for text, outcome in db.execute(
                """SELECT feedback, outcome FROM interaction_outcomes
                    WHERE robot_id=? AND event_id=? AND id<>? AND feedback IS NOT NULL""",
                (robot_id, event, selected),
            ):
                if _confirmed_feedback(outcome) and not _WITHDRAW_RATING.match(text):
                    supported.add(text)
        if habit and (habit[0] is not None or not any(
            {**_classify_feedback_signal(text), "event_id": event[:64]} == json.loads(habit[1])
            for text in supported
        )):
            db.execute(
                "DELETE FROM learned_habits WHERE robot_id=? AND key='feedback_signal'",
                (robot_id,),
            )
        for owner, key, value in facts:
            if owner is None and any(" ".join(text[:160].split()) == value for text in supported):
                continue
            db.execute(
                "DELETE FROM semantic_fact_sources WHERE event_id=? AND fact_key=?", (event, key),
            )
            remaining, = db.execute(
                "SELECT COUNT(*) FROM semantic_fact_sources WHERE fact_key=?", (key,),
            ).fetchone()
            if remaining:
                db.execute(
                    "UPDATE semantic_facts SET observation_count=? WHERE fact_key=?",
                    (remaining, key),
                )
            else:
                db.execute("DELETE FROM semantic_facts WHERE fact_key=?", (key,))

    def save_feedback_fact(
        self, robot_id: str, event_id: str, outcome_id: str, feedback: str, consent_epoch: int,
    ) -> None:
        """Recheck the selected annotation inside the delayed writer's transaction."""
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            current = db.execute(
                """SELECT feedback, outcome FROM interaction_outcomes
                    WHERE robot_id=? AND event_id=? AND id=? AND created_at>=?""",
                (robot_id, event_id, outcome_id, time.time() - _OUTCOME_RETENTION_S),
            ).fetchone()
            if not current or current[0] != feedback.strip():
                return
            if not _confirmed_feedback(current[1]):
                return
            key = f"feedback_{event_id[:24]}".lower().replace("-", "_")
            value = current[0][:160]
            if db.execute(
                """SELECT 1 FROM semantic_facts JOIN semantic_fact_sources USING (fact_key)
                    WHERE fact_key=? AND predicate='operator_feedback' AND status='active'
                      AND (value<>? OR (event_id=? AND source_outcome_id IS NOT ?))""",
                (key, " ".join(value.split()), event_id, outcome_id),
            ).fetchone():
                key = "feedback." + hashlib.sha256(outcome_id.encode()).hexdigest()[:40]
            fact = self._consolidate_semantic_fact_tx(
                db, robot_id, fact_key=key, predicate="operator_feedback", value=value,
                source_event_ids=[event_id], confidence=0.9, consent_epoch=consent_epoch,
                verified_at=time.time(),
            )
            if fact is not None:
                db.execute(
                    """UPDATE semantic_fact_sources SET source_outcome_id=?
                        WHERE fact_key=? AND event_id=?""",
                    (outcome_id, key, event_id),
                )

    def attach_outcome_feedback(
        self,
        robot_id: str,
        event_id: str,
        feedback: str,
        *,
        outcome_id: str | None = None,
        now: float | None = None,
    ) -> tuple[str, bool] | None:
        """Annotate one retained outcome; return its ID and whether it can teach."""
        self._require_robot(robot_id)
        if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
            raise ValueError("Invalid outcome event_id")
        if outcome_id is not None:
            self._validate_entity_id(outcome_id, "outcome ID")
        clean_feedback = self._validate_brief_text(
            feedback, _MAX_FEEDBACK_LEN, "outcome feedback",
        )
        ts = self._coerce_now(now)
        cutoff = ts - _OUTCOME_RETENTION_S
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            # Once sealed, a missing tombstone no longer proves an event was not forgotten.
            rows = db.execute(
                """SELECT id, outcome FROM interaction_outcomes
                    WHERE robot_id=? AND event_id=? AND created_at >= ?
                      AND (? IS NULL OR id=?)
                      AND EXISTS (SELECT 1 FROM deletion_fence_guard
                                  WHERE singleton=1 AND writes_sealed=0)
                      AND NOT EXISTS (SELECT 1 FROM deleted_episode_ids WHERE event_id=?)
                    LIMIT 2""",
                (robot_id, event_id, cutoff, outcome_id, outcome_id, event_id),
            ).fetchall()
            if len(rows) > 1:
                raise ValueError("Multiple outcomes match this event; specify outcome_id")
            if not rows:
                return None
            selected_id, outcome = rows[0]
            db.execute(
                "UPDATE interaction_outcomes SET feedback=? WHERE robot_id=? AND id=?",
                (clean_feedback, robot_id, selected_id),
            )
            # Explicit annotation is independent of automatic generalization.
            # Submitted/unknown playback and ambiguous wording cannot teach
            # either a habit or a derived semantic fact.
            confirmed = _confirmed_feedback(outcome)
            withdraw = bool(_WITHDRAW_RATING.match(clean_feedback))
            signal = _classify_feedback_signal(clean_feedback) if confirmed and not withdraw else {}
            can_teach = bool(signal)
            if confirmed and (withdraw or can_teach):
                self._retire_feedback(db, robot_id, event_id, selected_id)
            if can_teach:
                self._write_habit(
                    db, robot_id, "feedback_signal",
                    json.dumps({**signal, "event_id": event_id[:64]}),
                    "operator_feedback", ts, event_id, selected_id,
                )
        return str(selected_id), can_teach

    # --- Visible, Resettable Learned Habits ---

    def capture_response_style_order(self, robot_id: str) -> int | None:
        """Allocate at an affirmative ACK or an acquired explicit mutation transaction."""
        self._require_robot(robot_id)
        with self._response_style_lock:
            order = self._response_style_orders[robot_id]
            if order == _MAX_RESPONSE_STYLE_ORDER:
                return None
            order += 1
            self._response_style_orders[robot_id] = order
            return order

    @staticmethod
    def _advance_response_style_floor(db: sqlite3.Connection, order: int) -> bool:
        # Commit the per-pet watermark in the same transaction as the style.
        # Forget may remove a learned row, but must not revive superseded learning.
        return db.execute(
            """INSERT INTO pet_settings(singleton,manual_quiet,response_style_order)
               VALUES (1,0,?)
               ON CONFLICT(singleton) DO UPDATE SET
                   response_style_order=excluded.response_style_order
               WHERE excluded.response_style_order > pet_settings.response_style_order""",
            (order,),
        ).rowcount == 1

    def _retire_pending_response_styles(self, db: sqlite3.Connection, robot_id: str) -> None:
        order = self.capture_response_style_order(robot_id)
        # At saturation, explicit operator choices remain valid and deny every
        # previously issued token, while optional learning can no longer allocate.
        self._advance_response_style_floor(
            db, order if order is not None else _MAX_RESPONSE_STYLE_ORDER,
        )

    def set_habit(
        self,
        robot_id: str,
        key: str,
        value: object,
        *,
        source: str = "observed",
        now: float | None = None,
    ) -> LearnedHabit:
        self._require_robot(robot_id)
        self._reject_forbidden_habit_key(key)
        clean_source = self._validate_brief_text(source, 40, "habit source")
        try:
            value_json = json.dumps(
                value, ensure_ascii=True, allow_nan=False, separators=(",", ":"),
            )
        except (TypeError, ValueError) as exc:
            raise ValueError("Habit value must be finite JSON-serializable data") from exc
        if len(value_json) > _MAX_HABIT_VALUE_JSON_LEN:
            raise ValueError("Habit value exceeds bounded size limit")
        ts = self._coerce_now(now)
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            if key == "last_response_style":
                self._retire_pending_response_styles(db, robot_id)
            self._write_habit(db, robot_id, key, value_json, clean_source, ts, None)
        return LearnedHabit(
            robot_id=robot_id,
            key=key,
            value=json.loads(value_json),
            source=clean_source,
            updated_at=ts,
        )

    @staticmethod
    def _write_habit(
        db: sqlite3.Connection, robot_id: str, key: str, value_json: str,
        source: str, ts: float, source_event_id: str | None, source_outcome_id: str | None = None,
    ) -> None:
        db.execute(
            """INSERT INTO learned_habits
                   (robot_id, key, value_json, source, updated_at,
                    source_event_id, source_outcome_id)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(robot_id, key) DO UPDATE SET
                   value_json=excluded.value_json, source=excluded.source,
                   updated_at=excluded.updated_at, source_event_id=excluded.source_event_id,
                   source_outcome_id=excluded.source_outcome_id""",
            (robot_id, key, value_json, source, ts, source_event_id, source_outcome_id),
        )

    def list_habits(self, robot_id: str) -> list[LearnedHabit]:
        self._require_robot(robot_id)
        with self._connect(robot_id) as db:
            rows = db.execute(
                """SELECT robot_id, key, value_json, source, updated_at
                     FROM learned_habits
                    WHERE robot_id=?
                    ORDER BY key ASC""",
                (robot_id,),
            ).fetchall()
        habits: list[LearnedHabit] = []
        for r_id, key, value_json, source, updated_at in rows:
            habits.append(
                LearnedHabit(
                    robot_id=str(r_id),
                    key=str(key),
                    value=json.loads(str(value_json)),
                    source=str(source),
                    updated_at=float(updated_at),
                )
            )
        return habits

    def feedback_source_event(self, robot_id: str, value: dict[str, object]) -> str | None:
        """Resolve a current outcome rating without using its truncated display ID."""
        with self._connect(robot_id) as db:
            row = db.execute(
                """SELECT source_event_id, value_json FROM learned_habits
                   WHERE robot_id=? AND key='feedback_signal' AND source_outcome_id IS NOT NULL""",
                (robot_id,),
            ).fetchone()
        return row[0] if row and json.loads(row[1]) == value else None

    def reset_habits(self, robot_id: str) -> int:
        """Delete learned habits for robot_id without touching character or preferences."""
        self._require_robot(robot_id)
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            self._retire_pending_response_styles(db, robot_id)
            return db.execute(
                "DELETE FROM learned_habits WHERE robot_id=?", (robot_id,),
            ).rowcount

    # --- Versioned, Reversible Per-Pet Behavior Settings ---

    @staticmethod
    def _behavior_from_row(row: tuple[object, ...]) -> BehaviorProfile:
        try:
            raw_prefs = json.loads(str(row[3]))
            prefs = tuple(str(p) for p in raw_prefs) if isinstance(raw_prefs, list) else ()
        except json.JSONDecodeError:
            prefs = ()
        constraints = BehaviorConstraints()
        if len(row) > 6 and row[6] is not None:
            try:
                parsed = json.loads(str(row[6]))
                constraints = BehaviorConstraints.from_mapping(parsed)
            except (json.JSONDecodeError, ValueError):
                constraints = BehaviorConstraints()
        validate_pet_identity(row[7], row[8])
        return BehaviorProfile(
            name=row[7],
            voice=row[8],
            revision=int(row[0]),
            robot_id=str(row[1]),
            character=str(row[2]),
            preferences=prefs,
            note=str(row[4]),
            created_at=float(row[5]),
            constraints=constraints,
        )

    def get_behavior_revision(
        self, robot_id: str, revision: int,
    ) -> BehaviorProfile | None:
        self._require_robot(robot_id)
        if type(revision) is not int or revision <= 0:
            return None
        with self._connect(robot_id) as db:
            row = db.execute(
                """SELECT revision, robot_id, character, preferences_json, note,
                          created_at, constraints_json, name, voice
                     FROM pet_behavior_revisions
                    WHERE robot_id=? AND revision=?""",
                (robot_id, revision),
            ).fetchone()
        return self._behavior_from_row(row) if row is not None else None

    def get_effective_behavior(
        self, robot_id: str, default_character: str = "",
        default_preferences: Iterable[str] = (),
    ) -> BehaviorProfile:
        self._require_robot(robot_id)
        with self._connect(robot_id) as db:
            row = db.execute(
                """SELECT revision, robot_id, character, preferences_json, note,
                          created_at, constraints_json, name, voice
                     FROM pet_behavior_revisions
                    WHERE robot_id=?
                    ORDER BY revision DESC
                    LIMIT 1""",
                (robot_id,),
            ).fetchone()
        if row is None:
            return BehaviorProfile(
                robot_id=robot_id,
                revision=0,
                character=default_character,
                preferences=tuple(default_preferences),
                note="",
                created_at=0.0,
                constraints=BehaviorConstraints(),
            )
        return self._behavior_from_row(row)

    def save_behavior_revision(
        self,
        robot_id: str,
        expected_revision: int,
        *,
        character: str,
        preferences: Iterable[str],
        constraints: BehaviorConstraints | None = None,
        name: str | None = None,
        voice: str | None = None,
        validate_name: Callable[[str | None], None] | None = None,
        note: str = "",
        now: float | None = None,
    ) -> BehaviorProfile:
        self._require_robot(robot_id)
        if type(expected_revision) is not int or expected_revision < 0:
            raise ValueError("expected_revision must be a non-negative integer")
        validate_pet_identity(name, voice)
        if name is not None and validate_name is not None:
            validate_name(name)
        clean_character = clean_behavior_character(character)
        clean_prefs = self._reject_permission_escalation(preferences)
        if constraints is not None and not isinstance(constraints, BehaviorConstraints):
            raise ValueError("constraints must be a BehaviorConstraints instance")
        if type(note) is not str or len(note) > _MAX_NOTE_LEN:
            raise ValueError("Invalid behavior revision note")
        if _INVALID_MEMORY_CHARACTER.search(note):
            raise ValueError("Invalid behavior revision note")
        clean_note = note.strip()
        ts = self._coerce_now(now)
        prefs_json = json.dumps(list(clean_prefs), ensure_ascii=True, separators=(",", ":"))
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            current_row = db.execute(
                """SELECT revision, constraints_json, name, voice
                     FROM pet_behavior_revisions
                    WHERE robot_id=?
                    ORDER BY revision DESC
                    LIMIT 1""",
                (robot_id,),
            ).fetchone()
            current_rev = int(current_row[0]) if current_row is not None else 0
            if current_rev != expected_revision:
                raise BehaviorRevisionConflict(
                    f"Expected behavior revision {expected_revision}, got {current_rev}"
                )
            if current_row is not None:
                name = name or current_row[2]
                voice = voice or current_row[3]
            if constraints is None:
                effective_constraints = BehaviorConstraints()
                if current_row is not None and current_row[1] is not None:
                    try:
                        effective_constraints = BehaviorConstraints.from_mapping(
                            json.loads(str(current_row[1]))
                        )
                    except (json.JSONDecodeError, ValueError):
                        effective_constraints = BehaviorConstraints()
            else:
                effective_constraints = constraints
            constraints_json = json.dumps(
                effective_constraints.as_dict(),
                ensure_ascii=True,
                allow_nan=False,
                separators=(",", ":"),
            )
            cursor = db.execute(
                """INSERT INTO pet_behavior_revisions (
                       robot_id, character, preferences_json, constraints_json,
                       note, created_at, name, voice
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (robot_id, clean_character, prefs_json, constraints_json, clean_note,
                 ts, name, voice),
            )
            new_rev = int(cursor.lastrowid)
        return BehaviorProfile(
            robot_id=robot_id,
            revision=new_rev,
            name=name,
            voice=voice,
            character=clean_character,
            preferences=clean_prefs,
            note=clean_note,
            created_at=ts,
            constraints=effective_constraints,
        )

    def list_behavior_revisions(
        self, robot_id: str, *, limit: int = 20,
    ) -> list[BehaviorProfile]:
        self._require_robot(robot_id)
        if type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError("Behavior revision limit must be 1..100")
        with self._connect(robot_id) as db:
            rows = db.execute(
                """SELECT revision, robot_id, character, preferences_json, note,
                          created_at, constraints_json, name, voice
                     FROM pet_behavior_revisions
                    WHERE robot_id=?
                    ORDER BY revision DESC
                    LIMIT ?""",
                (robot_id, limit),
            ).fetchall()
        return [self._behavior_from_row(row) for row in rows]

    def undo_behavior_revision(
        self,
        robot_id: str,
        target_revision: int,
        default_character: str = "",
        default_preferences: Iterable[str] = (),
        *,
        validate_name: Callable[[str | None], None] | None = None,
        now: float | None = None,
    ) -> BehaviorProfile:
        self._require_robot(robot_id)
        if type(target_revision) is not int or target_revision < 0:
            raise ValueError("target_revision must be a non-negative integer")
        ts = self._coerce_now(now)
        with self._connect(robot_id) as db:
            db.execute("BEGIN IMMEDIATE")
            if target_revision == 0:
                name = voice = None
                character = clean_behavior_character(default_character)
                prefs = self._reject_permission_escalation(default_preferences)
                constraints = BehaviorConstraints()
            else:
                target = db.execute(
                    """SELECT revision, robot_id, character, preferences_json, note,
                              created_at, constraints_json, name, voice
                         FROM pet_behavior_revisions
                        WHERE robot_id=? AND revision=?""",
                    (robot_id, target_revision),
                ).fetchone()
                if target is None:
                    raise ValueError("Target behavior revision not found")
                restored = self._behavior_from_row(target)
                name, voice = restored.name, restored.voice
                character = restored.character
                prefs = self._reject_permission_escalation(restored.preferences)
                constraints = restored.constraints
            if validate_name is not None:
                validate_name(name)
            prefs_json = json.dumps(list(prefs), ensure_ascii=True, separators=(",", ":"))
            constraints_json = json.dumps(
                constraints.as_dict(), ensure_ascii=True, allow_nan=False, separators=(",", ":"),
            )
            note = f"undo:{target_revision}"
            cursor = db.execute(
                """INSERT INTO pet_behavior_revisions (
                       robot_id, character, preferences_json, constraints_json,
                       note, created_at, name, voice
                   ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                (robot_id, character, prefs_json, constraints_json, note, ts, name, voice),
            )
            new_rev = int(cursor.lastrowid)
        return BehaviorProfile(
            robot_id=robot_id,
            revision=new_rev,
            name=name,
            voice=voice,
            character=character,
            preferences=prefs,
            note=note,
            created_at=ts,
            constraints=constraints,
        )

    # --- Linked Forgetting ---

    @classmethod
    def _forget_linked_context_tx(
        cls, db: sqlite3.Connection, robot_id: str, clean_ids: list[str],
    ) -> tuple[dict[str, int], tuple[StandingIntent, ...]]:
        marks = ",".join("?" for _ in clean_ids)
        for event_id in clean_ids:
            cls._fence_episode_replay(db, event_id)
        ideas_deleted = db.execute(
            f"DELETE FROM short_lived_ideas WHERE robot_id=? AND source_event_id IN ({marks})",
            (robot_id, *clean_ids),
        ).rowcount
        prior_intents = tuple(cls._intent_from_row(row) for row in db.execute(
            f"SELECT {cls._INTENT_COLUMNS} FROM standing_intents "
            f"WHERE robot_id=? AND source_event_id IN ({marks})",
            (robot_id, *clean_ids),
        ).fetchall())
        intents_removed = db.execute(
            f"DELETE FROM standing_intents WHERE robot_id=? AND source_event_id IN ({marks})",
            (robot_id, *clean_ids),
        ).rowcount
        projects_deleted = db.execute(
            f"DELETE FROM pet_projects WHERE robot_id=? AND source_event_id IN ({marks})",
            (robot_id, *clean_ids),
        ).rowcount
        cls._retract_observations(db, robot_id, clean_ids)
        db.execute(
            f"DELETE FROM learned_habits WHERE robot_id=? AND source_event_id IN ({marks})",
            (robot_id, *clean_ids),
        )
        outcomes_cleared = db.execute(
            f"""UPDATE interaction_outcomes
                   SET cue='', feedback=NULL
                 WHERE robot_id=? AND event_id IN ({marks})
                   AND (cue <> '' OR feedback IS NOT NULL)""",
            (robot_id, *clean_ids),
        ).rowcount
        # Linked-only forgetting retires feedback, not the retained episode's
        # independently witnessed facts. Count remaining exact source links
        # before removing them, preserving the episode-delete status contract.
        db.execute(
            f"""WITH feedback_support AS (
                   SELECT s.fact_key, SUM(s.event_id NOT IN ({marks})) AS remaining
                     FROM semantic_fact_sources s JOIN semantic_facts f USING (fact_key)
                    WHERE f.predicate='operator_feedback' AND f.status='active'
                    GROUP BY s.fact_key HAVING remaining < COUNT(*)
                 )
                 UPDATE semantic_facts
                    SET observation_count=CASE WHEN remaining > 0 THEN remaining
                                               ELSE observation_count END,
                        status=CASE WHEN remaining = 0 THEN 'forgotten' ELSE status END
                   FROM feedback_support
                  WHERE semantic_facts.fact_key=feedback_support.fact_key""",
            clean_ids,
        )
        db.execute(
            f"""DELETE FROM semantic_fact_sources
                 WHERE event_id IN ({marks}) AND fact_key IN (
                    SELECT fact_key FROM semantic_facts WHERE predicate='operator_feedback'
                 )""",
            clean_ids,
        )
        return {
            "ideas_deleted": ideas_deleted,
            "intents_removed": intents_removed,
            "projects_deleted": projects_deleted,
            "outcomes_cleared": outcomes_cleared,
        }, prior_intents

    def forget_linked_context(
        self, robot_id: str, *, event_ids: tuple[str, ...] = (),
    ) -> dict[str, int]:
        """Purge ideas, reminders, projects, and outcome cues/feedback; fence resurrection."""
        self._require_robot(robot_id)
        if not event_ids:
            return {
                "ideas_deleted": 0,
                "intents_removed": 0,
                "projects_deleted": 0,
                "outcomes_cleared": 0,
            }
        clean_ids: list[str] = []
        for event_id in dict.fromkeys(event_ids):
            if type(event_id) is not str or not _EVENT_ID.fullmatch(event_id):
                raise ValueError("Invalid memory event ID")
            clean_ids.append(event_id)
        with self._standing_target_mutation(robot_id, request_ids=clean_ids):
            with self._connect(robot_id) as db:
                db.execute("BEGIN IMMEDIATE")
                counts, prior_intents = self._forget_linked_context_tx(db, robot_id, clean_ids)
            self._retire_standing_targets(prior_intents)
            return counts
