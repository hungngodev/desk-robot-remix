from __future__ import annotations

import os
import re
import secrets
import threading
import time
import tomllib
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from ipaddress import ip_address
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlparse
from weakref import ReferenceType, ref

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StrictBool,
    ValidationError,
    field_validator,
    model_validator,
)

from .fleet_identity import device_identity_key, valid_unique_robot_ids
from .private_files import read_private_env as read_private_env
from .realtime_omni_protocol import pet_name_key
from .serial_device import is_local_serial_path

ModelApiFormat = Literal["ollama", "openai"]
DEFAULT_MODEL_ENDPOINT_URL = "http://127.0.0.1:11434"
DEFAULT_MODEL_NAME = "qwen3:8b"


def is_local_endpoint(url: str) -> bool:
    """Return whether the model endpoint names this machine's loopback interface."""
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return False
    host = parsed.hostname.rstrip(".").casefold()
    if host == "localhost":
        return True
    try:
        addr = ip_address(host)
    except ValueError:
        return False
    mapped = getattr(addr, "ipv4_mapped", None)
    if mapped is not None:
        addr = mapped
    return str(addr) in {"127.0.0.1", "::1"}


@dataclass(frozen=True, slots=True)
class ModelEndpointConfig:
    """Single model endpoint descriptor (100% local by default)."""

    url: str = DEFAULT_MODEL_ENDPOINT_URL
    model: str = DEFAULT_MODEL_NAME
    api_format: ModelApiFormat = "ollama"
    api_key_env: str | None = None

    @property
    def is_local(self) -> bool:
        return is_local_endpoint(self.url)

CredentialEnvName = Annotated[str, Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$")]
LocalClockTime = Annotated[
    str, Field(strict=True, min_length=5, max_length=5,
               pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$"),
]


def mac_local_hhmm() -> str:
    """Mac wall time at minute precision, following local zone and DST."""
    return time.strftime("%H:%M", time.localtime())


def quiet_hours_active(schedule: tuple[str, str] | None) -> bool:
    """Use the Mac's real local wall clock, including midnight and DST."""
    if schedule is None:
        return False
    start, end = schedule
    now = mac_local_hhmm()
    if start < end:
        return start <= now < end
    return now >= start or now < end


def _head_host(url: str) -> str:
    host = (urlparse(url).hostname or "").rstrip(".").casefold()
    try:
        address = ip_address(host)
    except ValueError:
        return host
    # IPv4-mapped IPv6 is another spelling of the same physical address.
    return str(getattr(address, "ipv4_mapped", None) or address)


def _require_service_url(value: str, name: str) -> None:
    """Parse enabled service endpoints before any client can use credentials."""
    try:
        endpoint = urlparse(value)
        port = endpoint.port
        valid = (
            endpoint.scheme in {"http", "https"} and bool(endpoint.hostname)
            and endpoint.username is None and endpoint.password is None
            and not endpoint.query and not endpoint.fragment
            and not any(char.isspace() or ord(char) < 32 for char in value)
            and port != 0 and not endpoint.netloc.endswith(":")
        )
    except ValueError:
        valid = False
    if not valid:
        raise ValueError(f"{name} must have a valid http(s) hostname and port")


def _require_boolean_assignment(model: BaseModel, name: str, value: object) -> None:
    field = type(model).model_fields.get(name)
    if field is not None and field.annotation is bool and type(value) is not bool:
        raise ValueError(f"{name} must be a boolean")


class BellySqueezeCommissioning(BaseModel):
    """Disarmed no-motion AIN0 divider commissioning bounds (never Newtons)."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)
    unloaded_min_raw: int = Field(strict=True, ge=0, le=26399)
    unloaded_max_raw: int = Field(strict=True, ge=0, le=26399)
    squeezed_min_raw: int = Field(strict=True, ge=0, le=26399)
    squeezed_max_raw: int = Field(strict=True, ge=0, le=26399)
    polarity: Literal[1, -1]
    max_noise_spread_raw: int = Field(strict=True, ge=1, le=2000)
    fitted_span_min_raw: int = Field(strict=True, ge=0, le=26399)
    fitted_span_max_raw: int = Field(strict=True, ge=1, le=26399)

    @model_validator(mode="after")
    def _validate_bands(self) -> BellySqueezeCommissioning:
        if self.unloaded_min_raw > self.unloaded_max_raw:
            raise ValueError("unloaded_min_raw must not exceed unloaded_max_raw")
        if self.squeezed_min_raw > self.squeezed_max_raw:
            raise ValueError("squeezed_min_raw must not exceed squeezed_max_raw")
        if self.unloaded_max_raw - self.unloaded_min_raw > self.max_noise_spread_raw:
            raise ValueError("Unloaded AIN0 spread exceeds max_noise_spread_raw")
        if self.squeezed_max_raw - self.squeezed_min_raw > self.max_noise_spread_raw:
            raise ValueError("Squeezed AIN0 spread exceeds max_noise_spread_raw")
        if self.fitted_span_min_raw >= self.fitted_span_max_raw:
            raise ValueError("fitted_span_min_raw must be below fitted_span_max_raw")
        low = min(self.unloaded_min_raw, self.squeezed_min_raw)
        high = max(self.unloaded_max_raw, self.squeezed_max_raw)
        if low < self.fitted_span_min_raw or high > self.fitted_span_max_raw:
            raise ValueError("Commissioning bands must lie inside fitted AIN0 span")
        gap = (
            self.squeezed_min_raw - self.unloaded_max_raw
            if self.polarity == 1
            else self.unloaded_min_raw - self.squeezed_max_raw
        )
        if gap <= 0 or gap < self.max_noise_spread_raw:
            raise ValueError("AIN0 unloaded and squeezed bands must separate by noise spread")
        return self

    def threshold_allowed(self, threshold: int) -> bool:
        """True only when threshold sits inside the fitted span and polarity gap."""
        if (
            type(threshold) is not int
            or not self.fitted_span_min_raw <= threshold <= self.fitted_span_max_raw
        ):
            return False
        if self.polarity == 1:
            return self.unloaded_max_raw < threshold <= self.squeezed_min_raw
        return self.squeezed_max_raw <= threshold < self.unloaded_min_raw


def renamed_character(character: str, old: str, new: str) -> str:
    prefix = f"You are {old},"
    if character.startswith(prefix):
        return f"You are {new}," + character[len(prefix):]
    return character


class RobotConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)
    _motion_toggle_generation: int = PrivateAttr(default=0)
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    name: str
    persona: str = "You are a desk robot."
    preferences: tuple[str, ...] = ()
    head_url: str = "http://127.0.0.1:8081"
    token_env: CredentialEnvName
    # The bridge uses literal identity matching; only an empty string is unmapped.
    device_id: str = Field(default="", pattern=r"^\S*$")
    motion_enabled: StrictBool = False
    # Set only after verifying installed driver, wiring, and flashed WROOM.
    motor_backend: Literal["stepper_28byj48", "dc_pwm_guarded"] | None = None
    # Optional physical sensor-triggered interactions. None means NOT calibrated.
    nose_twist_threshold_counts: int | None = Field(default=None, strict=True, ge=80, le=1800)
    # AIN0 3.3 V divider rail is ~26400 counts at 125 uV/count.
    squeeze_raw_threshold: int | None = Field(default=None, strict=True, ge=100, le=26399)
    squeeze_raw_commissioning: BellySqueezeCommissioning | None = None
    proximity_near_raw_threshold: int | None = Field(default=None, strict=True, ge=25, le=245)
    battery_low_percent: int = Field(default=20, strict=True, ge=5, le=40)
    # Calibrate against raw paw IR readings. Reflectance cannot establish touch.
    paw_contact_ir_raw_threshold: int | None = Field(default=None, strict=True, ge=1000, le=250000)
    # Ambient change thresholds use actual SHT41 readings, never guessed room conditions.
    ambient_temp_change_centi: int | None = Field(default=None, strict=True, ge=100, le=2000)
    ambient_humidity_change_centi: int | None = Field(default=None, strict=True, ge=500, le=3000)
    # Only opt-in after observing repeatable BMP280 readings in the actual shell.
    bmp280_pressure_change_pa: int | None = Field(default=None, strict=True, ge=100, le=5000)
    handling_tilt_threshold_deg: int = Field(default=38, strict=True, ge=25, le=75)
    handling_shake_delta_mg: int = Field(default=550, strict=True, ge=300, le=1400)
    side_near_threshold_mm: int | None = Field(default=None, strict=True, ge=35, le=1000)
    calibration: Path | None = None
    dock_calibration: Path | None = None
    side_calibration: Path | None = None
    autonomous_low_battery_dock_enabled: StrictBool = False
    # Actual AVR dock beacon is flashed per physical station. Never infer
    # an assigned dock from a pet name or from one matching IR observation.
    dock_beacon_id: int | None = Field(default=None, strict=True, ge=1, le=5)
    dock_marker_id: int | None = Field(default=None, strict=True, ge=0, le=586)
    dock_turn_sign: int | None = Field(default=None, strict=True, ge=-1, le=1)
    dock_forward_sign: int | None = Field(default=None, strict=True, ge=-1, le=1)
    voice: str = "af_heart"
    _configured_identity: tuple[str, str] | None = PrivateAttr(default=None)

    @property
    def configured_name(self) -> str:
        return self._configured_identity[0] if self._configured_identity else self.name

    def apply_identity(self, name: str | None, voice: str | None) -> None:
        if self._configured_identity is None:
            if name is None and voice is None:
                return
            self._configured_identity = self.name, self.voice
        self.name = name or self.configured_name
        self.voice = voice or self._configured_identity[1]

    @property
    def motion_toggle_generation(self) -> int:
        return self._motion_toggle_generation

    def __setattr__(self, name: str, value: object) -> None:
        _require_boolean_assignment(self, name, value)
        previous = getattr(self, "motion_enabled", None) if name == "motion_enabled" else None
        super().__setattr__(name, value)
        if (name == "motion_enabled" and previous is not None
                and value is not previous and hasattr(self, "_motion_toggle_generation")):
            self._motion_toggle_generation += 1

    @model_validator(mode="after")
    def local_http(self):
        if pet_name_key(self.name) in (None, "robot"):
            raise ValueError(
                "Pet name must start with a letter, use 1..32 letters, digits, spaces, _ or -, "
                "and cannot be the reserved address 'robot'"
            )
        if self.dock_turn_sign == 0 or self.dock_forward_sign == 0:
            raise ValueError("Dock movement polarity cannot be zero")
        if self.squeeze_raw_threshold is not None:
            if self.squeeze_raw_commissioning is None:
                raise ValueError(
                    "squeeze_raw_threshold requires squeeze_raw_commissioning evidence"
                )
            if not self.squeeze_raw_commissioning.threshold_allowed(self.squeeze_raw_threshold):
                raise ValueError(
                    "squeeze_raw_threshold must sit inside the fitted AIN0 commissioning gap"
                )
        try:
            u = urlparse(self.head_url)
            port = u.port
        except ValueError:
            # urllib may include malformed address or port text in its exception.
            raise ValueError("head_url must have a valid hostname and port") from None
        if (
            u.scheme not in ("http", "https") or not u.hostname
            or u.username is not None or u.password is not None
            or u.query or u.fragment or any(char.isspace() for char in self.head_url)
        ):
            raise ValueError("head_url must be an http(s) URL without embedded credentials")
        if port == 0:
            raise ValueError("head_url port must be nonzero")
        return self


_CONSENT_LOCK_INIT = threading.RLock()
_CONSENT_LOCKS: dict[int, tuple[ReferenceType[Settings], threading.RLock]] = {}


def _release_consent_lock(key: int, dead_ref: ReferenceType[Settings]) -> None:
    with _CONSENT_LOCK_INIT:
        entry = _CONSENT_LOCKS.get(key)
        if entry is not None and entry[0] is dead_ref:
            del _CONSENT_LOCKS[key]


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, hide_input_in_errors=True)
    # Global live camera grant covers every configured pet. Private Pydantic
    # storage never becomes a serializable configuration or model instruction.
    _camera_consent_generation: int = PrivateAttr(default=0)
    _camera_revocation_listeners: list[ReferenceType[Callable[[Settings], None]]] = PrivateAttr(
        default_factory=list,
    )
    _camera_consent_started_at: float = PrivateAttr(default=0.0)
    _voice_memory_consent_generation: int = PrivateAttr(default=0)
    _transcript_consent_generation: int = PrivateAttr(default=0)
    _voice_memory_consent_started_at: float = PrivateAttr(default=0.0)
    _transcript_consent_started_at: float = PrivateAttr(default=0.0)
    _room_station_consent_generation: int = PrivateAttr(default=0)
    _room_revocation_listeners: list[ReferenceType[Callable[[Settings], None]]] = PrivateAttr(
        default_factory=list,
    )
    _fleet_sharing_consent_generation: int = PrivateAttr(default=0)
    _fleet_social_autonomy_generation: int = PrivateAttr(default=0)
    _fleet_auto_fanout_consent_generation: int = PrivateAttr(default=0)
    robots: list[RobotConfig]
    mode: Literal["hardware", "simulation"] = "hardware"
    virtual_interactive: StrictBool = False
    virtual_world: Literal["desk", "mujoco"] = "desk"
    chat_backend: Literal["auto", "simulated", "local_model"] = "auto"
    speaker_backend: Literal["auto", "simulated", "kokoro", "virtual"] = "auto"
    scene_backend: Literal["auto", "simulated", "local_vlm"] = "auto"
    vision_backend: Literal["auto", "simulated", "yolo"] = "auto"
    coordinator_token_env: CredentialEnvName = "DESK_ROBOT_API_TOKEN"
    tools_token_env: CredentialEnvName = "DESK_ROBOT_TOOL_TOKEN"
    model_endpoint_url: str = DEFAULT_MODEL_ENDPOINT_URL
    model_name: str = DEFAULT_MODEL_NAME
    model_api_format: ModelApiFormat = "ollama"
    model_api_key_env: CredentialEnvName | None = None
    kokoro_url: str = "http://127.0.0.1:8880"
    speech_bridge_url: str = "http://127.0.0.1:8766"
    speech_bridge_token_env: CredentialEnvName = "DESK_ROBOT_SPEECH_TOKEN"
    vision_weights: Path | None = None
    vision_model: str = ""  # Explicit local Ollama VLM; never silently use a cloud model.
    # Explicit opt-ins for Xiaozhi memory, model-estimated transcripts, vision, and idle autostart.
    voice_memory_tools_enabled: StrictBool = False
    voice_transcript_memory_enabled: StrictBool = False
    voice_vision_tools_enabled: StrictBool = False
    pet_autostart_enabled: StrictBool = True
    mac_attention_enabled: StrictBool = False  # Q15 opt-in local HID/Focus collector.
    # Persisted local setup preferences restored across restarts (Q10).
    # motion_enabled ALWAYS boots False independently of these flags.
    camera_enabled: StrictBool = True
    mic_enabled: StrictBool = True
    pet_activity_min_interval_seconds: float = Field(default=30.0, strict=True, ge=5.0, le=600.0)
    pet_activity_max_interval_seconds: float = Field(default=90.0, strict=True, ge=5.0, le=600.0)
    # Optional daily local-time window; fixed for the lifetime of this config.
    pet_quiet_hours: tuple[LocalClockTime, LocalClockTime] | None = Field(
        default=None, frozen=True,
    )
    fleet_text_sharing_enabled: StrictBool = False  # Opt-in local, provenance-tagged text only.
    fleet_social_autonomy_enabled: StrictBool = False  # Opt-in pet-to-pet dialogue.
    room_station_enabled: StrictBool = False  # One explicit USB source, never an extra robot
    room_station_port: str | None = None  # Actual local /dev/tty.* device
    room_station_context_enabled: StrictBool = False  # Consent for all pets to read room facts
    # Optional actual ADC endpoints for one physical probe, never fake defaults.
    room_station_soil_dry_adc: int | None = Field(default=None, strict=True, ge=1, le=4094)
    room_station_soil_wet_adc: int | None = Field(default=None, strict=True, ge=1, le=4094)
    fleet_text_auto_fanout_enabled: StrictBool = False  # Q41 private by default.
    dock_station_markers: dict[int, int] = Field(default_factory=dict)
    vision_weights_sha256: str | None = None
    max_job_seconds: float = Field(default=45, strict=True, ge=1, le=120)
    trials_file: Path = Path("../../docs/records/physical-trials.csv")
    memory_dir: Path = Path("../data/private/memory")

    @field_validator("pet_quiet_hours")
    @classmethod
    def validate_pet_quiet_hours(cls, window: tuple[str, str] | None) -> tuple[str, str] | None:
        if window is not None and window[0] == window[1]:
            raise ValueError("Quiet hours need distinct start and end times")
        return window

    @field_validator("dock_station_markers", mode="before")
    @classmethod
    def validate_dock_station_markers(cls, value: object) -> object:
        if not isinstance(value, Mapping):
            return value
        normalized = {}
        for beacon, marker in value.items():
            # TOML table keys are strings; accept only canonical decimal IDs.
            if type(beacon) is str and beacon in ("1", "2", "3", "4", "5"):
                beacon = int(beacon)
            if (
                type(beacon) is not int or not 1 <= beacon <= 5
                or type(marker) is not int or not 0 <= marker <= 586
                or beacon in normalized
            ):
                raise ValueError("Invalid or duplicate dock station identity")
            normalized[beacon] = marker
        return normalized

    def model_post_init(self, __context: object) -> None:
        if self.mode == "simulation" and "memory_dir" not in self.model_fields_set:
            default_dir = (
                "../data/private/virtual-pet-memory"
                if self.virtual_interactive
                else "../data/private/simulation-memory"
            )
            object.__setattr__(self, "memory_dir", Path(default_dir))
        # A boot-time live grant also needs a local monotonic admission fence.
        if self.voice_vision_tools_enabled:
            self._camera_consent_started_at = time.monotonic()
        if self.voice_memory_tools_enabled:
            self._voice_memory_consent_started_at = time.monotonic()
        if self.voice_transcript_memory_enabled:
            self._transcript_consent_started_at = time.monotonic()

    @model_validator(mode="after")
    def unique_ids(self):
        if self.virtual_world == "mujoco" and not (
            self.mode == "simulation" and self.virtual_interactive
        ):
            raise ValueError("MuJoCo requires an interactive simulation profile")
        _require_service_url(self.model_endpoint_url, "model_endpoint_url")
        if is_local_endpoint(self.model_endpoint_url):
            for name in (self.model_name, self.vision_model):
                if name.strip().casefold().endswith((":cloud", "-cloud")):
                    raise ValueError("Remote cloud tags are unavailable for local inference")
        if self.mode == "hardware":
            if (
                self.virtual_interactive
                or "simulated" in (
                    self.chat_backend,
                    self.speaker_backend,
                    self.scene_backend,
                    self.vision_backend,
                )
                or self.speaker_backend == "virtual"
            ):
                raise ValueError(
                    "Hardware mode cannot enable simulated or virtual interactive overrides"
                )
            _require_service_url(self.kokoro_url, "kokoro_url")
        elif self.virtual_interactive or self.speaker_backend in ("kokoro", "virtual"):
            _require_service_url(self.kokoro_url, "kokoro_url")
        if any(robot.device_id for robot in self.robots):
            _require_service_url(self.speech_bridge_url, "speech_bridge_url")
        if self.pet_activity_min_interval_seconds > self.pet_activity_max_interval_seconds:
            raise ValueError(
                "Pet activity minimum interval cannot exceed maximum"
            )
        if self.voice_transcript_memory_enabled and (
            self.mode != "hardware" or not self.voice_memory_tools_enabled
        ):
            raise ValueError(
                "Spoken transcript retention needs hardware and separate voice memory consent"
            )
        # pet_autostart_enabled defaults True; runtime gates hardware camera
        # observation on voice_vision_tools_enabled, vision_model, and device_id.
        if self.fleet_social_autonomy_enabled and not self.fleet_text_sharing_enabled:
            raise ValueError("Automatic peer dialogue requires explicit local text sharing consent")
        if self.room_station_enabled and (
            self.mode != "hardware" or not is_local_serial_path(self.room_station_port)
        ):
            raise ValueError("Room station requires a real explicit local USB serial port")
        if self.room_station_context_enabled and not self.room_station_enabled:
            raise ValueError("Room station context needs explicit source enable and consent")
        soil_dry = self.room_station_soil_dry_adc
        soil_wet = self.room_station_soil_wet_adc
        if (soil_dry is None) != (soil_wet is None):
            raise ValueError("Soil calibration needs both measured dry and wet ADC values")
        if soil_dry is not None:
            if not self.room_station_enabled:
                raise ValueError("Soil calibration requires a real enabled room station")
            from .soil_calibration import SoilCalibration
            SoilCalibration(soil_dry, soil_wet)
        ids = [r.id for r in self.robots]
        # Per-pet SQLite filenames may alias on a case-insensitive Mac APFS
        # volume. Reject case variants before initializing any fleet services.
        if not valid_unique_robot_ids(ids):
            raise ValueError("At least one robot and unique robot IDs are required")
        if len({pet_name_key(r.name) for r in self.robots}) != len(ids):
            raise ValueError("Fleet requires unique pet names after Unicode and case comparison")
        credential_names = self.credential_env_names()
        if len(set(credential_names)) != len(credential_names):
            raise ValueError("Fleet requires unique credential environment names")
        if self.mode == "hardware":
            hosts = [_head_host(r.head_url) for r in self.robots]
            if len(set(hosts)) != len(hosts):
                raise ValueError("Hardware fleet requires unique head hosts")
            voices = [r.voice.strip().casefold() for r in self.robots]
            if not all(voices) or len(set(voices)) != len(voices):
                raise ValueError("Hardware fleet requires nonblank unique voices")
        device_ids = [device_identity_key(r.device_id) for r in self.robots if r.device_id]
        if len(set(device_ids)) != len(device_ids):
            raise ValueError("device_id must uniquely identify a robot")
        docks = [r.dock_beacon_id for r in self.robots if r.dock_beacon_id is not None]
        if len(set(docks)) != len(docks):
            raise ValueError("Each physical dock beacon may be assigned to only one robot")
        markers = [r.dock_marker_id for r in self.robots if r.dock_marker_id is not None]
        if len(set(markers)) != len(markers):
            raise ValueError("Each physical dock marker may be assigned to only one robot")
        if self.dock_station_markers:
            for beacon, marker in self.dock_station_markers.items():
                if (
                    type(beacon) is not int or not 1 <= beacon <= 5
                    or type(marker) is not int or not 0 <= marker <= 586
                ):
                    raise ValueError("Authoritative dock station map requires 1..5 to 0..586")
            if len(set(self.dock_station_markers.values())) != len(self.dock_station_markers):
                raise ValueError("Authoritative dock station markers must be one-to-one")
            marker_to_beacon = {m: b for b, m in self.dock_station_markers.items()}
            for robot in self.robots:
                if robot.dock_beacon_id is not None:
                    if robot.dock_beacon_id not in self.dock_station_markers:
                        raise ValueError(
                            "Assigned dock_beacon_id missing from dock_station_markers"
                        )
                    if (
                        robot.dock_marker_id is not None
                        and robot.dock_marker_id != self.dock_station_markers[robot.dock_beacon_id]
                    ):
                        raise ValueError(
                            "Robot dock_marker_id does not match assigned dock station beacon"
                        )
                if (
                    robot.dock_marker_id is not None
                    and marker_to_beacon.get(robot.dock_marker_id) != robot.dock_beacon_id
                ):
                    raise ValueError(
                        "Robot dock_marker_id belongs to a different dock station beacon"
                    )
        if self.vision_weights_sha256 is not None:
            digest = self.vision_weights_sha256
            if (
                type(digest) is not str
                or len(digest) != 64
                or any(ch not in "0123456789abcdefABCDEF" for ch in digest)
            ):
                raise ValueError("vision_weights_sha256 must be a 64-character SHA-256 hex digest")
            object.__setattr__(self, "vision_weights_sha256", digest.lower())
        return self

    @property
    def model_endpoint(self) -> ModelEndpointConfig:
        """Return the single typed model endpoint descriptor."""
        return ModelEndpointConfig(
            url=self.model_endpoint_url,
            model=self.model_name,
            api_format=self.model_api_format,
            api_key_env=self.model_api_key_env,
        )

    @property
    def local_vision_model(self) -> str:
        """The named vision model is usable only at a local endpoint."""
        return self.vision_model if self.model_endpoint.is_local else ""

    def credential_env_names(self) -> tuple[str, ...]:
        extra = (self.model_api_key_env,) if self.model_api_key_env is not None else ()
        return (
            self.coordinator_token_env,
            self.tools_token_env,
            self.speech_bridge_token_env,
            *extra,
            *(robot.token_env for robot in self.robots),
        )

    def _ensure_consent_lock(self) -> threading.RLock:
        """Return this instance's persistent RLock without storing an unpickleable attr."""
        key = id(self)
        with _CONSENT_LOCK_INIT:
            entry = _CONSENT_LOCKS.get(key)
            if entry is not None and entry[0]() is self:
                return entry[1]
            lock = threading.RLock()
            owner_ref = ref(self, lambda dead, k=key: _release_consent_lock(k, dead))
            _CONSENT_LOCKS[key] = (owner_ref, lock)
            return lock

    def __setattr__(self, name: str, value: object) -> None:
        _require_boolean_assignment(self, name, value)
        camera_listeners: tuple[ReferenceType[Callable[[Settings], None]], ...] = ()
        room_listeners: tuple[ReferenceType[Callable[[Settings], None]], ...] = ()
        with self._ensure_consent_lock():
            was_granted = (
                name == "voice_vision_tools_enabled"
                and getattr(self, "voice_vision_tools_enabled", False) is True
            )
            memory_was_granted = (
                name == "voice_memory_tools_enabled"
                and getattr(self, "voice_memory_tools_enabled", False) is True
            )
            social_was_granted = (
                name == "fleet_social_autonomy_enabled"
                and getattr(self, "fleet_social_autonomy_enabled", False) is True
            )
            room_was_granted = (
                name == "room_station_context_enabled"
                and getattr(self, "room_station_context_enabled", False) is True
            )
            transcript_was_granted = (
                name == "voice_transcript_memory_enabled"
                and getattr(self, "voice_transcript_memory_enabled", False) is True
            )
            sharing_was_granted = (
                name == "fleet_text_sharing_enabled"
                and getattr(self, "fleet_text_sharing_enabled", False) is True
            )
            fanout_was_granted = (
                name == "fleet_text_auto_fanout_enabled"
                and getattr(self, "fleet_text_auto_fanout_enabled", False) is True
            )
            super().__setattr__(name, value)
            if was_granted and not self.voice_vision_tools_enabled:
                self._camera_consent_generation += 1
                camera_listeners = tuple(self._camera_revocation_listeners)
            elif (
                name == "voice_vision_tools_enabled"
                and self.voice_vision_tools_enabled
                and not was_granted
            ):
                self._camera_consent_started_at = time.monotonic()
            if memory_was_granted and not self.voice_memory_tools_enabled:
                self._voice_memory_consent_generation += 1
            elif (name == "voice_memory_tools_enabled"
                  and self.voice_memory_tools_enabled and not memory_was_granted):
                self._voice_memory_consent_started_at = time.monotonic()
            if room_was_granted and not self.room_station_context_enabled:
                self._room_station_consent_generation += 1
                room_listeners = tuple(self._room_revocation_listeners)
            if transcript_was_granted and not self.voice_transcript_memory_enabled:
                self._transcript_consent_generation += 1
            elif (name == "voice_transcript_memory_enabled"
                  and self.voice_transcript_memory_enabled and not transcript_was_granted):
                self._transcript_consent_started_at = time.monotonic()
            if sharing_was_granted and not self.fleet_text_sharing_enabled:
                self._fleet_sharing_consent_generation += 1
            if social_was_granted and not self.fleet_social_autonomy_enabled:
                self._fleet_social_autonomy_generation += 1
            if fanout_was_granted and not self.fleet_text_auto_fanout_enabled:
                self._fleet_auto_fanout_consent_generation += 1
        # Invoke revocation listeners outside _consent_lock to avoid deadlocks.
        for listener_ref in camera_listeners:
            listener = listener_ref()
            if listener is not None:
                listener(self)
        for listener_ref in room_listeners:
            listener = listener_ref()
            if listener is not None:
                listener(self)

    def register_camera_revocation(self, listener: Callable[[Settings], None]) -> None:
        """Keep a weak listener; the runtime owns its lifetime."""
        self._camera_revocation_listeners = [
            entry for entry in self._camera_revocation_listeners if entry() is not None
        ]
        self._camera_revocation_listeners.append(ref(listener))

    @property
    def camera_consent_generation(self) -> int:
        return self._camera_consent_generation

    @property
    def camera_consent_started_at(self) -> float:
        return self._camera_consent_started_at

    @property
    def voice_memory_consent_generation(self) -> int:
        return self._voice_memory_consent_generation

    @property
    def transcript_consent_generation(self) -> int:
        return self._transcript_consent_generation

    @property
    def voice_memory_consent_started_at(self) -> float:
        return self._voice_memory_consent_started_at

    @property
    def transcript_consent_started_at(self) -> float:
        return self._transcript_consent_started_at

    @property
    def room_station_consent_generation(self) -> int:
        return self._room_station_consent_generation

    @property
    def fleet_sharing_consent_generation(self) -> int:
        return self._fleet_sharing_consent_generation

    @property
    def fleet_social_autonomy_generation(self) -> int:
        return self._fleet_social_autonomy_generation

    @property
    def fleet_auto_fanout_consent_generation(self) -> int:
        return self._fleet_auto_fanout_consent_generation

    def robot(self, robot_id: str) -> RobotConfig:
        for robot in self.robots:
            if robot.id == robot_id:
                return robot
        raise KeyError(robot_id)


def secret(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if len(value) < 32:
        raise ValueError(f"Set {name} to a unique token of at least 32 characters")
    if not re.fullmatch(r"[A-Za-z0-9._~+/-]+=*", value):
        raise ValueError(f"Set {name} to a valid ASCII bearer token")
    return value


def api_credentials(settings: Settings) -> tuple[str, str]:
    """Reject configured bearer reuse before the Mac starts serving requests."""
    operator = secret(settings.coordinator_token_env)
    tool = secret(settings.tools_token_env)
    if secrets.compare_digest(operator, tool):
        raise ValueError("Operator and tool tokens must be different")
    seen = {operator: settings.coordinator_token_env, tool: settings.tools_token_env}
    for name in (settings.speech_bridge_token_env, *(r.token_env for r in settings.robots)):
        # Simulation and unused transports need not configure a credential.
        if not os.environ.get(name, "").strip():
            continue
        value = secret(name)
        if value in seen:
            raise ValueError(f"Credential values must be distinct: {seen[value]} and {name}")
        seen[value] = name
    return operator, tool


class ConfigurationError(ValueError):
    """Rejected local configuration, safe to render in startup diagnostics."""


def _validation_diagnostic(error: ValidationError) -> str:
    issues = []
    for item in error.errors(include_input=False, include_context=False, include_url=False):
        loc = item["loc"]
        fields = Settings.model_fields
        parts = []
        for part in loc:
            if isinstance(part, int):
                parts.append(str(part))
            elif part in fields:
                parts.append(part)
                fields = RobotConfig.model_fields if part == "robots" else {}
            else:
                parts.append("unknown field")
                break
        issues.append(f"{'.'.join(parts) or 'configuration'} ({item['type']})")
    return "Invalid configuration: " + "; ".join(issues)


def _resolve_config_path(path: Path) -> Path:
    # Filesystem errors can contain private filenames or symlink targets.
    try:
        return path.resolve()
    except (OSError, RuntimeError, ValueError):
        pass
    raise ConfigurationError("Cannot resolve configuration path")


def load_settings(
    path: str | Path, *, overrides: Mapping[str, object] | None = None,
) -> Settings:
    """Load local settings with explicit, validated startup overrides.

    Overrides replace entire top-level values, including the robot list.
    They come from the trusted local caller, never environment or remote data.
    """
    path = _resolve_config_path(Path(path))
    try:
        with path.open("rb") as stream:
            data = tomllib.load(stream)
    except (tomllib.TOMLDecodeError, UnicodeDecodeError):
        diagnostic = "invalid TOML or UTF-8"
    except (OSError, ValueError):
        diagnostic = "file unavailable"
    else:
        diagnostic = None
    if diagnostic is not None:
        raise ConfigurationError(f"Cannot read configuration: {diagnostic}")
    if overrides is not None:
        data.update(overrides)
    try:
        settings = Settings.model_validate(data)
    except ValidationError as error:
        diagnostic = _validation_diagnostic(error)
    else:
        diagnostic = None
    if diagnostic is not None:
        raise ConfigurationError(diagnostic)
    for robot in settings.robots:
        if robot.calibration and not robot.calibration.is_absolute():
            robot.calibration = _resolve_config_path(path.parent / robot.calibration)
    for robot in settings.robots:
        if robot.dock_calibration and not robot.dock_calibration.is_absolute():
            robot.dock_calibration = _resolve_config_path(path.parent / robot.dock_calibration)
        if robot.side_calibration and not robot.side_calibration.is_absolute():
            robot.side_calibration = _resolve_config_path(path.parent / robot.side_calibration)
    if settings.vision_weights and not settings.vision_weights.is_absolute():
        settings.vision_weights = _resolve_config_path(path.parent / settings.vision_weights)
    if not settings.trials_file.is_absolute():
        settings.trials_file = _resolve_config_path(path.parent / settings.trials_file)
    if not settings.memory_dir.is_absolute():
        # Keep lexical ancestors visible to MemoryStore's private-path guard.
        # resolve() would erase a symlink in the configured directory chain.
        settings.memory_dir = path.parent / settings.memory_dir
    return settings
