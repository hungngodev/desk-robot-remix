"""Runtime owner for spatial memory, occupancy grid, search, and routes.

Connects per-robot PoseFence, SpatialGrid, SpatialMemory, resolve_object_target,
propose_object_search, detect_object_frame, and plan_route behind fail-closed
safety defaults. Never grants motor or charging rights directly.
"""

from __future__ import annotations

import asyncio
import math
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Callable

from .config import Settings
from .memory import MemoryStore
from .object_detector import DetectorFrame, DetectorReceipt, detect_object_frame
from .object_search import ObjectSearchResult, SearchViewpoint, propose_object_search
from .object_targets import (
    ObjectEvidence,
    ObjectOwner,
    ObjectQuery,
    ObjectTarget,
    resolve_object_target,
)
from .route_planner import GridSnapshot, RouteRequest, RouteResult, SafetyEnvelope, plan_route
from .sensor_event_contract import is_finite_number
from .sleep_clock import continuous_monotonic
from .spatial_bracket import StationaryBracket, validate_stationary_bracket
from .spatial_capture import bracket_matches_frame, bracket_matches_sighting
from .spatial_frames import FrameError, PlanarTransform, odom_base_transform, wrap_yaw_rad
from .spatial_grid import CELL_MM, GridEvidenceError, RangeCellBatch, SpatialGrid
from .spatial_memory import SpatialEvidence, SpatialMemory, SpatialSighting
from .spatial_pose import PoseError, PoseFence, PoseReceipt
from .spatial_projection import FloorProjectionCalibration, ProjectedFloorPoint
from .vision import Vision

if TYPE_CHECKING:
    from .virtual_spatial import VirtualSurvey

DEFAULT_MAX_TARGET_SEARCH_ATTEMPTS = 3
DEFAULT_TARGET_SEARCH_COOLDOWN_US = 30_000_000


@dataclass
class RobotSpatialState:
    robot_id: str
    pose_fence: PoseFence
    grid: SpatialGrid | None = None
    last_navigation_pose: PoseReceipt | None = None
    map_to_odom: PlanarTransform | None = None
    epoch: int = 1
    body_boot: int = 0
    origin_id: str = "unanchored"
    anchor_id: str = "unanchored"
    calibration_id: str = "uncalibrated"
    camera_boot: int = 0
    envelope: SafetyEnvelope | None = None
    viewpoints: list[SearchViewpoint] = field(default_factory=list)
    observations: list[ObjectEvidence] = field(default_factory=list)
    search_attempts: dict[str, tuple[int, int]] = field(default_factory=dict)
    inspected_viewpoints: dict[tuple[str, str, str], set[tuple[tuple[int, int], int]]] = field(
        default_factory=dict,
    )
    anchored_cliff_borders: dict[tuple[str, str, int, int], set[tuple[int, int]]] = field(
        default_factory=dict,
    )
    floor_projection: FloorProjectionCalibration | None = None
    invalidated_reason: str | None = "unanchored"
    sleep_offset_s: float | None = None
    transport_generation: int | None = None
    virtual_survey: VirtualSurvey | None = None
    surveying: bool = False
    virtual_source_current: Callable[[], bool] | None = None


def _sync_anchored_cliff_borders(state: RobotSpatialState, grid: SpatialGrid) -> None:
    """Sync anchored cliff border updates and deletions (empty sets) to runtime archive."""
    for key, cells in grid._anchored_cliff_borders.items():
        if cells:
            state.anchored_cliff_borders[key] = set(cells)
        else:
            state.anchored_cliff_borders.pop(key, None)


def _sighting_receipt_key(evidence: ObjectEvidence) -> tuple:
    return (
        evidence.source,
        evidence.label.strip().lower(),
        evidence.origin_id,
        evidence.epoch,
        evidence.anchor_id,
        evidence.calibration_id,
        evidence.camera_boot,
        evidence.camera_grant,
        evidence.frame_seq,
        evidence.receipt_us,
        evidence.floor_mm,
    )


def _viewpoints_for_request(
    state: RobotSpatialState, *, session_id: str, turn_id: str, target_key: str,
) -> tuple[SearchViewpoint, ...]:
    inspected = state.inspected_viewpoints.get((session_id, turn_id, target_key))
    if not inspected:
        return tuple(state.viewpoints)
    return tuple(
        replace(vp, inspected_in_request=True)
        if (vp.cell, vp.heading) in inspected
        else vp
        for vp in state.viewpoints
    )


def _compute_navigation_plan(
    *,
    snapshot: GridSnapshot,
    envelope: SafetyEnvelope,
    observations: tuple[ObjectEvidence, ...],
    viewpoints: tuple[SearchViewpoint, ...],
    owner: ObjectOwner | None,
    query: ObjectQuery | None,
    robot_id: str,
    origin_id: str,
    epoch: int,
    anchor_id: str,
    session_id: str,
    turn_id: str,
    start: tuple[int, int],
    heading: int,
    goal: tuple[int, int] | None,
    goal_heading: int | None,
    current_us: int,
    now_continuous_us: int | None = None,
    horizon_us: int,
    clock_us: Callable[[], int],
    request_current: Callable[[], bool],
    hardware_mode: bool,
    search_budget_reject: str | None,
) -> tuple[RouteResult, ObjectTarget | None, ObjectSearchResult | None, tuple[bool, bool]]:
    """Compute a bounded read-only route/search proposal from immutable inputs."""
    target_res: ObjectTarget | None = None
    search_res: ObjectSearchResult | None = None
    chosen_goal = goal
    clear_attempts = False
    record_attempt = False

    if query is not None and owner is not None:
        target_res = resolve_object_target(
            query, owner, observations,
            now_us=current_us, now_continuous_us=now_continuous_us,
        )
        if chosen_goal is None:
            if (
                target_res.status == "current_sighting"
                and target_res.confirmed_floor_mm is not None
            ):
                clear_attempts = True
                cx, cy = target_res.confirmed_floor_mm
                chosen_goal = (cx // CELL_MM, cy // CELL_MM)
            elif viewpoints:
                if search_budget_reject is not None:
                    return (
                        RouteResult("rejected", search_budget_reject),
                        target_res,
                        None,
                        (clear_attempts, False),
                    )
                route_deadline_us = min(current_us + horizon_us, query.deadline_us)
                route_req = RouteRequest(
                    robot_id=robot_id,
                    origin_id=origin_id,
                    epoch=epoch,
                    anchor_id=anchor_id,
                    session_id=session_id,
                    turn_id=turn_id,
                    start=start,
                    heading=heading,
                    goal=start,
                    deadline_us=route_deadline_us,
                    goal_heading=goal_heading,
                )
                search_res = propose_object_search(
                    snapshot,
                    route_req,
                    envelope,
                    query,
                    owner,
                    target_res,
                    viewpoints,
                    now_us=current_us,
                    clock_us=clock_us,
                    request_is_current=request_current,
                )
                if search_res.status == "viewpoint_proposal" and search_res.route is not None:
                    record_attempt = True
                    return search_res.route, target_res, search_res, (clear_attempts, True)
                return (
                    RouteResult("rejected", search_res.reason),
                    target_res,
                    search_res,
                    (clear_attempts, False),
                )
            else:
                return (
                    RouteResult("rejected", target_res.reason),
                    target_res,
                    None,
                    (clear_attempts, False),
                )

    if chosen_goal is None:
        return (
            RouteResult("rejected", "missing_goal_or_target"),
            target_res,
            search_res,
            (clear_attempts, record_attempt),
        )

    route_deadline_us = (
        min(current_us + horizon_us, query.deadline_us)
        if query is not None else current_us + horizon_us
    )
    route_req = RouteRequest(
        robot_id=robot_id,
        origin_id=origin_id,
        epoch=epoch,
        anchor_id=anchor_id,
        session_id=session_id,
        turn_id=turn_id,
        start=start,
        heading=heading,
        goal=chosen_goal,
        deadline_us=route_deadline_us,
        goal_heading=goal_heading,
    )
    route_res = plan_route(
        snapshot,
        route_req,
        envelope,
        now_us=current_us,
        clock_us=clock_us,
        request_is_current=request_current,
    )
    return route_res, target_res, search_res, (clear_attempts, record_attempt)


class SpatialRuntime:
    """Cohesive per-robot spatial coordinator shared across Runtime, API, and Controller."""

    def __init__(
        self,
        settings: Settings,
        memory: MemoryStore,
        *,
        max_search_attempts: int = DEFAULT_MAX_TARGET_SEARCH_ATTEMPTS,
        search_cooldown_us: int = DEFAULT_TARGET_SEARCH_COOLDOWN_US,
    ):
        if (type(max_search_attempts) is not int or max_search_attempts <= 0
                or type(search_cooldown_us) is not int or search_cooldown_us <= 0):
            raise ValueError("Invalid search attempt budget or cooldown")
        self.settings = settings
        self.memory = memory
        self.spatial_memory = SpatialMemory(memory)
        self.virtual_stream: Callable[[str, object], int | None] | None = None
        self.virtual_busy: Callable[[str], bool] | None = None
        self.max_search_attempts = max_search_attempts
        self.search_cooldown_us = search_cooldown_us
        self.host_boot_id = f"host-{uuid.uuid4().hex[:16]}"
        self.states: dict[str, RobotSpatialState] = {
            robot.id: RobotSpatialState(robot_id=robot.id, pose_fence=PoseFence(robot.id))
            for robot in settings.robots
        }
        self._plan_executor: ThreadPoolExecutor | None = None
        self._plan_executor_closed = False
        self._plan_shutdown: asyncio.Task[None] | None = None
        self._executor_lock = threading.Lock()

    def _get_plan_executor(self) -> ThreadPoolExecutor:
        with self._executor_lock:
            if self._plan_executor_closed:
                raise RuntimeError("Spatial planner is closed")
            if self._plan_executor is None:
                self._plan_executor = ThreadPoolExecutor(
                    max_workers=1, thread_name_prefix="spatial-plan",
                )
            return self._plan_executor

    async def close(self) -> None:
        with self._executor_lock:
            self._plan_executor_closed = True
            executor = self._plan_executor
            if executor is None:
                return
            task = self._plan_shutdown
            if task is None:
                # Keep the real join owned after a caller's shutdown deadline.
                task = asyncio.create_task(asyncio.to_thread(
                    executor.shutdown, wait=True, cancel_futures=True,
                ))
                self._plan_shutdown = task
                task.add_done_callback(lambda done: None if done.cancelled() else done.exception())
        await asyncio.shield(task)

    @staticmethod
    def now_us() -> int:
        return int(time.monotonic() * 1_000_000)

    @staticmethod
    def now_continuous_us() -> int:
        return int(continuous_monotonic() * 1_000_000)

    def check_host_suspend(
        self, robot_id: str, *, transport_generation: int | None = None,
    ) -> bool:
        """Invalidate cached grid/clock references on host suspend or transport change."""
        state = self.states.get(robot_id)
        if state is None:
            return False
        self.state(robot_id)  # Revoke a changed virtual camera before planning or pose IO.
        if (transport_generation is not None
                and state.transport_generation is not None
                and transport_generation != state.transport_generation):
            state.transport_generation = transport_generation
            self.invalidate_robot(
                robot_id, reason="transport_generation_changed", clear_clock_reference=True,
            )
            return True
        if transport_generation is not None:
            state.transport_generation = transport_generation
        try:
            offset = continuous_monotonic() - time.monotonic()
        except OSError:
            self.invalidate_robot(
                robot_id, reason="clock_discontinuity", clear_clock_reference=True,
            )
            return True
        if not math.isfinite(offset):
            self.invalidate_robot(
                robot_id, reason="clock_discontinuity", clear_clock_reference=True,
            )
            return True
        if state.sleep_offset_s is None:
            state.sleep_offset_s = offset
            return False
        if offset - state.sleep_offset_s > 0.05:
            state.sleep_offset_s = offset
            self.invalidate_robot(
                robot_id, reason="host_suspend", clear_clock_reference=True,
            )
            return True
        if offset < state.sleep_offset_s:
            state.sleep_offset_s = offset
        return False

    def state(self, robot_id: str) -> RobotSpatialState:
        state = self.states[robot_id]
        if (survey := state.virtual_survey) is not None:
            if (state.grid is None
                    or not 0 <= self.now_us() - survey.received_us < state.grid.ttl_us):
                self.invalidate_robot(robot_id, reason="virtual_survey_expired")
            elif state.virtual_source_current is None or not state.virtual_source_current():
                self.invalidate_robot(robot_id, reason="virtual_source_changed")
        return state

    async def observe_virtual_desk(self, robot_id: str, head: object) -> None:
        """Survey a disarmed interactive rig at most once per refresh interval."""
        stream = self.virtual_stream
        if (self.settings.mode != "simulation" or not self.settings.virtual_interactive
                or not self.settings.camera_enabled or stream is None):
            return
        from .calibration import Calibration
        from .virtual_desk import VirtualDeskHead
        from .virtual_spatial import survey

        state = self.state(robot_id)
        robot = self.settings.robot(robot_id)
        if (not isinstance(head, VirtualDeskHead) or head.id != robot_id
                or not robot.motion_enabled or robot.calibration is None
                or self.virtual_busy is None or self.virtual_busy(robot_id)
                or state.surveying or self.check_host_suspend(robot_id)):
            return
        generation = stream(robot_id, head)
        if generation is None:
            return
        if state.virtual_survey is not None:
            if 0 <= self.now_us() - state.virtual_survey.received_us < 1_500_000:
                return
            self.invalidate_robot(robot_id, reason="virtual_resurvey")
        epoch = state.epoch
        grant = self.settings.camera_consent_generation
        toggle = robot.motion_toggle_generation

        def source_current() -> bool:
            return (
                self.settings.camera_enabled and robot.motion_enabled
                and self.settings.camera_consent_generation == grant
                and robot.motion_toggle_generation == toggle
                and stream(robot_id, head) == generation
            )

        def current() -> bool:
            return (state.epoch == epoch and source_current()
                    and self.virtual_busy is not None and not self.virtual_busy(robot_id))

        state.surveying = True
        try:
            calibration = await asyncio.to_thread(Calibration.load, robot.calibration)
            if not current():
                return
            calibration.verify_ready(robot_id=robot_id)
            result = await survey(self, head, calibration, generation, current)
            if result is None or state.map_to_odom is None:
                return
            state.virtual_survey = result
            state.virtual_source_current = source_current
            survey_epoch = state.epoch

            def retire() -> None:
                if state.epoch == survey_epoch:
                    self.invalidate_robot(robot_id, reason="virtual_scene_changed")

            head.on_survey_retired(retire)
        except (OSError, ValueError, RuntimeError):
            if state.epoch == epoch or state.map_to_odom is not None:
                self.invalidate_robot(robot_id, reason="virtual_survey_unqualified")
        finally:
            state.surveying = False

    def invalidate_robot(
        self, robot_id: str, *, reason: str, clear_clock_reference: bool = False,
    ) -> None:
        """Invalidate map continuity, viewpoints, and pose fence on pickup, STOP, or fault."""
        state = self.states.get(robot_id)
        if state is None:
            return
        drop_clock = clear_clock_reference or reason in {
            "host_suspend", "transport_generation_changed", "clock_discontinuity",
        }
        state.epoch += 1
        state.invalidated_reason = reason
        state.pose_fence.invalidate(reason)
        if state.virtual_survey is not None or state.surveying:
            # The actual head retains its replay fence. Do not revoke its next
            # qualified bracket when replacing the old, already invalid grid.
            state.pose_fence = PoseFence(robot_id)
            state.virtual_survey = None
            state.virtual_source_current = None
            state.floor_projection = None
        state.last_navigation_pose = None
        state.map_to_odom = None
        if state.grid is not None:
            _sync_anchored_cliff_borders(state, state.grid)
            state.grid.invalidate_origin(
                state.body_boot, f"reset-{state.epoch}", clear_clock_reference=drop_clock,
            )
            state.grid.epoch = state.epoch
            state.origin_id = state.grid.origin_id
        else:
            state.origin_id = f"reset-{state.epoch}"
        state.viewpoints.clear()
        state.search_attempts.clear()
        state.inspected_viewpoints.clear()

    def bind_qualified_grid(
        self,
        robot_id: str,
        *,
        body_boot: int,
        origin_id: str,
        anchor_id: str,
        calibration_id: str,
        camera_boot: int,
        width: int,
        height: int,
        envelope: SafetyEnvelope,
        ttl_us: int = 2_000_000,
        anchored: bool = False,
        map_to_odom: PlanarTransform | None = None,
    ) -> SpatialGrid:
        """Bind a bounded per-robot occupancy grid for an identified origin and calibration."""
        state = self.states[robot_id]
        if (type(anchored) is not bool or type(camera_boot) is not int
                or not 0 <= camera_boot <= 0xffffffff):
            raise ValueError("Invalid spatial anchor identity")
        if map_to_odom is not None and (
            type(map_to_odom) is not PlanarTransform
            or (map_to_odom.parent, map_to_odom.child) != ("map", "odom")
        ):
            raise ValueError("Invalid map-to-odom localization transform")
        previous_grid = state.grid
        if previous_grid is not None:
            _sync_anchored_cliff_borders(state, previous_grid)
            if (
                body_boot != state.body_boot
                or origin_id != state.origin_id
                or anchor_id != state.anchor_id
                or calibration_id != state.calibration_id
                or camera_boot != state.camera_boot
            ):
                state.pose_fence.invalidate("map_rebound")
            # A map-to-odom correction on an uninterrupted origin means prior cells
            # in that frame used an unverified transform; drop that frame's cache.
            if (
                previous_grid.anchored
                and state.invalidated_reason is None
                and body_boot == state.body_boot
                and origin_id == state.origin_id
                and state.map_to_odom != map_to_odom
            ):
                state.anchored_cliff_borders.pop(previous_grid._anchor_frame_key(), None)
        next_epoch = state.epoch + 1
        grid_type = SpatialGrid
        if state.surveying and self.settings.mode == "simulation":
            from .virtual_spatial import VirtualDepthGrid

            grid_type = VirtualDepthGrid
        grid = grid_type(
            robot_id,
            body_boot,
            origin_id,
            anchor_id,
            calibration_id,
            width,
            height,
            epoch=next_epoch,
            ttl_us=ttl_us,
        )
        grid.inherit_clock_reference(previous_grid)
        state.epoch = next_epoch
        state.body_boot = body_boot
        state.origin_id = origin_id
        state.anchor_id = anchor_id
        state.calibration_id = calibration_id
        state.camera_boot = camera_boot
        state.envelope = envelope
        state.map_to_odom = map_to_odom
        state.last_navigation_pose = None
        state.invalidated_reason = None if anchored else "unanchored"
        grid.anchored = anchored
        if anchored and map_to_odom is not None:
            grid.restore_anchored_cliff_borders(state.anchored_cliff_borders)
        else:
            grid._anchored_cliff_borders = {
                key: set(cells) for key, cells in state.anchored_cliff_borders.items()
            }
        state.grid = grid
        state.viewpoints.clear()
        state.search_attempts.clear()
        state.inspected_viewpoints.clear()
        return grid

    def observe_pose(
        self,
        robot_id: str,
        payload: dict | PoseReceipt,
        *,
        received_at: float | None = None,
        request_started_at: float | None = None,
        source_fence: PoseFence | None = None,
    ) -> PoseReceipt:
        """Validate pose stream continuity; reset spatial map epoch if origin/boot changes."""
        if self.check_host_suspend(robot_id):
            raise PoseError("Spatial evidence invalidated after host suspend")
        state = self.states[robot_id]
        stamp = time.monotonic() if received_at is None else received_at
        if type(payload) is PoseReceipt:
            previous = state.last_navigation_pose
            if (not isinstance(source_fence, PoseFence)
                    or payload.robot_id != robot_id
                    or source_fence.current(stamp) is not payload
                    or not source_fence.owns_continuous_receipt(payload)
                    or (previous is not None and payload.seq <= previous.seq)):
                self.invalidate_robot(robot_id, reason="pose_receipt_not_current")
                raise PoseError("Navigation pose receipt not current")
            state.pose_fence = source_fence
            receipt = payload
        else:
            if self.settings.mode == "hardware":
                self.invalidate_robot(robot_id, reason="pose_receipt_untyped")
                raise PoseError("Hardware navigation requires authenticated pose receipt")
            try:
                receipt = state.pose_fence.observe(
                    payload,
                    stamp,
                    request_started_at=request_started_at,
                )
            except PoseError:
                self.invalidate_robot(robot_id, reason=state.pose_fence.blocked_reason)
                raise
        if state.grid is not None and state.body_boot > 0 and (
            receipt.body_boot != state.body_boot
        ):
            self.invalidate_robot(robot_id, reason="body_boot_changed")
            raise PoseError("Pose body boot differs from anchored map")
        if state.grid is not None and state.grid.anchored and (
            str(receipt.origin) != state.origin_id
            or receipt.head_boot != state.camera_boot
            or not receipt.qualified_xy
        ):
            self.invalidate_robot(robot_id, reason="pose_anchor_identity_changed")
            raise PoseError("Pose origin, head boot or quality differs from anchored map")
        state.last_navigation_pose = receipt
        return receipt

    def localized_pose_cell_heading(
        self,
        robot_id: str,
        receipt: PoseReceipt,
        *,
        yaw_tolerance_rad: float = math.pi / 6,
    ) -> tuple[tuple[int, int], int]:
        """Project a validated PoseReceipt through map_to_odom into grid (cell, heading)."""
        if (
            not is_finite_number(yaw_tolerance_rad)
            or not 0.0 <= yaw_tolerance_rad < (math.pi / 4)
        ):
            raise PoseError("Invalid lattice yaw tolerance")
        state = self.states[robot_id]
        if (state.grid is None or not state.grid.anchored
                or state.map_to_odom is None
                or type(receipt) is not PoseReceipt
                or receipt.robot_id != robot_id
                or not receipt.qualified_xy
                or (state.body_boot > 0 and receipt.body_boot != state.body_boot)
                or str(receipt.origin) != state.origin_id
                or receipt.head_boot != state.camera_boot):
            raise PoseError("Map-localized pose unavailable")
        try:
            map_base = state.map_to_odom.compose(odom_base_transform(receipt))
        except FrameError as exc:
            raise PoseError("Invalid map-to-base pose transform") from exc
        try:
            cell = state.grid.cell_at_mm(map_base.x_mm, map_base.y_mm)
        except ValueError as exc:
            raise PoseError("Localized pose outside anchored spatial grid") from exc
        heading = round(map_base.yaw_rad / (math.pi / 2)) % 4
        if abs(wrap_yaw_rad(map_base.yaw_rad - heading * (math.pi / 2))) > yaw_tolerance_rad:
            raise PoseError("Localized heading diverges from lattice orientation")
        return cell, heading

    def verify_pose_matches_route_state(
        self,
        robot_id: str,
        receipt: PoseReceipt,
        *,
        expected_cell: tuple[int, int],
        expected_heading: int,
        yaw_tolerance_rad: float = math.pi / 6,
    ) -> tuple[tuple[int, int], int]:
        """Fail closed and invalidate map if observed localized pose diverges from route state."""
        try:
            actual = self.localized_pose_cell_heading(
                robot_id, receipt, yaw_tolerance_rad=yaw_tolerance_rad,
            )
        except PoseError:
            self.invalidate_robot(robot_id, reason="pose_odometry_divergence")
            raise
        if actual != (expected_cell, expected_heading):
            self.invalidate_robot(robot_id, reason="pose_odometry_divergence")
            raise PoseError(
                f"Observed pose {actual} diverges from route state "
                f"{(expected_cell, expected_heading)}"
            )
        return actual

    def record_range_batch(
        self, robot_id: str, batch: RangeCellBatch, *, now_us: int | None = None,
    ) -> None:
        if self.check_host_suspend(robot_id):
            raise GridEvidenceError("Range evidence invalidated after host suspend")
        state = self.states[robot_id]
        if state.grid is None:
            raise ValueError("Spatial grid not initialized for robot")
        was_anchored = state.grid.anchored
        try:
            state.grid.record(batch, now_us=self.now_us() if now_us is None else now_us)
        except GridEvidenceError:
            if was_anchored and not state.grid.anchored:
                self.invalidate_robot(robot_id, reason="range_clock_invalidated")
            raise

    def register_viewpoint(self, robot_id: str, viewpoint: SearchViewpoint) -> None:
        state = self.states[robot_id]
        if (
            viewpoint.robot_id != robot_id
            or viewpoint.origin_id != state.origin_id
            or viewpoint.epoch != state.epoch
            or viewpoint.anchor_id != state.anchor_id
            or viewpoint.calibration_id != state.calibration_id
        ):
            raise ValueError("Viewpoint epoch or origin mismatch")
        state.viewpoints = [
            vp for vp in state.viewpoints if vp.viewpoint_id != viewpoint.viewpoint_id
        ][-31:]
        state.viewpoints.append(viewpoint)

    def record_viewpoint_inspected(
        self,
        robot_id: str,
        *,
        label: str,
        session_id: str,
        turn_id: str,
        viewpoint_id: str | None = None,
        cell: tuple[int, int],
        heading: int,
        expected_epoch: int,
        expected_origin_id: str,
        expected_anchor_id: str,
        expected_calibration_id: str,
        expected_camera_boot: int,
        expected_camera_grant: int,
    ) -> bool:
        """Mark one reached viewpoint pose inspected for the current request only."""
        state = self.states.get(robot_id)
        if state is None or state.grid is None or not state.grid.anchored:
            return False
        if (
            not isinstance(label, str) or not label.strip()
            or not isinstance(session_id, str) or not session_id
            or not isinstance(turn_id, str) or not turn_id
            or type(cell) is not tuple or len(cell) != 2
            or any(type(axis) is not int for axis in cell)
            or type(heading) is not int or heading not in range(4)
        ):
            return False
        current_grant = getattr(self.settings, "camera_consent_generation", 0)
        if (
            state.epoch != expected_epoch
            or state.origin_id != expected_origin_id
            or state.anchor_id != expected_anchor_id
            or state.calibration_id != expected_calibration_id
            or state.camera_boot != expected_camera_boot
            or current_grant != expected_camera_grant
        ):
            return False
        if viewpoint_id is not None and not any(
            vp.viewpoint_id == viewpoint_id
            and vp.cell == cell
            and vp.heading == heading
            for vp in state.viewpoints
        ):
            return False
        key = (session_id, turn_id, label.strip().lower())
        seen = state.inspected_viewpoints.get(key)
        if seen is None:
            if len(state.inspected_viewpoints) >= 16:
                oldest = next(iter(state.inspected_viewpoints))
                state.inspected_viewpoints.pop(oldest, None)
            seen = set()
            state.inspected_viewpoints[key] = seen
        if len(seen) >= 64 and (cell, heading) not in seen:
            return False
        seen.add((cell, heading))
        return True

    def bind_floor_projection(
        self, robot_id: str, calibration: FloorProjectionCalibration,
    ) -> None:
        """Bind a bounded pinhole + mount floor calibration for one robot."""
        state = self.states[robot_id]
        if not isinstance(calibration, FloorProjectionCalibration):
            raise ValueError("Invalid floor projection calibration")
        if self.settings.mode == "hardware" and not calibration.measured:
            raise ValueError("Hardware floor projection requires measured calibration")
        state.floor_projection = calibration

    def project_stationary_sighting(
        self,
        robot_id: str,
        *,
        label: str,
        confidence: float,
        u_px: float,
        v_px: float,
        image_width: int,
        image_height: int,
        camera_sensor_pid: str,
        before: PoseReceipt,
        after: PoseReceipt,
        previous_camera: tuple[int, int, int],
        camera: tuple[int, int, int],
        camera_received_at: float,
        stream_generation_before: int | None = None,
        stream_generation_after: int | None = None,
        motion_epoch_before: int | None = None,
        motion_epoch_after: int | None = None,
        disarmed_before: bool | None = None,
        disarmed_after: bool | None = None,
        now: float | None = None,
        max_optical_lag_s: float = 0.10,
        max_body_lag_s: float = 0.15,
        seen_at_wall_s: float | None = None,
        expected_epoch: int | None = None,
        expected_anchor_id: str | None = None,
        expected_camera_grant: int | None = None,
    ) -> tuple[StationaryBracket, ProjectedFloorPoint, ObjectEvidence]:
        """Validate a stationary capture bracket and project a pixel into anchored map mm."""
        if self.check_host_suspend(robot_id):
            raise ValueError("Spatial evidence invalidated after host suspend")
        state = self.states[robot_id]
        if state.grid is None or not state.grid.anchored or state.map_to_odom is None:
            raise ValueError("Anchored spatial map_to_odom required")
        calibration = state.floor_projection
        if calibration is None:
            raise ValueError("Floor projection calibration not bound")
        if self.settings.mode == "hardware":
            if not calibration.measured:
                raise ValueError("Hardware floor projection requires measured calibration")
            if (
                type(stream_generation_before) is not int
                or type(stream_generation_after) is not int
                or type(motion_epoch_before) is not int
                or type(motion_epoch_after) is not int
                or type(disarmed_before) is not bool
                or type(disarmed_after) is not bool
            ):
                raise ValueError(
                    "Hardware stationary projection requires explicit stream, "
                    "epoch, and disarm evidence"
                )
        else:
            if stream_generation_before is None:
                stream_generation_before = 1
            if stream_generation_after is None:
                stream_generation_after = 1
            if motion_epoch_before is None:
                motion_epoch_before = 1
            if motion_epoch_after is None:
                motion_epoch_after = 1
            if disarmed_before is None:
                disarmed_before = True
            if disarmed_after is None:
                disarmed_after = True
        if not isinstance(label, str) or not label.strip():
            raise ValueError("Object label required")
        if not is_finite_number(confidence) or not 0.0 <= confidence <= 1.0:
            raise ValueError("Object confidence must be finite in [0, 1]")
        bracket = validate_stationary_bracket(
            fence=state.pose_fence,
            before=before,
            after=after,
            previous_camera=previous_camera,
            camera=camera,
            camera_received_at=camera_received_at,
            stream_generation_before=stream_generation_before,
            stream_generation_after=stream_generation_after,
            motion_epoch_before=motion_epoch_before,
            motion_epoch_after=motion_epoch_after,
            disarmed_before=disarmed_before,
            disarmed_after=disarmed_after,
            now=time.monotonic() if now is None else now,
            max_optical_lag_s=max_optical_lag_s,
            max_body_lag_s=max_body_lag_s,
        )
        if (
            bracket.robot_id != robot_id
            or (state.body_boot > 0 and bracket.body_boot != state.body_boot)
            or str(bracket.origin) != state.origin_id
            or bracket.camera_identity[0] != state.camera_boot
            or camera[0] != state.camera_boot
        ):
            raise ValueError("Stationary bracket identity differs from bound map")
        if calibration.calibration_id != state.calibration_id:
            raise ValueError("Floor projection calibration differs from bound map")
        if expected_epoch is not None and state.epoch != expected_epoch:
            raise ValueError("Spatial epoch changed before projection")
        if expected_anchor_id is not None and state.anchor_id != expected_anchor_id:
            raise ValueError("Spatial anchor changed before projection")
        if (
            expected_camera_grant is not None
            and getattr(self.settings, "camera_consent_generation", 0) != expected_camera_grant
        ):
            raise ValueError("Camera consent grant changed before projection")
        projected = calibration.project(
            u_px,
            v_px,
            image_width=image_width,
            image_height=image_height,
            camera_sensor_pid=camera_sensor_pid,
        )
        map_base = state.map_to_odom.compose(bracket.odom_base)
        x_map_mm, y_map_mm = map_base.point(projected.x_mm, projected.y_mm)
        receipt_us = int(round(camera_received_at * 1_000_000))
        earliest_us = min(receipt_us, math.floor(bracket.earliest_image_at * 1_000_000))
        latest_cap = math.ceil(bracket.latest_image_at * 1_000_000)
        latest_us = min(receipt_us, max(earliest_us, latest_cap))
        mid_us = (earliest_us + latest_us) // 2
        evidence = ObjectEvidence(
            robot_id=robot_id,
            label=label.strip(),
            source="camera_seen",
            seen_at_wall_s=time.time() if seen_at_wall_s is None else seen_at_wall_s,
            receipt_us=receipt_us,
            origin_id=state.origin_id,
            epoch=state.epoch,
            anchor_id=state.anchor_id,
            calibration_id=calibration.calibration_id,
            camera_boot=camera[0],
            host_boot_id=self.host_boot_id,
            camera_grant=getattr(self.settings, "camera_consent_generation", 0),
            frame_seq=camera[1],
            floor_mm=(round(x_map_mm), round(y_map_mm)),
            projection_qualified=bool(calibration.measured),
            confidence=float(confidence),
            captured_us=mid_us,
            captured_earliest_us=earliest_us,
            captured_latest_us=latest_us,
            uncertainty_mm=projected.uncertainty_mm,
        )
        return bracket, projected, evidence

    def record_object_sighting(
        self,
        robot_id: str,
        evidence: ObjectEvidence,
        *,
        event_id: str | None = None,
        spatial_evidence: SpatialEvidence | None = None,
        stationary_bracket: StationaryBracket | None = None,
    ) -> bool:
        """Record volatile object observation and optionally attach to episodic SQLite row."""
        state = self.states[robot_id]
        if (
            not isinstance(evidence, ObjectEvidence)
            or evidence.source not in ("camera_seen", "camera_not_seen", "user_reported")
            or not isinstance(evidence.label, str)
            or not evidence.label.strip()
        ):
            raise ValueError("Invalid object evidence")
        if evidence.robot_id != robot_id:
            raise ValueError("Object evidence robot identity mismatch")
        if (
            self.settings.mode == "hardware"
            and (evidence.source in ("camera_seen", "camera_not_seen")
                 or spatial_evidence is not None)
            and not bracket_matches_sighting(
                stationary_bracket, robot_id=robot_id,
                camera_boot=state.camera_boot, evidence=evidence,
            )
        ):
            return False
        if evidence.reported_us is not None:
            return False  # Only this owner may stamp a correction.
        if evidence.source == "user_reported":
            if evidence.host_boot_id is not None:
                return False
            evidence = replace(evidence, host_boot_id=self.host_boot_id, reported_us=self.now_us())
        else:
            current_grant = getattr(self.settings, "camera_consent_generation", 0)
            has_identity = any(
                val is not None
                for val in (
                    evidence.origin_id,
                    evidence.anchor_id,
                    evidence.calibration_id,
                    evidence.camera_boot,
                    evidence.host_boot_id,
                    evidence.camera_grant,
                )
            ) or evidence.epoch is not None
            owner_matches = (
                evidence.origin_id == state.origin_id
                and evidence.epoch == state.epoch
                and evidence.anchor_id == state.anchor_id
                and evidence.calibration_id == state.calibration_id
                and evidence.camera_boot == state.camera_boot
                and evidence.host_boot_id == self.host_boot_id
                and evidence.camera_grant == current_grant
            )
            if has_identity and not owner_matches:
                return False
            key = _sighting_receipt_key(evidence)
            if any(
                existing.source != "user_reported" and _sighting_receipt_key(existing) == key
                for existing in state.observations
            ):
                return False
        state.observations.append(evidence)
        if len(state.observations) > 64:
            state.observations = state.observations[-64:]
        if evidence.source == "camera_seen" and (
            state.grid is not None and owner_matches
        ):
            state.search_attempts.pop(evidence.label.strip().lower(), None)
        if event_id is not None and spatial_evidence is not None:
            return self.spatial_memory.attach(robot_id, event_id, spatial_evidence)
        return True

    def make_owner(
        self,
        robot_id: str,
        *,
        session_id: str = "operator-session",
        turn_id: str = "operator-turn",
    ) -> ObjectOwner:
        state = self.states[robot_id]
        hw = self.settings.mode == "hardware"
        camera_allowed = True if not hw else self.settings.voice_vision_tools_enabled
        memory_allowed = True if not hw else self.settings.voice_memory_tools_enabled
        return ObjectOwner(
            robot_id=robot_id,
            session_id=session_id,
            turn_id=turn_id,
            origin_id=state.origin_id,
            epoch=state.epoch,
            anchor_id=state.anchor_id,
            calibration_id=state.calibration_id,
            camera_boot=state.camera_boot,
            host_boot_id=self.host_boot_id,
            camera_grant=self.settings.camera_consent_generation,
            camera_allowed=camera_allowed,
            memory_allowed=memory_allowed,
        )

    @staticmethod
    def _check_search_attempt_budget(
        state: RobotSpatialState, target_key: str, current_us: int, cooldown_us: int,
        max_attempts: int,
    ) -> tuple[int, str | None]:
        prior_count, last_us = state.search_attempts.get(target_key, (0, 0))
        if prior_count > 0 and current_us < last_us:
            return prior_count, "invalid_navigation_clock"
        if prior_count > 0 and current_us - last_us >= cooldown_us:
            prior_count = 0
        if prior_count >= max_attempts:
            return prior_count, "search_cooldown_active"
        return prior_count, None

    def make_query(
        self,
        robot_id: str,
        *,
        label: str,
        session_id: str = "operator-session",
        turn_id: str = "operator-turn",
        horizon_us: int = 1_500_000,
        now_us: int | None = None,
        now_continuous_us: int | None = None,
    ) -> ObjectQuery:
        """Capture an immutable ObjectQuery with paired admission clocks."""
        state = self.states[robot_id]
        created_us = self.now_us() if now_us is None else now_us
        created_cont = (
            self.now_continuous_us() if now_continuous_us is None else now_continuous_us
        )
        return ObjectQuery(
            robot_id=robot_id,
            label=label,
            session_id=session_id,
            turn_id=turn_id,
            origin_id=state.origin_id,
            epoch=state.epoch,
            anchor_id=state.anchor_id,
            calibration_id=state.calibration_id,
            camera_boot=state.camera_boot,
            host_boot_id=self.host_boot_id,
            camera_grant=self.settings.camera_consent_generation,
            created_us=created_us,
            deadline_us=created_us + horizon_us,
            created_continuous_us=created_cont,
            deadline_continuous_us=created_cont + horizon_us,
        )

    def plan_navigation(
        self,
        robot_id: str,
        *,
        start: tuple[int, int] = (0, 0),
        heading: int = 0,
        goal: tuple[int, int] | None = None,
        label: str | None = None,
        goal_heading: int | None = None,
        session_id: str = "operator-session",
        turn_id: str = "operator-turn",
        now_us: int | None = None,
        now_continuous_us: int | None = None,
        horizon_us: int = 1_500_000,
        query: ObjectQuery | None = None,
    ) -> tuple[RouteResult, ObjectTarget | None, ObjectSearchResult | None]:
        """Resolve optional target/search viewpoint and compute a bounded route proposal."""
        if self.check_host_suspend(robot_id):
            return RouteResult("rejected", "host_suspend"), None, None
        state = self.states[robot_id]
        if state.grid is None or state.envelope is None:
            return RouteResult("rejected", "unanchored_or_stale_map"), None, None
        current_us = self.now_us() if now_us is None else now_us
        current_cont_us = (
            self.now_continuous_us() if now_continuous_us is None else now_continuous_us
        )
        if (type(current_us) is not int or current_us < 0
                or type(horizon_us) is not int or horizon_us <= 0):
            return RouteResult("rejected", "invalid_budget"), None, None
        grid = state.grid
        envelope = state.envelope
        epoch = state.epoch
        camera_boot = state.camera_boot
        camera_grant = self.settings.camera_consent_generation
        snapshot: GridSnapshot = grid.to_route_snapshot(now_us=current_us)

        def request_current() -> bool:
            current = self.states[robot_id]
            return (
                current is state and current.epoch == epoch and current.grid is grid
                and current.envelope == envelope and grid.epoch == epoch and grid.anchored
                and current.origin_id == snapshot.origin_id
                and current.anchor_id == snapshot.anchor_id
                and current.calibration_id == snapshot.calibration_id
                and current.camera_boot == camera_boot
                and (self.settings.mode != "hardware" or (
                    self.settings.voice_vision_tools_enabled
                    and self.settings.camera_consent_generation == camera_grant
                ))
            )

        target_key = label.strip().lower() if label is not None else ""
        owner: ObjectOwner | None = None
        active_query: ObjectQuery | None = None
        search_budget_reject: str | None = None
        prior_count = 0
        viewpoints: tuple[SearchViewpoint, ...] = ()
        if label is not None:
            owner = self.make_owner(robot_id, session_id=session_id, turn_id=turn_id)
            if query is not None:
                if (not isinstance(query, ObjectQuery)
                        or query.robot_id != robot_id or query.label != label
                        or query.session_id != session_id or query.turn_id != turn_id):
                    return RouteResult("rejected", "query_identity_mismatch"), None, None
                active_query = query
            else:
                active_query = self.make_query(
                    robot_id, label=label, session_id=session_id, turn_id=turn_id,
                    horizon_us=horizon_us, now_us=current_us,
                    now_continuous_us=current_cont_us,
                )
            viewpoints = _viewpoints_for_request(
                state, session_id=session_id, turn_id=turn_id, target_key=target_key,
            )
            prior_count, search_budget_reject = self._check_search_attempt_budget(
                state,
                target_key,
                current_us,
                self.search_cooldown_us,
                self.max_search_attempts,
            )

        route_res, target_res, search_res, (clear_attempts, record_attempt) = (
            _compute_navigation_plan(
                snapshot=snapshot,
                envelope=envelope,
                observations=tuple(state.observations),
                viewpoints=viewpoints,
                owner=owner,
                query=active_query,
                robot_id=robot_id,
                origin_id=state.origin_id,
                epoch=epoch,
                anchor_id=state.anchor_id,
                session_id=session_id,
                turn_id=turn_id,
                start=start,
                heading=heading,
                goal=goal,
                goal_heading=goal_heading,
                current_us=current_us,
                now_continuous_us=current_cont_us,
                horizon_us=horizon_us,
                clock_us=self.now_us,
                request_current=request_current,
                hardware_mode=self.settings.mode == "hardware",
                search_budget_reject=search_budget_reject,
            )
        )
        if clear_attempts and request_current():
            state.search_attempts.pop(target_key, None)
        if record_attempt and request_current():
            state.search_attempts[target_key] = (prior_count + 1, current_us)
        return route_res, target_res, search_res

    async def plan_navigation_async(
        self,
        robot_id: str,
        *,
        start: tuple[int, int] = (0, 0),
        heading: int = 0,
        goal: tuple[int, int] | None = None,
        label: str | None = None,
        goal_heading: int | None = None,
        session_id: str = "operator-session",
        turn_id: str = "operator-turn",
        now_us: int | None = None,
        now_continuous_us: int | None = None,
        horizon_us: int = 1_500_000,
        extra_current: Callable[[], bool] | None = None,
        timeout_s: float = 1.5,
        query: ObjectQuery | None = None,
    ) -> tuple[RouteResult, ObjectTarget | None, ObjectSearchResult | None]:
        """Run bounded planning off the event loop and fence queued preemptions."""
        if self.check_host_suspend(robot_id):
            return RouteResult("rejected", "host_suspend"), None, None
        state = self.states[robot_id]
        if state.grid is None or state.envelope is None:
            return RouteResult("rejected", "unanchored_or_stale_map"), None, None
        current_us = self.now_us() if now_us is None else now_us
        current_cont_us = (
            self.now_continuous_us() if now_continuous_us is None else now_continuous_us
        )
        if (type(current_us) is not int or current_us < 0
                or type(horizon_us) is not int or horizon_us <= 0
                or type(timeout_s) not in (int, float) or not 0.01 <= timeout_s <= 5.0):
            return RouteResult("rejected", "invalid_budget"), None, None
        grid = state.grid
        envelope = state.envelope
        epoch = state.epoch
        origin_id = state.origin_id
        anchor_id = state.anchor_id
        camera_boot = state.camera_boot
        camera_grant = self.settings.camera_consent_generation
        snapshot: GridSnapshot = grid.to_route_snapshot(now_us=current_us)

        def request_current() -> bool:
            current = self.states[robot_id]
            return (
                current is state and current.epoch == epoch and current.grid is grid
                and current.envelope == envelope and grid.epoch == epoch and grid.anchored
                and current.origin_id == snapshot.origin_id
                and current.anchor_id == snapshot.anchor_id
                and current.calibration_id == snapshot.calibration_id
                and current.camera_boot == camera_boot
                and (self.settings.mode != "hardware" or (
                    self.settings.voice_vision_tools_enabled
                    and self.settings.camera_consent_generation == camera_grant
                ))
                and (extra_current is None or extra_current() is True)
            )

        if not request_current():
            return RouteResult("rejected", "request_invalidated"), None, None

        target_key = label.strip().lower() if label is not None else ""
        owner: ObjectOwner | None = None
        active_query: ObjectQuery | None = None
        search_budget_reject: str | None = None
        prior_count = 0
        viewpoints: tuple[SearchViewpoint, ...] = ()
        if label is not None:
            owner = self.make_owner(robot_id, session_id=session_id, turn_id=turn_id)
            if query is not None:
                if (not isinstance(query, ObjectQuery)
                        or query.robot_id != robot_id or query.label != label
                        or query.session_id != session_id or query.turn_id != turn_id):
                    return RouteResult("rejected", "query_identity_mismatch"), None, None
                active_query = query
            else:
                active_query = self.make_query(
                    robot_id, label=label, session_id=session_id, turn_id=turn_id,
                    horizon_us=horizon_us, now_us=current_us,
                    now_continuous_us=current_cont_us,
                )
            viewpoints = _viewpoints_for_request(
                state, session_id=session_id, turn_id=turn_id, target_key=target_key,
            )
            prior_count, search_budget_reject = self._check_search_attempt_budget(
                state,
                target_key,
                current_us,
                self.search_cooldown_us,
                self.max_search_attempts,
            )

        observations = tuple(state.observations)
        hardware_mode = self.settings.mode == "hardware"
        cancel_event = threading.Event()
        loop = asyncio.get_running_loop()
        real_deadline = loop.time() + min(float(timeout_s), horizon_us / 1_000_000.0)
        clock_us = self.now_us

        def run_worker():
            return _compute_navigation_plan(
                snapshot=snapshot,
                envelope=envelope,
                observations=observations,
                viewpoints=viewpoints,
                owner=owner,
                query=active_query,
                robot_id=robot_id,
                origin_id=origin_id,
                epoch=epoch,
                anchor_id=anchor_id,
                session_id=session_id,
                turn_id=turn_id,
                start=start,
                heading=heading,
                goal=goal,
                goal_heading=goal_heading,
                current_us=current_us,
                now_continuous_us=current_cont_us,
                horizon_us=horizon_us,
                clock_us=clock_us,
                request_current=lambda: not cancel_event.is_set(),
                hardware_mode=hardware_mode,
                search_budget_reject=search_budget_reject,
            )

        future = loop.run_in_executor(self._get_plan_executor(), run_worker)
        try:
            while not future.done():
                if not request_current():
                    cancel_event.set()
                    future.cancel()
                    return RouteResult("rejected", "request_invalidated"), None, None
                remaining = real_deadline - loop.time()
                if remaining <= 0:
                    cancel_event.set()
                    future.cancel()
                    return RouteResult("rejected", "deadline_expired"), None, None
                await asyncio.wait((future,), timeout=min(0.015, remaining))
        except asyncio.CancelledError:
            cancel_event.set()
            future.cancel()
            raise

        # Yield once so any queued call_soon preemption (STOP/VAD/pickup/cliff)
        # executes on the owner loop before consuming the worker proposal.
        await asyncio.sleep(0)
        if not request_current():
            return RouteResult("rejected", "request_invalidated"), None, None
        if loop.time() >= real_deadline:
            return RouteResult("rejected", "deadline_expired"), None, None
        route_res, target_res, search_res, (clear_attempts, record_attempt) = future.result()
        if clear_attempts:
            state.search_attempts.pop(target_key, None)
        if record_attempt:
            state.search_attempts[target_key] = (prior_count + 1, current_us)
        return route_res, target_res, search_res

    async def confirm_target_frame(
        self,
        detector: Vision,
        frame: DetectorFrame,
        *,
        label: str,
        session_id: str = "operator-session",
        turn_id: str = "operator-turn",
        model_qualified: bool = True,
        qualified_model_sha256: str | None = None,
        require_metric_projection: bool = True,
        safety_clear,
        request_is_current,
        stationary_bracket: StationaryBracket | None = None,
        query: ObjectQuery | None = None,
    ) -> DetectorReceipt:
        if self.check_host_suspend(frame.robot_id):
            return DetectorReceipt("rejected", "host_suspend")
        if self.settings.mode == "hardware" and require_metric_projection:
            rejected = bracket_matches_frame(stationary_bracket, frame)
            if rejected is not None:
                return DetectorReceipt("rejected", rejected)
        state = self.states[frame.robot_id]
        now_us = self.now_us()
        owner = self.make_owner(frame.robot_id, session_id=session_id, turn_id=turn_id)
        if query is not None:
            if (not isinstance(query, ObjectQuery)
                    or query.robot_id != frame.robot_id or query.label != label
                    or query.session_id != session_id or query.turn_id != turn_id):
                return DetectorReceipt("rejected", "query_identity_mismatch")
            if query.created_continuous_us is not None:
                now_cont_us = self.now_continuous_us()
                if (type(query.deadline_continuous_us) is not int
                        or now_cont_us < query.created_continuous_us
                        or now_cont_us >= query.deadline_continuous_us):
                    return DetectorReceipt("rejected", "deadline_or_clock_invalid")
            active_query = query
        else:
            active_query = ObjectQuery(
                robot_id=frame.robot_id, label=label, session_id=session_id, turn_id=turn_id,
                origin_id=state.origin_id, epoch=state.epoch, anchor_id=state.anchor_id,
                calibration_id=state.calibration_id, camera_boot=state.camera_boot,
                host_boot_id=self.host_boot_id,
                camera_grant=self.settings.camera_consent_generation,
                created_us=min(now_us, frame.captured_us), deadline_us=now_us + 2_000_000,
            )
        def live_owner_current() -> bool:
            # An immutable admission snapshot is not a live owner. A caller's
            # job can still be running while its camera/map/grant was replaced.
            return (
                request_is_current() is True
                and (
                    self.settings.mode != "hardware"
                    or not require_metric_projection
                    or stationary_bracket is not None
                )
                and self.states.get(frame.robot_id) is state
                and self.make_owner(
                    frame.robot_id, session_id=session_id, turn_id=turn_id,
                ) == owner
            )

        resolved_sha = (
            qualified_model_sha256
            if qualified_model_sha256 is not None
            else getattr(self.settings, "vision_weights_sha256", None)
        )
        return await detect_object_frame(
            detector,
            frame,
            active_query,
            owner,
            model_qualified=model_qualified,
            qualified_model_sha256=resolved_sha,
            now_us=now_us,
            clock_us=self.now_us,
            request_is_current=(
                live_owner_current if callable(request_is_current) else request_is_current
            ),
            safety_clear=safety_clear,
        )

    def grid_summary(self, robot_id: str, *, now_us: int | None = None) -> dict:
        state = self.state(robot_id)
        current_us = self.now_us() if now_us is None else now_us
        base = {
            "robot_id": robot_id,
            "epoch": state.epoch,
            "origin_id": state.origin_id,
            "anchor_id": state.anchor_id,
            "calibration_id": state.calibration_id,
            "anchored": bool(state.grid.anchored) if state.grid is not None else False,
            "blocked_reason": state.invalidated_reason or state.pose_fence.blocked_reason,
            "viewpoints": len(state.viewpoints),
            "navigation_authorized": False,
            "motor_authorized": False,
            "charging_authorized": False,
            "physical_acceptance_pass": False,
        }
        if state.grid is None:
            return {**base, "initialized": False}
        if (survey := state.virtual_survey) is not None:
            base.update(
                source="virtual_local_depth", dock_localized=False,
                forward_step_coverage={
                    "required_cells": survey.required_cells,
                    "downward_ray_cells": survey.downward_ray_cells,
                    "synthetic_floor_cells": survey.synthetic_floor_cells,
                },
                blocked_reason=None if state.viewpoints else "no_supported_forward_step",
            )
        snap = state.grid.snapshot(now_us=current_us)
        counts: dict[str, int] = {}
        for cell_state in snap.support:
            counts[cell_state] = counts.get(cell_state, 0) + 1
        return {
            **base,
            "initialized": True,
            "width": snap.width,
            "height": snap.height,
            "cell_mm": snap.cell_mm,
            "observed_at_us": snap.observed_at_us,
            "expires_at_us": snap.expires_at_us,
            "cell_counts": counts,
        }

    def recall_memory(
        self, robot_id: str, object_key: str, *, now_wall: float | None = None,
    ) -> dict:
        state = self.states[robot_id]
        sighting: SpatialSighting | None = self.spatial_memory.last_seen(
            robot_id,
            object_key,
            now=time.time() if now_wall is None else now_wall,
            current_origin=(state.body_boot, state.origin_id),
        )
        if sighting is None:
            return {
                "robot_id": robot_id,
                "object_key": object_key,
                "status": "unknown",
                "navigation_authorized": False,
                "arrived": False,
                "motor_authorized": False,
            }
        ev = sighting.evidence
        return {
            "robot_id": robot_id,
            "object_key": object_key,
            "status": sighting.status,
            "event_id": sighting.event_id,
            "observed_at": ev.observed_at,
            "age_s": sighting.age_s,
            "episode_confidence": sighting.episode_confidence,
            "body_boot": ev.body_boot,
            "frame": ev.frame,
            "anchor_id": ev.anchor_id,
            "origin_id": ev.origin_id,
            "calibration_id": ev.calibration_id,
            "x_mm": ev.x_mm,
            "y_mm": ev.y_mm,
            "uncertainty_mm": ev.uncertainty_mm,
            "navigation_authorized": False,
            "arrived": False,
            "motor_authorized": False,
        }
