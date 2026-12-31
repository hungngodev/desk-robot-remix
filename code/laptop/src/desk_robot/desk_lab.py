"""Optional MuJoCo sensor rig. Positions enter in mm, MuJoCo operates in metres."""

from __future__ import annotations

import json
import math
from functools import cache
from importlib.resources import files
from io import BytesIO
from threading import local
from xml.etree.ElementTree import Element, SubElement, tostring

import numpy as np
from PIL import Image

from .virtual_desk import (
    _MAX_TOF_MM,
    _MIN_TOF_MM,
    FLOOR_TOF_HEIGHT_MM,
    JAW_CENTER_MM,
    JAW_HALF_LENGTH_MM,
    JAW_HALF_WIDTH_MM,
    JAW_SIDE_MM,
    PET_CAMERA_FOV_Y,
    PET_CAMERA_HEIGHT,
    PET_CAMERA_PITCH,
    PET_CAMERA_WIDTH,
    PET_CAMERA_X_MM,
    PET_CAMERA_Z_MM,
    VirtualDeskWorld,
)


def _metres(*values: float) -> str:
    return " ".join(str(v / 1000) for v in values)


class LabDesk(VirtualDeskWorld):
    """Use one 3D scene for all eight sensors and the fixed onboard camera."""

    _layout = None
    # MuJoCo frees GL resources in the current context. Close the old view
    # before creating another on this thread, even when alternating pets.
    _camera = local()

    def __post_init__(self) -> None:
        import mujoco

        self._mj = mujoco
        self._view_options = mujoco.MjvOption()
        # The yellow diagnostic ray can join a wrapper to the chassis in the JPEG.
        self._view_options.flags[mujoco.mjtVisFlag.mjVIS_RANGEFINDER] = False
        super().__post_init__()

    def _scene(self):
        objects = []
        for obj in self.objects.values():
            if not obj.occluded:
                held = obj.name == self.held_object
                xy = self._held_xy if held else (obj.x_mm, obj.y_mm)
                yaw = self._held_yaw_mrad if held else obj.yaw_mrad
                objects.append((obj.shape, xy, yaw, obj.color_rgb, obj.radius_mm, held))
        layout = (
            self.width_mm,
            self.height_mm,
            self.radius_mm,
            tuple(self.obstacles.values()),
            self.floor_sites_mm(),
            tuple(objects),
            self.dock.x_mm,
            self.dock.y_mm,
        )
        if layout != self._layout:
            model = self._compile(objects)
            self.release_camera()
            self._data = self._mj.MjData(model)
            self._model = model
            self._layout = layout
        data = self._data
        half = self.yaw_mrad / 2000
        data.mocap_pos[0] = (
            self.x_mm / 1000,
            self.y_mm / 1000,
            0.15 if self.lifted_off_desk else 0,
        )
        data.mocap_quat[0] = (math.cos(half), 0, 0, math.sin(half))
        data.mocap_pos[1] = data.mocap_pos[0]
        data.mocap_pos[1, 2] += self.jaw_lift_mm / 1000
        data.mocap_quat[1] = data.mocap_quat[0]
        self._mj.mj_forward(self._model, data)
        return data

    def _compile(self, objects):
        scene = Element("mujoco")
        visual = SubElement(scene, "visual")
        SubElement(visual, "global", offwidth="960", offheight="720")
        SubElement(visual, "headlight", ambient=".65 .65 .65", diffuse=".35 .35 .35")
        assets = SubElement(scene, "asset")
        SubElement(
            assets,
            "mesh",
            name="wrapper",
            scale=".014 .014 .014",
            vertex="1 0 0 -1 0 0 0 1 0 0 -1 0 0 0 1 0 0 -1",
        )
        body = SubElement(scene, "worldbody")
        cx, cy = self.width_mm / 2, self.height_mm / 2
        SubElement(
            body,
            "geom",
            type="box",
            pos=_metres(cx, cy, -10),
            size=_metres(cx, cy, 10),
            rgba=".84 .81 .77 1",
        )
        SubElement(body, "camera", name="observer", pos=_metres(cx, cy, 900), fovy="45")
        SubElement(
            body,
            "geom",
            type="box",
            pos=_metres(self.dock.x_mm, self.dock.y_mm, 25),
            size=".018 .06 .025",
            rgba=".2 .25 .28 1",
        )
        for block in self.obstacles.values():
            x, y = block.width_mm / 2, block.height_mm / 2
            SubElement(
                body,
                "geom",
                type="box",
                pos=_metres(block.x_mm + x, block.y_mm + y, 55),
                size=_metres(x, y, 55),
                rgba=".38 .4 .42 1",
            )
        rig = SubElement(body, "body", name="pip", mocap="true")
        jaws = SubElement(body, "body", name="jaws", mocap="true")
        for shape, (x, y), yaw, rgb, radius, held in objects:
            # Keep every part in object coordinates. A grasp changes only
            # the parent and the object's transform relative to that parent.
            half = yaw / 2000
            parent = SubElement(
                jaws if held else body, "frame", pos=_metres(x, y, 0),
                quat=f"{math.cos(half)} 0 0 {math.sin(half)}",
            )
            color = " ".join(str(c / 255) for c in rgb) + " 1"
            if shape == "candy":
                SubElement(
                    parent, "geom", type="mesh", mesh="wrapper", pos=_metres(0, 0, 14), rgba=color
                )
                continue
            if shape == "tape":
                for i in range(16):
                    points = [
                        (0, 0.8 * radius * math.sin(t), radius * (1 + 0.8 * math.cos(t)))
                        for t in (i * math.pi / 8, (i + 1) * math.pi / 8)
                    ]
                    SubElement(
                        parent,
                        "geom",
                        type="capsule",
                        size=_metres(radius * 0.2),
                        fromto=_metres(*points[0], *points[1]),
                        rgba=color,
                    )
                continue
            if shape == "key":
                SubElement(
                    parent,
                    "geom",
                    type="cylinder",
                    size=".011 .002",
                    pos=_metres(0, 17, 2),
                    rgba=color,
                )
                for offset in (-18, -11):
                    SubElement(
                        parent,
                        "geom",
                        type="box",
                        size=".005 .002 .002",
                        pos=_metres(6, offset, 2),
                        rgba=color,
                    )
            kind, size, z = {
                "key": ("box", _metres(4, radius, 2), 2),
                "block": ("box", _metres(radius, radius, radius), radius),
            }[shape]
            SubElement(parent, "geom", type=kind, pos=_metres(0, 0, z), size=size, rgba=color)
        SubElement(
            rig,
            "geom",
            type="cylinder",
            size=_metres(self.radius_mm, 28),
            pos="0 0 .028",
            rgba=".18 .23 .26 1",
        )
        # The whole lab head sits back so the lens can see the lift at x = 80 mm.
        head_x = PET_CAMERA_X_MM - 28
        SubElement(
            rig, "geom", type="box", size=".027 .028 .027",
            pos=_metres(head_x, 0, 84), rgba=".94 .96 1 1",
        )
        SubElement(
            rig, "camera", name="eyes", pos=_metres(PET_CAMERA_X_MM, 0, PET_CAMERA_Z_MM),
            xyaxes=f"0 -1 0 {math.sin(PET_CAMERA_PITCH)} 0 {math.cos(PET_CAMERA_PITCH)}",
            fovy=str(PET_CAMERA_FOV_Y),
        )
        for side in (-1, 1):
            SubElement(
                rig,
                "geom",
                type="box",
                size=".038 .009 .018",
                pos=_metres(0, side * 49, 18),
                rgba=".13 .15 .18 1",
            )
            SubElement(
                jaws,
                "geom",
                type="box",
                size=_metres(JAW_HALF_LENGTH_MM, JAW_HALF_WIDTH_MM, 7),
                pos=_metres(JAW_CENTER_MM, side * JAW_SIDE_MM, 9),
                rgba=".31 .36 .40 1",
            )
        sensors = SubElement(scene, "sensor")
        for i, axis in enumerate(("1 0 0", "0 1 0", "0 -1 0", "-1 0 0")):
            name = f"range{i}"
            SubElement(rig, "site", name=name, pos="0 0 .032", zaxis=axis, rgba="0 0 0 0")
            SubElement(sensors, "rangefinder", site=name)
        for i, (x, y) in enumerate(self.floor_sites_mm()):
            name = f"floor{i}"
            pos = _metres(x, y, FLOOR_TOF_HEIGHT_MM)
            SubElement(rig, "site", name=name, pos=pos, zaxis="0 0 -1", rgba="0 0 0 0")
            SubElement(sensors, "rangefinder", site=name)
        return self._mj.MjModel.from_xml_string(tostring(scene, encoding="unicode"))

    def measure_ranges_mm(self) -> tuple[int, list[int]]:
        distances = self._scene().sensordata[:4]
        mm = [
            -1
            if i in self.range_fault_lanes
            else _MAX_TOF_MM
            if d < 0
            else min(_MAX_TOF_MM, max(_MIN_TOF_MM, round(d * 1000)))
            for i, d in enumerate(distances)
        ]
        return mm[0], mm[1:]

    def measure_floor_safe(self) -> list[bool]:
        lanes_mm = (float(d) * 1000 for d in self._scene().sensordata[4:])
        return [
            safe and _MIN_TOF_MM <= mm <= _MAX_TOF_MM and abs(mm - FLOOR_TOF_HEIGHT_MM) < 5
            for safe, mm in zip(super().measure_floor_safe(), lanes_mm, strict=True)
        ]

    def render_pet_camera(
        self, width: int = PET_CAMERA_WIDTH, height: int = PET_CAMERA_HEIGHT,
    ) -> bytes:
        return self._render("eyes", width, height)

    def observer_view(self) -> bytes:
        return self._render("observer", 960, 720)

    def release_camera(self) -> None:
        view = getattr(self._camera, "view", None)
        if view is not None and view.model is getattr(self, "_model", None):
            view.close()
            self._camera.view = None

    def _render(self, camera: str, width: int, height: int) -> bytes:
        data = self._scene()
        view = getattr(self._camera, "view", None)
        if view is not None and (
            view.model is not self._model or (view.width, view.height) != (width, height)
        ):
            view.close()
            self._camera.view = view = None
        if view is None:
            self._camera.view = view = self._mj.Renderer(self._model, height=height, width=width)
        view.update_scene(data, camera=camera, scene_option=self._view_options)
        frame = view.render()
        out = BytesIO()
        Image.fromarray(frame).save(out, "JPEG", quality=95)
        return out.getvalue()


def pickup_features(jpeg: bytes, box: tuple[float, float, float, float]) -> np.ndarray:
    """Preserve aspect and include the occluding edges around a proposed grasp."""
    import cv2

    x0, y0, x1, y1 = box
    side = round(max(x1 - x0, y1 - y0) * 4 / 3)
    center = ((x0 + x1 - 1) / 2, (y0 + y1 - 1) / 2)
    with Image.open(BytesIO(jpeg)) as frame:
        chip = cv2.getRectSubPix(np.asarray(frame.convert("RGB")), (side, side), center)
    gray = cv2.cvtColor(chip, cv2.COLOR_RGB2GRAY)
    patch = cv2.resize(gray, (32, 32), interpolation=cv2.INTER_AREA)
    hog = cv2.HOGDescriptor((32, 32), (16, 16), (8, 8), (8, 8), 9)
    features = hog.compute(patch).ravel()
    return features / max(np.linalg.norm(features), 1e-12)


@cache
def _pickup_models() -> dict[str, list[float]]:
    return json.loads(files(__package__).joinpath("lab_pickup.json").read_text(encoding="utf-8"))


def confirm_lab_pickup(jpeg: bytes, box: tuple[float, float, float, float], query: str) -> bool:
    """Score the first grounded view only. A raised target has different geometry."""
    model = _pickup_models().get(query.split()[-1])
    if model is None:
        return False
    bias, *weights = model
    return bool(pickup_features(jpeg, box) @ np.asarray(weights, dtype=np.float32) + bias > 0)
