"""Controllable virtual desk world, honest pixel vision, and device session manager.

All geometry, floor safety, ToF ranges, camera pixels, jaw contact, dock state,
and canonical v2 pose/aux telemetry derive from ONE world and controlled clock.
Simulator ground truth (`truth_snapshot()`) stays strictly outside vision and
brain inputs. Never grants physical motor or charging authority.
"""

from __future__ import annotations

import asyncio
import math
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from typing import Any, Literal

import numpy as np
from PIL import Image, ImageDraw
from pydantic import BaseModel, ConfigDict, Field

from .command_framing import drive_arguments, expected_ack, validate_command
from .dock_ir import dock_beacon_code, validate_ir
from .dock_timing import DOCK_OBSERVATION_MAX_AGE_MS
from .expression_policy import simulated_face_state
from .object_detector import DEFAULT_MIN_CONFIDENCE, DetectorFrame, select_unique_detection
from .private_files import read_private_text, replace_private_text
from .sensor_event_contract import is_uint
from .spatial_capture import VerifiedStationaryCapture, capture_stationary_frame
from .spatial_pose import PoseError, PoseFence, PoseReceipt
from .tof_optics import CRITICAL_EXPIRY_MS, MIN_SIGNAL_97, SIDE_EXPIRY_MS, validate_optics
from .transport import HeadError
from .virtual_media import VirtualFrame
from .vision import Detection, SceneChange, Vision

ObjectShape = Literal["key", "tape", "block", "candy"]
BODY_IDLE_WATCHDOG_MS = 500
BODY_ACTIVE_WHEEL_WATCHDOG_MS = 200
# Nominal 28BYJ-48 gearing, CAD wheel envelope and host odometry test track.
# These predict commanded travel without slip, not measured wheel output.
_HALF_STEP_MM = math.pi * 32.5 / 4075.7728
_TRACK_MM = 100.0
_DESK_EDGE_MARGIN_MM = 30.0
PET_CAMERA_WIDTH = 320
PET_CAMERA_HEIGHT = 240
PET_CAMERA_X_MM = 38
PET_CAMERA_Z_MM = 93
# Synthetic optical center, 5 mm above the wire minimum. Not a PCB rim height.
FLOOR_TOF_HEIGHT_MM = 35
# Synthetic underbody range raster. The 20 mm pixels cover the resting
# footprint and one step ahead. These are not physical VL53L0X capabilities.
DEPTH_PITCH_MM = 20
DEPTH_PIXELS = tuple((x, y) for x in range(-4, 6) for y in range(-4, 5))
PET_CAMERA_FOV_Y = 94
PET_CAMERA_PITCH = math.atan2(.423, .906)
_MAX_TOF_MM = 1300
_MIN_TOF_MM = 30
_FUEL_CONVERSION_MS = 250  # AccessorySensors::power, MAX17048
_DOCK_SAMPLE_MS = 100
CRITICAL_SAMPLE_MS = 33  # TofBus.cpp timing budget, idealized without bus contention.
_SIDE_SAMPLE_MS = 60  # Minimum distinct acquisition interval in SideRangeEvents.
_NEC_BURST_MS = 150  # Approximate classic NEC frame and the station 1 quiet gap.
# Shared with the MuJoCo jaw boxes. Stroke is a synthetic fixture until measured.
JAW_CENTER_MM = 66.0
JAW_HALF_LENGTH_MM = 16.0
JAW_SIDE_MM = 22.0
JAW_HALF_WIDTH_MM = 3.0
_LIFT_STROKE_MM = 20.0

_COLOR_RANGES: dict[str, tuple[tuple[int, int], tuple[int, int], tuple[int, int]]] = {
    "red": ((160, 255), (0, 90), (0, 90)),
    "blue": ((0, 90), (0, 100), (160, 255)),
    "green": ((0, 90), (150, 255), (0, 90)),
    "yellow": ((160, 255), (150, 255), (0, 90)),
}
_SHAPE_ALIASES: dict[str, ObjectShape] = {
    "key": "key",
    "keys": "key",
    "tape": "tape",
    "block": "block",
    "blocks": "block",
    "cube": "block",
    "cubes": "block",
    "candy": "candy",
    "candies": "candy",
}
DESK_OBJECT_NOUNS = frozenset(_SHAPE_ALIASES)


class VirtualDeskClock:
    """Deterministic monotonic microsecond clock for repeatable desk replays."""

    def __init__(self, start_us: int = 1_000_000_000) -> None:
        if type(start_us) is not int or start_us < 0:
            raise ValueError("start_us must be a non-negative integer")
        self._now_us = start_us

    @property
    def now_us(self) -> int:
        return self._now_us

    @property
    def now_ms(self) -> int:
        return self._now_us // 1000

    @property
    def now_s(self) -> float:
        return self._now_us / 1_000_000.0

    def advance_us(self, dt_us: int) -> int:
        if type(dt_us) is not int or dt_us < 0:
            raise ValueError("dt_us must be a non-negative integer")
        self._now_us += dt_us
        return self._now_us

    def advance_ms(self, dt_ms: int) -> int:
        if type(dt_ms) is not int or dt_ms < 0:
            raise ValueError("dt_ms must be a non-negative integer")
        return self.advance_us(dt_ms * 1000)


@dataclass
class DeskObject:
    name: str
    x_mm: float
    y_mm: float
    color_rgb: tuple[int, int, int]
    shape: ObjectShape
    radius_mm: float = 20.0
    occluded: bool = False
    weight_g: float = 15.0
    liftable: bool = True
    yaw_mrad: float = 0.0  # World orientation, including while carried.


@dataclass(frozen=True)
class DeskObstacle:
    id: str
    x_mm: float
    y_mm: float
    width_mm: float
    height_mm: float

    def contains(self, px: float, py: float, *, pad: float = 0.0) -> bool:
        return (
            self.x_mm - pad <= px <= self.x_mm + self.width_mm + pad
            and self.y_mm - pad <= py <= self.y_mm + self.height_mm + pad
        )


class SavedDesk(BaseModel):
    """Retain the game, never the old device or any authority to move."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, strict=True)
    robot_id: str
    width_mm: float = Field(gt=0)
    height_mm: float = Field(gt=0)
    dock_xy: tuple[float, float]
    objects: dict[str, DeskObject]
    obstacles: dict[str, DeskObstacle]


@dataclass
class DockStation:
    x_mm: float = 120.0
    y_mm: float = 300.0
    yaw_mrad: int = 0
    tag_id: int = 0
    beacon_id: int = 1
    left_ir: bool = True
    right_ir: bool = True
    contact: bool = False
    left_seated: bool = False
    right_seated: bool = False
    charging_current_ma: int = 0
    observing: bool = True

    @property
    def ir_active(self) -> bool:
        return self.left_ir and self.right_ir

    @property
    def seated(self) -> bool:
        return self.left_seated and self.right_seated

    @property
    def verified_charging(self) -> bool:
        """True only when IR, contact, seat, AND net positive current all hold."""
        return (
            self.observing
            and self.ir_active
            and self.contact
            and self.seated
            and self.charging_current_ma > 0
        )


@dataclass(slots=True)
class _Stepper:
    """StepperDrive.cpp at 1 ms service with immediate phase commits."""

    rate_milli: int = 0  # thousandths of a half-step per second
    phase_age_ms: int = 0

    def stop(self) -> None:
        self.rate_milli = self.phase_age_ms = 0

    def tick(self, percent: int) -> int:
        # At acceptance the retained phase energizes without advancing. Each
        # subsequent ms ramps by 320 half-steps/s² toward 400/s at full scale.
        if not percent:
            return 0
        target = percent * 4000  # command_framing already bounds this to ±40%.
        if self.rate_milli * target < 0:
            target = 0
        self.rate_milli += max(-320, min(320, target - self.rate_milli))
        if not self.rate_milli:
            self.phase_age_ms = 0
            return 0
        self.phase_age_ms += 1
        # Compare against the current period, discarding any timing overshoot.
        if self.phase_age_ms * abs(self.rate_milli) < 1_000_000:
            return 0
        self.phase_age_ms = 0
        return 1 if self.rate_milli > 0 else -1


def _segment_intersects_aabb(
    x0: float, y0: float, x1: float, y1: float, obs: DeskObstacle, *, pad: float = 0.0,
    pad_y: float | None = None,
) -> bool:
    pad_y = pad if pad_y is None else pad_y
    dx, dy = x1 - x0, y1 - y0
    tmin, tmax = 0.0, 1.0
    for p, q_min, q_max in (
        (dx, obs.x_mm - pad - x0, obs.x_mm + obs.width_mm + pad - x0),
        (dy, obs.y_mm - pad_y - y0, obs.y_mm + obs.height_mm + pad_y - y0),
    ):
        if abs(p) < 1e-9:
            if q_min > 0 or q_max < 0:
                return False
        else:
            t1, t2 = q_min / p, q_max / p
            if t1 > t2:
                t1, t2 = t2, t1
            tmin = max(tmin, t1)
            tmax = min(tmax, t2)
            if tmin > tmax:
                return False
    return True


def _ray_aabb_distance(
    x0: float, y0: float, dx: float, dy: float, obs: DeskObstacle,
) -> float | None:
    tmin, tmax = 0.0, float(_MAX_TOF_MM)
    for p, q_min, q_max in (
        (dx, obs.x_mm - x0, obs.x_mm + obs.width_mm - x0),
        (dy, obs.y_mm - y0, obs.y_mm + obs.height_mm - y0),
    ):
        if abs(p) < 1e-9:
            if q_min > 0 or q_max < 0:
                return None
        else:
            t1, t2 = q_min / p, q_max / p
            if t1 > t2:
                t1, t2 = t2, t1
            tmin = max(tmin, t1)
            tmax = min(tmax, t2)
            if tmin > tmax:
                return None
    return tmin if tmin >= 0 else None


@dataclass(slots=True)
class _Acquisition:
    """A device clock with a nonzero uint32 sequence, independent of polling."""

    seq: int = 0
    at_ms: int = 0

    def record(self, count: int, at_ms: int) -> None:
        self.seq = (self.seq - 1 + count) % 0xffffffff + 1
        self.at_ms = at_ms

    def advance(self, now: int, period: int, *, edge: bool = False) -> int:
        count, age = divmod(now - self.at_ms, period)
        if not self.seq or edge:
            count, age = 1, 0
        if count:
            self.record(count, now - age)
        return count


@dataclass(frozen=True, slots=True)
class _Conversion:
    at_ms: int
    mm: int
    signal_97: int = 64
    ambient_97: int = 0
    range_status: int = 11

    def fault(self, lane: int, now: int, *, optical: bool = False) -> str | None:
        if (self.range_status != 11 or self.signal_97 < MIN_SIGNAL_97
                or not _MIN_TOF_MM <= self.mm <= _MAX_TOF_MM):
            return "invalid_sample"
        # CliffGuard::diagnostic also checks the local geometry. Optical
        # diagnostics retain chip-valid returns outside this virtual fixture.
        if not optical:
            if lane < 4 and abs(self.mm - FLOOR_TOF_HEIGHT_MM) >= 5:
                return "floor_out_of_range"
            if lane == 4 and self.mm <= _MIN_TOF_MM:
                return "front_obstacle"
        if now - self.at_ms >= (CRITICAL_EXPIRY_MS if lane < 5 else SIDE_EXPIRY_MS):
            return "stale_sample"
        return None


@dataclass(slots=True)
class _Instruments:
    boot_id: int
    fuel: _Acquisition = field(default_factory=_Acquisition)
    cell_mv: int = 0
    soc_centi: int = 0
    dock: _Acquisition = field(default_factory=_Acquisition)
    dock_pins: tuple[bool, ...] | None = None
    pack: _Acquisition = field(default_factory=_Acquisition)
    pack_ma: int = 0
    beacon: _Acquisition = field(default_factory=_Acquisition)
    left_ir: _Acquisition = field(default_factory=_Acquisition)
    right_ir: _Acquisition = field(default_factory=_Acquisition)
    side: _Acquisition = field(default_factory=_Acquisition)
    critical: _Acquisition = field(default_factory=_Acquisition)
    tof: list[_Conversion | None] = field(default_factory=lambda: [None] * 8)
    replayed: set[int] = field(default_factory=set)
    ray_faults: frozenset[int] = frozenset()

    def range_fields(self, now: int, start: int, stop: int, *, optical: bool = False) -> dict:
        readings = self.tof[start:stop]
        return {
            "present_mask": sum(1 << i for i, r in enumerate(readings) if r is not None),
            "valid_mask": sum(1 << i for i, r in enumerate(readings)
                              if r and not r.fault(start + i, now, optical=optical)),
            "mm": [r.mm if r else 0 for r in readings],
            "age_ms": [min(now - r.at_ms, 0xffffffff) if r else 0 for r in readings],
        }


@dataclass
class VirtualDeskWorld:
    """Single source of truth for desk geometry, physics, sensors, and evaluator state."""

    width_mm: float = 900.0
    height_mm: float = 600.0
    clock: VirtualDeskClock = field(default_factory=VirtualDeskClock)
    world_epoch: int = 1
    survey_revision: int = field(default=0, init=False)
    retire_survey: Callable[[], None] | None = field(default=None, init=False, repr=False)
    body_boot: int = 1
    head_boot: int = 1
    origin: int = 1
    x_mm: float = 300.0
    y_mm: float = 300.0
    yaw_mrad: float = 0.0
    radius_mm: float = 55.0
    armed: bool = False
    lift_attached: bool = False
    grip_attached: bool = False
    motor: tuple[int, int] = (0, 0)
    _left: _Stepper = field(default_factory=_Stepper, init=False, repr=False)
    _right: _Stepper = field(default_factory=_Stepper, init=False, repr=False)
    drive_deadline_ms: int = 0
    last_control_ms: int = 0
    last_motion_ms: int = 0
    command_timeout_latched: bool = False
    grip_angle: int = 60
    lift_angle: int = 60
    held_object: str | None = None
    _held_xy: tuple[float, float] = field(default=(0.0, 0.0), init=False, repr=False)
    _held_yaw_mrad: float = field(default=0.0, init=False, repr=False)
    jaw_force_raw: int = 120
    force_excess: bool = False
    wheel_stalled: bool = False
    lifted_off_desk: bool = False
    cliff_fault_sensor: int | None = None
    _cliff_reason: str = field(default="floor_out_of_range", init=False)
    range_fault_lanes: set[int] = field(default_factory=set)
    cell_mv: int = 3950
    soc_centi: int = 8200
    low_battery_event: bool = False
    spectator_yaw_rad: float = 0.0
    dock: DockStation = field(default_factory=DockStation)
    objects: dict[str, DeskObject] = field(default_factory=dict)
    obstacles: dict[str, DeskObstacle] = field(default_factory=dict)
    _samples: _Instruments = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.last_motion_ms = self.clock.now_ms
        if not self.objects:
            self._seed_default_objects()
        self._samples = _Instruments(self.body_boot)
        self._sample_instruments()

    def _sample_instruments(self) -> None:
        """Advance each instrument on world time. Repeated reads replay its last result."""
        now = self.clock.now_ms
        if self._samples.boot_id != self.body_boot:
            self._samples = _Instruments(self.body_boot)
        samples = self._samples
        if samples.fuel.advance(now, _FUEL_CONVERSION_MS):
            samples.cell_mv, samples.soc_centi = self.cell_mv, self.soc_centi
        critical = samples.critical.advance(now, CRITICAL_SAMPLE_MS)
        sides = samples.side.advance(now, _SIDE_SAMPLE_MS)
        changed = samples.ray_faults ^ self.range_fault_lanes
        if critical or sides or changed:
            samples.ray_faults = frozenset(self.range_fault_lanes)
            front, side_mm = self.measure_ranges_mm()
            if critical:
                floors = [FLOOR_TOF_HEIGHT_MM if ok else 0 for ok in self.measure_floor_safe()]
                for i, mm in enumerate(floors):
                    if i not in samples.replayed:
                        samples.tof[i] = _Conversion(samples.critical.at_ms, mm)
            # An injected loss or reconnection affects only that horizontal ray.
            for ray, mm in enumerate((front, *side_mm)):
                if ray + 4 in samples.replayed:
                    continue
                if ray in changed or (sides if ray else critical):
                    clock = samples.side if ray else samples.critical
                    at = now if ray in changed else clock.at_ms
                    samples.tof[ray + 4] = _Conversion(at, max(mm, 0))
        d = self.dock
        bursts = samples.beacon.advance(now, _NEC_BURST_MS)
        if not d.observing:
            samples.dock_pins = None
            samples.pack_ma = 0
            return
        # Pin changes are observable immediately. Optical changes alone cannot
        # supply any of the three fresh clear-pin readings needed to release a latch.
        pins = (d.left_seated, d.right_seated, d.contact, d.verified_charging)
        samples.dock.advance(now, _DOCK_SAMPLE_MS, edge=pins != samples.dock_pins)
        pack_ma = d.charging_current_ma if d.contact and d.seated else 0
        samples.pack.advance(
            now, _DOCK_SAMPLE_MS, edge=samples.dock_pins is None or pack_ma != samples.pack_ma,
        )
        samples.dock_pins, samples.pack_ma = pins, pack_ma
        if bursts:
            # A masked receiver misses this burst and keeps its last receipt.
            if d.left_ir:
                samples.left_ir.record(bursts, samples.beacon.at_ms)
            if d.right_ir:
                samples.right_ir.record(bursts, samples.beacon.at_ms)

    def _seed_default_objects(self) -> None:
        self.objects = {
            "red keys": DeskObject("red keys", 520.0, 300.0, (235, 25, 25), "key"),
            "blue keys": DeskObject("blue keys", 520.0, 380.0, (25, 55, 235), "key"),
            "red tape": DeskObject("red tape", 540.0, 230.0, (235, 25, 25), "tape"),
            "blue block": DeskObject("blue block", 420.0, 210.0, (25, 55, 235), "block"),
            "wrapped candy": DeskObject(
                "wrapped candy", 460.0, 410.0, (240, 210, 25), "candy", weight_g=8.0,
            ),
        }

    @classmethod
    def resume(cls, root: Path, robot_id: str) -> VirtualDeskWorld:
        path = root / f"{robot_id}.desk.json"
        try:
            data = read_private_text(path)
        except FileNotFoundError:
            return cls()
        scene = SavedDesk.model_validate_json(data)
        if scene.robot_id != robot_id:
            raise ValueError("Virtual desk belongs to a different pet")
        world = cls(width_mm=scene.width_mm, height_mm=scene.height_mm)
        world.dock.x_mm, world.dock.y_mm = scene.dock_xy
        world.objects = scene.objects
        world.obstacles = scene.obstacles
        world.body_boot = uuid.uuid4().int & 0xFFFFFFFF or 1
        world.head_boot = uuid.uuid4().int & 0xFFFFFFFF or 1
        return world

    def save(self, root: Path, robot_id: str) -> None:
        scene = SavedDesk(
            robot_id=robot_id, width_mm=self.width_mm, height_mm=self.height_mm,
            dock_xy=(self.dock.x_mm, self.dock.y_mm),
            objects=self.objects, obstacles=self.obstacles,
        )
        data = scene.model_dump_json()
        if len(data.encode()) > 65536:
            raise ValueError("Virtual desk exceeds private file size limit")
        replace_private_text(root / f"{robot_id}.desk.json", data, fsync_dir=True)

    def copy_scene_for_body(self) -> VirtualDeskWorld:
        """Keep game geometry, not a body's pose, faults, clock, or authority."""
        scene = type(self)(
            width_mm=self.width_mm,
            height_mm=self.height_mm,
            dock=DockStation(
                x_mm=self.dock.x_mm, y_mm=self.dock.y_mm,
                yaw_mrad=self.dock.yaw_mrad, tag_id=self.dock.tag_id,
                beacon_id=self.dock.beacon_id,
            ),
            obstacles=self.obstacles.copy(),
        )
        # The constructor seeds default objects; keep an explicitly empty scene
        # empty and detach every mutable object from the retiring body.
        scene.objects = {name: replace(obj) for name, obj in self.objects.items()}
        return scene

    def _set_drive(self, left: int, right: int, deadline_ms: int) -> None:
        self.motor = (left, right)
        self.drive_deadline_ms = deadline_ms
        self.last_motion_ms = self.clock.now_ms
        if not left:
            self._left.stop()
        if not right:
            self._right.stop()

    def stop_motion(self) -> None:
        self._set_drive(0, 0, 0)

    def force_disarm(self) -> None:
        """Detach both servos and leave the payload at its last desk position."""
        self.stop_motion()
        self.armed = False
        self.lift_attached = False
        self.grip_attached = False
        self.release_object()

    def replay_tof(
        self, lane: int, *, mm: int | None, signal_97: int = 64,
        ambient_97: int = 0, range_status: int = 11,
    ) -> None:
        """Switch one mux lane to explicit conversions until reset. None disconnects it."""
        if (not is_uint(lane, 7) or (mm is not None and not is_uint(mm, 65535))
                or not is_uint(signal_97, 65535) or not is_uint(ambient_97, 65535)
                or not is_uint(range_status, 15)):
            raise ValueError("Invalid virtual VL53L0X conversion")
        self._sample_instruments()
        # A new healthy sample cannot erase an expired interval.
        self._enforce_interlocks()
        self._samples.replayed.add(lane)
        self._samples.tof[lane] = None if mm is None else _Conversion(
            self.clock.now_ms, mm, signal_97, ambient_97, range_status,
        )
        self._enforce_interlocks()

    def _enforce_interlocks(self) -> tuple[bool, str]:
        """Check the body independently of Mac polling. Preserve holding servo PWM."""
        if self.cliff_fault_sensor is None and not self.lifted_off_desk:
            floor = self.measure_floor_safe()
            if not all(floor):
                self.cliff_fault_sensor = floor.index(False)
            else:
                for lane in range(5):
                    # Live floor geometry is checked above. An injected ray
                    # dropout remains recoverable via range_fault_lanes below.
                    live_front = lane == 4 and 0 not in self.range_fault_lanes
                    if not live_front and lane not in self._samples.replayed:
                        continue
                    sample = self._samples.tof[lane]
                    reason = sample.fault(lane, self.clock.now_ms) if sample else "missing_sample"
                    if reason:
                        self.cliff_fault_sensor = lane
                        self._cliff_reason = reason
                        break
        if self.cliff_fault_sensor is not None:
            fault = self._cliff_reason
        elif 0 in self.range_fault_lanes:
            fault = "invalid_sample"
        elif not self.dock.observing:
            fault = "dock_gpio_missing_or_stale"
        elif self.dock.left_seated or self.dock.right_seated or self.dock.contact:
            fault = "dock_power_connected"
        elif self.command_timeout_latched:
            fault = "command_timeout_latched"
        elif self.lifted_off_desk:
            # The owner lifted the body. Mark it unavailable without inventing
            # a failed floor sensor or latching a fault after replacement.
            fault = "none"
        else:
            return True, "none"
        self.armed = False
        self.stop_motion()
        return False, fault

    def _apply_watchdog(self, now_ms: int) -> int:
        if not self.armed:
            self.stop_motion()
            return 0
        idle_dl = self.last_control_ms + BODY_IDLE_WATCHDOG_MS
        active_dl = self.last_control_ms + BODY_ACTIVE_WHEEL_WATCHDOG_MS
        active_expired = (
            any(self.motor) and self.drive_deadline_ms >= active_dl and now_ms >= active_dl
        )
        if active_expired or now_ms >= idle_dl:
            self.command_timeout_latched = True
            self.armed = False
            self.stop_motion()
            return 0
        if now_ms >= self.drive_deadline_ms:
            self.stop_motion()
        limit = BODY_ACTIVE_WHEEL_WATCHDOG_MS if any(self.motor) else BODY_IDLE_WATCHDOG_MS
        return max(0, limit - (now_ms - self.last_control_ms))

    def _jaw_path_blocked(
        self, nx: float, ny: float, next_yaw_mrad: float,
        payload: tuple[DeskObject, tuple[float, float]] | None,
    ) -> bool:
        """Sweep both jaws separately and any load. Lab obstacles exceed full lift."""
        if not self.obstacles:
            return False
        half_turn = math.remainder((next_yaw_mrad - self.yaw_mrad) / 1000, math.tau) / 2
        mid = self.yaw_mrad / 1000 + half_turn
        c, s = math.cos(mid), math.sin(mid)
        hx = abs(c) * JAW_HALF_LENGTH_MM + abs(s) * JAW_HALF_WIDTH_MM
        hy = abs(s) * JAW_HALF_LENGTH_MM + abs(c) * JAW_HALF_WIDTH_MM
        boxes = [(JAW_CENTER_MM, side, hx, hy) for side in (-JAW_SIDE_MM, JAW_SIDE_MM)]
        if payload is not None:
            obj, offset = payload
            # Rotation-independent bounds from LabDesk: wrapper vertices, key
            # ring and shaft, full block diagonal, or the outer tape radius.
            radius = obj.radius_mm
            if obj.shape == "candy":
                radius = 14.0
            elif obj.shape == "key":
                radius = max(17 + 11, math.hypot(4, radius))
            elif obj.shape == "block":
                radius *= math.sqrt(2)
            boxes.append((*offset, radius, radius))
        for forward, left, half_x, half_y in boxes:
            dx, dy = c * forward - s * left, s * forward + c * left
            # Bound rotation away from the midpoint by the longest corner arc.
            extra = abs(half_turn) * (math.hypot(forward, left) + math.hypot(half_x, half_y))
            if any(_segment_intersects_aabb(
                self.x_mm + dx, self.y_mm + dy, nx + dx, ny + dy, obs,
                pad=half_x + extra, pad_y=half_y + extra,
            ) for obs in self.obstacles.values()):
                return True
        return False

    def _advance_wheels(self, elapsed_ms: int) -> None:
        payload = None
        if self.held_object is not None and self.held_object in self.objects:
            payload = self.objects[self.held_object], self._held_xy
        for _ in range(elapsed_ms):
            left = self._left.tick(self.motor[0])
            right = self._right.tick(self.motor[1])
            if self.wheel_stalled or not (left or right):
                continue
            dist = (left + right) * 0.5 * _HALF_STEP_MM
            # Keep the virtual camera/calibration convention for positive turns.
            dyaw = (left - right) * _HALF_STEP_MM * 1000 / _TRACK_MM
            x, y, yaw = self.x_mm, self.y_mm, self.yaw_mrad
            direction = (yaw + dyaw / 2) / 1000.0
            nx = x + dist * math.cos(direction)
            ny = y + dist * math.sin(direction)
            nyaw = math.remainder(yaw + dyaw, 1000 * math.tau)
            if any(
                _segment_intersects_aabb(x, y, nx, ny, obs, pad=self.radius_mm)
                for obs in self.obstacles.values()
            ) or self._jaw_path_blocked(nx, ny, nyaw, payload):
                self.stop_motion()
                break
            self.x_mm, self.y_mm, self.yaw_mrad = nx, ny, nyaw
            ready, _ = self._enforce_interlocks()
            if not ready:
                # Retain the first failing lane and the last supported pose.
                self.x_mm, self.y_mm, self.yaw_mrad = x, y, yaw
                break
        if payload is not None:
            obj, (forward, left) = payload
            yaw_rad = self.yaw_mrad / 1000.0
            obj.x_mm = self.x_mm + forward * math.cos(yaw_rad) - left * math.sin(yaw_rad)
            obj.y_mm = self.y_mm + forward * math.sin(yaw_rad) + left * math.cos(yaw_rad)
            obj.yaw_mrad = math.remainder(self.yaw_mrad + self._held_yaw_mrad, 1000 * math.tau)

    def step(self, dt_ms: int) -> None:
        """Advance the clock and integrate the current bounded motion command."""
        if type(dt_ms) is not int or dt_ms < 0:
            raise ValueError("dt_ms must be a non-negative integer")
        target_ms = self.clock.now_ms + dt_ms
        if self.armed:
            self._sample_instruments()
            self._enforce_interlocks()
        # Integrate to each conversion while moving. A sample must describe
        # its acquisition pose even if a single replay step spans many ticks.
        while True:
            now = self.clock.now_ms
            boundary = target_ms
            if self.armed and any(self.motor):
                samples = self._samples
                deadline = min(
                    self.drive_deadline_ms, self.last_control_ms + BODY_ACTIVE_WHEEL_WATCHDOG_MS,
                )
                for lane in samples.replayed:
                    sample = samples.tof[lane]
                    if lane < 5 and sample:
                        deadline = min(deadline, sample.at_ms + CRITICAL_EXPIRY_MS)
                boundary = max(now, min(
                    target_ms, deadline, samples.critical.at_ms + CRITICAL_SAMPLE_MS,
                    samples.side.at_ms + _SIDE_SAMPLE_MS,
                ))
                # BodyControl ticks before the phase service on each deadline.
                end_ms = min(boundary, deadline - 1)
                if end_ms > self.last_motion_ms:
                    self._advance_wheels(end_ms - self.last_motion_ms)
                    self.last_motion_ms = end_ms
            self.clock.advance_ms(boundary - now)
            self._sample_instruments()
            if self.armed or self._samples.replayed:
                self._enforce_interlocks()
            self._apply_watchdog(boundary)
            if not self.armed:
                self.last_motion_ms = boundary
            if boundary == target_ms:
                return

    def floor_sites_mm(self) -> tuple[tuple[float, float], ...]:
        # Default payloads can sweep out to ±47.3 mm in this synthetic rig.
        r = self.radius_mm
        return ((r, 50.0), (r, -50.0), (-r, r * 0.4), (-r, -r * 0.4))

    def _floor_in_range(self) -> bool:
        return not self.lifted_off_desk and _MIN_TOF_MM <= FLOOR_TOF_HEIGHT_MM <= _MAX_TOF_MM

    def measure_floor_safe(self) -> list[bool]:
        if not self._floor_in_range():
            return [False, False, False, False]
        m = _DESK_EDGE_MARGIN_MM
        yaw = self.yaw_mrad / 1000.0
        safe: list[bool] = []
        for ox, oy in self.floor_sites_mm():
            sx = self.x_mm + ox * math.cos(yaw) - oy * math.sin(yaw)
            sy = self.y_mm + ox * math.sin(yaw) + oy * math.cos(yaw)
            safe.append(m <= sx <= self.width_mm - m and m <= sy <= self.height_mm - m)
        return safe

    def measure_local_depth(self) -> tuple[int | None, ...]:
        """Conservative first returns of a virtual distributed downward ToF array.

        Each pixel covers its entire square. Partial desk coverage, an intervening
        object (even one hidden from RGB), or a missing return cannot see floor.
        Both rigs share this additional simulated instrument and its geometry.
        """
        if not self._floor_in_range() or self.held_object is not None:
            return (None,) * len(DEPTH_PIXELS)
        yaw = self.yaw_mrad / 1000
        c, s = math.cos(yaw), math.sin(yaw)
        pad = DEPTH_PITCH_MM / 2 * (abs(c) + abs(s))
        margin = _DESK_EDGE_MARGIN_MM + pad
        dock = DeskObstacle("dock", self.dock.x_mm - 18, self.dock.y_mm - 60, 36, 120)
        # Use the actual oriented block extents, not its circumscribed
        # circle. On a cell boundary a box occupies the pixel on its own
        # side only. The planner separately inflates the robot envelope.
        blockers = []
        for obj in self.objects.values():
            angle = obj.yaw_mrad / 1000
            extent = obj.radius_mm
            if obj.shape == "block":
                extent *= abs(math.cos(angle)) + abs(math.sin(angle))
            elif obj.shape == "key":
                extent = max(28.0, math.hypot(4, extent))
            elif obj.shape == "candy":
                extent = 14.0
            blockers.append((obj.x_mm, obj.y_mm, extent + pad))
        depths = []
        for col, row in DEPTH_PIXELS:
            x = self.x_mm + DEPTH_PITCH_MM * (col * c - row * s)
            y = self.y_mm + DEPTH_PITCH_MM * (col * s + row * c)
            if (not (margin <= x <= self.width_mm - margin
                     and margin <= y <= self.height_mm - margin)
                    or dock.contains(x, y, pad=pad)
                    or any(obs.contains(x, y, pad=pad) for obs in self.obstacles.values())
                    or any(abs(x - bx) < r and abs(y - by) < r for bx, by, r in blockers)):
                depths.append(None)
            else:
                depths.append(FLOOR_TOF_HEIGHT_MM)
        return tuple(depths)

    def _raycast(self, rel_angle_rad: float) -> int:
        angle = self.yaw_mrad / 1000.0 + rel_angle_rad
        dx, dy = math.cos(angle), math.sin(angle)
        best = float(_MAX_TOF_MM)
        for obs in self.obstacles.values():
            hit = _ray_aabb_distance(self.x_mm, self.y_mm, dx, dy, obs)
            if hit is not None:
                best = min(best, hit)
        if abs(dx) > 1e-9:
            t_wall = ((self.width_mm if dx > 0 else 0.0) - self.x_mm) / dx
            if t_wall >= 0:
                best = min(best, t_wall)
        if abs(dy) > 1e-9:
            t_wall = ((self.height_mm if dy > 0 else 0.0) - self.y_mm) / dy
            if t_wall >= 0:
                best = min(best, t_wall)
        return max(_MIN_TOF_MM, min(_MAX_TOF_MM, round(best)))

    def measure_ranges_mm(self) -> tuple[int, list[int]]:
        """Return (front_mm, [left_mm, right_mm, rear_mm]) honoring injected faults."""
        angles = (0.0, math.pi / 2.0, -math.pi / 2.0, math.pi)
        vals = [
            -1 if idx in self.range_fault_lanes else self._raycast(ang)
            for idx, ang in enumerate(angles)
        ]
        return vals[0], vals[1:]

    def _ray_blocked(self, x1: float, y1: float) -> bool:
        return any(
            _segment_intersects_aabb(self.x_mm, self.y_mm, x1, y1, obs)
            for obs in self.obstacles.values()
        )

    def _scene_changed(self) -> None:
        # An external edit can veto a survey. It supplies no mapping evidence.
        self.survey_revision += 1
        if self.retire_survey is not None:
            self.retire_survey()

    def move_object(self, name: str, x_mm: float, y_mm: float) -> None:
        if name not in self.objects:
            raise KeyError(f"Unknown desk object: {name}")
        obj = self.objects[name]
        if name == self.held_object:
            self.release_object()
        obj.x_mm = float(x_mm)
        obj.y_mm = float(y_mm)
        self._scene_changed()

    def set_occluded(self, name: str, occluded: bool) -> None:
        if name not in self.objects:
            raise KeyError(f"Unknown desk object: {name}")
        self.objects[name].occluded = bool(occluded)
        self._scene_changed()

    def add_obstacle(self, obstacle: DeskObstacle) -> None:
        self.obstacles[obstacle.id] = obstacle
        self._scene_changed()

    def remove_obstacle(self, obs_id: str) -> None:
        self.obstacles.pop(obs_id, None)
        self._scene_changed()

    def set_wheel_stall(self, stalled: bool) -> None:
        self.wheel_stalled = bool(stalled)

    def set_lifted(self, lifted: bool) -> None:
        if lifted and not self.lifted_off_desk:
            # Relocation retires the old frame even if no one reads while lifted.
            self.origin += 1
            self.world_epoch += 1
            self._scene_changed()
        self.lifted_off_desk = bool(lifted)
        if lifted:
            self.armed = False
            self.stop_motion()

    def set_spectator_yaw(self, yaw_rad: float) -> None:
        self.spectator_yaw_rad = float(yaw_rad)

    @property
    def jaw_lift_mm(self) -> float:
        return _LIFT_STROKE_MM * max(0.0, min(1.0, (self.lift_angle - 60) / 50))

    def close_jaws(self) -> None:
        if self.held_object is not None:
            return
        self.jaw_force_raw = 140
        if self.jaw_lift_mm > 0:
            return
        yaw = self.yaw_mrad / 1000.0
        cos, sin = math.cos(yaw), math.sin(yaw)
        candidate = None
        for obj in self.objects.values():
            dx, dy = obj.x_mm - self.x_mm, obj.y_mm - self.y_mm
            forward, left = dx * cos + dy * sin, dy * cos - dx * sin
            if obj.occluded or not _between_jaws(forward, left):
                continue
            if candidate is not None or not obj.liftable or self._ray_blocked(obj.x_mm, obj.y_mm):
                return
            candidate = obj, (forward, left)
        if candidate is not None and not self._jaw_path_blocked(
            self.x_mm, self.y_mm, self.yaw_mrad, candidate,
        ):
            obj, self._held_xy = candidate
            self._held_yaw_mrad = obj.yaw_mrad - self.yaw_mrad
            self.held_object = obj.name
            self.jaw_force_raw = 2400 + round(obj.weight_g * 50)

    def release_object(self) -> None:
        self.held_object = None
        self.jaw_force_raw = 120

    def set_dock_state(
        self,
        *,
        ir_active: bool | None = None,
        left_ir: bool | None = None,
        right_ir: bool | None = None,
        contact: bool | None = None,
        seated: bool | None = None,
        left_seated: bool | None = None,
        right_seated: bool | None = None,
        charging_current_ma: int | None = None,
        observing: bool | None = None,
    ) -> None:
        self._sample_instruments()
        d = self.dock
        if ir_active is not None:
            d.left_ir = d.right_ir = ir_active
        if seated is not None:
            d.left_seated = d.right_seated = seated
        if left_ir is not None:
            d.left_ir = left_ir
        if right_ir is not None:
            d.right_ir = right_ir
        if left_seated is not None:
            d.left_seated = left_seated
        if right_seated is not None:
            d.right_seated = right_seated
        if contact is not None:
            d.contact = contact
        if charging_current_ma is not None:
            d.charging_current_ma = charging_current_ma
        if observing is not None:
            d.observing = observing
        if self.armed:
            self._enforce_interlocks()
        self._sample_instruments()

    def reset(self, scene: str = "default") -> None:
        self.force_disarm()
        self.world_epoch += 1
        self._scene_changed()
        self.origin += 1
        self.x_mm = 300.0
        self.y_mm = 300.0
        self.yaw_mrad = 0.0
        self.grip_angle = self.lift_angle = 60
        self.command_timeout_latched = False
        self.force_excess = False
        self.wheel_stalled = False
        self.lifted_off_desk = False
        self.cliff_fault_sensor = None
        self._cliff_reason = "floor_out_of_range"
        self.range_fault_lanes.clear()
        self.obstacles.clear()
        self.dock = DockStation()
        if scene == "red_tape_blue_keys":
            self.objects = {
                "red tape": DeskObject("red tape", 520.0, 260.0, (235, 25, 25), "tape"),
                "blue keys": DeskObject("blue keys", 520.0, 340.0, (25, 55, 235), "key"),
            }
        else:
            self._seed_default_objects()
        self._samples = _Instruments(self.body_boot)
        self._sample_instruments()

    def truth_snapshot(self) -> dict[str, object]:
        """Evaluator/owner overhead view — NEVER passed into vision or brain."""
        return {
            "world_epoch": self.world_epoch,
            "origin": self.origin,
            "body_boot": self.body_boot,
            "clock_ms": self.clock.now_ms,
            "fuel": {"cell_mv": self.cell_mv, "soc_centi": self.soc_centi},
            "robot": {
                "x_mm": round(self.x_mm, 2),
                "y_mm": round(self.y_mm, 2),
                "yaw_mrad": round(self.yaw_mrad),
                "armed": self.armed,
                "wheel_stalled": self.wheel_stalled,
                "lifted_off_desk": self.lifted_off_desk,
                "held_object": self.held_object,
                "cliff_fault_sensor": self.cliff_fault_sensor,
            },
            "dock": {
                "x_mm": self.dock.x_mm,
                "y_mm": self.dock.y_mm,
                "tag_id": self.dock.tag_id,
                "ir_active": self.dock.ir_active,
                "left_ir": self.dock.left_ir,
                "right_ir": self.dock.right_ir,
                "contact": self.dock.contact,
                "seated": self.dock.seated,
                "left_seated": self.dock.left_seated,
                "right_seated": self.dock.right_seated,
                "charging_current_ma": self.dock.charging_current_ma,
                "observing": self.dock.observing,
                "verified_charging": self.dock.verified_charging,
            },
            "objects": {
                name: {
                    "x_mm": o.x_mm,
                    "y_mm": o.y_mm,
                    "yaw_mrad": o.yaw_mrad,
                    "shape": o.shape,
                    "color_rgb": list(o.color_rgb),
                    "occluded": o.occluded,
                }
                for name, o in self.objects.items()
            },
            "obstacles": {
                oid: {
                    "x_mm": ob.x_mm,
                    "y_mm": ob.y_mm,
                    "width_mm": ob.width_mm,
                    "height_mm": ob.height_mm,
                }
                for oid, ob in self.obstacles.items()
            },
        }

    def release_camera(self) -> None:
        """Release any renderer owned by this world. The flat desk keeps none."""

    def render_pet_camera(
        self, width: int = PET_CAMERA_WIDTH, height: int = PET_CAMERA_HEIGHT,
    ) -> bytes:
        """Render fixed body-camera view with pure shape/color silhouettes (no labels)."""
        img = Image.new("RGB", (width, height), (245, 245, 245))
        draw = ImageDraw.Draw(img)
        if self.lifted_off_desk:
            out = BytesIO()
            img.save(out, "JPEG", quality=95)
            return out.getvalue()
        yaw = self.yaw_mrad / 1000.0
        focal = height / (2 * math.tan(math.radians(PET_CAMERA_FOV_Y / 2)))
        c, s = math.cos(yaw), math.sin(yaw)
        cp, sp = math.cos(PET_CAMERA_PITCH), math.sin(PET_CAMERA_PITCH)
        visible = []
        for obj in self.objects.values():
            if obj.occluded:
                continue
            dx, dy = obj.x_mm - self.x_mm, obj.y_mm - self.y_mm
            dist = math.hypot(dx, dy)
            forward = dx * c + dy * s - PET_CAMERA_X_MM
            if forward <= 0 or dist > 750 or self._ray_blocked(obj.x_mm, obj.y_mm):
                continue
            # Project silhouette centres on the interactive calibration's 10 mm plane.
            drop = PET_CAMERA_Z_MM - 10 - (self.jaw_lift_mm if obj.name == self.held_object else 0)
            depth = forward * cp + drop * sp
            cx = round(width / 2 + focal * (dx * s - dy * c) / depth)
            cy = round(height / 2 + focal * (drop * cp - forward * sp) / depth)
            visible.append((depth, obj, cx, cy))
        visible.sort(key=lambda item: item[0], reverse=True)
        for depth, obj, cx, cy in visible:
            scale = 0.75 * focal / depth
            col = obj.color_rgb
            if obj.shape == "key":
                hw, hh = int(round(26 * scale)), int(round(9 * scale))
                draw.rectangle((cx - hw, cy - hh, cx + hw, cy + hh), fill=col)
            elif obj.shape == "tape":
                r = int(round(20 * scale))
                inner = int(round(10 * scale))
                draw.ellipse((cx - r, cy - r, cx + r, cy + r), fill=col)
                draw.ellipse(
                    (cx - inner, cy - inner, cx + inner, cy + inner),
                    fill=(245, 245, 245),
                )
            elif obj.shape == "block":
                hs = int(round(18 * scale))
                draw.rectangle((cx - hs, cy - hs, cx + hs, cy + hs), fill=col)
            else:  # candy: diamond
                hr = int(round(20 * scale))
                draw.polygon(
                    [(cx, cy - hr), (cx + hr, cy), (cx, cy + hr), (cx - hr, cy)],
                    fill=col,
                )
        out = BytesIO()
        img.save(out, "JPEG", quality=95)
        return out.getvalue()


def _parse_label(label: str) -> tuple[str | None, ObjectShape | None] | None:
    words = set(label.casefold().split()) - {"a", "an", "the", "my", "wrapped"}
    if not words or words - _SHAPE_ALIASES.keys() - _COLOR_RANGES.keys():
        return None
    colors = words & _COLOR_RANGES.keys()
    shapes = {_SHAPE_ALIASES[w] for w in words if w in _SHAPE_ALIASES}
    if len(colors) > 1 or len(shapes) > 1:
        return None
    return next(iter(colors), None), next(iter(shapes), None)


def desk_label_names(label: str) -> set[str]:
    """Equivalent queries for an observed label, preserving its exact color."""
    prefix, space, noun = label.casefold().rpartition(" ")
    shape = _SHAPE_ALIASES.get(noun)
    if shape is None:
        return {label.casefold()}
    return {prefix + space + word for word, kind in _SHAPE_ALIASES.items() if kind == shape}


def survey_label(label: str, seen: set[str]) -> str:
    """Resolve only an unambiguous visual alias, never a relation or unknown word."""
    parsed = _parse_label(label)
    if parsed is None or label in seen:
        return label
    color, shape = parsed
    if shape is None:
        return label
    candidates = set()
    for name in seen:
        match = _parse_label(name)
        if match and match[1] == shape and color in (None, match[0]):
            candidates.add(name)
    return candidates.pop() if len(candidates) == 1 else label


def _connected_blobs(mask: np.ndarray) -> list[tuple[int, int, int, int, int]]:
    h, w = mask.shape
    visited = np.zeros_like(mask, dtype=bool)
    blobs: list[tuple[int, int, int, int, int]] = []
    ys, xs = np.nonzero(mask)
    for sy, sx in zip(ys.tolist(), xs.tolist(), strict=True):
        if visited[sy, sx]:
            continue
        stack = [(sy, sx)]
        visited[sy, sx] = True
        min_x = max_x = sx
        min_y = max_y = sy
        area = 0
        while stack:
            cy, cx = stack.pop()
            area += 1
            if cx < min_x:
                min_x = cx
            if cx > max_x:
                max_x = cx
            if cy < min_y:
                min_y = cy
            if cy > max_y:
                max_y = cy
            for ny, nx in ((cy - 1, cx), (cy + 1, cx), (cy, cx - 1), (cy, cx + 1)):
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not visited[ny, nx]:
                    visited[ny, nx] = True
                    stack.append((ny, nx))
        if area >= 80:
            blobs.append((min_x, min_y, max_x + 1, max_y + 1, area))
    return blobs


def _between_jaws(forward: float, lateral: float) -> bool:
    return (abs(forward - JAW_CENTER_MM) <= JAW_HALF_LENGTH_MM
            and abs(lateral) <= JAW_SIDE_MM - JAW_HALF_WIDTH_MM)


def _has_key_profile(blob: np.ndarray, left: float, top: float, focal: float) -> bool:
    """Look for a bow, narrow shaft and teeth along the silhouette's own axis."""
    y, x = np.nonzero(blob)
    dy = y + top + 0.5
    cp, sp = math.cos(PET_CAMERA_PITCH), math.sin(PET_CAMERA_PITCH)
    down = focal * sp + dy * cp
    if np.any(down <= 0):
        return False
    resting_depth = PET_CAMERA_Z_MM - 4
    scale = resting_depth / down
    points = np.column_stack(((x + left + 0.5) * scale, (focal * cp - dy * sp) * scale))
    center = points.mean(axis=0)
    points -= center
    _, axes = np.linalg.eigh(points.T @ points)
    across, along = (points @ axes).T
    width, length = np.ptp(across), np.ptp(along)
    if length < 1.65 * width:
        return False
    if not (18 <= width <= 28 and 40 <= length <= 58):
        # A raised silhouette must project between the jaws. Parallel
        # planes change only scale, so the same principal axes apply.
        raised = (resting_depth - _LIFT_STROKE_MM) / resting_depth
        lateral, forward = center * raised
        if not _between_jaws(PET_CAMERA_X_MM + forward, lateral):
            return False
        if not (18 <= width * raised <= 28 and 40 <= length * raised <= 58):
            return False

    # A foreshortened roll can fit the same envelope. Require one wide
    # end and a distinct waist just beyond the bow, before the teeth.
    u = (along - along.min()) / length
    bow, teeth = across[u < 1 / 3].std(), across[u > 2 / 3].std()
    if bow < teeth:
        u = 1 - u
        bow, teeth = teeth, bow
    shaft = across[(u >= 0.5) & (u <= 2 / 3)]
    return bool(shaft.size and 0.45 * bow <= teeth <= 0.9 * bow and shaft.std() < 0.7 * bow)


def _taper(profile: np.ndarray) -> float:
    quarter = len(profile) // 4
    ends = max(profile[:quarter].mean(), profile[-quarter:].mean())
    return float(profile[quarter:-quarter].mean() - ends)


def _spans_body(rows: np.ndarray, columns: np.ndarray) -> bool:
    # A close, rotated wrapper can lose a few pixels at every corner.
    # Require either a full chord within JPEG tolerance or 90% combined coverage.
    width, height = columns.size, rows.size
    horizontal, vertical = rows.max(), columns.max()
    return (horizontal >= width - 2 or vertical >= height - 2
            or horizontal + vertical >= 0.9 * (width + height))


def _classify_blob(
    blob: np.ndarray, area: int, left: float, top: float, height: int,
) -> ObjectShape | None:
    bh, bw = blob.shape
    if min(bw, bh) < 4:
        return None  # Too narrow to resolve a middle and two ends.
    aspect = bw / bh

    # Project the center ray using the fixed onboard camera. The flat
    # diamond has radius 15 mm (20 * .75), the lab octahedron 14 mm.
    # Bracket their apparent diameters using the inscribed sphere at
    # desk height and the larger outer radius at full lift.
    focal = height / (2 * math.tan(math.radians(PET_CAMERA_FOV_Y / 2)))
    center_y = top + bh / 2
    down = focal * math.sin(PET_CAMERA_PITCH) + center_y * math.cos(PET_CAMERA_PITCH)
    if down <= 0:
        return None
    inner_mm = 14.0 / math.sqrt(3)
    outer_mm = 15.0
    min_wrapper_px = 2 * inner_mm * down / PET_CAMERA_Z_MM
    # At any yaw the wrapper's equatorial square spans at least its
    # inscribed diameter. The flat diamond spans a full 30 mm.
    min_width_px = 14 * math.sqrt(2) * down / (PET_CAMERA_Z_MM - 14)
    max_wrapper_px = 2 * outer_mm * down / (PET_CAMERA_Z_MM - _LIFT_STROKE_MM - outer_mm)
    # Count actual support on each axis rather than accepting the
    # bounding box of a thin, tilted key or a hollow roll of tape.
    rows = blob.sum(axis=1)
    row_support = rows.max()
    columns = blob.sum(axis=0)
    column_support = columns.max()
    if min(row_support, column_support) > max_wrapper_px:
        return "block"

    # A gap between teeth is open on one side. A roll has a rim
    # above and below the void as well as to its left and right.
    middle = blob[:, bw // 3:bw - bw // 3]
    interior = middle[bh // 3:bh - bh // 3]
    center_row = blob[bh // 2]
    if (not center_row[bw // 2] and interior.mean() < 0.5
            and center_row[:bw // 2].any() and center_row[bw // 2:].any()
            and (middle[:bh // 2].any(axis=0) & middle[bh // 2:].any(axis=0)).any()):
        return "tape"

    # A diamond widens in the middle. A shaft between a ring and teeth
    # does not, even when the two silhouettes have the same aspect ratio.
    # A partly hidden wrapper can look elongated. A tapering silhouette
    # needs the span of the shorter flat key or a distinct bow and shaft.
    taper = _taper(columns)
    elongated = aspect >= 1.65 and taper <= 0.25 * bh
    if elongated and bw + 2 >= 39 * down / PET_CAMERA_Z_MM:
        return "key"
    # A tilted key can taper like a wrapper but has its widest section
    # off center. A tape roll can lose its visible hole when seen edge-on.
    if (not elongated and _spans_body(rows, columns) and interior.all() and taper > 1
            and min(bw, bh) + 2 >= min_wrapper_px and max(bw, bh) <= max_wrapper_px):
        # A convex wrapper has no narrow neck between two wider ends.
        neck = np.minimum(np.maximum.accumulate(rows), np.maximum.accumulate(rows[::-1])[::-1])
        if (row_support + 2 < min_width_px or _taper(rows) <= 1
                or max(bw, bh) > math.sqrt(3) * min(bw, bh)
                or (neck - rows).max() > max(2, row_support / 4)
                or center_row.sum() < 0.8 * row_support
                or columns[bw // 2] < 0.8 * column_support):
            return None
        return "candy"
    if area / (bw * bh) >= 0.78 and 0.75 <= aspect <= 1.33:
        return "block"
    if _has_key_profile(blob, left, top, focal):
        return "key"
    return None


def _touches_vertical_edge(pixels: np.ndarray, x0: int, y0: int, x1: int, y1: int) -> bool:
    """A contrast edge continuing above and below the crop may hide its other half."""
    margin = max(3, (y1 - y0) // 2)
    if y0 < margin or y1 + margin > pixels.shape[0]:
        return False
    for edge in (x0, x1):
        if edge < 2 or edge + 2 > pixels.shape[1]:
            continue
        strip = pixels[y0 - margin:y1 + margin, edge - 2:edge + 2].mean(axis=2)
        contrast = strip[:, 0] - strip[:, -1]
        above, below = np.median(contrast[:margin]), np.median(contrast[-margin:])
        if min(above, below) > 32 or max(above, below) < -32:
            return True
    return False


def _closed_ring(blob: np.ndarray) -> bool:
    """A center connected to the background may be a gap between teeth."""
    mask = Image.fromarray(np.pad(blob, 1).astype(np.uint8))
    ImageDraw.floodfill(mask, (0, 0), 2)
    return mask.getpixel((mask.width // 2, mask.height // 2)) == 0


class HonestDeskVision:
    """Pixel-only detector: classifies color + silhouette with zero world label access."""

    async def detect(self, jpeg: bytes, label: str) -> list[Detection]:
        parsed = _parse_label(label)
        if parsed is None:
            return []
        return await asyncio.to_thread(self._find, jpeg, label, *parsed)

    async def survey(self, jpeg: bytes) -> list[Detection]:
        return await asyncio.to_thread(self._find, jpeg, None, None, None)

    @staticmethod
    def supports(label: str) -> bool:
        return _parse_label(label) is not None

    def _find(
        self, jpeg: bytes, label: str | None,
        want_color: str | None, want_shape: ObjectShape | None,
    ) -> list[Detection]:
        return [
            Detection(label or f"{color} {shape}", 0.92, box, observed_label=f"{color} {shape}")
            for color, shape, box in self._blobs(jpeg, want_color)
            if want_shape is None or shape == want_shape
        ]

    async def preview_placement(self, jpeg: bytes, target: str, landmark: str, *, lab: bool):
        async def locate(query):
            if not self.supports(query):
                return {"status": "unsupported_label"}
            status, detection = select_unique_detection(
                await self.detect(jpeg, query), query, PET_CAMERA_WIDTH, PET_CAMERA_HEIGHT,
                DEFAULT_MIN_CONFIDENCE,
            )
            if detection is None:
                return {"status": status}
            if lab and query == target:
                from .desk_lab import confirm_lab_pickup

                if not confirm_lab_pickup(jpeg, detection.box, query):
                    return {"status": "unconfirmed_shape"}
            return {"status": status, "observed_label": detection.observed_label,
                    "box_px": detection.box}

        item = await locate(target)
        reference = await locate(landmark)
        status = "unresolved"
        if "box_px" in item and "box_px" in reference:
            x0, y0, x1, y1 = item["box_px"]
            a, b, c, d = reference["box_px"]
            separated = x1 <= a or c <= x0 or y1 <= b or d <= y0
            status = "both_visible" if separated else "overlapping_candidates"
        return {"status": status, "object": item, "landmark": reference}

    async def compare(self, before: bytes, after: bytes) -> SceneChange | None:
        if before == after:
            return None
        previous, current = set(self._blobs(before)), set(self._blobs(after))
        changed = sorted({color for color, _, _ in previous ^ current})
        if not changed:
            return None
        summary = f"Visible shapes changed ({', '.join(changed)})"
        additions = current - previous
        if len(additions) == 1 and not previous - current:
            (color, shape, _), = additions
            if not any((c, s) == (color, shape) for c, s, _ in previous):
                subject = f"{color} {shape}"
                return SceneChange(
                    "object", f"{summary}. Newly visible {subject}.", 0.92, "discovery", subject,
                )
        if len(changed) == 1:
            # Removal is still a change of shape, never a fresh sighting of the object.
            subject = f"{changed[0]} shapes"
            return SceneChange(
                "object", f"Visible {subject} changed.", 0.92, "shape_change", subject,
            )
        return SceneChange("object", summary, 0.92)

    @staticmethod
    def _blobs(
        jpeg: bytes, want_color: str | None = None,
    ) -> Iterator[tuple[str, ObjectShape, tuple[float, float, float, float]]]:
        with Image.open(BytesIO(jpeg)) as src, src.convert("RGB") as rgb:
            pixels = np.array(rgb)
        colors = [want_color] if want_color is not None else list(_COLOR_RANGES.keys())
        for cname in colors:
            (rlo, rhi), (glo, ghi), (blo, bhi) = _COLOR_RANGES[cname]
            if cname == "green":
                # Shading can leave only a block's bright edge above the
                # absolute green floor. Keep the same channel separation.
                other = np.maximum(pixels[:, :, 0], pixels[:, :, 2]).astype(np.int16)
                mask = (other <= rhi) & (pixels[:, :, 1] >= other + (glo - rhi))
            else:
                mask = (
                    (pixels[:, :, 0] >= rlo) & (pixels[:, :, 0] <= rhi)
                    & (pixels[:, :, 1] >= glo) & (pixels[:, :, 1] <= ghi)
                    & (pixels[:, :, 2] >= blo) & (pixels[:, :, 2] <= bhi)
                )
            blobs = _connected_blobs(mask)
            shapes: dict[int, ObjectShape] = {}
            rings: set[int] = set()
            for i, (x0, y0, x1, y1, area) in enumerate(blobs):
                if x0 == 0 or y0 == 0 or x1 == mask.shape[1] or y1 == mask.shape[0]:
                    continue  # A clipped block can look like a key.
                blob = mask[y0:y1, x0:x1]
                height, width = mask.shape
                origin = x0 - width / 2, y0 - height / 2
                detected_shape = _classify_blob(blob, area, *origin, height)
                if (detected_shape is None and cname == "yellow"
                        and _spans_body(blob.sum(axis=1), blob.sum(axis=0))):
                    # A dark facet can split the wrapper. Recover its hue only
                    # inside the measured outline, keeping the aiming point fixed.
                    red, green, blue = np.moveaxis(pixels[y0:y1, x0:x1].astype(np.int16), 2, 0)
                    shaded = (blue <= bhi) & (red - blue >= rlo - bhi) & (green - blue >= glo - bhi)
                    if _classify_blob(shaded, int(shaded.sum()), *origin, height) == "candy":
                        detected_shape = "candy"
                if detected_shape is None or _touches_vertical_edge(pixels, x0, y0, x1, y1):
                    continue
                shapes[i] = detected_shape
                if detected_shape == "tape" and len(blobs) > 1 and _closed_ring(blob):
                    rings.add(i)
            for i, detected_shape in shapes.items():
                x0, y0, x1, y1, area = blobs[i]
                # A jaw or post can split a key. Its bow alone resembles
                # a wrapper, even when the visible shaft is much smaller.
                if any(
                    min(y1, bottom) - max(y0, top) > max(0, left - x1, x0 - right)
                    for j, (left, top, right, bottom, size) in enumerate(blobs)
                    if i != j and (detected_shape == "candy" or 2 * size >= area)
                    and not (
                        (right < x0 or left > x1)
                        and ((i in rings and shapes.get(j) == "key")
                             or (j in rings and detected_shape == "key"))
                    )
                ):
                    continue
                yield cname, detected_shape, (float(x0), float(y0), float(x1), float(y1))


async def ground_desk_view(
    vision: Vision, frame: VirtualFrame, label: str,
) -> tuple[dict[str, object], str | None]:
    if label:
        desk = isinstance(vision, HonestDeskVision)
        unsupported = desk and not vision.supports(label)
        hits = [] if unsupported else await vision.detect(frame.jpeg_bytes, label)
        if desk and not hits:
            scene = await vision.survey(frame.jpeg_bytes)
            miss = (
                {"reason": "unsupported_label"} if unsupported else {"detected": False, "boxes": []}
            )
            return {
                "target": label, "visible_matches": [], **miss,
                "scene_labels": [d.observed_label for d in scene[:8]],
            }, None
    elif isinstance(vision, HonestDeskVision):
        hits = await vision.survey(frame.jpeg_bytes)
    else:
        return {}, None
    info: dict[str, object] = {
        "target": label or None, "detected": bool(hits), "boxes": [list(d.box) for d in hits[:8]],
    }
    if all(isinstance(d, Detection) and d.observed_label for d in hits[:8]):
        info["visible_matches"] = [d.observed_label for d in hits[:8]]
    if not label and not hits:
        info["surveyed_shapes"] = sorted(set(_SHAPE_ALIASES.values()))
    if not label and len(hits) != 1:
        # Count duplicates across the whole frame, even outside the displayed results.
        if "visible_matches" in info and 1 < len(hits) <= 128:
            counts = Counter(hit.observed_label for hit in hits)
            choices = []
            for item in hits[:8]:
                if counts[item.observed_label] != 1:
                    continue
                _, unique = select_unique_detection(
                    [item], item.label, frame.width, frame.height, DEFAULT_MIN_CONFIDENCE,
                )
                if unique:
                    choices.append(unique.observed_label)
            if choices:
                info["selectable_labels"] = choices
        return info, None
    _, hit = select_unique_detection(
        hits, label or hits[0].label, frame.width, frame.height, DEFAULT_MIN_CONFIDENCE,
    )
    return info, hit.observed_label if hit else None


@dataclass(frozen=True, slots=True)
class VirtualDepthFrame:
    sample_us: int
    received_us: int
    depth_mm: tuple[int | None, ...]


class VirtualDeskHead:
    """Full Head implementation emitting real-shaped v2 pose, aux, and camera evidence."""

    provenance_source: str = "virtual"

    def __init__(
        self, robot_id: str, world: VirtualDeskWorld, *, clock: Callable[[], float] | None = None,
    ) -> None:
        self._clock = clock
        self._last_tick_ms = int(clock() * 1000) if clock else 0
        self.id = robot_id
        self.world = world
        self.current_face: str = "neutral"
        self.speech_envelope: float = 0.0
        self.face_events: list[tuple[str, float]] = []
        self.expression_style: dict[str, object] | None = None
        self.commands: list[str] = []
        self._pose_seq = 0
        self.pose_fence = PoseFence(robot_id)
        self._pose_lock = asyncio.Lock()
        self._camera_seq = 0
        self.motion_epoch = 0
        self._aux_seq = 0
        self._last_camera_us = 0
        self._last_camera_jpeg: bytes | None = None

    def sync_world(self) -> None:
        # Interactive sessions use elapsed time. Replays drive the same physics explicitly.
        if self._clock:
            now = int(self._clock() * 1000)
            if now > self._last_tick_ms:
                self.world.step(now - self._last_tick_ms)
                self._last_tick_ms = now
                return
        self.world._sample_instruments()  # Replays may advance the clock directly.

    @property
    def servos_attached(self) -> bool:
        return self.world.lift_attached or self.world.grip_attached

    async def status(self) -> dict[str, object]:
        self.sync_world()
        now_ms = self.world.clock.now_ms
        watchdog_ms = self.world._apply_watchdog(now_ms)
        ready, fault = self.world._enforce_interlocks()
        samples = self.world._samples
        critical = samples.range_fields(now_ms, 0, 5)
        if (not ready or critical["valid_mask"] != 31) and self.world.retire_survey is not None:
            self.world.retire_survey()
        return {
            "robot_id": self.id,
            "provenance_source": self.provenance_source,
            "armed": self.world.armed,
            "motor": {"m0": self.world.motor[0], "m1": self.world.motor[1]},
            "drive_ms": max(0, self.world.drive_deadline_ms - now_ms),
            "servo": {
                "position_source": "commanded",
                "attached": self.servos_attached,
                "grip": self.world.grip_angle,
                "grip_target": self.world.grip_angle,
                "lift": self.world.lift_angle,
                "lift_target": self.world.lift_angle,
                "settled": True,
            },
            "watchdog_ms": watchdog_ms if self.world.armed else 0,
            "ranges": critical,
            # Share the body epoch without inventing an inertial measurement.
            "imu": {"boot_id": self.world.body_boot, "valid": False},
            "side_ranges": {
                "provenance_source": self.provenance_source,
                "boot_id": self.world.body_boot,
                **samples.range_fields(now_ms, 5, 8),
                "sample_ms": [r.at_ms & 0xffffffff if r else 0 for r in samples.tof[5:]],
                "motion_certified": False,
            },
            "safety": {
                "required": True,
                "ready": ready,
                "fault": fault,
                "sensor": (
                    255
                    if self.world.cliff_fault_sensor is None
                    else self.world.cliff_fault_sensor
                ),
            },
        }

    async def optics_status(self) -> dict:
        self.sync_world()
        samples = self.world._samples
        fields = samples.range_fields(self.world.clock.now_ms, 0, 8, optical=True)
        fields.pop("mm")
        fields.update(
            signal_97=[r.signal_97 if r else 0 for r in samples.tof],
            ambient_97=[r.ambient_97 if r else 0 for r in samples.tof],
            motor_authorized=False, physical_qualified=False,
        )
        result = validate_optics({"robot_id": self.id, "optics": fields}, self.id, elapsed_ms=0)
        return {**result, "provenance_source": self.provenance_source}

    async def pose(self) -> dict[str, object]:
        self.sync_world()
        self._pose_seq += 1
        lifted = self.world.lifted_off_desk
        return {
            "robot_id": self.id,
            "v": 2,
            "body_boot": self.world.body_boot,
            "origin": 0 if lifted else self.world.origin,
            "seq": self._pose_seq,
            "sample_us": self.world.clock.now_us,
            "x_mm": round(self.world.x_mm),
            "y_mm": round(self.world.y_mm),
            "yaw_mrad": round(self.world.yaw_mrad),
            "quality": "unavailable" if lifted else "valid",
            "heading_quality": "unavailable" if lifted else "valid",
            "xy_quality": "unavailable" if lifted else "valid",
            "head_boot": self.world.head_boot,
        }

    async def pose_status(self) -> PoseReceipt:
        """Admit the actual virtual body sample through the normal pose decoder."""
        async with self._pose_lock:
            started_at = time.monotonic()
            generation = self.pose_fence.generation
            previous = self.pose_fence.last
            try:
                self.sync_world()
                if (
                    self._clock is not None and previous is not None
                    and previous.body_boot == self.world.body_boot
                    and previous.sample_us == self.world.clock.now_us
                ):
                    # Interactive physics advances in milliseconds. Wait for the
                    # next real tick, never advance the source clock to pass the fence.
                    await asyncio.sleep(0.001)
                data = await self.pose()
            except (Exception, asyncio.CancelledError):
                self.pose_fence.invalidate("pose_transport_unavailable")
                raise
            if (
                previous is not None and data["body_boot"] == previous.body_boot
                and data["sample_us"] == previous.sample_us
            ):
                self.pose_fence.invalidate("pose_sample_not_advanced")
                raise HeadError("Pose sample has not advanced")
            try:
                return self.pose_fence.observe(
                    data, time.monotonic(), request_started_at=started_at,
                    expected_generation=generation,
                )
            except PoseError as exc:
                raise HeadError(f"Rejected pose receipt: {exc}") from exc

    async def ir_status(self) -> dict[str, object]:
        """Read the last terminal NEC burst seen by each independent receiver."""
        self.sync_world()
        samples = self.world._samples
        d = self.world.dock
        now = self.world.clock.now_ms
        code = dock_beacon_code(d.beacon_id)
        data = {
            "provenance_source": self.provenance_source,
            "robot_id": self.id, "motor_authorized": False,
            "charging_authorized": False, "physical_qualified": False,
        }
        for side, receiver, visible in (
            ("left", samples.left_ir, d.left_ir), ("right", samples.right_ir, d.right_ir),
        ):
            age = min(now - receiver.at_ms, 0xffffffff) if receiver.seq else 0xffffffff
            valid = d.observing and visible and age <= DOCK_OBSERVATION_MAX_AGE_MS
            data[f"{side}_seq"] = receiver.seq
            data[f"{side}_age_ms"] = age
            data[f"{side}_valid"] = valid
            data[f"{side}_code"] = code if valid else 0
        match = (
            data["left_valid"] and data["right_valid"]
            and abs(samples.left_ir.at_ms - samples.right_ir.at_ms) <= 120
        )
        data.update(match=match, code=code if match else 0)
        return validate_ir(data, self.id, require_receiver_codes=True)

    async def aux_status(self) -> dict[str, object]:
        self.sync_world()
        self._aux_seq += 1
        seq = self._aux_seq
        w = self.world
        d = w.dock
        samples = w._samples
        dock_age = min(w.clock.now_ms - samples.dock.at_ms, 0xffffffff)
        # shunt_uv = pack_ma * 5 to match aux._validate_pack_current()
        pack_ma = samples.pack_ma
        shunt_uv = pack_ma * 5
        dock_valid = bool(d.observing)
        return {
            "robot_id": self.id,
            "provenance_source": self.provenance_source,
            "pulse": {
                "present": True,
                "valid": True,
                "part_id": 0x15,
                "red": 1200,
                "ir": 1400,
                "age_ms": 20,
                "seq": seq,
                "bpm": None,
                "medical": False,
            },
            "angles": {
                "present_mask": 7,
                "valid_mask": 7,
                "raw": [2048, 2048, 2048],
                "magnet": [0x20, 0x20, 0x20],
                "boot_id": w.body_boot,
                "seq": [seq, seq, seq],
                "age_ms": [20, 20, 20],
            },
            "force": {
                "adc": [150, w.jaw_force_raw],
                "valid": True,
                "calibrated": False,
                "boot_id": w.body_boot,
                "jaw_seq": seq,
                "jaw_age_ms": 20,
                "jaw_valid": True,
                "belly_seq": seq,
                "belly_age_ms": 20,
                "belly_valid": True,
            },
            "climate": {
                "temp_centi": 2350,
                "rh_centi": 4400,
                "valid": True,
                "seq": seq,
                "age_ms": 50,
            },
            "power": {
                "cell_mv": samples.cell_mv,
                "soc_centi": samples.soc_centi,
                "bus_mv": 5000 if d.seated and d.observing else w.cell_mv,
                "shunt_uv": shunt_uv,
                "fuel_valid": True,
                "monitor_valid": True,
                "current_calibrated": False,
                "fuel_seq": samples.fuel.seq,
                "fuel_age_ms": w.clock.now_ms - samples.fuel.at_ms,
                "pack_ma": pack_ma,
                "pack_valid": dock_valid,
                "pack_seq": samples.pack.seq,
                "pack_age_ms": min(w.clock.now_ms - samples.pack.at_ms, 0xffffffff),
            },
            "proximity": {
                "raw": 40,
                "valid": True,
                "saturated": False,
                "seq": seq,
                "age_ms": 20,
                "gesture": 0,
                "gesture_events": 0,
                "g_age_ms": 20,
                "boot_id": w.body_boot,
            },
            "dock": {
                "present": dock_valid,
                "valid": dock_valid,
                "left_seated": d.left_seated if dock_valid else False,
                "right_seated": d.right_seated if dock_valid else False,
                "input_good": d.contact if dock_valid else False,
                "charge_indicated": d.verified_charging,
                "charging_verified": False,
                "seq": samples.dock.seq,
                "age_ms": dock_age,
            },
        }

    async def command(self, command: str) -> dict[str, object]:
        self.sync_world()
        op = validate_command(command)
        self.commands.append(command)
        del self.commands[:-1000]
        w = self.world
        now_ms = w.clock.now_ms
        w._apply_watchdog(now_ms)
        control = op in {"arm", "armdrive", "armlift", "drive", "lift", "grip", "keepalive"}
        if control:
            ready, _ = w._enforce_interlocks()
            if not ready:
                raise HeadError("Virtual body safety interlock latched")
        if op in {"arm", "armdrive", "armlift"}:
            if (op == "armdrive" and self.servos_attached) or (
                op == "armlift" and w.grip_attached
            ):
                raise HeadError("Body retains actuator PWM; preserve its hold")
            self.motion_epoch += 1
            w.armed = True
            w.stop_motion()
            if op == "arm":
                w.lift_attached = True
                w.grip_attached = True
            elif op == "armlift":
                w.lift_attached = True
        elif op == "disarm":
            w.force_disarm()
        elif op == "halt":
            # Terminal wheel stop retains the holding servo PWM.
            w.stop_motion()
            w.armed = False
        elif op == "stop":
            w.stop_motion()
        elif op in {"drive", "lift", "grip", "keepalive"} and not w.armed:
            raise HeadError("Body disarmed")
        if (op == "lift" and not w.lift_attached) or (op == "grip" and not w.grip_attached):
            raise HeadError("Actuator disarmed")
        if op == "drive":
            left, right, duration = drive_arguments(command)
            w._set_drive(left, right, now_ms + duration)
        elif op == "grip":
            angle = int(command.split()[1])
            w.grip_angle = angle
            if angle >= 95:
                w.close_jaws()
            else:
                w.release_object()
        elif op == "lift":
            angle = int(command.split()[1])
            if angle >= 95 and w.force_excess:
                raise HeadError("Excess jaw force prevents lift")
            w.lift_angle = angle
        if control or (op == "stop" and w.armed):
            w.last_control_ms = now_ms
        return {"ok": True, "reply": expected_ack(command), "robot_id": self.id}

    @property
    def survey_revision(self) -> int:
        return self.world.survey_revision

    def on_survey_retired(self, callback: Callable[[], None] | None) -> None:
        self.world.retire_survey = callback

    def depth_frame(self) -> VirtualDepthFrame:
        self.sync_world()
        sample_us = self.world.clock.now_us
        depths = self.world.measure_local_depth()
        return VirtualDepthFrame(sample_us, int(time.monotonic() * 1_000_000), depths)

    @property
    def camera_identity(self) -> tuple[int, int, int]:
        return self.world.head_boot, self._camera_seq, self._last_camera_us

    async def snapshot(self) -> bytes:
        self.sync_world()
        self._camera_seq += 1
        self._last_camera_us = self.world.clock.now_us
        jpeg = self.world.render_pet_camera()
        self._last_camera_jpeg = jpeg
        return jpeg

    async def capture_stationary_frame(
        self,
        fence: PoseFence,
        *,
        session_id: str,
        turn_id: str,
        origin_id: str,
        epoch: int,
        anchor_id: str,
        calibration_id: str,
        host_boot_id: str,
        camera_grant: int,
        replay_previous_jpeg: bool = False,
    ) -> VerifiedStationaryCapture:
        """Capture and verify a frame through production `spatial_capture`."""
        before_raw = await self.pose()
        before_s = self.world.clock.now_s
        before = fence.observe(before_raw, before_s, request_started_at=before_s)
        prev_cam = (self.world.head_boot, self._camera_seq, self._last_camera_us)
        # Advance past optical lag window so before pose strictly precedes earliest image time.
        self.world.clock.advance_ms(90)
        if replay_previous_jpeg and self._last_camera_jpeg is not None:
            jpeg = self._last_camera_jpeg
        else:
            jpeg = await self.snapshot()
        cam_us = self._last_camera_us
        cam_received_s = self.world.clock.now_s
        # Advance past body lag window so after pose strictly bounds latest image time.
        self.world.clock.advance_ms(130)
        after_raw = await self.pose()
        after_s = self.world.clock.now_s
        after = fence.observe(after_raw, after_s, request_started_at=after_s)
        frame = DetectorFrame(
            robot_id=self.id,
            session_id=session_id,
            turn_id=turn_id,
            origin_id=origin_id,
            epoch=epoch,
            anchor_id=anchor_id,
            calibration_id=calibration_id,
            camera_boot=self.world.head_boot,
            host_boot_id=host_boot_id,
            camera_grant=camera_grant,
            frame_seq=self._camera_seq,
            captured_us=cam_us,
            received_us=self.world.clock.now_us,
            seen_at_wall_s=self.world.clock.now_s,
            jpeg=jpeg,
        )
        return capture_stationary_frame(
            frame=frame,
            fence=fence,
            before=before,
            after=after,
            previous_camera=prev_cam,
            camera=(self.world.head_boot, self._camera_seq, cam_us),
            camera_received_at=cam_received_s,
            stream_generation_before=1,
            stream_generation_after=1,
            motion_epoch_before=self.world.world_epoch,
            motion_epoch_after=self.world.world_epoch,
            disarmed_before=not self.world.armed,
            disarmed_after=not self.world.armed,
            now=after_s,
        )

    async def face_event(self, event: str) -> dict[str, object]:
        if type(event) is not str or not event.strip():
            raise ValueError("face_event requires a non-empty event name")
        clean = event.strip()[:48]
        self.current_face = simulated_face_state(clean)
        self.face_events.append((clean, self.world.clock.now_s))
        del self.face_events[:-1000]
        return {"ok": True, "robot_id": self.id, "event": clean, "face": self.current_face}

    async def set_expression_style(self, style: object) -> dict[str, object]:
        if hasattr(style, "as_dict"):
            payload = dict(style.as_dict())
        elif isinstance(style, Mapping):
            payload = dict(style)
        else:
            raise ValueError("Unsupported expression style payload")
        self.expression_style = payload
        return {"ok": True, "robot_id": self.id, "expression_style": dict(payload)}

    def set_speech_envelope(self, level: float) -> float:
        if type(level) not in (int, float) or not math.isfinite(float(level)):
            raise ValueError("speech_envelope must be a finite number")
        clamped = max(0.0, min(1.0, float(level)))
        self.speech_envelope = clamped
        return clamped


@dataclass(frozen=True, slots=True)
class ActiveDeviceSession:
    robot_id: str
    device_id: str
    session_epoch: int
    provenance_source: str
    head: Any


class DeviceSessionManager:
    """Single-pet body handoff owner: swaps devices while keeping pet identity intact."""

    def __init__(
        self, initial: Mapping[str, tuple[str, str, Any]] | None = None,
    ) -> None:
        self._sessions: dict[str, ActiveDeviceSession] = {}
        for robot_id, (device_id, prov, head) in (initial or {}).items():
            self._sessions[robot_id] = ActiveDeviceSession(
                robot_id=robot_id,
                device_id=device_id,
                session_epoch=1,
                provenance_source=prov,
                head=head,
            )

    def current(self, robot_id: str) -> ActiveDeviceSession | None:
        return self._sessions.get(robot_id)

    def is_session_current(
        self, robot_id: str, device_id: str, session_epoch: int,
    ) -> bool:
        active = self._sessions.get(robot_id)
        return (
            active is not None
            and active.device_id == device_id
            and active.session_epoch == session_epoch
        )

    def swap_device(
        self,
        robot_id: str,
        *,
        new_head: Any,
        new_device_id: str | None = None,
        provenance_source: str = "virtual",
        runtime: Any = None,
    ) -> ActiveDeviceSession:
        """Retire prior session authority, require fresh Motion tap, preserve memory."""
        if getattr(new_head, "id", robot_id) != robot_id:
            raise ValueError("Body belongs to a different pet")
        prev = self._sessions.get(robot_id)
        next_epoch = (prev.session_epoch + 1) if prev is not None else 1
        dev_id = new_device_id or f"dev-{uuid.uuid4().hex[:8]}"
        session = ActiveDeviceSession(
            robot_id=robot_id,
            device_id=dev_id,
            session_epoch=next_epoch,
            provenance_source=provenance_source,
            head=new_head,
        )
        if runtime is not None:
            runtime.settings.robot(robot_id).motion_enabled = False
            spatial = getattr(runtime, "spatial", None)
            if spatial is not None:
                spatial.invalidate_robot(robot_id, reason="device_handoff")
            media = getattr(runtime, "virtual_media", None)
            if media is not None:
                media.retire_device(robot_id)
            pet = runtime.pet
            turn = pet.turn_states[robot_id]
            turn.finish(turn.on_stop().value)
            for owner in (runtime, getattr(runtime, "coordinator", None), pet):
                heads = getattr(owner, "heads", None)
                if isinstance(heads, dict):
                    heads[robot_id] = new_head
        self._sessions[robot_id] = session
        return session
