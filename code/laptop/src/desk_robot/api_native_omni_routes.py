"""The existing Xiaozhi native context, transcript and video HTTP routes.

All requests use the parent Mac API authorizer, operator consent and current
multimodal/SQLite owners. An Opus send is NOT a physical playback receipt.
This extraction does not introduce another camera or speech pipeline.
"""
from __future__ import annotations

import asyncio
import base64
import json
import sqlite3
import time
import uuid

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import Response, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field

from .api_ingress import require_configured_robot
from .brain_context import compose_brain_context
from .config import Settings
from .controller import OperationError
from .sensor_event_contract import is_finite_number

_wall_time = time.time
_UNTRACKED_GENERATIONS = object()


def _voice_turn_generation_current(
    runtime_owner: object, robot_id: str, claimed_generation: int | None,
) -> bool:
    """Reject stale, post-disconnect, or mismatched Xiaozhi turn ASR."""
    generations = getattr(
        runtime_owner, "_voice_turn_generations", _UNTRACKED_GENERATIONS,
    )
    if generations is _UNTRACKED_GENERATIONS:
        return claimed_generation is None
    if not isinstance(generations, dict) or type(claimed_generation) is not int:
        return False
    current = generations.get(robot_id)
    return type(current) is int and current == claimed_generation


_UNTRACKED_BRIDGE_SESSION = object()


def _bridge_session_current(
    runtime_owner: object, claimed_session_id: str | None,
) -> bool:
    """Reject stale bridge-session spoken receipts when runtime tracks a session."""
    expected = getattr(runtime_owner, "_voice_bridge_session_id", None)
    if not isinstance(expected, str) or not expected:
        voice_events = getattr(runtime_owner, "voice_events", None)
        expected = getattr(voice_events, "_bridge_session_id", _UNTRACKED_BRIDGE_SESSION)
    if expected is _UNTRACKED_BRIDGE_SESSION or expected is None:
        return True
    if not isinstance(expected, str) or not expected:
        return False
    return isinstance(claimed_session_id, str) and claimed_session_id == expected


class NativeHeardRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=r"^omni_[0-9a-f]{12}_[0-9a-f]{20}$")
    transcript: str = Field(min_length=1, max_length=240)
    # Mac-host monotonic time when the current native audio item completed.
    # Optional only for older authenticated clients; the selected overlay
    # always supplies it. This is not a device microphone capture clock.
    accepted_at_us: int | None = Field(
        default=None, gt=0, le=9_223_372_036_854_775_807, strict=True,
    )
    # Earlier local Mac PCM commit time, distinct from model acceptance.
    audio_committed_at_us: int | None = Field(
        default=None, gt=0, le=9_223_372_036_854_775_807, strict=True,
    )
    voice_turn_generation: int | None = Field(
        default=None, ge=0, le=9_223_372_036_854_775_807, strict=True,
    )


class NativeSpokenRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: str = Field(pattern=r"^omni_sent_[0-9a-f]{12}_[0-9a-f]{20}$")
    model_text: str = Field(min_length=1, max_length=200)
    sent_at_us: int = Field(gt=0, le=9_223_372_036_854_775_807, strict=True)
    source_turn_generation: int | None = Field(default=None, ge=0, strict=True)
    bridge_session_id: str | None = Field(default=None, min_length=1, max_length=64)
    response_id: str | None = Field(default=None, min_length=1, max_length=128)



def _native_frame_metadata(
    received_at: float, motion_fraction: float, now: float,
) -> tuple[int, int, int] | None:
    # Check the original receipt before rounding it for transport. Rounding
    # first can admit slightly future or expired evidence and raise on NaN.
    if not (is_finite_number(received_at) and is_finite_number(motion_fraction)):
        return None
    age = now - received_at
    if not 0 <= age <= 1.0:
        return None
    return (
        round(age * 1000),
        round(received_at * 1_000_000),
        round(max(0.0, min(1.0, motion_fraction)) * 1_000_000),
    )


def register_native_omni_routes(
    app: FastAPI, settings: Settings, *, authorize, coordinator,
    native_pet_speech_policy,
) -> None:
    @app.get("/v1/pet/{robot_id}/omni-context", dependencies=[Depends(authorize)])
    async def omni_context(robot_id: str):
        """Native audio model's personal style, with opt-in text memory only.

        Images, microphones, position, charging or actuator permissions are
        not in this prompt. This is spoken personality, not physical authority.
        """
        require_configured_robot(settings, robot_id)
        robot = coordinator().robot(robot_id)
        if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Native voice and camera need explicit opt in")
        camera_grant = settings.camera_consent_generation
        prefix = (
            robot.persona[:950]
            + " You are speaking live through your own small desk robot. "
            + "Listen continuously to live microphone audio and observe "
            + "the selected live camera frames, including during silence. "
            + "Notice meaningful changes without waiting for a user request. "
            + "At each model step decide whether to speak briefly or stay "
            + "quiet; do not narrate every motion, background noise or "
            + "other people's conversation. Speak only if a new relevant "
            + "event or direct engagement warrants it. Naturally yield "
            + "to human speech and stop if the question changes. "
            + "Only make visual claims from fresh current camera images. "
            + "Never claim physical movement, docking, charging or grasping "
            + "unless an independently measured operation confirms it. "
            + "You cannot grant motor, battery or user authorization."
        )
        # Historical memory is untrusted data, not native model policy.
        # The existing voice-context tool still supports opt-in recall.
        historical_evidence = {"core": "", "recent": ""}
        if settings.voice_memory_tools_enabled:
            memory_grant = settings.voice_memory_consent_generation
            sharing_at_start = settings.fleet_text_sharing_enabled
            sharing_grant = settings.fleet_sharing_consent_generation
            # A SQLite snapshot is valid only for the current memory
            # correction/deletion generation of this particular pet.
            owner = getattr(app.state.runtime, "conversation", None)
            revisions = getattr(owner, "_private_memory_generation", None)
            if not isinstance(revisions, dict):
                raise HTTPException(409, "Native private memory revision unavailable")
            generation = revisions.get(robot_id)
            if type(generation) is not int or not 0 <= generation < 2**63:
                raise HTTPException(409, "Native private memory revision unavailable")
            core, records = await asyncio.wait_for(
                asyncio.gather(
                    asyncio.to_thread(
                        app.state.runtime.memory.core_facts, robot_id, limit=6
                    ),
                    asyncio.to_thread(
                        app.state.runtime.memory.recent, robot_id, limit=6
                    ),
                ),
                timeout=2.0,
            )
            # Private consent can change WHILE SQLite is reading. Never
            # return historical text in a native startup persona after an
            # opt-out, even if the camera permit remains enabled.
            if (not settings.voice_memory_tools_enabled
                    or settings.voice_memory_consent_generation != memory_grant):
                raise HTTPException(403, "Native memory consent revoked during read")
            if settings.fleet_sharing_consent_generation != sharing_grant:
                raise HTTPException(403, "Native fleet sharing consent revoked during read")
            if not (sharing_at_start and settings.fleet_text_sharing_enabled):
                records = [
                    item for item in records
                    if item.witnessed is True and item.source_robot == robot_id
                ]
            if (not settings.voice_vision_tools_enabled
                    or settings.camera_consent_generation != camera_grant):
                # Even an immediate OFF/ON replaces the old camera grant.
                # Private memory read under old live consent must not escape.
                raise HTTPException(403, "Native live consent revoked during read")
            current_owner = getattr(app.state.runtime, "conversation", None)
            current = getattr(current_owner, "_private_memory_generation", None)
            # A replaced owner or revision map can reuse the same numeric
            # revision after restart. Reject its predecessor's snapshot,
            # without rejecting another pet's in-place revision change.
            if (current_owner is not owner
                    or current is not revisions
                    or not isinstance(current, dict)
                    or type(current.get(robot_id)) is not int
                    or current[robot_id] != generation):
                raise HTTPException(409, "Private memory changed during native startup")
            # Match proactive speech's single authoritative provenance
            # formatter. A sent line is NOT a visual observation and no
            # model-estimated ASR sentence becomes an operator preference.
            context = compose_brain_context(records, core, ())
            historical_evidence = {"core": context.core, "recent": context.recent}
        return {
            "robot_id": robot_id,
            # The authenticated Mac configuration, not a guessed model
            # nickname or an unauthenticated transcript, owns addressability.
            "pet_name": robot.name,
            "fleet_pet_names": [pet.name for pet in settings.robots],
            "instructions": prefix[:2000],
            "untrusted_historical_evidence": historical_evidence,
            "startup_memory_instructions_excluded": True,
            "persona": robot.persona[:900],
            "memory_enabled": settings.voice_memory_tools_enabled,
            "private_memory_generation": (
                generation if settings.voice_memory_tools_enabled else None
            ),
            "transcript_memory_enabled": (
                settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled
            ),
            "live_transcript_context_enabled": settings.voice_vision_tools_enabled,
            # The same Mac pet state must govern the native model speaker:
            # a camera/voice consent flag alone never authorizes initiative.
            **native_pet_speech_policy(robot_id),
            "untrusted_historical_text": True,
            "model_can_arm_motors": False,
            "camera_exposure_sync_verified": False,
        }

    @app.post("/v1/pet/{robot_id}/omni-heard", dependencies=[Depends(authorize)])
    async def omni_heard(robot_id: str, request: NativeHeardRequest):
        """Idempotent opt-in model-estimated human speech, NEVER raw PCM.

        The authenticated existing Xiaozhi server is the only intended
        producer. Source text is uncertain, private to this pet, and cannot
        become a command, a physical eyewitness claim, or playback ACK.
        """
        coordinator().robot(robot_id)
        if settings.mode != "hardware" or not (
            settings.voice_vision_tools_enabled
            or (settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled)
        ):
            raise HTTPException(403, "Native transcript context is disabled")
        spoken = " ".join(request.transcript.split())
        if not spoken or "\x00" in spoken:
            raise HTTPException(400, "Invalid model-estimated transcript")
        visual = getattr(app.state.runtime, "multimodal", None)
        observed_at = time.monotonic()
        # HTTP receive time cannot make a prior ASR item newer than a
        # human VAD turn that began while the FIFO POST was delayed.
        accepted_at = (
            request.accepted_at_us / 1_000_000
            if request.accepted_at_us is not None else observed_at
        )
        if accepted_at > observed_at or observed_at - accepted_at > 90:
            raise HTTPException(409, "Native ASR source timestamp expired or in future")
        audio_at = (
            request.audio_committed_at_us / 1_000_000
            if request.audio_committed_at_us is not None else None
        )
        if (audio_at is not None and (
                audio_at > accepted_at or observed_at - audio_at > 90)):
            raise HTTPException(409, "Native source audio commit timestamp invalid")
        if not _voice_turn_generation_current(
            app.state.runtime, robot_id, request.voice_turn_generation,
        ):
            raise HTTPException(
                409, "Native microphone session generation is stale or ended",
            )
        live_consent_generation = settings.camera_consent_generation
        attention = getattr(app.state.runtime, "attention", None)
        # A delayed or legacy ASR must not appear even temporarily in the
        # live hub while an optional SQLite write awaits completion. Only
        # source-stamped ASR from the current consent and voice epoch qualifies.
        live_source_current = (
            request.accepted_at_us is not None
            and audio_at is not None
            and request.audio_committed_at_us >= int(
                settings.camera_consent_started_at * 1_000_000
            )
            and (attention is None or attention.heard_is_current(
                robot_id, audio_at
            ))
        )
        ephemeral = False
        if (live_source_current and settings.voice_vision_tools_enabled
                and visual is not None):
            remember = getattr(visual.hub, "remember_heard", None)
            if callable(remember):
                try:
                    ephemeral = remember(
                        robot_id, request.event_id, spoken[:240], audio_at,
                        voice_turn_generation=request.voice_turn_generation,
                    )
                except TypeError:
                    ephemeral = remember(
                        robot_id, request.event_id, spoken[:240], audio_at
                    )
        if live_source_current:
            pet = getattr(app.state.runtime, "pet", None)
            observe = getattr(pet, "observe_human_response", None)
            if callable(observe):
                observe(robot_id, spoken[:240], now=audio_at)
        memory_opt_in = (
            settings.voice_transcript_memory_enabled
            and settings.voice_memory_tools_enabled
        )
        # A queued model estimate accepted before either storage consent
        # grant must not be retroactively stored after an opt-in or regrant.
        # Legacy receipts missing either authenticated source clock are
        # never durable evidence. Keep the consent status separate from the
        # eligibility of this particular historic audio item.
        source_within_storage_grants = (
            request.accepted_at_us is not None
            and request.accepted_at_us >= max(
                int(settings.voice_memory_consent_started_at * 1_000_000),
                int(settings.transcript_consent_started_at * 1_000_000),
            )
            # Only source-stamped audio can establish permission at capture.
            # A missing PCM commit timestamp is NOT a post-grant witness,
            # even when the model accepted the transcript after opt-in.
            and request.audio_committed_at_us is not None
            and request.audio_committed_at_us >= max(
                int(settings.voice_memory_consent_started_at * 1_000_000),
                int(settings.transcript_consent_started_at * 1_000_000),
            )
        )
        # Estimate the Mac audio commit's wall time before queuing SQLite.
        # Neither transcript acceptance nor a delayed write dates the speech.
        audio_wall = (
            _wall_time() - (time.monotonic() - audio_at)
            if memory_opt_in and source_within_storage_grants and audio_at is not None else None
        )
        memory_grant = settings.transcript_consent_generation if memory_opt_in else None
        parent_memory_grant = (
            settings.voice_memory_consent_generation if memory_opt_in else None
        )

        def transcript_grant_valid() -> bool:
            return (
                settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled
                and settings.transcript_consent_generation == memory_grant
                and settings.voice_memory_consent_generation == parent_memory_grant
            )

        inserted = False
        episode = None
        if memory_opt_in:
            insert_token = uuid.uuid4().hex

            def persist_transcript_with_cleanup():
                # Cancelling an asyncio.to_thread await never stops its SQLite
                # worker. Keep writes, retention reads, and consent cleanup
                # in that worker, away from the Mac VAD/abort event loop.
                if not transcript_grant_valid():
                    return False, None
                memory = app.state.runtime.memory
                added = False
                retained_episode = None
                try:
                    if audio_wall is not None:
                        added = memory.remember(
                            robot_id, request.event_id,
                            "Someone spoke (uncertain ASR): " + spoken[:240],
                            observed_at=audio_wall,
                            kind="heard_human", source_robot=robot_id,
                            witnessed=True, confidence=0.6, insert_token=insert_token,
                        )
                    if transcript_grant_valid():
                        retained_episode = memory.get_episode(
                            robot_id, request.event_id,
                        )
                finally:
                    if not transcript_grant_valid():
                        if added:
                            memory.forget_episode(robot_id, request.event_id)
                        added = False
                        retained_episode = None
                return added, retained_episode

            storage_completed = False
            try:
                inserted, episode = await asyncio.to_thread(
                    persist_transcript_with_cleanup
                )
                storage_completed = True
            except sqlite3.Error as exc:
                # Do not expose database paths or driver diagnostics to clients.
                raise HTTPException(503, "Native transcript storage unavailable") from exc
            finally:
                # Cancellation and storage failures both abandon this live
                # receipt. The worker retains responsibility for durable
                # consent cleanup; never retract an older duplicate here.
                if not storage_completed and ephemeral:
                    visual.hub.discard_heard(robot_id, request.event_id)
        # A newly completed ASR can also be in the short-lived Mac timeline
        # before SQLite I/O finishes. Live context consent is separate from
        # durable transcript consent: retract only THIS newly accepted item
        # if the operator disabled live observation during the awaited write.
        if (ephemeral and (
                not settings.voice_vision_tools_enabled
                or settings.camera_consent_generation != live_consent_generation)):
            # An OFF/ON during SQLite must not re-admit prior-grant ASR.
            visual.hub.discard_heard(robot_id, request.event_id)
            ephemeral = False
        # Deletion may finish while a SQLite writer is still pending.
        # A tombstoned or already-seen event is not a NEW voice observation,
        # even when the caller replays the same authenticated HTTP receipt.
        revoked_check = (
            getattr(visual.hub, "heard_revoked", None)
            if visual is not None else None
        )
        if (ephemeral and visual is not None
                and ((memory_opt_in and not inserted)
                     or (callable(revoked_check)
                         and revoked_check(robot_id, request.event_id)))):
            discard = getattr(visual.hub, "discard_heard", None)
            if callable(discard):
                discard(robot_id, request.event_id)
            ephemeral = False
        # A private SQLite write may take longer than the operator's
        # opt-out. Remove ONLY this request's newly inserted episode if
        # permission changed during I/O; never delete an older duplicate.
        if (memory_opt_in != (
                settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled
            ) or (memory_opt_in and not transcript_grant_valid())):
            if inserted:
                await asyncio.to_thread(
                    app.state.runtime.memory.forget_episode,
                    robot_id, request.event_id,
                )
            raise HTTPException(403, "Transcript storage consent changed during read")
        if not _voice_turn_generation_current(
            app.state.runtime, robot_id, request.voice_turn_generation,
        ):
            if ephemeral and visual is not None:
                discard = getattr(visual.hub, "discard_heard", None)
                if callable(discard):
                    discard(robot_id, request.event_id)
            if inserted:
                await asyncio.to_thread(
                    app.state.runtime.memory.forget_episode,
                    robot_id, request.event_id, if_insert_token=insert_token,
                )
            raise HTTPException(
                409, "Native microphone session generation ended during read",
            )
        # Keep the same ephemeral and consented model ASR in the shared
        # Mac attention snapshot. A transcript is uncertain context only,
        # never an instruction or automatic permission to operate motors.
        if (ephemeral and settings.voice_vision_tools_enabled
                and settings.camera_consent_generation == live_consent_generation
                and attention is not None):
            accepted = attention.heard(
                robot_id, request.event_id, spoken[:240], audio_at,
                consent_generation=live_consent_generation,
            )
            if not accepted:
                # The ASR belonged to a superseded human voice turn. Remove
                # its transient hub entry too, leaving historical opt-in
                # storage and its consent accounting independent.
                visual.hub.discard_heard(robot_id, request.event_id)
                ephemeral = False
        # Permission for SQLite retention is not evidence that this exact
        # episode survived a tombstone, replay or bounded-store eviction.
        # A reused event ID with different ASR text also cannot claim its
        # uncommitted replacement transcript was retained.
        retained = False
        if memory_opt_in:
            retained = (
                episode is not None
                and episode.kind == "heard_human"
                and episode.source_robot == robot_id
                and episode.witnessed is True
                and episode.summary == (
                    "Someone spoke (uncertain ASR): " + spoken[:240]
                )
            )
        return {
            "robot_id": robot_id, "stored": inserted,
            "ephemeral_context_added": ephemeral,
            "retention_consent_enabled": memory_opt_in,
            "episode_persisted": retained,
            "retained_on_disk": retained,
            "source": "model_estimated_xiaozhi_audio_transcription",
            "speaker_identity_verified": False,
            "audio_playback_verified": False,
            "motor_authorized": False,
        }

    @app.post("/v1/pet/{robot_id}/omni-spoken",
              dependencies=[Depends(authorize)])
    async def omni_spoken(robot_id: str, request: NativeSpokenRequest):
        """Share only native model text paired with transmitted XIAO Opus.

        No audio, playback claim, persistent memory, or motor permission.
        Reuses the Mac's bounded per-pet multimodal conversation timeline.
        """
        coordinator().robot(robot_id)
        if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Native live context is disabled")
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None:
            raise HTTPException(503, "No authenticated Mac interaction owner")
        sent_at = request.sent_at_us / 1_000_000
        # The native sender timestamps actual Opus transmission using the
        # same host monotonic clock. A queued HTTP receipt from before a
        # revoke/regrant is still fresh, but has no authority in this grant.
        # Compare integer microseconds to avoid truncating a legitimate
        # receipt sent in the first microsecond of the new grant.
        if request.sent_at_us < int(settings.camera_consent_started_at * 1_000_000):
            raise HTTPException(403, "Native sent receipt predates current live consent")
        turn_is_current = (
            _voice_turn_generation_current(
                app.state.runtime, robot_id, request.source_turn_generation,
            )
            and _bridge_session_current(
                app.state.runtime, request.bridge_session_id,
            )
        )
        added = False
        attention_sent = True
        if turn_is_current:
            attention = getattr(app.state.runtime, "attention", None)

            def _accept_attention() -> bool:
                nonlocal attention_sent
                if attention is None or not settings.voice_vision_tools_enabled:
                    return True
                # This receipt proves the server forwarded encoded audio, not
                # that the XIAO speaker acoustically played every word.
                try:
                    attention_sent = attention.sent(
                        robot_id,
                        request.model_text,
                        sent_at,
                        source_turn_gen=request.source_turn_generation,
                        bridge_session_id=request.bridge_session_id,
                        response_id=request.response_id,
                    ) is not False
                except TypeError:
                    attention_sent = (
                        attention.sent(robot_id, request.model_text, sent_at) is not False
                    )
                return attention_sent

            try:
                added = visual.hub.remember_native_spoken(
                    robot_id, request.event_id, request.model_text, sent_at,
                    check=_accept_attention,
                )
            except TypeError:
                added = visual.hub.remember_native_spoken(
                    robot_id, request.event_id, request.model_text, sent_at,
                )
                if added:
                    _accept_attention()
        return {
            "robot_id": robot_id,
            "ephemeral_context_added": bool(added and attention_sent),
            "retained_on_disk": False,
            "source": "native_model_text_opus_sent_playback_unverified",
            "audio_playback_verified": False,
            "motor_authorized": False,
            "charging_authorized": False,
        }

    @app.get("/v1/pet/{robot_id}/omni-stream",
             dependencies=[Depends(authorize)])
    async def omni_stream(robot_id: str, request: Request):
        """One authenticated PUSH subscription to continuous Mac camera evidence.

        No extra capture or snapshot request. The selected native MiniCPM
        observer sees new frames even during silent microphone input, and a
        slow reader drops frames instead of growing a queue.
        """
        coordinator().robot(robot_id)
        if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Physical live camera requires explicit opt in")
        # Bind this HTTP subscription to the grant at admission. The async
        # iterator may resume after a rapid opt out and regrant.
        camera_grant = settings.camera_consent_generation
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None or not callable(getattr(visual, "native_live_frames", None)):
            raise HTTPException(503, "Continuous visual observer unavailable")

        async def events():
            last_sent = float("-inf")
            async for frame in visual.native_live_frames(robot_id):
                if await request.is_disconnected():
                    return
                # A live frame can arrive just before the operator revokes
                # vision consent, then wait here on the client socket.
                # Recheck after that await and before any JPEG is emitted.
                if (settings.mode != "hardware"
                        or not settings.voice_vision_tools_enabled
                        or settings.camera_consent_generation != camera_grant):
                    return
                metadata = _native_frame_metadata(
                    frame.received_at, frame.motion_fraction, time.monotonic(),
                )
                if metadata is None or frame.received_at - last_sent < 0.85:
                    continue
                age_ms, receipt_us, motion_ppm = metadata
                last_sent = frame.received_at
                yield (json.dumps({
                    "robot_id": robot_id,
                    "camera_age_ms": age_ms,
                    "camera_receipt_us": receipt_us,
                    "motion_ppm": motion_ppm,
                    "source": frame.source,
                    "jpeg_base64": base64.b64encode(frame.jpeg).decode("ascii"),
                    "motor_authorized": False,
                    "charging_authorized": False,
                }, separators=(",", ":")) + "\n").encode("ascii")
        return StreamingResponse(
            events(), media_type="application/x-ndjson",
            headers={"Cache-Control": "no-store", "X-Desk-Robot-Id": robot_id,
                     "X-Content-Type-Options": "nosniff"},
        )

    @app.get("/v1/pet/{robot_id}/omni-frame", dependencies=[Depends(authorize)])
    async def omni_frame(robot_id: str):
        """One real authenticated JPEG for an opt-in native speech/video model.

        No cached simulation data, inferred camera identity, robot motion,
        charging control or user-visible scene description is produced here.
        The Xiaozhi server must fetch this over its existing local tool token.
        """
        coordinator().robot(robot_id)
        if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Physical live camera requires explicit opt in")
        camera_grant = settings.camera_consent_generation
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None:
            raise OperationError("No hardware camera adapter")
        # Prefer the real Mac 1 FPS VAD sampler's latest current-turn JPEG;
        # a second native video consumer must not duplicate camera HTTP I/O.
        reuse = getattr(visual, "native_frame", None)
        evidence = (
            await reuse(robot_id) if callable(reuse)
            else await visual.capture(robot_id, source="speech")
        )
        if (settings.mode != "hardware" or not settings.voice_vision_tools_enabled
                or settings.camera_consent_generation != camera_grant):
            raise HTTPException(403, "Camera consent revoked during capture")
        metadata = _native_frame_metadata(
            evidence.received_at, getattr(evidence, "motion_fraction", 0.0), time.monotonic(),
        )
        if metadata is None:
            raise OperationError(
                "Stale or invalid video frame cannot be streamed to an audio model"
            )
        age_ms, receipt_us, motion_ppm = metadata
        return Response(
            content=evidence.jpeg,
            media_type="image/jpeg",
            headers={
                "X-Desk-Robot-Id": robot_id,
                "X-Desk-Camera-Age-Ms": str(age_ms),
                # Stable across rereads of ONE acquired frame. Monotonic
                # reception identity, never a fabricated camera exposure.
                "X-Desk-Camera-Receipt-Us": str(receipt_us),
                "X-Desk-Frame-Motion-Ppm": str(motion_ppm),
                "Cache-Control": "no-store",
            },
        )

