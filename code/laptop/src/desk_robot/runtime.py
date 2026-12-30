from __future__ import annotations

import asyncio
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from typing import Literal

import httpx

from .async_tool_scheduler import AsyncToolScheduler
from .attention import AttentionLedger
from .calibration import Calibration
from .config import Settings, secret
from .controller import Coordinator, OperationError
from .conversation import Conversation, KokoroHeadSpeaker, OllamaChat
from .live_voice_events import VoiceEventListener
from .memory import MemoryStore
from .memory_worker import MemoryAdmissionController, MemoryWriteBackpressure
from .multimodal import MultimodalOrchestrator
from .operations import bounded_head_reply as _bounded_head_reply
from .pet import PetController
from .room_station import RoomObservation, RoomSerialFeed, fresh_room_summary
from .simulator import (
    LocalVirtualSpeaker,
    SimulatedChat,
    SimulatedHead,
    SimulatedScene,
    SimulatedSpeaker,
    SimulationVision,
)
from .sleep_clock import continuous_monotonic, validate_elapsed_with_sleep
from .soil_calibration import SoilCalibration
from .spatial_runtime import SpatialRuntime
from .speech_adapters import runtime_http_client
from .transport import HttpHead
from .virtual_desk import DeviceSessionManager, HonestDeskVision, VirtualDeskHead, VirtualDeskWorld
from .virtual_media import VirtualMediaHub
from .vision import OllamaScene, YoloWorldVision

_MONITOR_STOP_TIMEOUT_S = 0.35
_RUNTIME_VOICE_STOP_TIMEOUT_S = 2.5
_RUNTIME_PET_STOP_TIMEOUT_S = 5.0
_RUNTIME_TOOL_SHUTDOWN_TIMEOUT_S = 2.0


async def _bounded_monitor_stop(coro, *, on_task=None) -> None:
    """One stalled decoder cannot block the five-head monitor outage abort."""
    task = asyncio.ensure_future(coro)
    if callable(on_task):
        on_task(task)
    await _bounded_head_reply(
        task, seconds=_MONITOR_STOP_TIMEOUT_S,
        timeout_message="Physical XIAO STOP unconfirmed on monitor loss",
    )


class InputPermissionSaveError(RuntimeError):
    """A requested input choice could not be saved."""


def audio_permission_fields(settings: Settings) -> dict[str, bool | None]:
    """Report the configured host context policy separately from physical microphone state."""
    if settings.mode == "hardware":
        return {"mic_enabled": None, "host_audio_cues_enabled": bool(settings.mic_enabled)}
    return {"mic_enabled": bool(settings.mic_enabled)}


class Runtime:
    _camera_permission_tasks: set[asyncio.Task] | tuple[asyncio.Task, ...] = ()
    _close_task: asyncio.Task | None = None
    _closed: bool = False
    _closed_owners: set[str] | None = None
    _drain_operator_memory_mutations = None
    _fatal_service_error: BaseException | None = None
    _has_pending_memory_mutations = None
    _last_room_context_error_log_at: float | None = None
    _last_voice_turn_generations: dict[str, int] | None = None
    _room_connection_epoch: int = 0
    _room_context_outage_active: bool = False
    _room_stop: asyncio.Event | None = None
    _room_task: asyncio.Task | None = None
    _shutdown_step_tasks: dict[str, asyncio.Task] | None = None
    _unsettled_memory_drain: asyncio.Task | None = None
    _unsettled_native_stops: set[asyncio.Task] | None = None
    _voice_deferred_dispatch_task: asyncio.Task | None = None
    _voice_edge_generation: int = 0
    _voice_gap_generations: dict[str, int] | None = None
    _voice_speech_active: set[str] | None = None
    _voice_stop_attempt: int = 0
    _voice_stop_unconfirmed: bool = False
    _voice_turn_generations: dict[str, int] | None = None
    attention: AttentionLedger | None = None
    conversation: Conversation | None = None
    coordinator: Coordinator | None = None
    memory_admission: MemoryAdmissionController | None = None
    multimodal: MultimodalOrchestrator | None = None
    room_context_failures: int = 0
    spatial: SpatialRuntime | None = None
    tool_scheduler: AsyncToolScheduler | None = None

    @classmethod
    async def create(
        cls,
        settings: Settings,
        *,
        heads: dict | None = None,
        chat=None,
        speaker=None,
        scene=None,
        vision=None,
    ) -> Runtime:
        """Initialize durable memory off-loop before constructing async owners."""
        memory = await asyncio.to_thread(
            MemoryStore, settings.memory_dir, [r.id for r in settings.robots],
        )
        return cls(
            settings,
            memory=memory,
            heads=heads,
            chat=chat,
            speaker=speaker,
            scene=scene,
            vision=vision,
        )

    @staticmethod
    def virtual_desk_type(settings: Settings) -> type[VirtualDeskWorld]:
        if settings.virtual_world == "desk":
            return VirtualDeskWorld
        from importlib.util import find_spec

        from .desk_lab import LabDesk

        if find_spec("mujoco") is None or find_spec("cv2") is None:
            raise ValueError(
                "For the 3D desk run uv sync --extra dev --extra lab --python 3.11 --locked"
            )
        return LabDesk

    @staticmethod
    def _build_heads(settings: Settings, client: httpx.AsyncClient) -> dict:
        if settings.mode == "simulation":
            if settings.virtual_interactive:
                world = Runtime.virtual_desk_type(settings)
                return {
                    r.id: VirtualDeskHead(
                        r.id, world.resume(settings.memory_dir, r.id), clock=time.monotonic,
                    )
                    for r in settings.robots
                }

            def _sim_head(robot) -> SimulatedHead:
                if robot.calibration is None:
                    return SimulatedHead(robot.id)
                try:
                    cal = Calibration.load(robot.calibration)
                except (OSError, ValueError):
                    # Defer missing/corrupt fixture diagnostics to Coordinator._pickup
                    # and CLI doctor/demo instead of aborting API startup.
                    return SimulatedHead(robot.id)
                return SimulatedHead(
                    robot.id,
                    grip_open=cal.grip_open,
                    grip_closed=cal.grip_closed,
                    lift_down=cal.lift_down,
                    lift_up=cal.lift_up,
                )

            return {r.id: _sim_head(r) for r in settings.robots}
        return {
            r.id: HttpHead(
                r, client, strict_capture=True, require_body_protocol=True,
                camera_grant=lambda: (
                    settings.camera_consent_generation, settings.voice_vision_tools_enabled,
                ),
            )
            for r in settings.robots
        }

    @staticmethod
    def _build_chat(settings: Settings, client: httpx.AsyncClient):
        choice = settings.chat_backend
        if choice == "local_model" or (
            choice == "auto" and (settings.mode == "hardware" or settings.virtual_interactive)
        ):
            return OllamaChat(settings, client)
        return SimulatedChat()

    @staticmethod
    def _build_speaker(settings: Settings, client: httpx.AsyncClient, heads: dict):
        choice = settings.speaker_backend
        if choice == "kokoro" or (choice == "auto" and settings.mode == "hardware"):
            return KokoroHeadSpeaker(
                settings,
                client,
                require_head_drain_receipt=True,
                heads=heads,
                playback_confirm_timeout_s=1.5,
            )
        if choice == "virtual" or (
            choice == "auto" and settings.mode == "simulation" and settings.virtual_interactive
        ):
            return LocalVirtualSpeaker(settings, client)
        return SimulatedSpeaker()

    @staticmethod
    def _build_scene(settings: Settings, client: httpx.AsyncClient):
        choice = settings.scene_backend
        if choice == "local_vlm" or (
            choice == "auto"
            and (
                settings.mode == "hardware"
                or (settings.virtual_interactive and bool(settings.vision_model.strip()))
            )
        ):
            if not settings.local_vision_model.strip():
                return None
            return OllamaScene(
                client, url=settings.model_endpoint_url, model=settings.vision_model,
            )
        return HonestDeskVision() if settings.virtual_interactive else SimulatedScene()

    @staticmethod
    def _build_vision(settings: Settings):
        choice = settings.vision_backend
        if choice == "yolo" or (choice == "auto" and settings.mode == "hardware"):
            return YoloWorldVision(
                settings.vision_weights,
                expected_sha256=getattr(settings, "vision_weights_sha256", None),
            )
        if settings.virtual_interactive:
            return HonestDeskVision()
        return SimulationVision()

    def __init__(
        self,
        settings: Settings,
        *,
        memory: MemoryStore | None = None,
        heads: dict | None = None,
        chat=None,
        speaker=None,
        scene=None,
        vision=None,
    ):
        self.settings = settings
        self.memory = (
            memory if memory is not None
            else MemoryStore(settings.memory_dir, [r.id for r in settings.robots])
        )
        # The current interactive product has one pet and global Settings grants.
        # Never apply one pet's persisted input choices to another robot's runtime.
        self._input_permission_owner = (
            settings.robots[0].id
            if settings.virtual_interactive and len(settings.robots) == 1
            else None
        )
        self._input_permission_requests: dict[str, str] = {}
        self.mic_permission_choice: Callable[
            [str, bool, Literal["requested", "committed"]], None
        ] | None = None
        if self._input_permission_owner is not None:
            camera, mic = self.memory.initial_input_permissions.get(
                self._input_permission_owner, (None, None),
            )
            if camera is not None:
                settings.camera_enabled = camera
                settings.voice_vision_tools_enabled = camera
            if mic is not None:
                settings.mic_enabled = mic
        # This shared client carries head, voice and model credentials.
        # Ambient system proxies must not intercept private Mac/LAN traffic.
        self.client = runtime_http_client()
        self._camera_permission_tasks: set[asyncio.Task] = set()
        self._camera_revoke_unconfirmed: set[str] = set()
        self._save_games = heads is None and settings.virtual_interactive
        heads = heads if heads is not None else self._build_heads(settings, self.client)
        vision = vision if vision is not None else self._build_vision(settings)
        chat = chat if chat is not None else self._build_chat(settings, self.client)
        speaker = (
            speaker if speaker is not None else self._build_speaker(settings, self.client, heads)
        )
        scene = scene if scene is not None else self._build_scene(settings, self.client)
        self.attention = AttentionLedger([r.id for r in settings.robots])
        self.tool_scheduler = AsyncToolScheduler()
        self.memory_admission = MemoryAdmissionController(
            optional_workers=8, per_robot_optional_limit=4,
        )
        self.coordinator = Coordinator(settings, heads, vision)
        self.coordinator.on_robot_stop = self._preempt_robot_turn
        if callable(getattr(settings, "register_camera_revocation", None)):
            # Settings keeps only a weak reference. Retain the actual callback
            # object for this runtime's lifetime, including rapid OFF/ON edges.
            self._camera_revocation_callback = self._camera_permission_revoked
            settings.register_camera_revocation(self._camera_revocation_callback)
        self.conversation = Conversation(
            settings, chat, speaker, memory=self.memory,
            memory_admission=self.memory_admission,
        )
        self.conversation.coordinator_jobs = self.coordinator.jobs
        self.conversation.host_stop_state = self.coordinator.host_stop_state
        self.conversation.attention = self.attention
        self.conversation._voice_turn_generations_fn = (
            lambda: self._voice_turn_generations
        )
        self.pet = PetController(
            settings, heads, self.conversation, self.memory, scene,
            on_local_fault=self.coordinator.stop_for_local_fault,
            on_low_battery_dock=self._on_low_battery_dock,
            on_dock_inhibit_changed=self._on_dock_inhibit_changed,
        )
        self.conversation._on_timed_quiet_extended = self.pet._record_timed_quiet_extension
        self.spatial = SpatialRuntime(settings, self.memory)
        self.coordinator.spatial = self.spatial
        self.coordinator.is_quiet = self.pet.is_quiet
        self.pet.spatial = self.spatial
        self.pet.coordinator = self.coordinator
        # Shared read-only activity context for the pet; the Coordinator
        # still exclusively owns the job, permits and physical commands.
        self.pet.coordinator_jobs = self.coordinator.jobs
        self.pet.host_stop_state = self.coordinator.host_stop_state
        self.pet._voice_turn_generations_fn = (
            lambda: self._voice_turn_generations
        )
        self.pet.attention = self.attention
        self.virtual_media: VirtualMediaHub | None = None
        self.device_sessions: DeviceSessionManager | None = None
        self._suspended_virtual_games: dict[str, VirtualDeskWorld] = {}
        if settings.mode == "simulation":
            self.virtual_media = VirtualMediaHub(
                [r.id for r in settings.robots],
                camera_enabled=settings.camera_enabled,
                mic_enabled=settings.mic_enabled,
            )
            self.pet.virtual_media = self.virtual_media
            if settings.virtual_interactive:
                self.spatial.virtual_stream = self._virtual_survey_stream
                self.spatial.virtual_busy = self.coordinator._robot_busy
                self.device_sessions = DeviceSessionManager(
                    {
                        r.id: (r.device_id or r.id, "virtual", heads[r.id])
                        for r in settings.robots
                    }
                )
        self.multimodal: MultimodalOrchestrator | None = None
        if settings.mode == "hardware":
            # One lock serves background visual comparison and user question
            # inference across ALL five pets; no second camera transport.
            self.multimodal = MultimodalOrchestrator(
                settings, heads, scene, self.pet._vision_lock
            )
            self.pet.multimodal = self.multimodal
            self.pet._vision_admission = self.multimodal._model_admission
            self.conversation.multimodal = self.multimodal
            # Qualified hardware exploration shares this SAME stream.
            # Never start a second capture loop when the body is driving.
            self.coordinator.multimodal = self.multimodal
            self.multimodal.preempt_background_vision = (
                self.pet.preempt_background_vision
            )
            # A human's look is higher priority for its ENTIRE camera +
            # inference lifetime, not just the instant preemption is sent.
            self.multimodal.begin_direct_vision = self.pet.begin_direct_vision
            self.multimodal.end_direct_vision = self.pet.end_direct_vision
        self.voice_events: VoiceEventListener | None = None
        # Authenticated Xiaozhi tool receipt owner, distinct from Mac turn epoch.
        # None means disconnected or untrusted; absent robot IDs have no owner.
        self._voice_turn_generations: dict[str, int] | None = None
        # Historical comparison only; never a current tool receipt owner.
        self._last_voice_turn_generations: dict[str, int] = {}
        self._voice_gap_generations: dict[str, int] | None = None
        self._voice_task: asyncio.Task | None = None
        self._room_stop = asyncio.Event()
        self._room_task: asyncio.Task | None = None
        self.room_feed: RoomSerialFeed | None = None
        # The USB thread may emit faster than the Mac can consume room context.
        # One coalesced, latest-only callback cannot crowd out live human VAD.
        self._room_dispatch_lock = threading.Lock()
        # Queue provenance belongs to the original sharing grant, not a later ON.
        self._room_dispatch_pending = None
        self._room_dispatch_enqueued = False
        self._room_connection_epoch = 0
        self.room_context_failures = 0
        self._room_context_outage_active = False
        self._last_room_context_error_log_at: float | None = None
        self._closed = False
        self._close_task: asyncio.Task | None = None
        self._shutdown_step_tasks: dict[str, asyncio.Task] = {}
        self._fatal_service_error: RuntimeError | None = None
        self._voice_stop_attempt = 0
        self._voice_stop_unconfirmed = False
        self._voice_speech_active: set[str] = set()
        self._virtual_started: bool = False
        self.local_voice = False

    def _on_room_observation(
        self, observation: RoomObservation, *, epoch: int | None = None,
        grant_generation: int | None = None,
    ) -> None:
        """One Mac owner shares only opt-in, ephemeral environmental facts."""
        if (not self._closed and self.settings.room_station_context_enabled
                and self.multimodal is not None):
            if epoch is None:
                epoch = self._room_connection_epoch
            if epoch != self._room_connection_epoch:
                return
            if (grant_generation is not None and grant_generation !=
                    getattr(self.settings, "room_station_consent_generation", None)):
                return
            hub = self.multimodal.hub
            stamp = getattr(hub, "admitted_room_stamp", None)
            recovering = self._room_context_outage_active and callable(stamp)
            previous = stamp() if recovering else None
            hub.remember_room(observation, epoch=epoch, grant_generation=grant_generation)
            if recovering:
                # A rejected replay may have the exact same stamp as the cache.
                admitted = stamp()
                now = time.monotonic()
                cont_now = continuous_monotonic()
                recv_cont = getattr(observation, "received_continuous_at", None)
                age_s, reason = validate_elapsed_with_sleep(
                    observation.received_at,
                    recv_cont,
                    now_monotonic=now,
                    now_continuous=cont_now,
                )
                if (admitted != previous and admitted == (observation.received_at, epoch)
                        and reason is None and age_s is not None and age_s <= 12
                        and fresh_room_summary(
                            observation, now=now, continuous_now=cont_now,
                        ) is not None):
                    self._room_context_outage_active = False
                    self._last_room_context_error_log_at = None

    def _record_room_context_failure(self, exc: Exception) -> None:
        self.room_context_failures += 1
        now = time.monotonic()
        last_log = self._last_room_context_error_log_at
        new_outage = not self._room_context_outage_active
        self._room_context_outage_active = True
        if new_outage or last_log is None or now - last_log >= 10.0:
            self._last_room_context_error_log_at = now
            logging.getLogger(__name__).error(
                "Room context consumer failed (%d total): %s",
                self.room_context_failures,
                type(exc).__name__,
            )

    def _on_room_disconnect(self) -> None:
        """Invalidate pending and cached room state when USB disconnects."""
        with self._room_dispatch_lock:
            self._room_connection_epoch += 1
            epoch = self._room_connection_epoch
            self._room_dispatch_pending = None
        multimodal = self.multimodal
        hub = getattr(multimodal, "hub", None)
        if hub is not None and hasattr(hub, "invalidate_room"):
            try:
                hub.invalidate_room(epoch=epoch)
            except Exception as exc:
                self._record_room_context_failure(exc)
                # A failed callback may already have advanced the hub. Fence
                # cache reads without invoking it again or retiring two epochs.
                previous = getattr(hub, "_room_connection_epoch", None)
                if type(previous) is int and previous < epoch:
                    hub._room_connection_epoch = epoch

    def _deliver_room_observation(self) -> None:
        """Consume the latest room measurement, not every intermediate sample.

        Only the event-loop thread calls this method. The serial reader never
        waits for environmental prompt assembly, inference or other UI work.
        """
        with self._room_dispatch_lock:
            queued = self._room_dispatch_pending
            self._room_dispatch_pending = None
            self._room_dispatch_enqueued = False
            current_conn_epoch = self._room_connection_epoch
        if queued is not None:
            observation, grant_generation, granted_at_queue, conn_epoch = queued
            if (
                not granted_at_queue
                or conn_epoch != current_conn_epoch
                or not self.settings.room_station_context_enabled
                or getattr(self.settings, "room_station_consent_generation", None)
                != grant_generation
            ):
                return
            try:
                self._on_room_observation(
                    observation, epoch=conn_epoch, grant_generation=grant_generation,
                )
            except Exception as exc:
                self._record_room_context_failure(exc)

    def _room_acquisition_scope(self) -> tuple[int, int] | None:
        """Capture immutable (consent_generation, connection_epoch) before SYNC."""
        with self._room_dispatch_lock:
            if self._closed:
                return None
            grant_before = getattr(
                self.settings, "room_station_consent_generation", None
            )
            granted = self.settings.room_station_context_enabled
            grant_after = getattr(
                self.settings, "room_station_consent_generation", None
            )
            if not granted or type(grant_after) is not int or grant_before != grant_after:
                return None
            conn_epoch = self._room_connection_epoch
            if type(conn_epoch) is not int:
                return None
            return (grant_after, conn_epoch)

    def _queue_room_observation(self, loop, observation: RoomObservation) -> None:
        """Bound the USB-to-Mac handoff to one scheduled callback per runtime.

        The station provides replaceable read-only environmental snapshots,
        not discrete safety or motor events. Under a burst, the latest valid
        observation wins, so a noisy USB producer cannot queue thousands of
        callbacks ahead of human voice and camera tasks. A closing event loop
        must not silently schedule into a new connection epoch.
        """
        with self._room_dispatch_lock:
            if self._closed:
                return
            # Serial callbacks and operator consent updates run on different
            # threads. Both values must belong to the SAME permission epoch.
            # Otherwise an old ON sample could be tagged with a new grant.
            grant_before = getattr(
                self.settings, "room_station_consent_generation", None
            )
            granted = self.settings.room_station_context_enabled
            grant_after = getattr(
                self.settings, "room_station_consent_generation", None
            )
            # Denied or ambiguous reports have no consumer. Drop them before
            # waking the loop, while preserving ownership of any queued callback.
            if not granted or grant_before != grant_after:
                self._room_dispatch_pending = None
                return
            conn_epoch = self._room_connection_epoch
            acq_gen = getattr(observation, "acquisition_consent_generation", None)
            acq_epoch = getattr(observation, "acquisition_connection_epoch", None)
            if (acq_gen is not None and acq_gen != grant_after) or (
                acq_epoch is not None and acq_epoch != conn_epoch
            ):
                return
            self._room_dispatch_pending = (
                observation.admit(), grant_after, True, conn_epoch,
            )
            if self._room_dispatch_enqueued:
                return
            self._room_dispatch_enqueued = True
        try:
            loop.call_soon_threadsafe(self._deliver_room_observation)
        except RuntimeError:
            with self._room_dispatch_lock:
                self._room_dispatch_pending = None
                self._room_dispatch_enqueued = False
            if not self._closed:
                raise

    def _on_dock_inhibit_changed(self, robot_id: str, inhibited: bool) -> None:
        if self._closed:
            return
        setter = getattr(self.coordinator, "set_dock_charge_inhibition", None)
        if callable(setter):
            setter(robot_id, inhibited)

    def _virtual_survey_stream(self, robot_id: str, head: object) -> int | None:
        if (self._closed or self.virtual_media is None
                or self.coordinator.heads.get(robot_id) is not head):
            return None
        media = self.virtual_media.status(robot_id)
        if not media["camera_available"] or media["source"] != "virtual_desk":
            return None
        return self.virtual_media.desk_epoch(robot_id)

    def _apply_input_permissions(
        self, robot_id: str, camera_enabled: bool | None, mic_enabled: bool | None,
    ) -> None:
        if camera_enabled is not None:
            self.settings.camera_enabled = camera_enabled
            self.settings.voice_vision_tools_enabled = camera_enabled
            if self.virtual_media is not None:
                self.virtual_media.set_camera_enabled(robot_id, camera_enabled)
        if mic_enabled is not None:
            self.settings.mic_enabled = mic_enabled
            if self.virtual_media is not None:
                self.virtual_media.set_mic_enabled(robot_id, mic_enabled)

    async def apply_owner_permissions(
        self, robot_id: str, *, camera_enabled: bool | None = None,
        mic_enabled: bool | None = None, motion_enabled: bool | None = None,
        host_audio_cues_enabled: bool | None = None,
    ) -> None:
        if self._closed:
            raise OperationError("Runtime no longer active")
        robot = self.settings.robot(robot_id)
        unsupported = None
        if self.settings.mode == "hardware":
            if mic_enabled is not None:
                unsupported = (
                    "Hardware microphone uses the physical BOOT mute; "
                    "use host_audio_cues_enabled for host context"
                )
                mic_enabled = None
            else:
                mic_enabled = host_audio_cues_enabled
        elif host_audio_cues_enabled is not None:
            unsupported = (
                "Host audio cues control is only available for hardware; "
                "use mic_enabled in simulation"
            )
            mic_enabled = False if mic_enabled is False else None
        if unsupported:
            # An unsupported field must never grant a new permission. Preserve
            # supported explicit denials, including urgent motion retirement.
            camera_enabled = False if camera_enabled is False else None
            motion_enabled = False if motion_enabled is False else None
        requested = tuple(
            field for field, value in (
                ("camera_enabled", camera_enabled), ("mic_enabled", mic_enabled),
            ) if value is not None
        )
        request_id = None
        if robot_id == self._input_permission_owner and requested:
            request_id = uuid.uuid4().hex
            for field in requested:
                self._input_permission_requests[field] = request_id
            # A requested denial is immediate, even while SQLite is busy.
            self._apply_input_permissions(
                robot_id, False if camera_enabled is False else None,
                False if mic_enabled is False else None,
            )
            if mic_enabled is not None and self.mic_permission_choice is not None:
                self.mic_permission_choice(robot_id, mic_enabled, "requested")
        else:
            self._apply_input_permissions(robot_id, camera_enabled, mic_enabled)

        # Motion is never part of the durable input preference transaction.
        # A mixed operation may not wait for SQLite before stopping motion.
        if motion_enabled is not None:
            robot.motion_enabled = motion_enabled
            if not motion_enabled:
                await self.coordinator.stop_motion_only(robot_id)
        if (self.settings.virtual_interactive and self.spatial is not None
                and (motion_enabled is False or camera_enabled is False)):
            self.spatial.invalidate_robot(robot_id, reason="virtual_permission_revoked")

        async def survey_on_grant() -> None:
            if (self.settings.virtual_interactive and self.spatial is not None
                    and (motion_enabled or camera_enabled)):
                await self.spatial.observe_virtual_desk(robot_id, self.coordinator.heads[robot_id])

        if request_id is None:
            if unsupported:
                raise OperationError(unsupported)
            await survey_on_grant()
            return

        def current(field: str) -> bool:
            return self._input_permission_requests.get(field) == request_id

        loop = asyncio.get_running_loop()

        def grant_committed(camera: bool | None, mic: bool | None) -> None:
            if not self._closed:
                try:
                    self._apply_input_permissions(
                        robot_id,
                        True if camera is True and current("camera_enabled") else None,
                        True if mic is True and current("mic_enabled") else None,
                    )
                finally:
                    # This acknowledges SQLite's commit, not native capture.
                    if (mic is not None and current("mic_enabled")
                            and self.mic_permission_choice is not None):
                        self.mic_permission_choice(robot_id, mic, "committed")

        def save() -> None:
            camera, mic = self.memory.save_input_permissions(
                robot_id, camera_enabled, mic_enabled, can_commit=current,
            )
            # The admitted write may outlive a disconnected request. Only its
            # current committed grants can run on the owner loop.
            loop.call_soon_threadsafe(grant_committed, camera, mic)

        if self._closed:
            raise InputPermissionSaveError("Input permissions could not be saved")
        try:
            receipt = await self.memory_admission.submit_required(
                request_id=request_id, robot_id=robot_id, write=save,
            )
        except MemoryWriteBackpressure as exc:
            raise InputPermissionSaveError("Input permissions could not be saved") from exc
        if not all(current(field) for field in requested):
            raise OperationError("Input permission request superseded")
        if not receipt.committed:
            raise InputPermissionSaveError("Input permissions could not be saved")
        if unsupported:
            raise OperationError(unsupported)
        await survey_on_grant()

    def _camera_permission_revoked(self, _settings) -> None:
        if self._closed:
            return
        self.pet.cancel_active_vision()
        for robot_id, head in self.coordinator.heads.items():
            retire = getattr(head, "retire_camera_permission", None)
            if not callable(retire):
                continue
            retire()  # Never wait for network before discarding local frames.
            try:
                loop = asyncio.get_running_loop()
            except RuntimeError:
                self._camera_revoke_unconfirmed.add(robot_id)
                continue  # The device lease still expires without a renewer.
            task = loop.create_task(head.revoke_camera_permission())
            self._camera_permission_tasks.add(task)

            def completed(done, robot_id=robot_id):
                self._camera_permission_tasks.discard(done)
                if done.cancelled() or done.exception() is not None:
                    self._camera_revoke_unconfirmed.add(robot_id)
                    logging.getLogger(__name__).warning(
                        "Device camera revoke unconfirmed; bounded lease expiry applies"
                    )
                else:
                    self._camera_revoke_unconfirmed.discard(robot_id)
            task.add_done_callback(completed)

    async def _close_device_camera_permissions(self) -> None:
        pending = tuple(self._camera_permission_tasks)
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)
        calls = []
        for head in getattr(self.coordinator, "heads", {}).values():
            if isinstance(head, VirtualDeskHead):
                head.world.release_camera()
            retire = getattr(head, "retire_camera_permission", None)
            if callable(retire):
                retire()
                if getattr(head, "camera_permission_needs_revoke", False):
                    calls.append(head.revoke_camera_permission(force=True))
        if calls:
            tasks = [asyncio.create_task(call) for call in calls]
            try:
                await asyncio.gather(*tasks)
            finally:
                # One failed head must not release the shared client while a peer is revoking.
                await asyncio.gather(*tasks, return_exceptions=True)

    async def _on_low_battery_dock(self, robot_id: str, initial_low: bool) -> None:
        if self._closed:
            return
        requester = getattr(
            self.coordinator,
            "request_autonomous_low_battery_dock",
            None,
        )
        if callable(requester):
            await requester(robot_id, initial_low=initial_low)

    def _on_optional_voice_done(self, task: asyncio.Task) -> None:
        if self._closed:
            return
        cause = None if task.cancelled() else task.exception()
        if cause is not None:
            logging.getLogger(__name__).warning(
                "Optional virtual voice listener stopped (%s); typed chat continues",
                type(cause).__name__,
            )

    def world_for(self, robot_id: str) -> VirtualDeskWorld | None:
        head = self.coordinator.heads.get(robot_id)
        if isinstance(head, VirtualDeskHead):
            head.sync_world()
            return head.world
        return None

    def replace_virtual_body(self, robot_id: str) -> VirtualDeskWorld:
        active = self.world_for(robot_id)
        if self.device_sessions is None or active is None:
            raise ValueError("No interactive virtual body")
        saved = self._suspended_virtual_games.get(robot_id)
        if saved is None:
            suspended = active.copy_scene_for_body()
            world = type(active)()
            world.objects.clear()
        else:
            suspended = None
            world = saved.copy_scene_for_body()
        # Each activation has a fresh head and world, even when resuming a game.
        # A retired head must never mutate the scene the current body observes.
        world.head_boot = (active.head_boot + 1) & 0xFFFFFFFF or 1
        world.body_boot = (active.body_boot + 1) & 0xFFFFFFFF or 1
        self.device_sessions.swap_device(
            robot_id,
            new_head=VirtualDeskHead(robot_id, world, clock=time.monotonic),
            runtime=self,
        )
        active.release_camera()
        if suspended is not None:
            self._suspended_virtual_games[robot_id] = suspended
        else:
            self._suspended_virtual_games.pop(robot_id, None)
        return world

    def _start_virtual_interactive(self) -> None:
        """Start the single virtual interactive pet loop without touching hardware."""
        if self._virtual_started:
            return
        self._virtual_started = True
        has_bridge_token = bool(os.environ.get(self.settings.speech_bridge_token_env, "").strip())
        configured = (
            not self.local_voice and has_bridge_token
            and any(r.device_id for r in self.settings.robots)
        )
        self.pet.set_voice_monitor_ready(not configured)
        if configured and self._voice_task is None:
            self.coordinator.set_voice_state(monitor_enforced=True, monitor_ready=False)
            self.voice_events = VoiceEventListener(
                self.client,
                url=self.settings.speech_bridge_url,
                token=secret(self.settings.speech_bridge_token_env),
                robot_ids={robot.id for robot in self.settings.robots},
                on_interrupt=self._on_voice_interrupt,
                on_global_interrupt=self._on_voice_global,
                on_monitor_ready=self._on_voice_monitor_ready,
                on_speech_snapshot=self._on_voice_snapshot,
                on_voice_generations=self._on_voice_generations,
                require_snapshot=True,
                require_turn_generations=True,
            )
            self._voice_task = asyncio.create_task(self.voice_events.run())
            self._voice_task.add_done_callback(self._on_optional_voice_done)
        if self.settings.pet_autostart_enabled:
            for robot in self.settings.robots:
                self.pet.start(robot.id)

    def _preempt_robot_turn(self, robot_id: str) -> None:
        if self.settings.virtual_interactive and self.spatial is not None:
            self.spatial.invalidate_robot(robot_id, reason="virtual_stop")
        try:
            self.tool_scheduler.p0_preempt_robot(robot_id)
        finally:
            turn = self.pet.turn_states[robot_id]
            turn.finish(turn.on_stop().value)
            self.pet._cancel_owned_tasks(
                robot_id=robot_id, kinds=frozenset({"mac_voice_turn"}),
            )

    async def start(self):
        """Bridge Xiaozhi's real voice interruption into Mac speech cancellation."""
        if self._closed:
            raise RuntimeError("Closed runtime cannot restart voice listeners")
        if self.settings.mode == "simulation":
            if self.settings.virtual_interactive:
                self._start_virtual_interactive()
            return
        if self._voice_task is not None:
            return
        if any(getattr(robot, "dock_calibration", None) is not None
               for robot in self.settings.robots):
            from .dock_runtime import prewarm_detector_pool

            await prewarm_detector_pool()
            # Prewarming yields: close or another start may have won ownership.
            if self._closed:
                raise RuntimeError("Closed runtime cannot restart voice listeners")
            self._cancel_deferred_voice_dispatch()
        if self._voice_task is not None:
                return
        # Validate opt-in room prerequisites before opening any camera transport.
        room_feed = None
        if self.settings.room_station_enabled and self._room_task is None:
            try:
                import serial  # noqa: F401, room extra only
            except ImportError:
                self.room_station_degraded = True
                self.room_station_last_error = "pyserial_unavailable"
                logging.getLogger(__name__).warning(
                    "Optional room station missing pyserial; continuing degraded"
                )
            else:
                loop = asyncio.get_running_loop()
                dry = self.settings.room_station_soil_dry_adc
                soil_calibration = (
                    SoilCalibration(dry, self.settings.room_station_soil_wet_adc)
                    if dry is not None else None
                )
                room_feed = RoomSerialFeed(
                    self.settings.room_station_port,
                    lambda observation: self._queue_room_observation(
                        loop, observation
                    ),
                    soil_calibration=soil_calibration,
                    on_disconnect=self._on_room_disconnect,
                    scope_provider=self._room_acquisition_scope,
                )
        # Visual consent enables a persistent feed independently of voice
        # activity or pet autostart. One Mac stream consumer per real head.
        # The pet still needs its separate opt-in to speak proactively.
        if self.multimodal is not None:
            self.multimodal.start_streams()
        if room_feed is not None:
            self.room_feed = room_feed
            self.room_station_degraded = False
            self.room_station_last_error = None
            self._room_task = asyncio.create_task(
                room_feed.run(self._room_stop),
            )
            self._room_task.add_done_callback(
                lambda task: self._on_optional_room_service_done(task)
            )
        if not any(robot.device_id for robot in self.settings.robots):
            return
        sync_voice = getattr(self.coordinator, "set_voice_state", None)
        if callable(sync_voice):
            sync_voice(monitor_enforced=True, monitor_ready=False, voice_stop_unconfirmed=False)
        self.voice_events = VoiceEventListener(
            self.client, url=self.settings.speech_bridge_url,
            token=secret(self.settings.speech_bridge_token_env),
            robot_ids={robot.id for robot in self.settings.robots},
            on_interrupt=self._on_voice_interrupt,
            on_global_interrupt=self._on_voice_global,
            on_monitor_ready=self._on_voice_monitor_ready,
            on_speech_snapshot=self._on_voice_snapshot,
            on_voice_generations=self._on_voice_generations,
            require_snapshot=True,
            require_turn_generations=True,
        )
        self._voice_task = asyncio.create_task(self.voice_events.run())
        self._voice_task.add_done_callback(
            lambda task: self._on_service_done("Native voice monitor", task)
        )
        if self.settings.pet_autostart_enabled:
            self.pet.on_low_battery_dock = self._on_low_battery_dock
            self.pet.on_dock_inhibit_changed = self._on_dock_inhibit_changed
            # Boot into autonomous observation when camera consent, local VLM,
            # and a mapped Xiaozhi device_id are configured. Current voice monitor
            # is NOT ready yet, so events stay silent until VAD is live.
            if (
                self.settings.voice_vision_tools_enabled
                and self.settings.vision_model.strip()
            ):
                for robot in self.settings.robots:
                    if robot.device_id:
                        self.pet.start(robot.id)


    def _clear_ephemeral_heard(self, robot_id: str | None = None) -> None:
        hub = getattr(self.multimodal, "hub", None)
        if hub is None:
            return
        history = getattr(hub, "heard_history", None)
        if not isinstance(history, dict):
            return
        targets = (robot_id,) if robot_id is not None else tuple(history)
        generations = getattr(hub, "heard_generations", None)
        for rid in targets:
            if rid in history:
                history[rid].clear()
            if isinstance(generations, dict) and rid in generations:
                generations[rid].clear()

    def _on_voice_generations(self, generations: dict[str, int] | None) -> None:
        """Keep only current authenticated Xiaozhi source turn ownership.

        The voice listener calls this before awaiting a slow human speaker
        STOP. It is not a Mac turn counter, motor grant or tool execution.
        """
        if self._closed:
            return
        self._voice_turn_generations = (
            None if generations is None else dict(generations)
        )
        if generations is not None:
            previous = self._last_voice_turn_generations or {}
            visual = self.multimodal
            retire = getattr(visual, "retire_superseded_looks", None)
            if callable(retire):
                retire(generations)
            hub = getattr(visual, "hub", None)
            if hub is not None:
                # A missing or replaced Xiaozhi turn cannot lend its cached
                # tool/ASR evidence to the next session. Keep peer context,
                # historical transmitted speech and receipt replay fences.
                for robot_id, generation in previous.items():
                    if generations.get(robot_id) != generation:
                        hub.discard_tool_receipts(robot_id)
                        self._clear_ephemeral_heard(robot_id)
            self._last_voice_turn_generations = dict(generations)
        else:
            self._clear_ephemeral_heard()

    def _recovered_voice_starts(self, active: frozenset[str]) -> set[str]:
        """Distinguish a missed turn from the same VAD lease after a replay gap."""
        prior = self._voice_gap_generations
        current = self._voice_turn_generations
        if prior is None or current is None:
            return set()
        self._voice_gap_generations = None
        return {
            robot_id for robot_id in active
            if robot_id not in prior
            or (robot_id in current and current[robot_id] != prior[robot_id])
        }

    def _begin_voice_stop(self) -> int:
        """Keep a separate pending STOP receipt while cameras mark human VAD."""
        attempt = self._voice_stop_attempt + 1
        self._voice_stop_attempt = attempt
        # Set before any await so cancellation and newer callbacks fail closed.
        self._voice_stop_unconfirmed = True
        return attempt

    def _confirm_voice_stop(self, attempt: int) -> None:
        # A slower older STOP cannot clear a newer unresolved preemption.
        if self._voice_stop_attempt == attempt:
            self._voice_stop_unconfirmed = False

    async def _preempt_audio_floor(self) -> None:
        """Human and VAD transport failures share one five-pet audio owner."""
        # Independent five-pet and coordinated social audio owners must be
        # cancelled concurrently. Waiting for a slow pet's Xiaozhi session
        # teardown BEFORE stopping a separate group speaker delays human VAD
        # interruption, especially during a failed network call.
        results = await asyncio.gather(
            *(self.pet.interrupt(robot.id) for robot in self.settings.robots),
            self.conversation.stop(),
            return_exceptions=True,
        )
        failures = [result for result in results if isinstance(result, BaseException)]
        if failures:
            raise RuntimeError("Unable to preempt one or more pet speakers") from failures[0]

    async def _stop_autonomous_roaming_for_voice(self) -> None:
        """Human VAD or monitor loss stops active exploration, not manual jobs.

        The coordinator already owns WROOM STOP and local watchdog recovery.
        It must be dispatched alongside the urgent speaker stop, never
        serially behind a slow audio or camera task.
        """
        coordinator = self.coordinator
        stop = getattr(coordinator, "stop_active_exploration", None)
        if callable(stop):
            await stop()

    async def _on_voice_snapshot(
        self, active: frozenset[str], bridge_session_id: str, replacing_bridge: bool,
    ) -> None:
        if self._closed:
            return
        visual = self.multimodal
        # The authenticated snapshot describes the server state before
        # asynchronous decoder STOP. Later live VAD edges supersede it.
        voice_edges_at_snapshot = self._voice_edge_generation
        # A start may be missing from the replay ring after reconnect.
        # Active VAD from the authenticated server is enough to stop any
        # currently playing unsolicited or group speech before reconciliation.
        # A finite visual barge hold is not an explicit VAD start. Without
        # hardware vision, the runtime's existing speech-floor set owns VAD.
        previously_active = (
            {rid for rid in visual.hub.robots if visual.hub.voice_until[rid] == float("inf")}
            if visual is not None else set(self._voice_speech_active or ())
        )
        recovered_starts = self._recovered_voice_starts(active)
        missing_starts = (active - previously_active) | recovered_starts
        missing_ends = previously_active - active
        preempt_error = None
        prepared_epochs: dict[str, int] = {}
        # Camera preparation already set voice_until=inf on a failed STOP.
        # A matching retry snapshot must still retry the unresolved speaker
        # abort instead of publishing a healthy monitor and cursor.
        retry_unconfirmed_stop = self._voice_stop_unconfirmed
        attention = self.attention
        if attention is not None:
            generations = self._voice_turn_generations or {}
            # A failed bootstrap can leave VAD prepared without committing
            # its bridge session. Bind a replacement's positive turns even
            # when the already active head needs no further physical STOP.
            for robot_id in active if replacing_bridge else missing_starts:
                generation = generations.get(robot_id, 0)
                if generation > 0:
                    attention.human_started(
                        robot_id, time.monotonic(), source_turn_gen=generation,
                        bridge_session_id=bridge_session_id,
                    )
        if missing_starts or retry_unconfirmed_stop:
            prepare = getattr(visual, "prepare_human_turn", None)
            # Mark authenticated VAD NOW. A slow Xiaozhi STOP cannot keep
            # old camera or VLM activity alive during speaker teardown.
            if callable(prepare):
                for robot_id in sorted(missing_starts):
                    prepare(robot_id, end_expected=True)
                # Preparing a second active pet invalidates all peers' prior
                # visual generations. Read tokens only after the whole fleet
                # snapshot has been prepared, before the slow speaker STOP.
                read_epoch = getattr(visual, "prepared_turn_epoch", None)
                if callable(read_epoch) and missing_starts:
                    # Preparing any new start also retired the fallback
                    # samplers of peers whose human VAD is still active.
                    for robot_id in active:
                        token = read_epoch(robot_id)
                        if type(token) is int:
                            prepared_epochs[robot_id] = token
            # A recovered VAD snapshot can be the FIRST evidence of a
            # speaking human. Both speech and roaming stop concurrently.
            stop_attempt = self._begin_voice_stop()
            sync_voice = getattr(self.coordinator, "set_voice_state", None)
            if callable(sync_voice):
                sync_voice(
                    active_robots=set(active) | set(self._voice_speech_active or ()),
                    voice_stop_unconfirmed=True,
                )
            outcomes = await asyncio.gather(
                self._preempt_audio_floor(),
                self._stop_autonomous_roaming_for_voice(),
                return_exceptions=True,
            )
            failures = [
                result for result in outcomes
                if isinstance(result, BaseException)
            ]
            if failures:
                # Unconfirmed audio or body STOP remains visible; camera
                # VAD reconciliation still occurs below.
                preempt_error = failures[0]
            else:
                self._confirm_voice_stop(stop_attempt)
            if self._closed:
                return
            if self._voice_edge_generation != voice_edges_at_snapshot:
                # A newer start/end supersedes the entire recovered snapshot.
                # Do not rearm its camera, release a newer human speech floor,
                # or resurrect an already ended VAD via stale reconciliation.
                # A fresh authenticated snapshot can reconcile other peers.
                if preempt_error is not None:
                    raise preempt_error
                return
            if visual is not None:
                for robot_id in sorted(missing_starts | prepared_epochs.keys()):
                    if callable(prepare):
                        token = prepared_epochs.get(robot_id)
                        if type(token) is int:
                            visual.start_speech_frames(
                                robot_id, prepared_epoch=token,
                            )
                        else:
                            visual.start_speech_frames(robot_id)
                    else:
                        visual.voice_started(robot_id)
        # A lost speech_end also stops an optional camera sampler, if present.
        for robot_id in sorted(missing_ends):
            if attention is not None:
                attention.human_ended(robot_id, time.monotonic())
            if visual is not None:
                visual.voice_ended(robot_id)
        if visual is not None:
            visual.hub.reconcile_speech_snapshot(active, time.monotonic())
        # A transport outage cancels optional camera workers without
        # pretending a still-active human stopped speaking. Resume their
        # sampler ONLY after the authenticated monitor is healthy again.
        recovering = getattr(visual, "_reconnect_needs_sampler", None)
        if (recovering and getattr(self.pet, "voice_monitor_ready", False)
                and preempt_error is None
                and not self._voice_stop_unconfirmed):
            read_epoch = getattr(visual, "prepared_turn_epoch", None)
            for robot_id in sorted(active & recovering):
                if robot_id not in missing_starts and robot_id not in prepared_epochs:
                    if callable(read_epoch):
                        # The outage already fenced every old visual turn.
                        # Preparing another start here would cancel the
                        # recovered sampler of every previously resumed peer.
                        visual.start_speech_frames(
                            robot_id, prepared_epoch=read_epoch(robot_id),
                        )
                    else:
                        visual.voice_started(robot_id)
            recovering.clear()
        self._voice_speech_active = set(active)
        if active:
            self._cancel_deferred_voice_dispatch()
        coord = self.coordinator
        sync_voice = getattr(coord, "set_voice_state", None)
        if callable(sync_voice):
            sync_voice(
                active_robots=self._voice_speech_active,
                voice_stop_unconfirmed=self._voice_stop_unconfirmed,
            )
        if preempt_error is not None:
            raise preempt_error
        if (
            not self._voice_speech_active
            and not self._voice_stop_unconfirmed
        ):
            await self._schedule_deferred_voice_dispatch()

    async def _on_voice_monitor_ready(self, ready: bool) -> None:
        if self._closed:
            return
        # Re-enable spontaneous voice only after a successful authenticated
        # event-stream bootstrap or ordered poll, never on a guessed timeout.
        coord = self.coordinator
        sync_voice = getattr(coord, "set_voice_state", None)
        if ready:
            if self._voice_stop_unconfirmed:
                raise RuntimeError("Voice monitor recovery requires confirmed STOP")
            self.pet.set_voice_monitor_ready(True)
            if callable(sync_voice):
                sync_voice(
                    monitor_enforced=True,
                    monitor_ready=True,
                    voice_stop_unconfirmed=False,
                )
            if not self._voice_speech_active:
                await self._schedule_deferred_voice_dispatch()
            return
        # A dead VAD monitor cannot certify a current signed tool turn.
        self._cancel_deferred_voice_dispatch()
        self._voice_turn_generations = None
        self._clear_ephemeral_heard()
        if callable(sync_voice):
            sync_voice(monitor_enforced=True, monitor_ready=False)
        try:
            self.pet.set_voice_monitor_ready(False)
        finally:
            # A failed health notification must not skip stopping roaming.
            await self._stop_autonomous_roaming_for_voice()

    async def _on_voice_global(self, reason: str) -> None:
        if self._closed:
            return  # Shutdown owns the final physical STOP and teardown.
        if reason not in ("gap", "reset", "stream_unavailable"):
            raise ValueError("Unsupported global voice transport fault")
        # Ordered replay handles ordinary reconnects. A gap can hide both
        # an end and a new start for the same still-active robot. A reset
        # retires the server epoch even when numeric generations coincide.
        if reason == "reset":
            self._voice_gap_generations = {}
        elif reason == "gap" and self._voice_gap_generations is None:
            self._voice_gap_generations = dict(
                self._last_voice_turn_generations or {}
            )
        self._cancel_deferred_voice_dispatch()
        self._voice_turn_generations = None
        self._clear_ephemeral_heard()
        stop_attempt = self._begin_voice_stop()
        coord = self.coordinator
        sync_voice = getattr(coord, "set_voice_state", None)
        if callable(sync_voice):
            sync_voice(
                monitor_enforced=True,
                monitor_ready=False,
                voice_stop_unconfirmed=True,
            )
        failures: list[BaseException] = []
        # Neither synchronous callback may skip the independent native
        # decoder, group audio, or roaming STOP owners.
        try:
            self.pet.set_voice_monitor_ready(False)
        except Exception as exc:
            failures.append(exc)
        visual = self.multimodal
        invalidate = getattr(visual, "voice_transport_unavailable", None)
        if callable(invalidate):
            try:
                invalidate()  # Sync cancellation; no camera/network await here.
            except Exception as exc:
                failures.append(exc)
        # The Mac's pet/group task cancellation does not itself flush an
        # autonomous native MiniCPM response already on the Xiaozhi head.
        # Use the monitor-loss operation, not ordinary human barge or the
        # operator's persistent revoke. Keep other cleanup independent.
        native_stops = []
        if getattr(self.settings, "mode", None) == "hardware":
            robots = [r for r in self.settings.robots if getattr(r, "device_id", None)]
            if robots:
                speaker = getattr(self.conversation, "speaker", None)
                monitor_stop = getattr(speaker, "monitor_lost", None)
                if not callable(monitor_stop):
                    failures.append(RuntimeError("Native speaker monitor STOP unavailable"))
                else:
                    native_stops = [
                        self._start_native_monitor_stop(monitor_stop, robot) for robot in robots
                    ]
        outcomes = await asyncio.gather(
            self._preempt_audio_floor(),
            self._stop_autonomous_roaming_for_voice(),
            *native_stops,
            return_exceptions=True,
        )
        failures.extend(result for result in outcomes
                        if isinstance(result, BaseException))
        if failures:
            raise RuntimeError(
                "Voice monitor lost; physical speaker stop unconfirmed"
            ) from failures[0]
        self._confirm_voice_stop(stop_attempt)

    async def _on_voice_interrupt(
        self, robot_id: str, kind: str, event: object | None = None,
    ) -> None:
        if self._closed:
            return
        if robot_id not in {robot.id for robot in self.settings.robots}:
            raise KeyError(f"Unknown voice source: {robot_id}")
        # The listener validated this real VAD edge. Fence any earlier
        # asynchronously recovering server snapshot before changing leases.
        self._voice_edge_generation += 1
        source_turn_gen = getattr(event, "voice_turn_generation", None)
        if not isinstance(source_turn_gen, int) or isinstance(source_turn_gen, bool):
            source_turn_gen = None
        bridge_session_id = getattr(event, "bridge_session_id", None)
        if not isinstance(bridge_session_id, str) or not bridge_session_id:
            bridge_session_id = None
        attention = self.attention
        speech_active = self._voice_speech_active
        if speech_active is None:
            speech_active = set()
            self._voice_speech_active = speech_active
        coord = self.coordinator
        sync_voice = getattr(coord, "set_voice_state", None)
        visual = self.multimodal
        reports: list[BaseException] = []
        critical_failed = False

        @contextmanager
        def report(*, optional: bool = False):
            nonlocal critical_failed
            # Only synchronous notifications. An error must reach the listener
            # for replay, but cannot skip another owner or prevent urgent STOP.
            try:
                yield
            except (Exception, asyncio.CancelledError) as exc:
                reports.append(exc)
                if not optional:
                    critical_failed = True

        def raise_failures(urgent=()):
            errors = [*urgent, *reports]
            if errors:
                raise next((e for e in errors if isinstance(e, asyncio.CancelledError)), errors[0])

        if kind == "speech_end":
            speech_active.discard(robot_id)
            if callable(sync_voice):
                with report():
                    sync_voice(active_robots=speech_active)
            if attention is not None:
                with report():
                    attention.human_ended(
                        robot_id,
                        time.monotonic(),
                        source_turn_gen=source_turn_gen,
                        bridge_session_id=bridge_session_id,
                    )
            # Slow the camera sampler without clearing the question's evidence.
            if visual is not None:
                with report():
                    visual.voice_ended(robot_id)
            raise_failures()
            if (
                not speech_active
                and not self._voice_stop_unconfirmed
            ):
                await self._schedule_deferred_voice_dispatch()
            return
        self._cancel_deferred_voice_dispatch()
        if kind == "speech_start":
            speech_active.add(robot_id)
        if kind in ("speech_start", "normal", "group"):
            pet_turn_state = getattr(getattr(self, "pet", None), "turn_states", {}).get(robot_id)
            if pet_turn_state is not None:
                with report(optional=True):
                    pet_turn_state.interrupt_for_human()
        prepare = getattr(visual, "prepare_human_turn", None)
        # The VAD producer is authenticated already. Fence old camera/tool
        # work synchronously BEFORE awaiting slow audio STOP. This does not
        # launch another camera HTTP request, inference, or audio owner.
        prepared_epoch = None
        prepared_peers: dict[str, int] = {}
        with report():
            if callable(prepare) and kind in ("speech_start", "normal", "group"):
                prepared_epoch = prepare(robot_id, end_expected=kind == "speech_start")
                read_epoch = getattr(visual, "prepared_turn_epoch", None)
                if type(prepared_epoch) is int and callable(read_epoch):
                    # The new turn invalidates every peer's old fallback sampler,
                    # not just the initiating head. Save their new epochs before
                    # awaiting STOP; newer speech edges must fence this restart.
                    now = time.monotonic()
                    for peer in visual.hub.robots:
                        if peer != robot_id and visual.hub.user_active(peer, now):
                            prepared_peers[peer] = read_epoch(peer)
        stop_attempt = self._begin_voice_stop()
        published = False
        with report():
            if callable(sync_voice):
                sync_voice(active_robots=speech_active, voice_stop_unconfirmed=True)
            published = True
        if attention is not None and kind in ("speech_start", "normal", "group"):
            with report(optional=True):
                attention.human_started(
                    robot_id,
                    time.monotonic(),
                    source_turn_gen=source_turn_gen,
                    bridge_session_id=bridge_session_id,
                    continuous_at=continuous_monotonic(),
                )
        outcomes = await asyncio.gather(
            self._preempt_audio_floor(),
            self._stop_autonomous_roaming_for_voice(),
            return_exceptions=True,
        )
        failures = [
            result for result in outcomes if isinstance(result, BaseException)
        ]
        if not failures and published and self._voice_stop_attempt == stop_attempt:
            # A stale or failed publication cannot release a newer turn's latch.
            with report():
                if callable(sync_voice):
                    sync_voice(voice_stop_unconfirmed=False)
                self._confirm_voice_stop(stop_attempt)
        # Authenticated camera work can proceed after an audio or optional
        # attention failure, never after a failed critical turn fence/shutdown.
        if (visual is not None and not critical_failed and not self._closed
                and kind in ("speech_start", "normal", "group")):
            with report():
                if type(prepared_epoch) is int:
                    visual.start_speech_frames(robot_id, prepared_epoch=prepared_epoch)
                    for peer, epoch in sorted(prepared_peers.items()):
                        visual.start_speech_frames(peer, prepared_epoch=epoch)
                elif callable(prepare):
                    visual.start_speech_frames(robot_id)
                elif kind == "speech_start":
                    visual.voice_started(robot_id)
                else:
                    visual.voice_interrupted(robot_id)
        raise_failures(failures)

    def _cancel_deferred_voice_dispatch(self) -> None:
        task = self._voice_deferred_dispatch_task
        if task is not None and not task.done():
            task.cancel()

    async def _schedule_deferred_voice_dispatch(self) -> None:
        if (
            self._closed
            or self._voice_speech_active
            or self._voice_stop_unconfirmed
        ):
            return
        coord = self.coordinator
        schedule = getattr(coord, "schedule_deferred_dispatch", None)
        if callable(schedule):
            schedule()
            await asyncio.sleep(0)
            return
        dispatch = getattr(coord, "dispatch_next_deferred", None)
        if not callable(dispatch):
            return
        existing = self._voice_deferred_dispatch_task
        if existing is not None and not existing.done():
            return
        edge_gen = self._voice_edge_generation

        async def _run() -> None:
            if (
                self._closed
                or self._voice_edge_generation != edge_gen
                or self._voice_speech_active
                or self._voice_stop_unconfirmed
            ):
                return
            await dispatch()

        task = asyncio.create_task(_run())
        self._voice_deferred_dispatch_task = task
        task.add_done_callback(
            lambda done: None if done.cancelled() else done.exception()
        )
        await asyncio.sleep(0)

    def _track_native_stop(self, task: asyncio.Task) -> None:
        stops = self.__dict__.setdefault("_unsettled_native_stops", set())
        stops.add(task)
        task.add_done_callback(stops.discard)
        track_conv = getattr(self.conversation, "_track_speaker_abort", None)
        if callable(track_conv):
            track_conv(task)

    def _has_unsettled_native_stop(self) -> bool:
        stops = self._unsettled_native_stops
        return bool(stops and any(not task.done() for task in stops))

    def _start_native_monitor_stop(self, stop_fn, robot) -> asyncio.Task:
        return asyncio.create_task(
            _bounded_monitor_stop(stop_fn(robot), on_task=self._track_native_stop)
        )

    def _on_optional_room_service_done(self, task: asyncio.Task) -> None:
        """Invalidate optional room state on permanent exit without stopping pets."""
        if self._room_task is task:
            self._room_task = None
        if self._closed:
            return
        cause = None if task.cancelled() else task.exception()
        self._on_room_disconnect()
        self.room_station_degraded = True
        self.room_station_last_error = (
            "cancelled" if task.cancelled()
            else type(cause).__name__ if cause is not None else "stopped"
        )
        logging.getLogger(__name__).warning(
            "Optional room station stopped unexpectedly (%s); continuing degraded",
            self.room_station_last_error,
        )

    def _on_service_done(self, label: str, task: asyncio.Task) -> None:
        """An unexpected permanent service exit closes every runtime owner."""
        if self._closed:
            return  # Normal shutdown collects the existing task itself.
        cause = None if task.cancelled() else task.exception()
        failure = RuntimeError(f"{label} stopped unexpectedly")
        if cause is not None:
            failure.__cause__ = cause
        self._fatal_service_error = failure
        logging.getLogger(__name__).error(str(failure), exc_info=cause)
        # Fence late voice receipts before dispatching the one cleanup owner.
        # Ordinary serial/voice reconnect errors are handled by their loops
        # and do not reach this permanent-exit callback.
        shutdown = self._begin_shutdown()
        shutdown.add_done_callback(self._observe_fatal_shutdown)

    @staticmethod
    def _observe_fatal_shutdown(task: asyncio.Task) -> None:
        # The service failure may happen without an API lifespan waiter.
        # Consume the cleanup result, but retain it for the next close().
        logger = logging.getLogger(__name__)
        if task.cancelled():
            logger.error("Fatal runtime shutdown cancelled without confirmation")
        elif (error := task.exception()) is not None:
            logger.error("Fatal runtime shutdown failed", exc_info=error)

    def _begin_shutdown(self) -> asyncio.Task:
        self._closed = True
        self._virtual_started = False
        self._voice_turn_generations = None
        self._clear_ephemeral_heard()
        task = self._close_task
        fatal = self._fatal_service_error
        retry_failed_fatal = (
            task is not None
            and task.done()
            and (task.cancelled() or task.exception() is not None)
        )
        if task is None or (task.done() and (fatal is None or retry_failed_fatal)):
            task = asyncio.create_task(self._close_owners())
            self._close_task = task
        return task

    async def close(self):
        """Finish bounded owner cleanup before propagating caller cancellation."""
        task = self._begin_shutdown()
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            # A cancelled lifespan waiter must not cancel the physical STOP
            # owner or skip the remaining USB, audio, camera and HTTP cleanup.
            # Repeated caller cancellation must not detach the cleanup either.
            while not task.done():
                try:
                    await asyncio.shield(task)
                except asyncio.CancelledError:
                    continue
                except Exception:
                    break
            if not task.cancelled():
                error = task.exception()
                if error is not None:
                    logging.getLogger(__name__).error(
                        "Runtime shutdown failed during caller cancellation",
                        exc_info=error,
                    )
            raise
        except Exception as error:
            fatal = self._fatal_service_error
            if fatal is not None:
                raise fatal from error
            raise
        finally:
            if (task.done() and self._close_task is task
                    and self._fatal_service_error is None):
                self._close_task = None
        fatal = self._fatal_service_error
        if fatal is not None:
            raise fatal

    def _retire_shutdown_step(self, label: str, task: asyncio.Task) -> None:
        """Keep ownership until the task, not just its waiter, is terminal."""
        error = None
        if not task.cancelled():
            error = task.exception()
            if task.cancelling() and error is not None:
                logging.getLogger(__name__).error(
                    "Late %s shutdown failure", label, exc_info=error,
                )
        if self._shutdown_step_tasks.get(label) is task:
            # A successful owner may finish after its waiter's deadline.
            if not task.cancelled() and error is None:
                self._closed_owners.add(label)
            self._shutdown_step_tasks.pop(label)

    async def _close_owners(self):
        """Attempt every owner cleanup even after one unconfirmed STOP."""
        with self._room_dispatch_lock:
            self._room_dispatch_pending = None
        errors: list[Exception] = []
        pending = self._shutdown_step_tasks
        if pending is None:
            pending = self._shutdown_step_tasks = {}
        confirmed = self._closed_owners
        if confirmed is None:
            confirmed = self._closed_owners = set()

        async def step(label: str, operation, deadline: float) -> None:
            if label in confirmed and label not in pending:
                return
            task = pending.get(label)
            try:
                # The previous close may have timed out without terminating
                # this owner. Join it again rather than launching a duplicate.
                if task is None:
                    task = asyncio.create_task(operation())
                    pending[label] = task
                    task.add_done_callback(
                        lambda done: self._retire_shutdown_step(label, done)
                    )
                done, _ = await asyncio.wait({task}, timeout=deadline)
                if not done:
                    raise TimeoutError(f"{label} shutdown unconfirmed")
                await task
                confirmed.add(label)
            except asyncio.CancelledError:
                # A child owner may cancel itself independently of shutdown.
                # Never let that skip STOP attempts for the other four pets,
                # camera, speech and HTTP. An externally cancelled shutdown
                # still propagates, rather than masquerading as cleanup.
                if asyncio.current_task().cancelling():
                    raise
                errors.append(RuntimeError(
                    f"{label} shutdown task cancelled without confirmation"
                ))
            except Exception as exc:
                errors.append(exc)
            finally:
                if task is not None and not task.done() and not task.cancelling():
                    task.cancel()
                    # The registry and terminal callback retain and observe it.

        # Physical motor STOP is always attempted before expensive voice
        # and camera teardown. A stuck pet cannot starve its four peers.
        if self.settings.mode == "hardware":
            try:
                self.pet.set_voice_monitor_ready(False)
            except Exception as exc:
                errors.append(exc)
        await step("WROOM motion", self.coordinator.close, 4.0)
        tool_scheduler = self.tool_scheduler
        if tool_scheduler is not None:
            tool_scheduler.seal()
            for robot in self.settings.robots:
                try:
                    tool_scheduler.p0_preempt_robot(robot.id)
                except Exception as exc:
                    errors.append(exc)
        spatial = self.spatial
        if spatial is not None:
            for robot in self.settings.robots:
                try:
                    spatial.invalidate_robot(robot.id, reason="runtime_closed")
                except Exception as exc:
                    # One damaged map cannot skip the remaining pets or IO owners.
                    errors.append(exc)
        unconfirmed = getattr(self.coordinator, "shutdown_stop_failures", {})
        if unconfirmed:
            # An idle robot can still have an uncertain prior motor pulse.
            # Surface each failed physical STOP after attempting all cleanup.
            errors.append(RuntimeError(
                "WROOM shutdown STOP unconfirmed for "
                + ", ".join(sorted(unconfirmed))
            ))

        # Signal the independent USB producer promptly after WROOM STOP.
        # Its real thread may need time to drain; joining it must not delay
        # an urgent native decoder STOP.
        room_stop = self._room_stop
        if room_stop is not None:
            room_stop.set()

        # Shutdown must explicitly stop every native Xiaozhi decoder even
        # when the VAD monitor never emitted its normal loss callback.
        # Send to all heads in parallel; a silent or stalled peer cannot
        # prevent another robot from receiving the urgent bridge request.
        if self.settings.mode == "hardware":
            robots = [r for r in self.settings.robots if r.device_id]
            if robots:
                speaker = getattr(self.conversation, "speaker", None)
                monitor_stop = getattr(speaker, "monitor_lost", None)
                if not callable(monitor_stop):
                    errors.append(RuntimeError("Native speaker shutdown STOP unavailable"))
                else:
                    outcomes = await asyncio.gather(
                        *(self._start_native_monitor_stop(monitor_stop, robot) for robot in robots),
                        return_exceptions=True,
                    )
                    for robot, result in zip(robots, outcomes, strict=True):
                        if isinstance(result, BaseException):
                            errors.append(RuntimeError(
                                f"Native speaker shutdown STOP unconfirmed for {robot.id}"
                            ))
        unsettled = [
            task for task in (self._unsettled_native_stops or ())
            if not task.done()
        ]
        if unsettled:
            done, _ = await asyncio.wait(unsettled, timeout=_MONITOR_STOP_TIMEOUT_S)
            for task in done:
                if not task.cancelled():
                    task.exception()
            if self._has_unsettled_native_stop():
                errors.append(TimeoutError("Native speaker monitor STOP unconfirmed"))

        self._cancel_deferred_voice_dispatch()
        if self._voice_task is not None:
            task = self._voice_task
            # A repeated close must not interrupt an owner's ongoing cleanup.
            if not task.done() and not task.cancelling():
                task.cancel()
            done, _ = await asyncio.wait({task}, timeout=_RUNTIME_VOICE_STOP_TIMEOUT_S)
            if not done:
                errors.append(TimeoutError("Native voice monitor shutdown unconfirmed"))
                task.add_done_callback(
                    lambda done: None if done.cancelled() else done.exception()
                )
            elif not task.cancelled():
                error = task.exception()
                if error is not None:
                    errors.append(error)
            if done:
                self._voice_task = None
            # Otherwise retain the cancelled but still live task as owned.

        # Slow optional inference and USB joins cannot delay speaker STOP.
        # Cancelling a Coordinator job never terminates native CPU inference.
        # Report an unconfirmed shutdown rather than abandoning a live worker.
        vision_close = getattr(
            getattr(self.coordinator, "vision", None), "close", None
        )
        if callable(vision_close):
            await step("YOLO native inference", vision_close, 2.0)
        # Kill/reap the shared AprilTag processes only after physical STOP.
        # An unconfirmed reap keeps the old owner closed to every robot.
        if self.settings.mode == "hardware":
            from .dock_runtime import close_detector_pool
            await step("AprilTag native detector", close_detector_pool, 2.0)
        room_task = self._room_task
        if room_task is not None:
            async def wait_room_shutdown():
                # The generic shutdown deadline cancels its OWN waiter.
                # Shield the real USB reader so timeout does not cancel its
                # still-running OS worker or disguise unfinished ownership.
                await asyncio.shield(room_task)
            await step("Shared room USB", wait_room_shutdown, 1.0)
            # A stalled callback or serial worker may outlive the deadline.
            # Retain ownership until the actual reader task has terminated;
            # never turn an unconfirmed USB shutdown into an absent reader.
            if room_task.done():
                self._room_task = None
        await step("Pet observer", self.pet.close, _RUNTIME_PET_STOP_TIMEOUT_S)
        if getattr(self, "_save_games", False):
            async def save_virtual_games():
                for robot in self.settings.robots:
                    world = self._suspended_virtual_games.get(robot.id) or self.world_for(robot.id)
                    if world is not None:
                        await asyncio.to_thread(world.save, self.settings.memory_dir, robot.id)

            await step("Virtual desk", save_virtual_games, 2.0)
        camera = self.multimodal
        if camera is not None:
            await step("Camera orchestration", camera.close, 3.0)
        await step("Device camera permission", self._close_device_camera_permissions, 3.0)
        await step("Conversation", self.conversation.stop, 3.0)
        await step("Mac HTTP client", self.client.aclose, 3.0)
        if tool_scheduler is not None:
            await step("Read-only tools", tool_scheduler.drain, _RUNTIME_TOOL_SHUTDOWN_TIMEOUT_S)
        if spatial is not None:
            await step("Spatial planner", spatial.close, 2.0)
        # Audio STOP must never wait on SQLite. Drain only at runtime
        # shutdown, after speech and the optional memory producers stop.
        mem_admission = self.memory_admission
        op_drain = self._drain_operator_memory_mutations
        has_op_pending = self._has_pending_memory_mutations

        async def _drain_all_memory_writes() -> None:
            drain_reads = getattr(self.conversation, "drain_memory_reads", None)
            if callable(drain_reads):
                await drain_reads()
            if mem_admission is not None:
                settled = await mem_admission.seal_and_drain(
                    extra_drain=op_drain if callable(op_drain) else None,
                )
                if not settled:
                    raise TimeoutError("Memory admission shutdown unconfirmed")
                await asyncio.to_thread(mem_admission.close)
            elif callable(op_drain):
                await op_drain()

        def _any_memory_pending() -> bool:
            has_pending_reads = getattr(
                self.conversation, "has_pending_memory_reads", None,
            )
            return (
                (callable(has_pending_reads) and bool(has_pending_reads()))
                or (mem_admission is not None and mem_admission.has_pending())
                or (callable(has_op_pending) and bool(has_op_pending()))
            )

        memory_label = "Memory work"
        memory_unconfirmed = f"{memory_label} shutdown unconfirmed"
        if _any_memory_pending():
            confirmed.discard(memory_label)
        self.process_shutdown_confirmed = False
        if memory_label not in confirmed:
            # Even an idle executor can still be joining its threads when the
            # waiter times out. Retry must consume that same drain's outcome.
            memory_drain = self._unsettled_memory_drain
            if memory_drain is None:
                memory_drain = asyncio.create_task(_drain_all_memory_writes())
                self._unsettled_memory_drain = memory_drain
                memory_drain.add_done_callback(
                    lambda done: None if done.cancelled() else done.exception()
                )

            async def wait_memory_drain() -> None:
                try:
                    await asyncio.shield(memory_drain)
                finally:
                    if not asyncio.current_task().cancelling():
                        self._unsettled_memory_drain = None

            await step(memory_label, wait_memory_drain, 4.0)
            if not memory_drain.done():
                for idx, err in enumerate(errors):
                    if isinstance(err, TimeoutError) and str(err) == memory_unconfirmed:
                        errors[idx] = TimeoutError(
                            f"{memory_unconfirmed}; "
                            "process shutdown unconfirmed while SQLite worker finishes"
                        )
        if not errors and _any_memory_pending():
            confirmed.discard(memory_label)
            errors.append(TimeoutError(memory_unconfirmed))
        self.process_shutdown_confirmed = not errors
        if errors:
            raise errors[0]
