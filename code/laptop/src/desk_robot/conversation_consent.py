"""Source admission fence for a single group conversation."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from .brain_context import (
    UNTRACKED_VOICE_GENERATIONS,
    compose_brain_context,
    is_camera_derived_timeline_item,
    live_asr_in_current_grant,
)
from .sensor_event_contract import is_finite_number
from .sleep_clock import continuous_monotonic, validate_elapsed_with_sleep

if TYPE_CHECKING:
    from .config import Settings

ROOM_EVIDENCE_MAX_AGE_S = 12.0


def _valid_clock(value: float) -> bool:
    return is_finite_number(value) and value >= 0


@dataclass
class GroupContextConsent:
    """Capture grant generations once; a later grant cannot revive old evidence."""

    settings: Settings
    sharing_generation: int | None = None
    memory_generation: int | None = None
    camera_generation: int | None = None
    room_generation: int | None = None
    room_received_at: float | None = None
    room_received_continuous_at: float | None = None
    room_connection_epoch: int | None = None
    voice_turn_generations: object = field(default=UNTRACKED_VOICE_GENERATIONS)
    _voice_generations_fn: Callable[[], Mapping[str, int] | None] | None = field(
        default=None, repr=False,
    )
    _voice_sources: set[str] = field(default_factory=set, init=False, repr=False)

    @classmethod
    def capture(
        cls,
        settings: Settings,
        *,
        has_multimodal: bool,
        voice_generations_fn: Callable[[], Mapping[str, int] | None] | None = None,
    ) -> GroupContextConsent:
        fence = cls(settings)
        if callable(voice_generations_fn):
            snap = voice_generations_fn()
            fence.voice_turn_generations = (
                dict(snap) if isinstance(snap, Mapping) else None
            )
            fence._voice_generations_fn = voice_generations_fn
        if settings.mode == "hardware" and settings.fleet_text_sharing_enabled:
            fence.sharing_generation = settings.fleet_sharing_consent_generation
            if settings.voice_memory_tools_enabled:
                fence.memory_generation = settings.voice_memory_consent_generation
            if has_multimodal and settings.voice_vision_tools_enabled:
                fence.admit_camera()
        return fence

    def _sharing_current(self) -> bool:
        settings = self.settings
        return (
            self.sharing_generation is not None
            and settings.fleet_text_sharing_enabled
            and settings.fleet_sharing_consent_generation == self.sharing_generation
        )

    def _camera_current(self) -> bool:
        settings = self.settings
        return (
            self.camera_generation is not None
            and settings.voice_vision_tools_enabled
            and settings.camera_consent_generation == self.camera_generation
        )

    def allows_autonomous_social(self, *, has_permission_check: bool) -> bool:
        """Hardware peer dialogue needs its own opt-in and a live caller fence."""
        settings = self.settings
        return settings.mode != "hardware" or (
            has_permission_check
            and settings.fleet_social_autonomy_enabled
            and self._sharing_current()
        )

    def admit_camera(self) -> None:
        if self.camera_generation is None:
            self.camera_generation = self.settings.camera_consent_generation

    def admit_room(
        self,
        *,
        received_at: float | None = None,
        received_continuous_at: float | None = None,
        connection_epoch: int | None = None,
    ) -> None:
        if self.room_generation is None:
            self.room_generation = self.settings.room_station_consent_generation
        if self.room_received_at is None and received_at is not None:
            self.room_received_at = received_at
        if (
            self.room_received_continuous_at is None
            and received_continuous_at is not None
        ):
            self.room_received_continuous_at = received_continuous_at
        if self.room_connection_epoch is None and connection_epoch is not None:
            self.room_connection_epoch = connection_epoch

    def _effective_voice_generations(self) -> object:
        voice_generations = self.voice_turn_generations
        if callable(self._voice_generations_fn):
            live_gens = self._voice_generations_fn()
            if (
                not isinstance(voice_generations, Mapping)
                or not isinstance(live_gens, Mapping)
            ):
                return None
            return {
                robot_id: generation
                for robot_id, generation in voice_generations.items()
                if type(generation) is int and type(live_gens.get(robot_id)) is int
                and live_gens.get(robot_id) == generation
            }
        return voice_generations

    def _camera_item_allowed(
        self,
        item: dict,
        *,
        robot_id: str | None = None,
        voice_generations: object = UNTRACKED_VOICE_GENERATIONS,
        enforce_live_vision: bool = True,
    ) -> bool:
        settings = self.settings
        if settings.mode != "hardware" or not is_camera_derived_timeline_item(item):
            return True
        if enforce_live_vision:
            if not settings.voice_vision_tools_enabled:
                return False
            if (self.camera_generation is not None
                    and settings.camera_consent_generation != self.camera_generation):
                return False
        if "camera_consent_generation" in item:
            item_consent = item.get("camera_consent_generation")
            if type(item_consent) is not int or item_consent != settings.camera_consent_generation:
                return False
            if "source_at" in item:
                source_at = item.get("source_at")
                if (not _valid_clock(settings.camera_consent_started_at)
                        or not _valid_clock(source_at)
                        or source_at < settings.camera_consent_started_at):
                    return False
        if "voice_turn_generation" in item:
            item_turn = item.get("voice_turn_generation")
            if type(item_turn) is not int:
                return False
            if voice_generations is not UNTRACKED_VOICE_GENERATIONS:
                if (not isinstance(voice_generations, Mapping)
                        or robot_id is None
                        or type(voice_generations.get(robot_id)) is not int
                        or voice_generations.get(robot_id) != item_turn):
                    return False
        return True

    def filter_camera_items(
        self, timeline: list[dict], *, robot_id: str | None = None,
    ) -> list[dict]:
        """Exclude camera-derived receipts from superseded consent or voice turns.

        Caller (`_group_media_timeline`) checks initial opt-in before reading the
        hub and calls `admit_camera()` if any camera-derived cue survives so a
        revocation that raced during the hub read still aborts the turn.
        """
        if self.settings.mode != "hardware":
            return timeline
        voice_generations = self._effective_voice_generations()
        return [
            item for item in timeline
            if self._camera_item_allowed(
                item,
                robot_id=robot_id,
                voice_generations=voice_generations,
                enforce_live_vision=False,
            )
        ]

    def filter_live_transcripts(
        self, timeline: list[dict], *, now: float, robot_id: str | None = None,
    ) -> list[dict]:
        """Exclude expired ASR and evidence outside the group's current grants."""
        settings = self.settings
        if settings.mode != "hardware":
            return timeline
        start = settings.camera_consent_started_at
        if not _valid_clock(now) or not _valid_clock(start):
            # Invalid media timing cannot suppress independent safety evidence.
            return [
                item for item in timeline
                if item.get("channel") != "human_transcript"
                and not is_camera_derived_timeline_item(item)
            ]
        live_relay_allowed = self._sharing_current() and self._camera_current()
        # Match the hub's 30-second visible ASR lifetime at the admission boundary.
        earliest_source_at = max(start, now - 30.0)
        voice_generations = self._effective_voice_generations()
        return [
            item for item in timeline
            if live_asr_in_current_grant(
                item, now=now, enabled=live_relay_allowed,
                consent_started_at=earliest_source_at,
                voice_turn_generations=voice_generations,
            )
            and self._camera_item_allowed(
                item, robot_id=robot_id, voice_generations=voice_generations,
            )
        ]

    def render_interaction(self, timeline: list[dict], *, robot_id: str) -> str:
        """Keep only voice dependencies that affect this group's bounded prompt."""
        rows = tuple(timeline)
        text = compose_brain_context((), (), rows).interaction
        if (not text or self.settings.mode != "hardware"
                or not isinstance(self.voice_turn_generations, Mapping)):
            return text

        def source(item: dict) -> str | None:
            if type(item.get("voice_turn_generation")) is int:
                if item.get("channel") == "human_transcript":
                    return item.get("robot_id")
                if is_camera_derived_timeline_item(item):
                    return robot_id
            return None

        # The 400-character budget can drop a receipt or keep only its omission notice.
        # Compare the same snapshot without that source, never poll the hub again.
        for owner in {source(row) for row in rows}:
            if owner is None or owner in self._voice_sources:
                continue
            other = tuple(row for row in rows if source(row) != owner)
            if compose_brain_context((), (), other).interaction != text:
                self._voice_sources.add(owner)
        return text

    def revoked(
        self,
        *,
        private_memory_current: bool,
        now: float | None = None,
        continuous_now: float | None = None,
        current_room_epoch: int | None = None,
        room_current: Callable[[], bool] | None = None,
    ) -> bool:
        """Use the same source predicate for speech admission and prompt cleanup."""
        # A later peer can repeat an earlier reply, even with no new voice evidence.
        if self._voice_sources:
            current = self._effective_voice_generations()
            if not isinstance(current, Mapping) or not self._voice_sources.issubset(current):
                return True
        settings = self.settings
        room_stale = False
        if self.room_received_at is not None:
            room_stale = not _valid_clock(self.room_received_at) or (
                self.room_received_continuous_at is not None
                and not _valid_clock(self.room_received_continuous_at)
            )
            if not room_stale and now is not None:
                cont_now = (
                    continuous_monotonic()
                    if self.room_received_continuous_at is not None
                    and continuous_now is None
                    else continuous_now
                )
                elapsed, reason = validate_elapsed_with_sleep(
                    self.room_received_at,
                    self.room_received_continuous_at,
                    now_monotonic=now,
                    now_continuous=cont_now,
                )
                room_stale = (
                    reason is not None
                    or elapsed is None
                    or elapsed > ROOM_EVIDENCE_MAX_AGE_S
                )
        room_epoch_changed = (
            self.room_connection_epoch is not None
            and current_room_epoch is not None
            and current_room_epoch != self.room_connection_epoch
        )
        room_hub_revoked = False
        if self.room_generation is not None and room_current is not None:
            try:
                room_hub_revoked = room_current() is not True
            except Exception:
                # Unavailable room evidence fails closed without exposing diagnostics.
                room_hub_revoked = True
        return (
            (self.sharing_generation is not None and not self._sharing_current())
            or (self.memory_generation is not None
                and (not settings.voice_memory_tools_enabled
                     or settings.voice_memory_consent_generation != self.memory_generation))
            or (self.camera_generation is not None and not self._camera_current())
            or (self.room_generation is not None
                and (not settings.room_station_context_enabled
                     or settings.room_station_consent_generation != self.room_generation
                     or room_stale
                     or room_epoch_changed
                     or room_hub_revoked))
            or not private_memory_current
        )
