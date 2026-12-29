"""Camera observer loop and cosmetic OLED face cue scheduling."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Coroutine, Mapping
from dataclasses import dataclass
from typing import Any, Protocol, TypeAlias

from .config import Settings
from .expression_policy import model_mood_event, reserve_face_cue
from .memory import StoredObservation
from .operations import bounded_head_reply
from .transport import HeadError
from .vision import OllamaScene, SceneChange, VisualChangeGate
from .vision_admission import VisionCallAdmission

# Cosmetic OLED delivery and retry budgets are distinct from speech cooldowns.
PERSON_FACE_CUE_COOLDOWN_S = 10.0
PERSON_FACE_ATTEMPT_INTERVAL_S = 2.0
PERSON_FACE_REQUEST_TIMEOUT_S = 1.0
MODEL_FACE_CUE_COOLDOWN_S = 4.0
MODEL_FACE_ATTEMPT_INTERVAL_S = 1.0
MODEL_FACE_REQUEST_TIMEOUT_S = 0.7

CameraFrameCandidate: TypeAlias = tuple[
    bytes, float, tuple[int, int, int] | None, float | None, float | None
]


@dataclass(frozen=True)
class CameraMultimodalAdapter:
    hub: Any
    stream_owns_camera: Callable[[str], bool] | None
    wait_for_proactive_frame: Callable[..., Awaitable[Any]] | None
    sensor_burst_pending: Callable[[str], bool] | None
    capture: Callable[..., Awaitable[Any]] | None
    offer_proactive: Callable[[str, bytes, float], Awaitable[Any]] | None
    latest_fleet_human_turn_at: Callable[[], float] | None
    extract_frame: Callable[[Any], CameraFrameCandidate]


class CameraRobotState(Protocol):
    enabled: bool
    generation: int
    quiet_changed_at: float
    quiet_revision: int
    last_scene_frame_at: float | None
    stale_camera_events: int
    suppressed: int
    last_initiative_suppression: str | None
    events: int
    last_event: str | SceneChange | None
    last_error: str | None
    gate: VisualChangeGate
    last_person_face_cue_at: float | None
    last_person_face_attempt_at: float | None
    last_model_face_cue_at: float | None
    last_model_face_attempt_at: float | None

    def suppress_initiative(self, reason: str) -> None: ...


class CameraObserverHost(Protocol):
    settings: Settings
    states: Mapping[str, CameraRobotState]
    heads: Mapping[str, Any]
    conversation: Any
    scene: Any
    interval: float
    max_observation_age: float
    _closed: bool
    _speech_task: asyncio.Task[Any] | None
    _direct_vision_requests: Any
    _vision_preemption_epoch: int
    _vision_lock: asyncio.Lock
    _vision_admission: VisionCallAdmission | None
    _vision_inflight: asyncio.Task[Any] | None

    def _sync_visual_generation(self, robot_id: str) -> int | None: ...
    def _quiet_hours_active(self) -> bool: ...
    def is_quiet(self, robot_id: str) -> bool: ...
    def _human_active_in_fleet(self, now: float) -> bool: ...
    def _fleet_human_turn_generation(self) -> int | None: ...
    def _camera_generation_current(
        self, robot_id: str, generation: int | None,
    ) -> bool: ...
    def _observation_age_s(
        self,
        offered_at: float,
        offered_continuous_at: float | None = None,
        *,
        now_monotonic: float | None = None,
        now_continuous: float | None = None,
    ) -> float | None: ...
    async def _store_observation(
        self,
        robot_id: str,
        change: SceneChange,
        *,
        camera_derived: bool = False,
        camera_generation: int | None = None,
        camera_consent_generation: int | None = None,
        preemption_epoch: int | None = None,
        camera_received_at: float | None = None,
        camera_source_identity: tuple[int, int, int] | None = None,
        camera_received_wall_at: float | None = None,
        camera_received_continuous_at: float | None = None,
        source_head: object | None = None,
    ) -> StoredObservation | None: ...
    async def _cue_person_face(
        self,
        robot_id: str,
        change: SceneChange,
        generation: int,
        captured_at: float,
        preemption_epoch: int,
        camera_consent_generation: int | None = None,
        camera_generation: int | None = None,
        captured_continuous_at: float | None = None,
        admitted_quiet_revision: int | None = None,
    ) -> None: ...
    def _consider_speech(
        self,
        robot_id: str,
        change: SceneChange,
        generation: int,
        *,
        camera_derived: bool = False,
        received_at: float | None = None,
        received_continuous_at: float | None = None,
        offered_turn_gen: int | None = None,
        offered_quiet_revision: int | None = None,
        vision_epoch: int | None = None,
        camera_consent_generation: int | None = None,
        camera_generation: int | None = None,
        camera_episode_id: str | None = None,
        camera_region_key: str = "",
        person_cue_fallback: Callable[[], Coroutine[Any, Any, None]] | None = None,
        observation: StoredObservation | None = None,
        source_head: object | None = None,
    ) -> bool: ...
    def _schedule_face_cue(
        self, robot_id: str, make_coro: Callable[[], Coroutine[Any, Any, None]],
    ) -> asyncio.Task[None] | None: ...


async def observe_camera_loop(
    host: CameraObserverHost,
    robot_id: str,
    generation: int,
    *,
    get_multimodal: Callable[[], CameraMultimodalAdapter | None],
    now_monotonic: Callable[[], float],
    now_wall: Callable[[], float],
    continuous_now: Callable[[], float | None],
) -> None:
    """The one semantic camera owner also consumes sensor burst frames.

    An existing sensor-triggered XIAO snapshot is already in the bounded
    camera hub. Reusing it avoids a duplicate device request, and unlike
    the older code this path actually evaluates sensor-triggered frames
    for a visible change. The cheap VisualChangeGate, not the LLM,
    decides whether two genuinely new frames merit expensive inference.
    """
    state = host.states[robot_id]

    def frame_watermark(camera_after: float) -> float:
        # A cached frame retired by quiet or from before startup cannot wake the observer.
        last = state.last_scene_frame_at
        cutoff = max(state.quiet_changed_at, camera_after)
        return cutoff if last is None else max(last, cutoff)

    while state.enabled and state.generation == generation and not host._closed:
        try:
            source_head = host.heads.get(robot_id)
            hub_generation = host._sync_visual_generation(robot_id)
            camera_consent_generation = host.settings.camera_consent_generation
            scheduled_quiet = host._quiet_hours_active()

            def current_camera_grant(
                admitted_grant: int = camera_consent_generation,
                admitted_quiet_epoch: float = state.quiet_changed_at,
                admitted_quiet_rev: int = state.quiet_revision,
            ) -> bool:
                return (
                    not host._quiet_hours_active()
                    and state.quiet_changed_at == admitted_quiet_epoch
                    and state.quiet_revision == admitted_quiet_rev
                    and (host.settings.mode != "hardware"
                         or (host.settings.voice_vision_tools_enabled
                             and host.settings.camera_consent_generation
                                 == admitted_grant))
                )

            admitted_quiet_revision = state.quiet_revision
            desk_inactive = (
                host.settings.virtual_interactive
                and getattr(host, "virtual_media", None) is not None
                and hub_generation is None
            )
            if (desk_inactive or scheduled_quiet or (host.settings.mode == "hardware"
                    and not host.settings.voice_vision_tools_enabled)):
                state.gate.reset()
                state.last_scene_frame_at = None
                await asyncio.sleep(host.interval)
                continue
            if host.conversation.active is not None or (
                host._speech_task is not None and not host._speech_task.done()
            ):
                await asyncio.sleep(host.interval)
                continue

            # A direct look can begin and end while the first frame is decoding.
            # Bind the entire selection, including any pending capture, just once.
            preemption_epoch = (
                None if host._direct_vision_requests else host._vision_preemption_epoch
            )
            candidates: list[CameraFrameCandidate] = []
            mm = get_multimodal()
            camera_after = mm.hub.pet_camera_after(robot_id) if mm is not None else float("-inf")
            if mm is not None:
                hub = mm.hub
                # Camera captures have exactly one per-robot source owner,
                # already identity checked and chronologically ordered.
                after = frame_watermark(camera_after)
                candidates = [
                    mm.extract_frame(frame)
                    for frame in tuple(hub.frames[robot_id])
                    if frame.source in ("sensor", "proactive")
                    and frame.received_at > after
                ]
                if not candidates:
                    # Continuous head video populates the shared ring.
                    # The pet must CONSUME the feed, not start periodic
                    # physical JPEG requests while its stream owns capture.
                    if mm.stream_owns_camera is not None and mm.stream_owns_camera(robot_id):
                        # Wake when the existing JPEG stream publishes
                        # evidence, not after a fixed hub polling delay.
                        if mm.wait_for_proactive_frame is not None:
                            await mm.wait_for_proactive_frame(
                                robot_id, after, timeout_s=host.interval,
                            )
                        else:
                            await asyncio.sleep(host.interval)
                        continue
                if not candidates and hub.due(robot_id, now_monotonic()):
                    # The same XIAO cannot serve a sensor confirmation
                    # burst and an unrelated low-priority sampler. Wait
                    # for the authenticated sensor owner to publish.
                    if (mm.sensor_burst_pending is not None
                            and mm.sensor_burst_pending(robot_id)):
                        await asyncio.sleep(host.interval)
                        continue
                    # A pending VAD utterance is never a license to
                    # launch another low-priority background HTTP capture.
                    if host._human_active_in_fleet(now_monotonic()):
                        await asyncio.sleep(host.interval)
                        continue
                    if mm.capture is not None:
                        try:
                            evidence = await mm.capture(
                                robot_id, source="proactive",
                            )
                        except asyncio.CancelledError:
                            if asyncio.current_task().cancelling():
                                raise
                            # Xiaozhi/explicit question cancelled only
                            # the transient JPEG, not this observer.
                            await asyncio.sleep(host.interval)
                            continue
                        candidates = [mm.extract_frame(evidence)]
                    else:
                        # Lightweight test adaptors without a real
                        # orchestrator retain the original head path.
                        started = now_monotonic()
                        jpeg = await host.heads[robot_id].snapshot()
                        received = now_monotonic()
                        received_cont = continuous_now()
                        if received - started <= 2.0:
                            if mm.offer_proactive is not None:
                                await mm.offer_proactive(robot_id, jpeg, received)
                            candidates = [(
                                jpeg, received, None, now_wall(), received_cont,
                            )]
            else:
                started = now_monotonic()
                jpeg = await host.heads[robot_id].snapshot()
                received = now_monotonic()
                received_cont = continuous_now()
                if received - started <= 2.0:
                    candidates = [(
                        jpeg, received, None, now_wall(), received_cont,
                    )]

            for jpeg, received, camera_identity, camera_wall, camera_cont in candidates:
                frame_turn_gen = host._fleet_human_turn_generation()
                if (not state.enabled or state.generation != generation
                        or host._closed or not current_camera_grant()):
                    break
                if not host._camera_generation_current(robot_id, hub_generation):
                    state.stale_camera_events += 1
                    break
                if (received <= camera_after
                        or (state.last_scene_frame_at is not None
                            and received <= state.last_scene_frame_at)):
                    continue
                state.last_scene_frame_at = received
                if preemption_epoch != host._vision_preemption_epoch:
                    state.stale_camera_events += 1
                    continue
                # A brief human turn can begin and finish before this
                # permanent observer reaches the frame. The current VAD
                # flag alone would wrongly treat an old image as fresh.
                current_mm = get_multimodal()
                voice_started_at = (
                    current_mm.latest_fleet_human_turn_at
                    if current_mm is not None else None
                )
                if (voice_started_at is not None
                        and received <= voice_started_at()):
                    state.stale_camera_events += 1
                    continue
                age_s = host._observation_age_s(received, camera_cont)
                if age_s is None or age_s > host.max_observation_age:
                    state.stale_camera_events += 1
                    continue
                # Never analyze a proactive photo while a real person
                # is speaking; Xiaozhi controls that private camera turn.
                if host._human_active_in_fleet(now_monotonic()):
                    continue
                # Only Pillow runs off-thread. Never allow a late native
                # image decode to mutate the scene baseline after a human
                # VAD, explicit question or pause. The actual gate update
                # occurs synchronously on the event-loop owner.
                gray = await asyncio.to_thread(state.gate._reduced, jpeg)
                age_after_decode = host._observation_age_s(received, camera_cont)
                if (not state.enabled or state.generation != generation
                        or host._closed or not current_camera_grant()
                        or (host.settings.mode == "hardware"
                            and not host.settings.voice_vision_tools_enabled)
                        or host._vision_preemption_epoch != preemption_epoch
                        or not host._camera_generation_current(robot_id, hub_generation)
                        or host._direct_vision_requests
                        or host._human_active_in_fleet(now_monotonic())
                        or (voice_started_at is not None
                            and received <= voice_started_at())
                        or age_after_decode is None
                        or age_after_decode > host.max_observation_age):
                    state.stale_camera_events += 1
                    continue
                previous = state.gate.observe_reduced(jpeg, gray)
                if previous is None:
                    continue
                # A later frame in this batch can move the gate while speech waits.
                camera_region_key = state.gate.last_region_key
                if state.gate.last_is_recurring_nuisance:
                    state.suppress_initiative("recurring_visual_nuisance")
                    continue
                async with host._vision_lock:
                    # A direct human visual question may queue behind an
                    # existing comparator. All older background waiters
                    # must yield, even if they lacked an inference task
                    # when the explicit question called preempt().
                    if (preemption_epoch != host._vision_preemption_epoch
                            or not current_camera_grant()
                            or not host._camera_generation_current(robot_id, hub_generation)
                            or host._direct_vision_requests
                            or (host.settings.mode == "hardware"
                                and not host.settings.voice_vision_tools_enabled)):
                        state.stale_camera_events += 1
                        continue
                    if host._human_active_in_fleet(now_monotonic()):
                        continue
                    # An observation that has expired while queued for
                    # another robot's VLM must never start inference.
                    age = host._observation_age_s(received, camera_cont)
                    if age is None or age >= host.max_observation_age:
                        state.stale_camera_events += 1
                        continue
                    remaining = host.max_observation_age - age

                    def admit_comparison(
                        admitted_received: float = received,
                        admitted_continuous: float | None = camera_cont,
                        admitted_hub: int | None = hub_generation,
                        admitted_preemption: int | None = preemption_epoch,
                        grant_valid: Callable[[], bool] = current_camera_grant,
                    ) -> bool:
                        now = now_monotonic()
                        if not (
                            state.enabled and state.generation == generation
                            and not host._closed and grant_valid()
                            and admitted_preemption == host._vision_preemption_epoch
                            and not host._direct_vision_requests
                            and host._camera_generation_current(robot_id, admitted_hub)
                            and not host._human_active_in_fleet(now)
                        ):
                            return False
                        elapsed = host._observation_age_s(
                            admitted_received, admitted_continuous, now_monotonic=now,
                        )
                        if elapsed is None or elapsed >= host.max_observation_age:
                            raise TimeoutError("Proactive scene comparison expired")
                        return True

                    async def bounded_comparison(
                        previous: bytes = previous,
                        jpeg: bytes = jpeg,
                        remaining: float = remaining,
                        admit_comparison: Callable[[], bool] = admit_comparison,
                    ) -> SceneChange | None:
                        # Construct the request inside its cancellable owner:
                        # preemption before the first scheduling step must
                        # not leave an unawaited comparison coroutine.
                        async def compare_current() -> SceneChange | None:
                            # The actual model child may start a tick later.
                            if not admit_comparison():
                                return None
                            if isinstance(host.scene, OllamaScene):
                                return await host.scene.compare(
                                    previous, jpeg, admit=admit_comparison,
                                )
                            return await host.scene.compare(previous, jpeg)

                        # A retired model call can outlive the shared lock.
                        # Leave the second slot for a direct question.
                        admission = host._vision_admission
                        if admission is None:
                            comparison = compare_current()
                        elif admission.active():
                            return None
                        else:
                            comparison = admission.start(
                                compare_current, cancel_owner=asyncio.current_task(),
                            )
                        return await bounded_head_reply(
                            comparison,
                            seconds=remaining,
                            timeout_message="Proactive scene comparison expired",
                        )

                    # Cancel the bounded waiter, not just the underlying
                    # model task: an adapter suppressing cancellation must
                    # not retain the fleet vision lock until its deadline.
                    inference = asyncio.create_task(bounded_comparison())
                    host._vision_inflight = inference
                    try:
                        change = await inference
                    except TimeoutError:
                        # Cancel the expensive speculative request at its
                        # provenance deadline. A timeout is NOT a new
                        # scene or evidence that anyone stopped talking.
                        state.stale_camera_events += 1
                        continue
                    except asyncio.CancelledError:
                        # User speech cancelled the speculative VLM,
                        # not the permanent sensor/camera observation loop.
                        if asyncio.current_task().cancelling():
                            raise
                        continue
                    finally:
                        if host._vision_inflight is inference:
                            host._vision_inflight = None
                age_after_vlm = host._observation_age_s(received, camera_cont)
                if (age_after_vlm is None
                        or age_after_vlm > host.max_observation_age
                        or not current_camera_grant()
                        # A direct visual question may take precedence
                        # just as the speculative VLM returns. The model
                        # result is not yet permission to persist/share
                        # a camera memory or animate the face.
                        or preemption_epoch != host._vision_preemption_epoch
                        or host._direct_vision_requests
                        or not host._camera_generation_current(robot_id, hub_generation)
                        or (host.settings.mode == "hardware"
                            and not host.settings.voice_vision_tools_enabled)
                        or (voice_started_at is not None
                            and received <= voice_started_at())):
                    state.stale_camera_events += 1
                    continue
                if (change is not None and state.enabled
                        and state.generation == generation
                        and (host.settings.mode != "hardware"
                             or host.settings.voice_vision_tools_enabled)
                        and not host._human_active_in_fleet(now_monotonic())):
                    stored = await host._store_observation(
                        robot_id,
                        change,
                        camera_derived=True,
                        camera_generation=hub_generation,
                        camera_consent_generation=camera_consent_generation,
                        preemption_epoch=preemption_epoch,
                        camera_received_at=received,
                        camera_source_identity=camera_identity,
                        camera_received_wall_at=camera_wall,
                        camera_received_continuous_at=camera_cont,
                        source_head=source_head,
                    )
                    if stored is None:
                        state.stale_camera_events += 1
                        state.suppressed += 1
                        state.last_initiative_suppression = "camera_receipt_not_admitted"
                        continue
                    episode_id = stored.event_id
                    if (not current_camera_grant()
                            or not host._camera_generation_current(robot_id, hub_generation)):
                        state.stale_camera_events += 1
                        continue
                    # Wait until _consider_speech decides whether a proactive
                    # model task owns this observation so one camera person
                    # event emits at most ONE cosmetic OLED cue.
                    age_before_speak = host._observation_age_s(received, camera_cont)
                    if (not state.enabled or state.generation != generation
                            or host._closed or not current_camera_grant()
                            or host._vision_preemption_epoch != preemption_epoch
                            or not host._camera_generation_current(robot_id, hub_generation)
                            or (host.settings.mode == "hardware"
                                and not host.settings.voice_vision_tools_enabled)
                            or host._human_active_in_fleet(now_monotonic())
                            or (voice_started_at is not None
                                and received <= voice_started_at())
                            or age_before_speak is None
                            or age_before_speak > host.max_observation_age):
                        state.stale_camera_events += 1
                        continue
                    if (host.settings.mode != "hardware"
                            or host.settings.voice_vision_tools_enabled):
                        # A revoked camera guess may not even become a
                        # public pet status event or speech candidate.
                        state.events += 1
                        state.last_event = change
                        person_cue = (
                            (lambda rid=robot_id, ch=change, gen=generation, rec=received,
                             pe=preemption_epoch, ccg=camera_consent_generation,
                             cg=hub_generation, cont=camera_cont,
                             qrev=admitted_quiet_revision: host._cue_person_face(
                                 rid,
                                 ch,
                                 gen,
                                 rec,
                                 pe,
                                 captured_continuous_at=cont,
                                 camera_consent_generation=ccg,
                                 camera_generation=cg,
                                 admitted_quiet_revision=qrev,
                             ))
                            if change.kind == "person" else None
                        )
                        started_proactive = host._consider_speech(
                            robot_id,
                            change,
                            generation,
                            camera_derived=True,
                            received_at=received,
                            received_continuous_at=camera_cont,
                            offered_turn_gen=frame_turn_gen,
                            offered_quiet_revision=admitted_quiet_revision,
                            vision_epoch=preemption_epoch,
                            camera_consent_generation=camera_consent_generation,
                            camera_generation=hub_generation,
                            camera_episode_id=episode_id,
                            camera_region_key=camera_region_key,
                            person_cue_fallback=person_cue,
                            observation=stored, source_head=source_head,
                        )
                        if person_cue is not None and not started_proactive:
                            host._schedule_face_cue(robot_id, person_cue)
            # The camera stream owns the observation clock. Keep its
            # wait in the same error boundary as frame processing.
            wait_mm = get_multimodal()
            if (wait_mm is not None
                    and wait_mm.wait_for_proactive_frame is not None
                    and wait_mm.stream_owns_camera is not None
                    and wait_mm.stream_owns_camera(robot_id)):
                await wait_mm.wait_for_proactive_frame(
                    robot_id, frame_watermark(camera_after), timeout_s=host.interval,
                )
            else:
                await asyncio.sleep(host.interval)
        except asyncio.CancelledError:
            raise
        except HeadError:
            # Camera/provider exception messages may contain private media,
            # paths or context. Publish only a fixed diagnostic category.
            state.last_error = "Camera observer: HeadError"
            # A failed authenticated device requires explicit re-enable.
            state.enabled = False
            break
        except Exception:
            state.last_error = "Camera observer: processing failed"
            # A broken wait or processing step must not kill the observer
            # or cause a tight retry loop.
            await asyncio.sleep(host.interval)


async def cue_person_face(
    host: CameraObserverHost,
    robot_id: str,
    change: SceneChange,
    generation: int,
    captured_at: float,
    preemption_epoch: int,
    camera_consent_generation: int | None = None,
    camera_generation: int | None = None,
    captured_continuous_at: float | None = None,
    admitted_quiet_revision: int | None = None,
    *,
    initiative_evidence: Callable[[SceneChange], bool],
    get_head_face_event: Callable[[str], Callable[[str], Awaitable[Any]] | None],
    now_monotonic: Callable[[], float],
) -> None:
    """Animate this head only for a fresh, credible live person observation.

    Never infer identity, wake the mic, retry a physical command, or
    permit an obsolete camera comparison to affect the OLED.
    """
    def fresh(at: float) -> bool:
        try:
            age = host._observation_age_s(
                captured_at, captured_continuous_at, now_monotonic=at,
            )
        except OSError:
            return False
        return age is not None and age <= host.max_observation_age

    state = host.states[robot_id]
    now = now_monotonic()
    if (host.settings.mode != "hardware"
            or change.kind != "person"
            or not initiative_evidence(change)
            or not state.enabled or state.generation != generation
            or host.is_quiet(robot_id) or captured_at < state.quiet_changed_at
            or (admitted_quiet_revision is not None
                and state.quiet_revision != admitted_quiet_revision)
            or host._closed or not host.settings.voice_vision_tools_enabled
            or (camera_consent_generation is not None
                and host.settings.camera_consent_generation
                    != camera_consent_generation)
            or not host._camera_generation_current(robot_id, camera_generation)
            or host._human_active_in_fleet(now)
            or not fresh(now)):
        return
    cue = get_head_face_event(robot_id)
    if cue is None:
        return

    def current(confirmed_at: float) -> bool:
        return (
            host.settings.mode == "hardware"
            and state.enabled and state.generation == generation
            and not host.is_quiet(robot_id)
            and captured_at >= state.quiet_changed_at
            and (admitted_quiet_revision is None
                 or state.quiet_revision == admitted_quiet_revision)
            and not host._closed and host.settings.voice_vision_tools_enabled
            and (camera_consent_generation is None
                 or host.settings.camera_consent_generation
                    == camera_consent_generation)
            and host._camera_generation_current(robot_id, camera_generation)
            and host._vision_preemption_epoch == preemption_epoch
            and not host._human_active_in_fleet(confirmed_at)
            and fresh(confirmed_at)
        )

    reservation = None

    async def submit() -> None:
        nonlocal reservation
        # A direct look can preempt this cue before wait_for starts it.
        if not current(now_monotonic()):
            return
        reservation = reserve_face_cue(
            now,
            last_cue_at=state.last_person_face_cue_at,
            last_attempt_at=state.last_person_face_attempt_at,
            cooldown_s=PERSON_FACE_CUE_COOLDOWN_S,
            retry_s=PERSON_FACE_ATTEMPT_INTERVAL_S,
        )
        if reservation is not None:
            state.last_person_face_attempt_at = reservation.at
            state.last_person_face_cue_at = reservation.at
            await cue("person_detected")

    acknowledged = False
    try:
        await asyncio.wait_for(submit(), timeout=PERSON_FACE_REQUEST_TIMEOUT_S)
        # A delayed OLED receipt must still belong to the same live
        # visual and human-voice grant before consuming the cue budget.
        # A device frame already rendered cannot be recalled from Mac.
        acknowledged = reservation is not None and current(now_monotonic())
    except (HeadError, TimeoutError, OSError) as error:
        state.last_error = f"Head cosmetic cue unavailable: {type(error).__name__}"
    finally:
        # An unacknowledged or cancelled HTTP send is not a real cue.
        # Only this attempt may restore its previous cooldown.
        if reservation is not None:
            state.last_person_face_cue_at = reservation.settled_cue_at(
                state.last_person_face_cue_at, acknowledged=acknowledged,
            )


async def cue_decided_face(
    host: CameraObserverHost,
    robot_id: str,
    mood: object,
    permitted: Callable[[], bool],
    *,
    get_head_face_event: Callable[[str], Callable[[str], Awaitable[Any]] | None],
    now_monotonic: Callable[[], float],
) -> None:
    """Queue only a current model-selected cosmetic OLED expression.

    No independent sensor-to-emotion mapping, motor, TTS, wake, second
    model, or speaker arbitration. Invalid or obsolete decisions fail
    silently without disturbing the actual speech owner.
    """
    event = model_mood_event(mood)
    if event is None or host.settings.mode != "hardware" or not permitted():
        return
    state = host.states[robot_id]
    now = now_monotonic()
    cue = get_head_face_event(robot_id)
    if cue is None:
        return

    reservation = None

    async def submit() -> None:
        nonlocal reservation
        candidate = reserve_face_cue(
            now,
            last_cue_at=state.last_model_face_cue_at,
            last_attempt_at=state.last_model_face_attempt_at,
            cooldown_s=MODEL_FACE_CUE_COOLDOWN_S,
            retry_s=MODEL_FACE_ATTEMPT_INTERVAL_S,
        )
        # The timeout child can start after the original context expires.
        if candidate is None or not permitted():
            return
        reservation = candidate
        state.last_model_face_attempt_at = reservation.at
        state.last_model_face_cue_at = reservation.at
        await cue(event)

    acknowledged = False
    try:
        await asyncio.wait_for(submit(), timeout=MODEL_FACE_REQUEST_TIMEOUT_S)
        # A queued head request can outlive the Mac voice/consent grant.
        # Do not count its late receipt as a current accepted expression.
        # This cannot undo a frame already displayed by the device.
        acknowledged = reservation is not None and permitted()
    except (HeadError, TimeoutError, OSError, ValueError) as error:
        state.last_error = (
            f"Optional contextual OLED cue unavailable: {type(error).__name__}"
        )
    finally:
        if reservation is not None:
            state.last_model_face_cue_at = reservation.settled_cue_at(
                state.last_model_face_cue_at, acknowledged=acknowledged,
            )
