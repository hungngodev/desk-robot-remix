"""Full-duplex overlap arbitration, bounded mic pre-roll and STOP latency trace."""
from __future__ import annotations

import re
import unicodedata
from collections import deque
from dataclasses import dataclass
from typing import Literal

from .json_strict import is_nonnegative_finite_number as _valid_stamp

OverlapState = Literal["idle", "pending_overlap", "backchannel", "interrupt", "unknown"]

_BACKCHANNEL_TOKENS = frozenset({
    "yeah", "yes", "yep", "uh", "huh", "uh-huh", "mm", "mhm",
    "mm-hm", "mm-hmm", "okay", "ok", "right", "sure", "gotcha", "i see",
})
_EXPLICIT_STOP_RE = re.compile(
    r"\b(?:stop|halt|wait|hold\s+on|cancel|quiet|shut\s+up|be\s+quiet"
    r"|no|nope|don't|dont|never\s+mind|actually)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class OverlapKey:
    """Correlation identity for one overlapping human speech candidate."""

    connection_id: str
    robot_id: str
    output_generation: int
    candidate_generation: int


@dataclass
class _OverlapEntry:
    state: OverlapState
    started_at: float
    deadline_at: float
    deadline_continuous_at: float | None = None
    committed: bool = False


class OverlapDecisionArbiter:
    """Separate listener backchannels from committed floor-taking interruption."""

    MAX_ENTRIES = 64

    def __init__(self, *, max_pending_s: float = 0.45) -> None:
        if not _valid_stamp(max_pending_s) or max_pending_s <= 0:
            raise ValueError("Pending overlap window must be positive")
        self._max_pending_s = float(max_pending_s)
        self._entries: dict[OverlapKey, _OverlapEntry] = {}
        self._order: deque[OverlapKey] = deque()

    def begin_overlap(
        self, key: OverlapKey, *, now: float, deadline_s: float | None = None,
        now_continuous: float | None = None,
    ) -> OverlapState:
        """Register an active acoustic overlap without mutating current human goal."""
        if not _valid_stamp(now):
            raise ValueError("Invalid monotonic overlap clock")
        window = self._max_pending_s if deadline_s is None else float(deadline_s)
        if not _valid_stamp(window):
            raise ValueError("Invalid overlap deadline window")
        existing = self._entries.get(key)
        if existing is not None:
            self._expire_pending(existing, now=now, now_continuous=now_continuous)
            return existing.state
        while len(self._order) >= self.MAX_ENTRIES:
            oldest = self._order.popleft()
            self._entries.pop(oldest, None)
        self._entries[key] = _OverlapEntry(
            state="pending_overlap", started_at=now, deadline_at=now + window,
            deadline_continuous_at=(
                now_continuous + window if _valid_stamp(now_continuous) else None
            ),
        )
        self._order.append(key)
        return "pending_overlap"

    @staticmethod
    def _expire_pending(
        entry: _OverlapEntry, *, now: float, timed_out: bool = False,
        now_continuous: float | None = None,
    ) -> None:
        cont_expired = (
            _valid_stamp(now_continuous)
            and _valid_stamp(entry.deadline_continuous_at)
            and now_continuous >= entry.deadline_continuous_at
        )
        if (
            entry.state == "pending_overlap"
            and (timed_out or now >= entry.deadline_at or cont_expired)
        ):
            # The decision is terminal, but only resolve() may report its
            # one human interrupt to the owner. Admission cannot consume it.
            entry.state = "interrupt"

    def suppress_unsolicited_p3(
        self, robot_id: str, *, now: float, now_continuous: float | None = None,
    ) -> bool:
        """Veto unresolved overlap until its owner receives the interrupt decision."""
        if not _valid_stamp(now):
            return True
        for key, entry in self._entries.items():
            if key.robot_id == robot_id and not entry.committed:
                self._expire_pending(entry, now=now, now_continuous=now_continuous)
                cont_active = (
                    _valid_stamp(now_continuous)
                    and _valid_stamp(entry.deadline_continuous_at)
                    and now_continuous < entry.deadline_continuous_at
                )
                cont_missing = (
                    not _valid_stamp(now_continuous)
                    or not _valid_stamp(entry.deadline_continuous_at)
                )
                if entry.state != "backchannel" or (
                    now < entry.deadline_at and (cont_missing or cont_active)
                ):
                    return True
        return False

    def resolve(
        self,
        key: OverlapKey,
        *,
        now: float,
        transcript: str | None = None,
        robot_speaking: bool = True,
        consent_revoked: bool = False,
        safety_active: bool = False,
        connection_current: bool = True,
        timed_out: bool = False,
        classifier_failed: bool = False,
        now_continuous: float | None = None,
    ) -> tuple[OverlapState, bool]:
        """Classify overlap; returns (decision, newly_committed_human_interrupt).

        Never blindly whitelists standalone acknowledgment words across idle,
        explicit stop, withdrawal, safety, or continuation contexts.
        """
        if not connection_current or consent_revoked:
            self.invalidate_connection(key.connection_id, robot_id=key.robot_id)
            # Revoking source authority is a scope fence, not evidence that
            # a new human turn was committed. Repeated revocation stays inert.
            return ("unknown", False) if not consent_revoked else ("interrupt", False)
        entry = self._entries.get(key)
        if entry is None:
            return "unknown", False
        if entry.committed:
            # Already committed once for this exact key: never double-commit.
            return entry.state, False
        if _valid_stamp(now):
            self._expire_pending(
                entry, now=now, timed_out=timed_out, now_continuous=now_continuous,
            )
        if (not _valid_stamp(now) or safety_active or classifier_failed
                or entry.state == "interrupt"):
            entry.state = "interrupt"
            entry.committed = True
            return "interrupt", True
        cleaned = " ".join((transcript or "").casefold().split())
        stripped = re.sub(r"[^\w\s-]", "", cleaned).strip()
        words = stripped.split()
        if not words or not any(ch.isalnum() for ch in stripped):
            return entry.state, False
        if (not robot_speaking or cleaned.endswith(("?", "？"))
                or _EXPLICIT_STOP_RE.search(cleaned)):
            entry.state = "interrupt"
            entry.committed = True
            return "interrupt", True
        # Accept one standalone Vietnamese acknowledgment, not a question or continuation.
        vi_ack = unicodedata.normalize("NFC", cleaned.removesuffix(".")) == "ừ"
        if vi_ack or (
            len(words) <= 2 and (
                stripped in _BACKCHANNEL_TOKENS or all(w in _BACKCHANNEL_TOKENS for w in words)
            )
        ):
            entry.state = "backchannel"
            # ASR may extend an acknowledgment into a correction. Only an
            # interruption retires this candidate and advances the human turn.
            return "backchannel", False
        entry.state = "interrupt"
        entry.committed = True
        return "interrupt", True

    def entry_state(self, key: OverlapKey) -> OverlapState | None:
        """Inspect current state of an overlap candidate without mutating it."""
        entry = self._entries.get(key)
        return entry.state if entry is not None else None

    def is_expired_pending(
        self, key: OverlapKey, *, now: float, now_continuous: float | None = None,
    ) -> bool:
        """Return True when an uncommitted candidate has reached its deadline."""
        entry = self._entries.get(key)
        if entry is None or entry.committed or not _valid_stamp(now):
            return False
        self._expire_pending(entry, now=now, now_continuous=now_continuous)
        return entry.state == "interrupt"

    def retire_key(self, key: OverlapKey) -> None:
        """Retire an uncommitted candidate when its turn/output generation ends."""
        entry = self._entries.get(key)
        if entry is not None and not entry.committed:
            self._entries.pop(key, None)

    def invalidate_connection(self, connection_id: str, *, robot_id: str | None = None) -> None:
        for key in list(self._order):
            if key.connection_id == connection_id and (
                robot_id is None or key.robot_id == robot_id
            ):
                self._entries.pop(key, None)


@dataclass(frozen=True)
class StagedPcmFrame:
    """One validated post-AEC decoded 16 kHz mono frame retained in pre-roll/live FIFO."""

    pcm: bytes
    have_voice: bool
    captured_at: float
    captured_continuous_at: float | None
    seq: int


class MicPreRollBuffer:
    """Bounded 300ms (9600B) pre-roll ring + onset-frozen FIFO across speaker cleanup."""

    MAX_PREROLL_BYTES = 9600
    MAX_LIVE_FIFO_FRAMES = 25

    def __init__(self, *, max_age_s: float = 1.5) -> None:
        if not _valid_stamp(max_age_s) or max_age_s <= 0:
            raise ValueError("Invalid pre-roll max_age_s")
        self.max_age_s = float(max_age_s)
        self._scope: tuple[str, str, int] | None = None
        self._ring: deque[StagedPcmFrame] = deque()
        self._ring_bytes = 0
        self._frozen_prefix: list[StagedPcmFrame] = []
        self._live_fifo: deque[StagedPcmFrame] = deque()
        self._onset_committed = False
        self._last_seq: int | None = None
        self._overflowed = False

    def _reset_scope(self, scope: tuple[str, str, int]) -> None:
        self._scope = scope
        self._ring.clear()
        self._ring_bytes = 0
        self._frozen_prefix.clear()
        self._live_fifo.clear()
        self._onset_committed = False
        self._last_seq = None
        self._overflowed = False

    def clear(self, reason: str = "reset") -> None:
        """Discard ephemeral mic buffers on privacy revoke, disconnect or failure."""
        _ = reason
        self._scope = None
        self._ring.clear()
        self._ring_bytes = 0
        self._frozen_prefix.clear()
        self._live_fifo.clear()
        self._onset_committed = False
        self._last_seq = None
        self._overflowed = False

    @property
    def onset_committed(self) -> bool:
        return self._onset_committed

    def stage_frame(
        self,
        pcm: bytes,
        *,
        have_voice: bool,
        captured_at: float,
        captured_continuous_at: float | None,
        seq: int,
        connection_id: str,
        robot_id: str,
        consent_epoch: int,
        now: float,
    ) -> bool:
        """Retain validated PCM within current scope without duplicating forwarded output."""
        if (
            not isinstance(pcm, bytes) or not 32 <= len(pcm) <= 32000 or len(pcm) % 32
            or type(have_voice) is not bool
            or type(seq) is not int or seq < 0
            or not _valid_stamp(captured_at) or not _valid_stamp(now)
            or captured_at > now + 0.05
            or now - captured_at > self.max_age_s
        ):
            return False
        scope = (connection_id, robot_id, consent_epoch)
        if self._scope != scope:
            self._reset_scope(scope)
        if self._last_seq is not None and seq <= self._last_seq:
            return False
        self._last_seq = seq
        frame = StagedPcmFrame(
            pcm=pcm, have_voice=have_voice, captured_at=captured_at,
            captured_continuous_at=captured_continuous_at, seq=seq,
        )
        if not self._onset_committed:
            self._ring.append(frame)
            self._ring_bytes += len(pcm)
            while self._ring and (
                self._ring_bytes > self.MAX_PREROLL_BYTES
                or now - self._ring[0].captured_at > self.max_age_s
            ):
                dropped = self._ring.popleft()
                self._ring_bytes -= len(dropped.pcm)
            return True
        if len(self._live_fifo) >= self.MAX_LIVE_FIFO_FRAMES:
            # Fail closed on overflow rather than silently dropping mid-utterance words.
            self.clear("overflow")
            self._overflowed = True
            return False
        self._live_fifo.append(frame)
        return True

    def commit_onset(
        self,
        now: float,
        *,
        now_continuous: float | None,
        connection_id: str,
        robot_id: str,
        consent_epoch: int,
    ) -> bool:
        """Freeze the 300ms prefix at confirmed human onset for exactly-once drain."""
        scope = (connection_id, robot_id, consent_epoch)
        if not _valid_stamp(now) or self._scope != scope:
            return False
        if self._onset_committed:
            return True
        self._frozen_prefix = [
            f for f in self._ring
            if 0 <= now - f.captured_at <= self.max_age_s
            and _valid_stamp(now_continuous)
            and _valid_stamp(f.captured_continuous_at)
            and 0 <= now_continuous - f.captured_continuous_at <= self.max_age_s
        ]
        self._ring.clear()
        self._ring_bytes = 0
        self._onset_committed = True
        return True

    def drain_ordered(
        self,
        now: float,
        *,
        now_continuous: float | None = None,
        connection_id: str,
        robot_id: str,
        consent_epoch: int,
    ) -> list[StagedPcmFrame]:
        """Emit frozen prefix then pending live frames once in strict sequence order."""
        scope = (connection_id, robot_id, consent_epoch)
        if not _valid_stamp(now) or self._scope != scope or not self._onset_committed:
            return []

        def fresh(frame: StagedPcmFrame) -> bool:
            if not 0 <= now - frame.captured_at <= self.max_age_s:
                return False
            if _valid_stamp(now_continuous) and _valid_stamp(frame.captured_continuous_at):
                return 0 <= now_continuous - frame.captured_continuous_at <= self.max_age_s
            return True

        emitted: list[StagedPcmFrame] = []
        for frame in self._frozen_prefix:
            if fresh(frame):
                emitted.append(frame)
        self._frozen_prefix.clear()
        while self._live_fifo:
            frame = self._live_fifo.popleft()
            if fresh(frame):
                emitted.append(frame)
        return emitted


@dataclass(frozen=True)
class StopLatencyTrace:
    """Scoped STOP evidence; absent identities/milestones stay unknown (None).

    A completed transport send is not a head receipt or a digital cutoff.
    """

    robot_id: str | None
    connection_id: str | None
    turn_gen: int | None
    playback_gen: int | None
    stop_gen: int | None
    onset_at: float | None
    vad_commit_at: float | None
    fence_at: float | None
    stop_enqueued_at: float | None = None
    stop_sent_at: float | None = None
    head_received_at: float | None = None
    tx_disabled_at: float | None = None
    digital_cutoff_at: float | None = None
    acoustic_cutoff_at: float | None = None
    confirmed_delivery: bool = False
    confirmed_drain: bool = False
    clock_uncertainty_ms: float = 0.0

    def hop_durations_ms(self) -> dict[str, float | None]:
        def _ms(start: float | None, end: float | None) -> float | None:
            if start is None or end is None:
                return None
            return round((end - start) * 1000.0, 3)

        return {
            "onset_to_vad_commit_ms": _ms(self.onset_at, self.vad_commit_at),
            "vad_commit_to_stop_send_ms": _ms(self.vad_commit_at, self.stop_sent_at),
            "onset_to_digital_cutoff_ms": _ms(self.onset_at, self.digital_cutoff_at),
            "onset_to_acoustic_cutoff_ms": _ms(self.onset_at, self.acoustic_cutoff_at),
        }


class StopLatencyRecorder:
    """Bounded recent trace ring and counter summary for per-hop STOP diagnostics."""

    def __init__(self, *, maxlen: int = 64) -> None:
        self._traces: deque[StopLatencyTrace] = deque(maxlen=maxlen)
        self.total_recorded = 0
        self.unconfirmed_deliveries = 0

    def record(self, trace: StopLatencyTrace) -> None:
        self._traces.append(trace)
        self.total_recorded += 1
        if not trace.confirmed_delivery:
            self.unconfirmed_deliveries += 1

    def recent(self) -> list[StopLatencyTrace]:
        return list(self._traces)
