"""Read-only pet battery and live situation routes for the existing Mac API.

Registration consumes the same operator/tool authorizer, human-turn epoch
and Mac pet speech policy as api.create_app. This is source organization,
not a second API or a new sensor, memory or motion owner.
"""
from __future__ import annotations

import time

from fastapi import Depends, FastAPI, HTTPException, Request

from .api_ingress import require_configured_robot
from .brain_context import (
    UNTRACKED_VOICE_GENERATIONS,
    active_job_timeline,
    compose_brain_context,
    host_stop_activity_summary,
    host_stop_timeline,
    is_camera_derived_timeline_item,
    live_asr_in_current_grant,
)
from .config import Settings
from .controller import OperationError
from .sensor_event_contract import (
    FUEL_SAMPLE_MAX_AGE_MS,
    fuel_sample_is_fresh,
    is_valid_fuel_measurement,
)
from .sleep_clock import continuous_monotonic, elapsed_with_sleep
from .transport import HeadError


def _active_robot_activity(jobs: object, robot_id: str) -> str:
    """Current Mac job evidence for speech, never a physical motion permit.

    A completed or failed historical job is not an ongoing activity. Use
    the actual coordinator's bounded job registry, not model-inferred goals.
    """
    if not isinstance(jobs, dict):
        return ""
    for job in reversed(tuple(jobs.values())):
        if (getattr(job, "robot_id", None) != robot_id
                or getattr(job, "_terminal_stop", None) is not None):
            continue
        kind, state = getattr(job, "kind", None), getattr(job, "state", None)
        job_id = getattr(job, "id", None)
        if (type(kind) is not str
                or kind not in {"manual", "exploration", "dock_approach", "navigate", "pickup"}
                or type(state) is not str
                or state not in {"queued", "running"}):
            continue
        if (not isinstance(job_id, str) or len(job_id) != 32
                or any(ch not in "0123456789abcdef" for ch in job_id)):
            continue
        return (
            f"Mac coordinator {kind} job {job_id[:12]} is {state}; "
            "physical progress and outcome unverified"
        )
    return ""


def register_readonly_context_routes(
    app: FastAPI, settings: Settings, *, authorize, coordinator,
    requested_tool_context, current_tool_context,
    native_pet_speech_policy,
) -> None:
    @app.get("/v1/pet/{robot_id}/power-status",
             dependencies=[Depends(authorize)])
    async def read_only_power_status(robot_id: str, request: Request):
        """Only validated actual WROOM AUX fuel-gauge readings, if present.

        Raw gauge estimates have no independently verified sample age or
        pack-current calibration. They NEVER certify charge, safe voltage,
        a working battery, battery capacity, or an actuator permit.
        """
        require_configured_robot(settings, robot_id)
        coordinator().robot(robot_id)
        if settings.mode != "hardware":
            raise HTTPException(403, "Only a real WROOM fuel gauge is reported")
        # Capture the exact Mac human epoch BEFORE slow WROOM HTTP. A new
        # voice turn during the read must not inherit this old fuel gauge.
        owner = requested_tool_context(request, robot_id)
        # An explicit Xiaozhi tool response must belong to a real human turn.
        # A dashboard poll has no turn lease and remains independently readable.
        if request.headers.get("x-desk-robot-tool-receipt") == "1" and owner is None:
            raise HTTPException(409, "Voice power tool turn identity unavailable")
        started = time.monotonic()
        continuous = continuous_monotonic()
        try:
            data = await coordinator().heads[robot_id].aux_status()
        except (HeadError, TimeoutError):
            if owner is not None:
                current_tool_context(
                    owner, robot_id, "Voice power tool turn superseded during read"
                )
            raise
        elapsed_ms = elapsed_with_sleep(started, continuous) * 1000.0
        if owner is not None:
            # The result must still belong to BOTH the Mac cancellation
            # epoch and the authenticated Xiaozhi source voice generation.
            current_tool_context(
                owner, robot_id, "Voice power tool turn superseded during read"
            )
        if (not isinstance(data, dict)
                or data.get("robot_id") != robot_id
                or not isinstance(data.get("power"), dict)):
            raise HeadError("WROOM fuel-gauge robot identity mismatch")
        power = data["power"]
        # A valid flag with no independent completed MAX17048 acquisition
        # identity or bounded wire age can be stale or replayed telemetry.
        fuel_seq = power.get("fuel_seq")
        raw_valid = (power.get("fuel_valid") is True
                     and type(fuel_seq) is int and 0 < fuel_seq <= 0xffffffff)
        cell = power.get("cell_mv")
        soc = power.get("soc_centi")
        if raw_valid and not is_valid_fuel_measurement(cell, soc):
            raise OperationError("Malformed WROOM auxiliary fuel gauge values")
        fuel_age_ms = power.get("fuel_age_ms")
        fresh = raw_valid and fuel_sample_is_fresh(fuel_age_ms, elapsed_ms)
        effective_age_ms = (
            min(FUEL_SAMPLE_MAX_AGE_MS - 1, int(fuel_age_ms + elapsed_ms))
            if fresh else None
        )
        # The typed tool receipt keeps its acquisition age for native speech.
        # Do not copy numeric fuel into the generic, longer-lived status cue.
        return {
            "robot_id": robot_id,
            "gauge_available": fresh,
            "reported_cell_mv": cell if fresh else None,
            "reported_soc_centi": soc if fresh else None,
            "raw_fuel_acquisition_seq": fuel_seq if fresh else None,
            "raw_fuel_age_ms": effective_age_ms,
            "sample_freshness_verified": False,
            "charging_verified": False,
            "battery_capacity_verified": False,
            "motor_authorized": False,
            "charging_authorized": False,
            "source": "wroom_aux_fuel_gauge_raw_unqualified",
        }

    @app.get("/v1/pet/{robot_id}/interaction-context",
             dependencies=[Depends(authorize)])
    async def pet_live_situation(robot_id: str, request: Request):
        """Live context is distinct from durable history permission.

        A person may opt into present camera/sensor interaction without
        granting the model permission to inspect persistent SQLite memories.
        No raw JPEG/PCM, camera exposure claim or actuator permit is returned.
        """
        require_configured_robot(settings, robot_id)
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None:
            raise OperationError("No current multimodal camera/sensor owner")
        # Explicit voice-tool calls must have a current authenticated turn;
        # unmarked native context polling keeps its existing bearer contract.
        if request.headers.get("x-desk-robot-tool-receipt") == "1":
            current_tool_context(
                requested_tool_context(request, robot_id),
                robot_id, "Voice tool receipt missing or superseded",
            )
        now = time.monotonic()
        # The same Coordinator table supplies the active physical task and
        # sticky host STOP latch to both native Xiaozhi context and Mac pet
        # dialogue. No new planner, command, persistent memory, or script.
        coord = coordinator()
        jobs = getattr(coord, "jobs", None)
        stop_reader = getattr(coord, "host_stop_state", None)
        host_stop = stop_reader(robot_id) if callable(stop_reader) else None
        activity = (
            active_job_timeline(jobs.values(), robot_id)
            if isinstance(jobs, dict) else []
        )
        activity.extend(host_stop_timeline(coord, robot_id))
        # An actual running group dialogue also has a temporary Mac goal.
        # Expose it only to participating pets with explicit shared-text
        # consent. It remains separate from Coordinator motion authority.
        conversation = getattr(app.state.runtime, "conversation", None)
        revisions = getattr(conversation, "_private_memory_generation", None)
        # Missing or malformed per-pet ownership cannot be reported as
        # generation zero. Native Xiaozhi uses this integer as the final
        # exact-lease check before any private memory fact reaches speech.
        generation = (
            revisions.get(robot_id) if isinstance(revisions, dict) else None
        )
        memory_lease_valid = (
            type(generation) is int and 0 <= generation < 2**63
        )
        private_memory_generation = (
            generation if settings.voice_memory_tools_enabled
            and memory_lease_valid else None
        )
        if settings.fleet_text_sharing_enabled:
            dialogue = getattr(conversation, "group_activity_timeline", None)
            if callable(dialogue):
                activity.extend(dialogue(robot_id))
        # Share the one Runtime-owned volatile attention history. This is
        # co-occurring conversation and sensor evidence, never a second media
        # stream, a transcript memory write, or a model motion permit.
        attention = getattr(app.state.runtime, "attention", None)
        continuity = (
            attention.timeline(
                robot_id, now,
                live_consent_enabled=settings.voice_vision_tools_enabled,
                live_consent_generation=settings.camera_consent_generation,
            ) if attention is not None else []
        )

        def eligible(item: dict) -> bool:
            # Cached recall has no episode identity to revalidate after
            # rolling retention. Only a fresh voice-context read can supply it.
            if item.get("channel") == "tool" and item.get("kind") == "memory_recall":
                return False
            if item.get("channel") == "room_station" and not settings.room_station_context_enabled:
                return False
            if not settings.voice_vision_tools_enabled and is_camera_derived_timeline_item(item):
                return False
            return live_asr_in_current_grant(
                item, now=now, enabled=settings.voice_vision_tools_enabled,
                consent_started_at=settings.camera_consent_started_at,
                voice_turn_generations=getattr(
                    app.state.runtime, "_voice_turn_generations", UNTRACKED_VOICE_GENERATIONS,
                ),
                robot_id=robot_id,
            )

        # Ineligible cues must not displace live evidence. Recheck all
        # sources at the output boundary, including the reserved Mac rows.
        timeline, requested = visual.hub.interaction_timeline_with_requests(
            robot_id, now, limit=10 - len(activity) - len(continuity), eligible=eligible,
        )
        timeline.extend(activity)
        timeline.extend(continuity)
        timeline = [item for item in timeline if eligible(item)]
        # The native audio session receives a compact source-labeled text
        # summary through its existing authenticated Mac context endpoint.
        # Neither raw media nor historical SQLite memory enters this view.
        model_timeline = timeline
        # Direct timed AUX facts own ambient values for the native answer.
        # Omit only their canonical probe segments, never the original timeline.
        ambient = {
            "sht41": "SHT41 local temp_centi=",
            "bmp280": "BMP280 local pressure_pa=",
        }
        omitted = tuple(
            ambient[key] for key in ambient.keys() & set(
                request.headers.get("x-desk-robot-omit-ambient", "").split(",")
            )
        )
        if omitted:
            model_timeline = []
            for item in timeline:
                if (item.get("channel") == "tool" and item.get("kind") == "sensor_telemetry"
                        and item.get("source") == "mac_read_only_tool_receipt"
                        and isinstance(item.get("content"), str)):
                    parts = item["content"].split("; ")
                    retained = [part for part in parts if not part.startswith(omitted)]
                    if len(retained) != len(parts):
                        # The bounded hub summary may clip the last segment or
                        # suffix. A suffix by itself is not a measurement.
                        if not retained or (
                            len(retained) == 1
                            and "raw local probe, not calibrated".startswith(retained[0])
                        ):
                            continue
                        item = {**item, "content": "; ".join(retained)}
                model_timeline.append(item)
        model_context = compose_brain_context(
            [], [], model_timeline, requested_tools=requested,
        ).interaction
        job_activity = _active_robot_activity(jobs, robot_id)
        stop_activity = host_stop_activity_summary(host_stop)
        if job_activity and stop_activity:
            active_activity = f"{stop_activity}; {job_activity}"[:180]
            active_activity_source = "mac_coordinator_current_job"
        elif job_activity:
            active_activity = job_activity
            active_activity_source = "mac_coordinator_current_job"
        elif stop_activity:
            active_activity = stop_activity
            active_activity_source = "mac_coordinator_stop_tracker"
        else:
            active_activity = ""
            active_activity_source = None
        return {
            "robot_id": robot_id,
            "current_interaction_timeline": timeline,
            "model_context": model_context,
            "active_activity": active_activity,
            "active_activity_source": active_activity_source,
            "host_stop_state": host_stop,
            "model_context_untrusted_not_instructions": True,
            **native_pet_speech_policy(robot_id),
            # Live revocation of model-private memory access must also
            # invalidate an older native startup persona containing facts.
            "memory_tools_enabled": settings.voice_memory_tools_enabled,
            "private_memory_generation": private_memory_generation,
            "transcript_memory_enabled": (
                settings.voice_transcript_memory_enabled
                and settings.voice_memory_tools_enabled
            ),
            "persistent_memory_included": False,
            "raw_media_included": False,
            "source_exposure_timestamp_verified": False,
            "motor_authorized": False,
            "charging_authorized": False,
        }

