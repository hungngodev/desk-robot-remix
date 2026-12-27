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

import math
import os
import re
import sqlite3
import stat
import time
import unicodedata
from collections.abc import Callable
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timedelta, tzinfo
from difflib import SequenceMatcher
from functools import wraps
from pathlib import Path

from .fleet_identity import valid_unique_robot_ids
from .private_files import (
    is_private_robot_id,
    validate_private_directory_ancestry,
    validate_private_sqlite_files,
)

_EVENT_ID = re.compile(r"[A-Za-z0-9_-]{1,96}\Z")
_EVENT_KIND = re.compile(r"[a-z_]{1,40}\Z")
NATIVE_HEARD_TURN_PATTERN = r"^[0-9a-f]{12}:(?:0|[1-9][0-9]{0,18})$"
_RELAY_TOKEN = re.compile(r"[0-9a-f]{32}\Z")

# G005 producers use one canonical fictional event kind (no legacy "dream" alias).
# The event kind, not a generated story's wording, owns this boundary.
FICTIONAL_MEMORY_KINDS = ("fictional_dream",)
PEER_MEMORY_KINDS = ("peer_claim", "peer_report", "peer_utterance")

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
    """Private episode writes are disabled after the deletion fence fills."""


class CoreMemoryMutationSuperseded(RuntimeError):
    """A newer operator mutation retired this core slot request."""


class EpisodeMemoryMutationSuperseded(RuntimeError):
    """A newer operator correction or deletion retired this episode request."""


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


def _fts_query(text: str) -> str:
    """Safely quote bounded Unicode query tokens for SQLite FTS5 MATCH.

    Porter stemming and tokenization belong to SQLite, not custom Python
    suffix rules. Quoted individual tokens also prevent FTS5 operators or
    user hyphens from becoming query syntax.
    """
    # Streaming ASR and clients can send canonically equivalent NFD text, and
    # SQLite FTS5 unicode61 indexes simple lowercase rather than full casefold
    # (for example German "Straße" -> "straße" vs casefold "strasse").
    forms = (
        unicodedata.normalize("NFC", text.casefold()),
        unicodedata.normalize("NFC", text.lower()),
    )
    terms: list[str] = []
    seen_terms: set[str] = set()
    for raw_form in forms:
        stripped = _strip_trailing_time_qualifier(
            _VOICE_RECALL_PREFIX.sub("", raw_form.strip(), count=1)
        )
        for term in _WORDS.findall(stripped)[:96]:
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
    if len(row) != 9:
        return None
    (
        event_id, source, witnessed_raw, kind, summary, at,
        confidence, relevance, operator_edited_raw,
    ) = row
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
    age_days = max(0.0, now - float(at)) / 86400
    # BM25 scores are lower for better matches. Quantize tiny
    # floating noise so confidence, firsthand source and recency
    # fairly break equal-ranking topical results.
    rank = (
        round(-float(relevance), 6),
        float(confidence) + (0.25 if witnessed else 0) + 0.25 / (1 + age_days / 14),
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
        if any(SequenceMatcher(None, norm, prior).ratio() >= 0.88 for prior in comparable):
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
    ranked.sort(key=lambda entry: entry[0], reverse=True)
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
        self._protect_memory_root()
        self.initial_manual_quiet: set[str] = set()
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
            # Serialize schema inspection, DDL, triggers and FTS rebuild.
            # Otherwise competing initializers can both attempt ALTER TABLE.
            db.execute("BEGIN IMMEDIATE")
            self._initialize_episode_tables(db, robot)
            self._initialize_provenance_tables(db)
            self._initialize_deletion_fence(db)
            self._initialize_mutation_tables(db)
            self._seal_episode_mutation_budget(db)
            self._initialize_search_index(db)
            # Operator settings are neither recallable memories nor motion permissions.
            db.execute(
                """CREATE TABLE IF NOT EXISTS pet_settings (
                       singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                       manual_quiet INTEGER NOT NULL CHECK(manual_quiet IN (0,1))
                   )"""
            )
            if db.execute("SELECT 1 FROM pet_settings WHERE manual_quiet=1").fetchone():
                self.initial_manual_quiet.add(robot)

    def _initialize_episode_tables(self, db: sqlite3.Connection, robot: str) -> None:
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
                             CHECK(operator_edited IN (0,1))
                       )"""
        )
        self._bind_database_identity(db, robot)
        # Older private databases lack nullable relay or edit provenance columns.
        cols = {row[1] for row in db.execute("PRAGMA table_info(memories)")}
        if "native_heard_turn" not in cols:
            db.execute("ALTER TABLE memories ADD COLUMN native_heard_turn TEXT")
        if "relay_token" not in cols:
            db.execute("ALTER TABLE memories ADD COLUMN relay_token TEXT")
        if "operator_edited" not in cols:
            db.execute(
                "ALTER TABLE memories ADD COLUMN operator_edited INTEGER NOT NULL DEFAULT 0"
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
        db.execute(
            """CREATE TRIGGER IF NOT EXISTS memories_fts_update
                       AFTER UPDATE ON memories BEGIN
                         INSERT INTO memories_fts(memories_fts,rowid,summary,kind)
                         VALUES ('delete',old.rowid,old.summary,old.kind);
                         INSERT INTO memories_fts(rowid,summary,kind)
                         VALUES (new.rowid,new.summary,new.kind);
                       END;"""
        )

    @staticmethod
    def _bind_database_identity(db: sqlite3.Connection, robot_id: str) -> None:
        """Bind the database to its pet inside the existing schema transaction."""
        already_bound = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='memory_identity'"
        ).fetchone() is not None
        db.execute(
            """CREATE TABLE IF NOT EXISTS memory_identity (
                 singleton INTEGER PRIMARY KEY CHECK(singleton=1),
                 robot_id TEXT NOT NULL
               )"""
        )
        identity = db.execute(
            "SELECT robot_id FROM memory_identity WHERE singleton=1"
        ).fetchone()
        if identity is None:
            if already_bound:
                raise ValueError("Private memory database identity unavailable")
            # Legacy filenames are the only identity for core-only stores.
            # At least reject a legacy episode whose provenance contradicts
            # that filename before adopting the existing database.
            if db.execute(
                """SELECT 1 FROM memories WHERE
                   (witnessed=1 AND source_robot<>?) OR
                   (witnessed=0 AND source_robot=?) LIMIT 1""",
                (robot_id, robot_id),
            ).fetchone() is not None:
                raise ValueError("Legacy memory provenance disagrees with robot identity")
            db.execute(
                "INSERT INTO memory_identity(singleton,robot_id) VALUES (1,?)",
                (robot_id,),
            )
        elif identity != (robot_id,):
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
                "INSERT OR REPLACE INTO pet_settings(singleton,manual_quiet) VALUES (1,?)",
                (quiet,),
            )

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
            if db.execute(
                "SELECT writes_sealed FROM deletion_fence_guard WHERE singleton=1"
            ).fetchone() != (0,):
                # A bounded tombstone table cannot faithfully represent an
                # unbounded event-ID set. Reject every new episode write
                # instead of forgetting an old operator deletion.
                raise MemoryWriteSealed(
                    "Private episode writes sealed after deletion fence budget"
                )
            if db.execute(
                "SELECT 1 FROM deleted_episode_ids WHERE event_id=?",
                (event_id,),
            ).fetchone() is not None:
                return False
            cursor = db.execute(
                """INSERT OR IGNORE INTO memories
                   (event_id,source_robot,witnessed,kind,summary,observed_at,confidence,
                    relay_token,operator_edited,native_heard_turn)
                   VALUES (?,?,?,?,?,?,?,?,?,?)""",
                (
                    event_id, source_robot, int(witnessed), kind, summary.strip(),
                    float(when), float(confidence), relay_token, int(relay_operator_edited),
                    native_heard_turn,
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
                return False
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
                return False
            return retained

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
        excluded_kinds = (*FICTIONAL_MEMORY_KINDS, *PEER_MEMORY_KINDS)
        marks = ",".join("?" for _ in excluded_kinds)
        with self._connect(robot_id) as db:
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
                           COALESCE(m.operator_edited,0)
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
        return _rank_search_rows(
            robot_id, rows, now=time.time(), limit=limit, own_only=own_only, query=query,
        )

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
            # Only the operator-correctable description changes. Event identity,
            # source, firsthand/peer attribution, kind, time and confidence stay
            # immutable, and the existing FTS UPDATE trigger refreshes search.
            return db.execute(
                "UPDATE memories SET summary=?,relay_token=NULL,operator_edited=1 "
                "WHERE event_id=?",
                (clean, event_id),
            ).rowcount == 1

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
            return db.execute(
                "DELETE FROM memories WHERE event_id=?", (event_id,)
            ).rowcount == 1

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
                       )""",
                (*unique_ids, robot_id, *excluded_kinds),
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
