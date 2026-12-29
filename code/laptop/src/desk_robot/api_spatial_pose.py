"""Operator-only read-only diagnostics for the versioned body pose stream.

A body pose is local odometry evidence, not an anchored map or a grant to move.
The configured Head/PoseFence own source validation.
"""

from __future__ import annotations

import asyncio
import math
import sqlite3
import time
from typing import Annotated

import httpx
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .api_memory_routes import _require_no_pending_memory_mutation
from .operations import OperationError, bounded_head_reply
from .spatial_pose import PoseFence, PoseReceipt
from .transport import HeadError, PoseUnsupported
from .virtual_desk import VirtualDeskHead

# SpatialGrid admits at most 64 cells per axis. Reject coercions before
# submitting or deferring any job; the planner still checks the actual grid.
GridCoordinate = Annotated[int, Field(strict=True, ge=0, le=63)]
GridHeading = Annotated[int, Field(strict=True, ge=0, le=3)]


class NavigateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    label: str | None = Field(default=None, min_length=1, max_length=64)
    goal: tuple[GridCoordinate, GridCoordinate] | None = None
    goal_heading: GridHeading | None = None
    start: tuple[GridCoordinate, GridCoordinate] | None = None
    heading: GridHeading | None = None

    @model_validator(mode="after")
    def require_target(self):
        if self.label is None and self.goal is None:
            raise ValueError("Navigation requires a label or goal")
        return self


def _mac_age_ms(now: float, observed_at: float | None) -> float | None:
    """Elapsed Mac time only; missing or inconsistent clock evidence stays unknown."""
    if type(observed_at) not in (int, float) or not 0 <= observed_at <= now:
        return None
    age_ms = (now - observed_at) * 1000
    return age_ms if math.isfinite(age_ms) else None


def register_spatial_pose_route(
    app: FastAPI,
    *,
    operator,
    coordinator,
    authorize=None,
    settings=None,
    spatial=None,
    motion_ready=None,
) -> None:
    read_dep = authorize if authorize is not None else operator
    pose_reads: dict[str, asyncio.Future] = {}

    @app.get("/v1/robots/{robot_id}/pose", dependencies=[Depends(operator)])
    async def read_body_pose(robot_id: str):
        """Inspect one real head receipt without enabling a robot or navigation."""
        owner = coordinator()
        owner.robot(robot_id)
        head = owner.heads.get(robot_id)
        if head is None:
            raise HTTPException(503, "Pose head unavailable")
        reader = getattr(head, "pose_status", None)
        if not callable(reader):
            raise HTTPException(501, "Pose unsupported by configured head")
        if robot_id in pose_reads:
            raise HTTPException(503, "Pose diagnostic already in progress")
        virtual_source = (
            (head.world.world_epoch, head.world.lifted_off_desk)
            if isinstance(head, VirtualDeskHead) else None
        )

        try:
            # A cancelled adapter may still hold the shared status lock.
            pending = asyncio.ensure_future(reader())
            pose_reads[robot_id] = pending
            pending.add_done_callback(lambda _: pose_reads.pop(robot_id))
            receipt = await bounded_head_reply(
                pending, seconds=1.0, timeout_message="Pose diagnostic timed out",
            )
        except PoseUnsupported as exc:
            raise HTTPException(501, "Pose unsupported by head/body firmware") from exc
        except HeadError as exc:
            # Old Sense/WROOM versions have no pose command. Preserve that
            # compatibility outcome instead of making up an origin.
            cause = exc.__cause__
            if (isinstance(cause, httpx.HTTPStatusError)
                    and cause.response.status_code in (404, 501)):
                raise HTTPException(501, "Pose unsupported by head/body firmware") from exc
            raise

        if coordinator().heads.get(robot_id) is not head:
            raise HTTPException(409, "Pose head changed during read")
        if type(receipt) is not PoseReceipt or receipt.robot_id != robot_id:
            raise HeadError("Pose receipt robot identity mismatch")
        if isinstance(head, VirtualDeskHead) and virtual_source != (
            head.world.world_epoch, head.world.lifted_off_desk,
        ):
            # An old waiter may not retire a newer, already admitted pose.
            if head.pose_fence.last is receipt:
                head.pose_fence.invalidate("virtual_origin_changed")
            raise HTTPException(409, "Virtual pose origin changed during read")
        fence = getattr(head, "pose_fence", None)
        now = time.monotonic()
        current = fence.current(now) if isinstance(fence, PoseFence) else None
        blocked_reason = (
            fence.blocked_reason if isinstance(fence, PoseFence) else "no_pose_fence"
        )
        if current is not None and current is not receipt:
            blocked_reason = "receipt_not_current"

        return {
            "robot_id": robot_id,
            "schema_version": 1,
            # Availability describes the diagnostic reply, not usable odometry.
            "available": True,
            "mac_receipt_age_ms": _mac_age_ms(now, receipt.received_at),
            "mac_request_age_ms": _mac_age_ms(now, receipt.request_started_at),
            # The body clock has no verified synchronization to the Mac clock.
            "source_age_ms": None,
            "pose": {
                "body_boot": receipt.body_boot,
                "origin": receipt.origin,
                "seq": receipt.seq,
                "sample_us": receipt.sample_us,
                "x_mm": receipt.x_mm,
                "y_mm": receipt.y_mm,
                "yaw_mrad": receipt.yaw_mrad,
                "quality": receipt.quality,
                "v": receipt.v,
                "heading_quality": receipt.heading_quality,
                "xy_quality": receipt.xy_quality,
                "head_boot": receipt.head_boot,
            },
            "local_odometry_continuous": current is receipt,
            "blocked_reason": blocked_reason,
            "needs_reanchor": True,
            "map_anchored": False,
            "navigation_authorized": False,
            "motor_authorized": False,
            "charging_authorized": False,
            "physical_acceptance_pass": False,
        }

    def _spatial_owner():
        owner = spatial() if callable(spatial) else None
        if owner is None:
            owner = getattr(getattr(app.state, "runtime", None), "spatial", None)
        if owner is None:
            raise HTTPException(503, "Spatial runtime unavailable")
        return owner

    @app.get("/v1/robots/{robot_id}/spatial/grid", dependencies=[Depends(read_dep)])
    async def read_spatial_grid(robot_id: str):
        """Read-only occupancy summary for one robot; never grants motion."""
        coordinator().robot(robot_id)
        return _spatial_owner().grid_summary(robot_id)

    @app.get("/v1/robots/{robot_id}/spatial/memory", dependencies=[Depends(read_dep)])
    async def read_spatial_memory(
        robot_id: str,
        object_key: str = Query(min_length=1, max_length=64),
    ):
        """Read-only object spatial recall respecting private memory consent."""
        coordinator().robot(robot_id)
        if settings is not None and settings.mode == "hardware" and (
            not settings.voice_memory_tools_enabled
        ):
            raise HTTPException(403, "Spatial object memory recall requires memory consent")
        owner = _spatial_owner()
        runtime = getattr(app.state, "runtime", None)
        conversation = getattr(runtime, "conversation", None)
        revisions = getattr(conversation, "_private_memory_generation", None)
        revision = revisions.get(robot_id) if isinstance(revisions, dict) else None
        if type(revision) is not int or not 0 <= revision < 2**63:
            raise HTTPException(409, "Private memory revision unavailable")
        state = owner.state(robot_id)
        origin = (state.epoch, state.body_boot, state.origin_id)
        mode = getattr(settings, "mode", None)
        grant = getattr(settings, "voice_memory_consent_generation", None)
        if getattr(runtime, "_closed", False):
            raise HTTPException(503, "Spatial memory unavailable")
        _require_no_pending_memory_mutation(app, robot_id)
        try:
            result = await conversation._run_tracked_memory_read(
                owner.recall_memory, robot_id, object_key,
            )
        except ValueError as exc:
            raise HTTPException(400, "Invalid spatial memory query") from exc
        except (sqlite3.Error, OSError) as exc:
            raise HTTPException(503, "Spatial memory unavailable") from exc
        if getattr(runtime, "_closed", False):
            raise HTTPException(503, "Spatial memory unavailable")
        if (getattr(settings, "mode", None) != mode
                or getattr(settings, "voice_memory_consent_generation", None) != grant
                or (mode == "hardware" and not settings.voice_memory_tools_enabled)):
            raise HTTPException(403, "Spatial memory consent changed during read")
        current_runtime = getattr(app.state, "runtime", None)
        current_conversation = getattr(current_runtime, "conversation", None)
        current_revisions = getattr(current_conversation, "_private_memory_generation", None)
        if (current_runtime is not runtime or current_conversation is not conversation
                or not isinstance(current_revisions, dict)
                or type(current_revisions.get(robot_id)) is not int
                or current_revisions[robot_id] != revision):
            raise HTTPException(409, "Private memory changed during read")
        if (_spatial_owner() is not owner or owner.state(robot_id) is not state
                or (state.epoch, state.body_boot, state.origin_id) != origin):
            raise HTTPException(409, "Spatial origin changed during read")
        if (not isinstance(result, dict) or result.get("robot_id") != robot_id
                or result.get("object_key") != object_key):
            raise HTTPException(503, "Spatial memory identity mismatch")
        _require_no_pending_memory_mutation(app, robot_id)
        return result

    @app.post("/v1/robots/{robot_id}/navigate",
              dependencies=[Depends(operator)], status_code=202)
    async def navigate_robot(
        robot_id: str,
        request: NavigateRequest,
        http_request: Request,
        defer_on_voice: bool = False,
    ):
        """Start bounded qualified spatial navigation or object re-observation."""
        if motion_ready is not None:
            await motion_ready(http_request)
        coord = coordinator()
        robot = coord.robot(robot_id)

        def submit():
            return coord.navigate(
                robot_id,
                label=request.label,
                goal=request.goal,
                goal_heading=request.goal_heading,
                start=request.start,
                heading=request.heading,
            )

        if defer_on_voice and coord.voice_blocks_motion() is not None:
            if settings is not None and settings.mode == "hardware" and request.label is not None:
                expected_grant = settings.camera_consent_generation
                memory_grant = settings.voice_memory_consent_generation
                if (not settings.voice_vision_tools_enabled
                        or settings.camera_consent_generation != expected_grant):
                    raise OperationError("Hardware motion requires camera consent")
                if (not settings.voice_memory_tools_enabled
                        or settings.voice_memory_consent_generation != memory_grant):
                    raise OperationError("Object navigation requires private memory consent")

                def consent_check() -> bool:
                    return (
                        settings.voice_vision_tools_enabled
                        and settings.camera_consent_generation == expected_grant
                        and settings.voice_memory_tools_enabled
                        and settings.voice_memory_consent_generation == memory_grant
                        and robot.motion_enabled
                    )
            else:
                def consent_check() -> bool:
                    return robot.motion_enabled
            deferred = coord.defer_motion(
                robot_id,
                "navigate",
                submit_fn=submit,
                consent_check=consent_check,
            )
            return {
                "id": deferred.id,
                "robot_id": robot_id,
                "kind": "navigate",
                "state": "deferred_for_voice",
                "status_url": f"/v1/robots/{robot_id}/deferred/{deferred.id}",
                "physical_action_verified": False,
            }
        return submit().data()
