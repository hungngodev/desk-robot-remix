"""Bounded volatile conversational attention, not another agent or safety controller.

The existing Mac Runtime owns this small ledger. Only real Coordinator jobs may
authorize physical activity, and only existing Xiaozhi transports own speech.
Here we associate conversation, sent text and sensor edges in time so an LLM
can decide whether a cue matters without a compulsory canned reaction.
"""
from __future__ import annotations

import math
import re
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Sequence

from .brain_context import evidence_excerpt
from .observation_policy import ScopeFence, is_valid_scope_generation
from .sensor_event_contract import (
    SOUND_EVENT_KINDS,
    TOUCH_BURST_WINDOW_S,
    TOUCH_EVENT_KINDS,
    touch_burst_representative,
    touch_burst_summary,
)
from .sleep_clock import (
    continuous_monotonic,
    elapsed_with_sleep,
    is_valid_clock_sample,
    validate_elapsed_with_sleep,
)


def _clock(value: float) -> None:
    if not is_valid_clock_sample(value):
        raise ValueError("Attention timestamp must be finite and monotonic")
    # Every ledger event is a LOCAL Mac monotonic receipt, never a device
    # timestamp. A forged future start would prevent genuine later VAD/ASR
    # and speaker receipts from advancing the current conversational state.
    # Huge integers must be rejected rather than escaping as OverflowError.
    if float(value) > time.monotonic() + 1:
        raise ValueError("Attention timestamp must be finite and monotonic")


def _within_window(
    start_at: float,
    start_cont_at: float | None,
    now_at: float,
    now_cont_at: float | None,
    max_age: float,
) -> bool:
    """Return True when start..now fits within max_age across awake & suspend clocks."""
    return _age_seconds(start_at, start_cont_at, now_at, now_cont_at) <= max_age


def _age_seconds(
    start_at: float,
    start_cont_at: float | None,
    now_at: float,
    now_cont_at: float | None,
) -> float:
    """Return suspend-inclusive non-negative age in seconds."""
    return elapsed_with_sleep(
        start_at,
        start_cont_at if now_cont_at is not None else None,
        now_monotonic=now_at,
        now_continuous=now_cont_at,
    )


def _text(value: str, max_length: int) -> str:
    if not isinstance(value, str):
        raise ValueError("Attention text must be a string")
    return " ".join(value.split())[:max_length]


def _is_handling_interrupt(kind: str, detail: str | None) -> bool:
    return kind in {"handling_tilt", "handling_shake"} or (
        kind == "safety_fault" and detail == "floor_out_of_range_upright_lift"
    )


@dataclass
class _Attention:
    generation: int = 0
    cleared_at: float = -math.inf
    topic: str = ""
    topic_origin: str = "operator"
    topic_state: str = "none"
    topic_started_at: float = -math.inf
    topic_updated_at: float = 0
    # At most one recent operator topic survives when voluntary peer play
    # starts; it is historical data, never a second active task owner.
    prior_operator_topic: str = ""
    prior_operator_at: float = -math.inf
    prior_operator_state: str = ""
    voice_at: float = -math.inf
    voice_active: bool = False
    human_turns: int = 0
    voice_turn_gen: tuple[str | None, int] | None = None
    owner_token: int | None = None
    asr: str = ""
    asr_at: float = -math.inf
    # Ordering fence survives retraction of the associated private text.
    asr_order_at: float = -math.inf
    asr_consent_generation: int | None = None
    last_heard_id: str | None = None
    # One previous ASR fragment, with its original receipt and consent grant.
    # Only a handling interruption can carry it into the next voice epoch.
    interrupted_asr: tuple[str, str, float, int | None] | None = None
    # Short-lived candidate stashed across human_started() so handling status
    # arriving slightly after VAD onset can reconcile with the same fences.
    # The interrupted fragment followed by VAD time and both continuous receipts.
    pending_interrupted_asr: tuple[str, str, float, int | None, float, float, float] | None = None
    heard_ids: deque[str] = field(default_factory=lambda: deque(maxlen=24))
    sent_response_ids: deque[tuple[str | None, str]] = field(
        default_factory=lambda: deque(maxlen=32)
    )
    sent: str = ""
    sent_at: float = -math.inf
    sensor_edges: deque[tuple[str, float, int]] = field(
        default_factory=lambda: deque(maxlen=6)
    )
    sensor_details: dict[str, str] = field(default_factory=dict)
    touch_burst: dict | None = None
    topic_started_cont_at: float | None = None
    topic_updated_cont_at: float | None = None
    prior_operator_cont_at: float | None = None
    asr_cont_at: float | None = None
    sent_cont_at: float | None = None
    interrupted_asr_cont_at: float | None = None
    sensor_edge_cont_at: dict[tuple[str, float, int], float] = field(
        default_factory=dict
    )

    def remove_sensor_edge(self, edge: tuple[str, float, int]) -> None:
        self.sensor_edges.remove(edge)
        self.sensor_edge_cont_at.pop(edge, None)
        self.sensor_details.pop(edge[0], None)
        burst = self.touch_burst
        if burst and edge == (burst["kind"], burst["last_at"], burst["generation"]):
            self.touch_burst = None


class AttentionLedger:
    """One in-memory state per pet, no raw media or model-derived motor intent.

    Source labels and original timestamps survive synthesis; this is not a
    new model or microphone owner. A sensor edge is *coincident with* an
    activity, not automatically relevant, frightening or worth speaking about.
    """

    def __init__(self, robot_ids: Sequence[str]):
        if not robot_ids or len(set(robot_ids)) != len(robot_ids):
            raise ValueError("Attention requires unique robot identities")
        self._robots = {robot_id: _Attention() for robot_id in robot_ids}

    def _state(self, robot_id: str) -> _Attention:
        return self._robots[robot_id]

    def begin_topic(
        self, robot_id: str, topic: str, at: float, *,
        origin: str = "operator",
        continuous_at: float | None = None,
    ) -> int:
        """Record a real Mac Conversation.run topic, never a motion command."""
        _clock(at)
        cont_now = continuous_monotonic() if continuous_at is None else continuous_at
        if continuous_at is not None and not is_valid_clock_sample(cont_now):
            raise ValueError("Attention timestamp must be finite and monotonic")
        if type(origin) is not str or origin not in {"operator", "autonomous_social"}:
            raise ValueError("Unsupported conversation origin")
        cleaned = _text(topic, 100)
        if not cleaned:
            raise ValueError("Empty conversation topic")
        state = self._state(robot_id)
        # Late or duplicated topic callbacks cannot steal the current Mac
        # activity owner or erase its live sensor evidence.
        if state.generation > 0 and at <= max(state.topic_updated_at, state.cleared_at):
            raise ValueError("Topic start must follow prior topic activity")
        if origin == "autonomous_social":
            # Social banter may replace the current activity owner, but
            # never silently delete the recent human topic. Only retain a
            # completed/interrupted operator topic within its original
            # continuity window. Active human work requires its own priority
            # lease rather than a silently competing second task owner.
            if (state.topic_origin == "operator"
                    and state.topic_state in {"completed", "interrupted"}
                    and state.topic
                    and _within_window(
                        state.topic_updated_at, state.topic_updated_cont_at,
                        at, cont_now, 120.0,
                    )):
                state.prior_operator_topic = state.topic
                state.prior_operator_at = state.topic_updated_at
                state.prior_operator_cont_at = state.topic_updated_cont_at
                state.prior_operator_state = state.topic_state
        else:
            state.prior_operator_topic = ""
            state.prior_operator_at = -math.inf
            state.prior_operator_cont_at = None
            state.prior_operator_state = ""
            # A fresh operator topic is not a handling interruption. Retire
            # any prior interrupted resumption fragment and any stale ASR from
            # before the previous topic started (or the superseded resumption),
            # while retaining source ordering, safety, and the current turn's
            # triggering utterance.
            had_interrupted_asr = state.interrupted_asr is not None
            state.interrupted_asr = None
            state.interrupted_asr_cont_at = None
            state.pending_interrupted_asr = None
            if had_interrupted_asr or state.asr_at < state.topic_started_at:
                state.asr = ""
                state.asr_cont_at = None
                state.asr_consent_generation = None
                state.last_heard_id = None
            state.asr_order_at = max(state.asr_order_at, at)
            state.sent = ""
            state.sent_cont_at = None
        state.generation += 1
        state.topic = cleaned
        state.topic_origin = origin
        state.topic_state = "active"
        state.topic_started_at = at
        state.topic_updated_at = at
        state.topic_started_cont_at = cont_now
        state.topic_updated_cont_at = cont_now
        # Recent safety and handling observations remain useful when the
        # next human question is "why did you stop?". Carry only factual
        # historical evidence, not routine contacts or source task authority.
        # Keep the ORIGINAL generation so a late callback cannot impersonate
        # a new observation or grant movement.
        carry = [
            edge for edge in state.sensor_edges
            if edge[0] in {"safety_fault", "handling_tilt", "handling_shake"}
            and _within_window(
                edge[1], state.sensor_edge_cont_at.get(edge), at, cont_now, 120.0,
            )
        ]
        state.sensor_edges.clear()
        state.sensor_edges.extend(carry)
        state.touch_burst = None
        state.sensor_edge_cont_at = {
            edge: state.sensor_edge_cont_at[edge]
            for edge in carry if edge in state.sensor_edge_cont_at
        }
        # Details share the lifetime of their corresponding retained edge.
        state.sensor_details = {
            kind: state.sensor_details[kind]
            for kind, _, _ in carry if kind in state.sensor_details
        }
        return state.generation

    def finish_topic(
        self, robot_id: str, generation: int, at: float, *, interrupted: bool,
        continuous_at: float | None = None,
    ) -> bool:
        _clock(at)
        cont_now = continuous_monotonic() if continuous_at is None else continuous_at
        if continuous_at is not None and not is_valid_clock_sample(cont_now):
            raise ValueError("Attention timestamp must be finite and monotonic")
        if type(interrupted) is not bool:
            raise ValueError("Topic interruption status must be boolean")
        state = self._state(robot_id)
        if (type(generation) is not int
                or state.generation != generation
                or state.topic_state != "active"
                or at < state.topic_updated_at):
            return False
        state.topic_state = "interrupted" if interrupted else "completed"
        state.topic_updated_at = at
        state.topic_updated_cont_at = cont_now
        return True

    def heard_is_current(self, robot_id: str, at: float) -> bool:
        """Source time must not precede a newer voice start or ASR cue."""
        _clock(at)
        state = self._state(robot_id)
        return at > state.cleared_at and at >= max(state.voice_at, state.asr_order_at)

    def human_started(
        self,
        robot_id: str,
        at: float,
        *,
        source_turn_gen: int | None = None,
        bridge_session_id: str | None = None,
        continuous_at: float | None = None,
    ) -> None:
        _clock(at)
        cont_now = continuous_monotonic() if continuous_at is None else continuous_at
        if continuous_at is not None and not is_valid_clock_sample(cont_now):
            raise ValueError("Attention timestamp must be finite and monotonic")
        state = self._state(robot_id)
        if source_turn_gen is not None and state.voice_turn_gen is not None:
            prior_session, prior_gen = state.voice_turn_gen
            if bridge_session_id == prior_session:
                if source_turn_gen < prior_gen:
                    return
                if source_turn_gen > 0 and source_turn_gen == prior_gen:
                    return
        if at <= max(state.voice_at, state.cleared_at):
            return
        state.interrupted_asr = None
        state.interrupted_asr_cont_at = None
        if (state.asr and state.last_heard_id is not None
                and state.asr_cont_at is not None
                and _within_window(
                    state.asr_at, state.asr_cont_at, at, cont_now, 90.0,
                )
                and any(
                    state.voice_at <= stamp <= at
                    and _is_handling_interrupt(kind, state.sensor_details.get(kind))
                    and (edge_cont := state.sensor_edge_cont_at.get((kind, stamp, gen))) is not None
                    and _within_window(stamp, edge_cont, at, cont_now, 120.0)
                    and (
                        (stamp >= state.asr_at and edge_cont >= state.asr_cont_at)
                        or _within_window(stamp, edge_cont, state.asr_at, state.asr_cont_at, 90.0)
                    )
                    for kind, stamp, gen in state.sensor_edges
                )):
            state.interrupted_asr = (
                state.last_heard_id, state.asr, state.asr_at, state.asr_consent_generation,
            )
            state.interrupted_asr_cont_at = state.asr_cont_at
            state.pending_interrupted_asr = None
        elif (state.asr and state.last_heard_id is not None
              and state.asr_cont_at is not None and cont_now is not None
              and _within_window(
                  state.asr_at, state.asr_cont_at, at, cont_now, 90.0,
              )):
            state.pending_interrupted_asr = (
                state.last_heard_id, state.asr, state.asr_at,
                state.asr_consent_generation, at, state.asr_cont_at, cont_now,
            )
        else:
            state.pending_interrupted_asr = None
        state.voice_at = at
        state.voice_active = True
        state.human_turns += 1
        if source_turn_gen is not None:
            state.voice_turn_gen = (bridge_session_id, source_turn_gen)
        # The new human has priority even if their next words are too short
        # for a finished ASR transcript. Do not keep the previous model guess
        # labelled as the current task during that silence.
        if state.asr_at < at:
            state.asr = ""
            state.asr_cont_at = None
            state.asr_consent_generation = None
            state.last_heard_id = None

    def human_ended(
        self,
        robot_id: str,
        at: float,
        *,
        source_turn_gen: int | None = None,
        bridge_session_id: str | None = None,
    ) -> None:
        _clock(at)
        state = self._state(robot_id)
        if source_turn_gen is not None and state.voice_turn_gen is not None:
            prior_session, prior_gen = state.voice_turn_gen
            if (
                bridge_session_id is not None
                and prior_session is not None
                and bridge_session_id != prior_session
            ):
                return
            if bridge_session_id == prior_session and source_turn_gen < prior_gen:
                return
        if at >= state.voice_at:
            state.voice_active = False

    def set_owner_token(self, robot_id: str, owner_token: int | None) -> None:
        self._state(robot_id).owner_token = owner_token

    def heard(
        self, robot_id: str, event_id: str, transcript: str, at: float, *,
        consent_generation: int | None = None,
        continuous_at: float | None = None,
    ) -> bool:
        """An authenticated model ASR receipt is not an operator instruction."""
        _clock(at)
        cont_now = continuous_monotonic() if continuous_at is None else continuous_at
        if continuous_at is not None and not is_valid_clock_sample(cont_now):
            raise ValueError("Attention timestamp must be finite and monotonic")
        state = self._state(robot_id)
        if (not isinstance(event_id, str)
                or re.fullmatch(r"omni_[0-9a-f]{12}_[0-9a-f]{20}", event_id) is None):
            return False
        if not is_valid_scope_generation(consent_generation):
            return False
        if event_id in state.heard_ids or not self.heard_is_current(robot_id, at):
            # An old model transcript completing after a newer authenticated
            # VAD start cannot become that newer turn's conversational goal.
            return False
        cleaned = _text(transcript, 90)
        if not cleaned:
            return False
        state.heard_ids.append(event_id)
        state.asr = cleaned
        state.asr_at = at
        state.asr_cont_at = cont_now
        state.asr_order_at = at
        state.asr_consent_generation = consent_generation
        state.last_heard_id = event_id
        return True

    def discard_heard(self, robot_id: str, event_id: str) -> bool:
        """Retract matching ASR text, retaining replay and ordering fences."""
        state = self._state(robot_id)
        if not isinstance(event_id, str):
            return False
        if state.interrupted_asr is not None and state.interrupted_asr[0] == event_id:
            state.interrupted_asr = None
            state.interrupted_asr_cont_at = None
            return True
        if (state.pending_interrupted_asr is not None
                and state.pending_interrupted_asr[0] == event_id):
            if state.asr_at == state.pending_interrupted_asr[2]:
                state.asr_at = -math.inf
                state.asr_cont_at = None
            state.pending_interrupted_asr = None
            return True
        if state.last_heard_id != event_id:
            return False
        state.asr = ""
        state.asr_at = -math.inf
        state.asr_cont_at = None
        state.asr_consent_generation = None
        state.last_heard_id = None
        return True

    def sent(
        self, robot_id: str, text: str, at: float, *,
        continuous_at: float | None = None,
        source_turn_gen: int | None = None,
        bridge_session_id: str | None = None,
        response_id: str | None = None,
    ) -> bool:
        """Only *transmitted* model text, never physical playback confirmation."""
        _clock(at)
        cont_now = continuous_monotonic() if continuous_at is None else continuous_at
        if continuous_at is not None and not is_valid_clock_sample(cont_now):
            raise ValueError("Attention timestamp must be finite and monotonic")
        if bridge_session_id is not None and (
            type(bridge_session_id) is not str or not bridge_session_id.strip()
        ):
            return False
        if source_turn_gen is not None and (
            type(source_turn_gen) is not int or source_turn_gen < 0
        ):
            return False
        if response_id is not None and (
            type(response_id) is not str or not response_id.strip()
        ):
            return False
        state = self._state(robot_id)
        if state.voice_turn_gen is not None:
            prior_session, prior_gen = state.voice_turn_gen
            if (bridge_session_id is not None and prior_session is not None
                    and bridge_session_id != prior_session):
                return False
            if source_turn_gen is not None and (
                bridge_session_id == prior_session
                or bridge_session_id is None
                or prior_session is None
            ) and source_turn_gen < prior_gen:
                return False
        if response_id is not None and (bridge_session_id, response_id) in state.sent_response_ids:
            return False
        topic_cutoff = -math.inf
        if state.topic_state == "active":
            topic_cutoff = state.topic_updated_at
        elif state.topic_origin == "operator" and state.topic_state in {"completed", "interrupted"}:
            # Native send receipts use whole host monotonic microseconds.
            # A receipt in the same bucket as topic start is not provably older.
            topic_cutoff = math.floor(state.topic_started_at * 1_000_000) / 1_000_000
        if at < topic_cutoff:
            return False
        if at <= state.cleared_at or at < max(state.sent_at, state.voice_at):
            # Late old speech must not reappear after new human barge.
            return False
        cleaned = _text(text, 75)
        if not cleaned:
            return False
        state.sent, state.sent_at = cleaned, at
        state.sent_cont_at = cont_now
        if response_id is not None:
            state.sent_response_ids.append((bridge_session_id, response_id))
        return True

    def end_touch_burst(self, robot_id: str) -> None:
        """Keep the historical edge, but never combine two body boots."""
        burst = self._state(robot_id).touch_burst
        if burst is not None:
            burst["closed"] = True

    def sensor(
        self, robot_id: str, kind: str, at: float, *, detail: str | None = None,
        continuous_at: float | None = None,
    ) -> bool:
        """Preserve independent physical evidence during a dialogue or activity."""
        _clock(at)
        cont_now = continuous_monotonic() if continuous_at is None else continuous_at
        if continuous_at is not None and not is_valid_clock_sample(cont_now):
            raise ValueError("Attention timestamp must be finite and monotonic")
        state = self._state(robot_id)
        if at <= state.cleared_at:
            return False
        if not isinstance(kind, str) or not re.fullmatch(r"[a-z_]{1,40}", kind):
            return False
        if detail is not None and (
            not isinstance(detail, str)
            or not re.fullmatch(r"[a-z0-9_]{1,64}", detail)
        ):
            detail = None
        if (state.topic_state == "active"
                and at < state.topic_updated_at):
            # An old queued callback cannot become fresh context for a new goal.
            return False
        pending = state.pending_interrupted_asr
        reconciles_pending = False
        if (pending is not None and state.interrupted_asr is None
                and _is_handling_interrupt(kind, detail)):
            _, _, asr_at, _, vad_at, asr_cont, vad_cont = pending
            # An edge received before VAD can be processed just after it.
            reconciles_pending = (
                state.voice_at == vad_at
                and cont_now is not None
                and _within_window(asr_at, asr_cont, at, cont_now, 90.0)
                and at <= vad_at + 5.0 and cont_now <= vad_cont + 5.0
                and (at < vad_at or cont_now >= vad_cont)
            )
        if (state.topic_state != "active"
                and not reconciles_pending
                and not _within_window(
                    max(state.asr_at, state.sent_at),
                    (
                        state.asr_cont_at
                        if state.asr_at >= state.sent_at else state.sent_cont_at
                    ),
                    at, cont_now, 120.0,
                )):
            return False
        if not reconciles_pending and state.sensor_edges and at < state.sensor_edges[-1][1]:
            return False
        first_after_boot = False
        if kind in TOUCH_EVENT_KINDS:
            burst = state.touch_burst
            first_after_boot = burst is not None and burst.get("closed", False)
            if (
                burst is not None
                and not first_after_boot
                and burst["generation"] == state.generation
                and _within_window(
                    burst["first_at"], burst.get("first_continuous_at"),
                    at, cont_now, TOUCH_BURST_WINDOW_S,
                )
                and validate_elapsed_with_sleep(
                    burst["last_at"],
                    state.sensor_edge_cont_at.get(
                        (burst["kind"], burst["last_at"], state.generation)
                    ) if cont_now is not None else None,
                    now_monotonic=at,
                    now_continuous=cont_now,
                )[1] is None
            ):
                old_kind = burst["kind"]
                representative = touch_burst_representative(old_kind, kind)
                if representative != kind:
                    detail = state.sensor_details.get(representative)
                state.remove_sensor_edge((old_kind, burst["last_at"], state.generation))
                if representative != old_kind:
                    # An earlier burst may already own the promoted kind.
                    prior = next(
                        (edge for edge in state.sensor_edges if edge[0] == representative), None
                    )
                    if prior is not None:
                        state.remove_sensor_edge(prior)
                burst["counts"][kind] = burst["counts"].get(kind, 0) + 1
                burst["kind"] = representative
                burst["last_at"] = at
                state.touch_burst = burst
                new_edge = (representative, at, state.generation)
                state.sensor_edges.append(new_edge)
                state.sensor_edge_cont_at[new_edge] = cont_now
                if detail is not None:
                    state.sensor_details[representative] = detail
                return representative != old_kind
        previous = next(
            (edge for edge in state.sensor_edges if edge[0] == kind), None
        )
        if (previous is not None
                and not first_after_boot
                and previous[2] == state.generation
                and state.sensor_details.get(kind) == detail
                and _age_seconds(
                    previous[1], state.sensor_edge_cont_at.get(previous), at, cont_now,
                ) < 2.0
                and (kind != "safety_fault" or previous == state.sensor_edges[-1])):
            # Interleaved routine callbacks must not renew the same cue.
            # Preserve the existing adjacent-only fault debounce: an intervening
            # observation may represent a separate fault episode.
            return False
        # Repeated low-value gestures must not evict the one meaningful
        # handling or local safety cue during a longer conversation.
        if previous is not None:
            state.remove_sensor_edge(previous)
        if len(state.sensor_edges) == state.sensor_edges.maxlen:
            protected = {"safety_fault", "handling_tilt", "handling_shake", "side_object"}
            victim = next(
                (edge for edge in state.sensor_edges if edge[0] not in protected),
                state.sensor_edges[0],
            )
            state.remove_sensor_edge(victim)
        if kind in TOUCH_EVENT_KINDS:
            state.touch_burst = {
                "kind": kind,
                "counts": {kind: 1},
                "first_at": at,
                "first_continuous_at": cont_now,
                "last_at": at,
                "generation": state.generation,
            }
        edge = (kind, at, state.generation)
        if reconciles_pending and state.sensor_edges and at < state.sensor_edges[-1][1]:
            ordered = sorted([*state.sensor_edges, edge], key=lambda item: item[1])
            state.sensor_edges.clear()
            if state.sensor_edges.maxlen is not None:
                state.sensor_edges.extend(ordered[-state.sensor_edges.maxlen:])
            else:
                state.sensor_edges.extend(ordered)
        else:
            state.sensor_edges.append(edge)
        state.sensor_edge_cont_at[edge] = cont_now
        if detail is not None:
            state.sensor_details[kind] = detail
        else:
            state.sensor_details.pop(kind, None)
        if reconciles_pending:
            state.interrupted_asr = pending[:4]
            state.interrupted_asr_cont_at = pending[5]
            state.pending_interrupted_asr = None
        return True

    def timeline(
        self, robot_id: str, now: float, *,
        live_consent_enabled: bool = True,
        live_consent_generation: int | None = None,
        now_continuous: float | None = None,
    ) -> list[dict]:
        """One optional, source-labelled context cue with a fixed output cap."""
        _clock(now)
        cont_now = continuous_monotonic() if now_continuous is None else now_continuous
        if now_continuous is not None and not is_valid_clock_sample(cont_now):
            raise ValueError("Attention timestamp must be finite and monotonic")
        state = self._state(robot_id)
        pieces: list[str] = []
        # The accepted model transcript belongs to a newer authenticated
        # human voice epoch than the previous topic. It is still uncertain
        # ASR, NEVER a motion command, but must not be masked by old dialogue.
        asr_permitted = ScopeFence(
            consent_generation=state.asr_consent_generation,
        ).is_current(
            consent_enabled=live_consent_enabled is True,
            consent_generation=live_consent_generation,
            require_exact_consent=False,
        )
        newer_asr = (
            asr_permitted
            and bool(state.asr)
            and _within_window(state.asr_at, state.asr_cont_at, now, cont_now, 90.0)
            and (
                state.asr_at > state.topic_updated_at
                # Finishing old cleanup does not make a later human turn older.
                or (state.topic_state == "interrupted" and state.voice_at > state.topic_started_at)
            )
            and state.asr_at >= state.voice_at
        )
        if newer_asr:
            pieces.append(
                "Newer uncertain ASR words (not verified command): "
                + evidence_excerpt(state.asr, limit=66)
            )
        if state.interrupted_asr is not None:
            _, fragment, stamp, grant = state.interrupted_asr
            if (
                ScopeFence(consent_generation=grant).is_current(
                    consent_enabled=live_consent_enabled is True,
                    consent_generation=live_consent_generation,
                    require_exact_consent=False,
                )
                and _within_window(stamp, state.interrupted_asr_cont_at, now, cont_now, 90.0)
            ):
                pieces.append(
                    "Earlier ASR (uncertain context): " + evidence_excerpt(fragment, limit=40)
                )
        # A voluntary social topic has lower conversational priority than
        # the recent user's completed/interrupted topic. Preserve that fact
        # as attributed past context, never an active instruction or permit.
        if (state.topic_origin == "autonomous_social"
                and state.prior_operator_topic
                and _within_window(
                    state.prior_operator_at, state.prior_operator_cont_at,
                    now, cont_now, 120.0,
                )):
            pieces.append(
                "Earlier " + state.prior_operator_state
                + " operator topic (historical, no motion authority): "
                + state.prior_operator_topic
            )
        if (state.topic and
                (state.topic_state == "active" or
                 _within_window(
                     state.topic_updated_at, state.topic_updated_cont_at,
                     now, cont_now, 120.0,
                 ))):
            label = (
                "Ongoing conversation topic"
                if state.topic_state == "active" and not newer_asr
                else "Earlier " + state.topic_state + " conversation"
            )
            qualifier = (
                "not motion permission"
                if state.topic_origin == "operator"
                else "autonomous peer topic, not an operator command"
            )
            pieces.append(f"{label} ({qualifier}): {state.topic}")
        elif (asr_permitted and state.asr
              and _within_window(state.asr_at, state.asr_cont_at, now, cont_now, 90.0)
              and not newer_asr):
            pieces.append(
                "Earlier uncertain ASR words (not verified command): "
                + evidence_excerpt(state.asr, limit=66)
            )
        # Don't promote a remembered handling event to present sensor status.
        event_piece: str | None = None
        events = [
            (kind, at, generation) for kind, at, generation in state.sensor_edges
            if _within_window(
                at, state.sensor_edge_cont_at.get((kind, at, generation)),
                now, cont_now, 120.0,
            )
            and (
                generation == state.generation
                or (generation < state.generation and kind in {
                    "safety_fault", "handling_tilt", "handling_shake"
                })
            )
        ]
        if events:
            kind, stamp, gen = next(
                ((k, s, g) for k, s, g in reversed(events)
                 if k == "safety_fault"), events[-1]
            )
            detail = state.sensor_details.get(kind)
            burst = state.touch_burst
            edge_age_s = int(_age_seconds(
                stamp, state.sensor_edge_cont_at.get((kind, stamp, gen)),
                now, cont_now,
            ))
            if (
                kind in TOUCH_EVENT_KINDS
                and burst is not None
                and burst["last_at"] == stamp
                and sum(burst["counts"].values()) > 1
            ):
                summary = touch_burst_summary(burst["counts"])
                first_age = _age_seconds(
                    burst["first_at"], burst.get("first_continuous_at"), now, cont_now,
                )
                first_age_text = f"{int(first_age)}" if math.isfinite(first_age) else "unknown"
                description = (
                    f"WROOM {kind} burst ({summary[:48]}) "
                    f"{first_age_text}..{edge_age_s}s ago"
                )
            elif kind in SOUND_EVENT_KINDS:
                description = f"External sound report: {kind} {edge_age_s}s ago"
            else:
                description = f"WROOM {kind} edge {edge_age_s}s ago"
            if kind == "safety_fault" and detail == "floor_out_of_range_upright_lift":
                description += " (floor out of range; possible lift, not confirmed)"
            elif detail:
                description += f" ({detail[:20]})"
            # Preserve a handling cue over a flood of routine touch, but
            # never infer a scripted emotion or a physical command from it.
            another = next(
                ((name, observed, g) for name, observed, g in reversed(events)
                 if name in {"handling_tilt", "handling_shake"} and name != kind),
                None,
            )
            if another is None:
                another = next(
                    ((name, observed, g) for name, observed, g in reversed(events)
                     if name != kind), None
                )
            if another is not None:
                extra = ""
                if (
                    another[0] in TOUCH_EVENT_KINDS
                    and burst is not None
                    and burst["last_at"] == another[1]
                    and sum(burst["counts"].values()) > 1
                ):
                    extra = f" ({sum(burst['counts'].values())}x)"
                another_age_s = int(_age_seconds(
                    another[1], state.sensor_edge_cont_at.get(another),
                    now, cont_now,
                ))
                other = another[0]
                if other in SOUND_EVENT_KINDS:
                    other = f"external sound report: {other}"
                description += f"; also {other}{extra} {another_age_s}s ago"
            event_piece = description + " (historical, not current telemetry)"
            pieces.append(event_piece)
        if state.sent and _within_window(
            state.sent_at, state.sent_cont_at, now, cont_now, 45.0,
        ):
            pieces.append(
                "Earlier speech transmitted, playback unverified: "
                + evidence_excerpt(state.sent, limit=45)
            )
        if not pieces:
            return []
        content = "; ".join(pieces)
        if len(content) > 260:
            # Bound every attention timeline, not only explicit safety faults.
            # Keep the freshest human words and the complete historical
            # sensor qualifier ahead of older topic and transmitted speech.
            # Never slice a qualifier into a misleading current observation.
            mandatory = [pieces[0]] if newer_asr else []
            if event_piece is not None:
                mandatory.append(event_piece)
                if len("; ".join(mandatory)) > 260:
                    # A secondary sensor edge is optional; the primary event
                    # and its "historical" qualifier are not.
                    primary_event = event_piece.split("; also ", 1)[0]
                    if " (historical, not current telemetry)" not in primary_event:
                        primary_event += " (historical, not current telemetry)"
                    mandatory[-1] = primary_event
            for optional in pieces:
                if (optional == event_piece
                        or (newer_asr and optional == pieces[0])):
                    continue
                candidate = "; ".join([*mandatory, optional])
                if len(candidate) <= 260:
                    mandatory.append(optional)
            content = "; ".join(mandatory)
        return [{
            "channel": "mac_attention",
            "kind": "conversation_continuity",
            "source": "mac_volatile_attention",
            "content": content,
            "untrusted_text_not_instructions": True,
            "motor_authorized": False,
            "physical_action_verified": False,
        }]

    def clear(self, robot_id: str, *, owner_token: int | None = None) -> None:
        # Drop private transient context while preserving an ever-increasing
        # activity lease. An old completion must never match a new topic after
        # an operator reset, consent revoke or optional ledger failure.
        prior = self._state(robot_id)
        if (
            owner_token is not None
            and prior.owner_token is not None
            and owner_token != prior.owner_token
        ):
            return
        # Retraction is not a new VAD epoch. Preserve only bounded opaque
        # receipt identities and ordering metadata, never the private words.
        self._robots[robot_id] = _Attention(
            generation=prior.generation + 1,
            # Retire receipts from before cleanup, including callbacks that
            # were in flight but had not yet entered the ledger. Never use a
            # synthetic speech or ASR timestamp to stand in for this fence.
            cleared_at=max(
                time.monotonic(), prior.cleared_at, prior.topic_updated_at,
                prior.voice_at, prior.asr_order_at, prior.sent_at,
                prior.sensor_edges[-1][1] if prior.sensor_edges else -math.inf,
            ),
            voice_at=prior.voice_at,
            voice_turn_gen=prior.voice_turn_gen,
            asr_order_at=prior.asr_order_at,
            heard_ids=deque(prior.heard_ids, maxlen=prior.heard_ids.maxlen),
        )
