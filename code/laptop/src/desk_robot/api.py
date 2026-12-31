from __future__ import annotations

import asyncio
import hashlib
import hmac
import inspect
import secrets
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from typing import Literal

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse, Response
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .api_dock_routes import register_dock_routes
from .api_ingress import APIIngress, authorized_token, require_configured_robot, token_matches
from .api_lifecycle import require_runtime_ready, runtime_lifespan, runtime_ready
from .api_memory_mutations import create_memory_mutation_owner
from .api_memory_routes import (
    CoreMemoryRequest as CoreMemoryRequest,
)
from .api_memory_routes import (
    register_memory_routes,
    register_voice_context_route,
)
from .api_native_omni_routes import (
    NativeHeardRequest as NativeHeardRequest,
)
from .api_native_omni_routes import (
    NativeSpokenRequest as NativeSpokenRequest,
)
from .api_native_omni_routes import (
    register_native_omni_routes,
)
from .api_pet_routes import register_pet_routes
from .api_readonly_context import register_readonly_context_routes
from .api_readonly_planner import (
    ReadonlyPlanRequest as ReadonlyPlanRequest,
)
from .api_readonly_planner import (
    register_readonly_planner_routes,
)
from .api_robot_status import register_robot_status_routes
from .api_spatial_pose import register_spatial_pose_route
from .api_virtual_ui import register_virtual_ui_routes
from .brain_context import latest_pickup_job
from .config import Settings, api_credentials, secret
from .controller import OperationError
from .conversation import Conversation, conversation_turns
from .operations import bounded_head_reply as _bounded_head_reply
from .realtime_omni_protocol import PickupColor, tool_receipt_message, valid_bridge_session_id
from .runtime import InputPermissionSaveError, Runtime, audio_permission_fields
from .streamed_ollama import OllamaStreamProviderError
from .transport import HeadError

_PET_SHUTDOWN_TIMEOUT_S = 1.0
# Bound camera lock acquisition as well as the transport's own I/O deadline.
_CAMERA_PREVIEW_TIMEOUT_S = 5.0
_TOOL_RECEIPT_MAX_AGE_US = 5_000_000
# Retain consumed IDs strictly longer than _TOOL_RECEIPT_MAX_AGE_US on the same
# monotonic clock domain so an expired replay entry can never become fresh again.
_TOOL_RECEIPT_REPLAY_TTL_S = 10.0
_TOOL_RECEIPT_MAX_REPLAY_ENTRIES = 512


class CommandRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    command: str = Field(max_length=95)


class VisionQuestion(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=3, max_length=280)


class PickupRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    target: Literal["key", "candy"]
    color: PickupColor | None = None

    @model_validator(mode="after")
    def require_explicit_color(self):
        if "color" in self.model_fields_set and self.color is None:
            raise ValueError("Omit color for a category request")
        return self


class PlacementLandmark(BaseModel):
    model_config = ConfigDict(extra="forbid")
    relation: Literal["beside"]
    target: Literal["mug", "block"]


class PlacementPreview(PickupRequest):
    destination: PlacementLandmark


class QuietRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    quiet: bool


class DeepFocusRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    active: bool


class SoundEventRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["sound_clap", "whistle"]
    description: str = Field(default="", max_length=160)


class PeerShareRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    to_robot: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,40}$")
    event_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,96}$")


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    robot_ids: list[str] = Field(min_length=2, max_length=5)
    topic: str = Field(min_length=1, max_length=500)
    utterances: int | None = Field(default=None, ge=1, le=10, strict=True)

    @model_validator(mode="after")
    def bounded_group(self):
        if not self.topic.strip():
            raise ValueError("Group topic must not be blank")
        self.utterances = conversation_turns(self.robot_ids, self.utterances)
        return self


async def _bounded_cleanup(coro, *, seconds: float, message: str):
    """A cancelled but uncooperative adapter must not block later STOPs."""
    return await _bounded_head_reply(coro, seconds=seconds, timeout_message=message)


def create_app(
    settings: Settings, runtime: Runtime | None = None, *, local_voice: bool = False,
) -> FastAPI:
    security = HTTPBearer(auto_error=False)

    @asynccontextmanager
    async def lifespan(app):
        async def create_runtime() -> Runtime:
            # Separate operator and model credentials: models cannot mint motion permits.
            app.state.operator_token, app.state.tool_token = api_credentials(settings)
            owner = runtime if runtime is not None else await Runtime.create(settings)
            if local_voice:
                owner.local_voice = True
            # The actual lifespan owner may be constructed after route
            # registration. Bind the same required mutation/drain owner here.
            owner._has_pending_memory_mutations = app.state._has_pending_memory_mutations
            owner._drain_operator_memory_mutations = app.state._drain_operator_memory_mutations
            conversation = inspect.getattr_static(owner, "conversation", None)
            if isinstance(conversation, Conversation):
                conversation._has_pending_memory_mutations = (
                    app.state._has_pending_memory_mutations
                )
            return owner

        async with runtime_lifespan(app.state, create_runtime=create_runtime):
            if local_voice:
                from .mac_voice import mac_voice_session
                from .speech_adapters import OllamaChat

                owner = app.state.runtime
                chat = owner.conversation.chat
                load = asyncio.create_task(chat.preload()) if isinstance(chat, OllamaChat) else None
                try:
                    async with mac_voice_session(owner, stop_pet_and_audio):
                        yield
                finally:
                    if load is not None:
                        load.cancel()
                        await asyncio.gather(load, return_exceptions=True)
            else:
                yield

    app = FastAPI(title="Desk robot controls", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        APIIngress, tokens=lambda: (app.state.operator_token, app.state.tool_token),
        mode=settings.mode,
    )
    consumed_tool_receipts: dict[str, float] = {}
    sound_event_buckets: dict[tuple[str, str], list[float]] = {}
    sound_event_limit = 6
    sound_event_window_s = 10.0
    sound_event_max_buckets = 64
    group_request_active = False

    async def authorize(credentials: HTTPAuthorizationCredentials | None = Depends(security)):
        if (
            credentials is None
            or not credentials.credentials.isascii()
            or not authorized_token(
                credentials.credentials, app.state.operator_token, app.state.tool_token,
            )
        ):
            raise HTTPException(401, "A valid private token is required")

    async def operator(credentials: HTTPAuthorizationCredentials | None = Depends(security)):
        if (
            credentials is None
            or not credentials.credentials.isascii()
            or not token_matches(credentials.credentials, app.state.operator_token)
        ):
            raise HTTPException(403, "An operator token is required")

    @app.get("/v1/health", dependencies=[Depends(operator)])
    async def health() -> JSONResponse:
        """Report Mac lifecycle, not physical connectivity or movement authority."""
        owner = app.state.runtime
        ready = runtime_ready(app.state)
        warnings = []
        if settings.mode == "simulation":
            warnings.append({"code": "simulation_mode"})
        else:
            warnings.append({"code": "hardware_connectivity_not_verified_by_health"})
        if settings.room_station_enabled:
            room = getattr(owner, "room_feed", None)
            if room is None:
                if getattr(owner, "room_station_last_error", None) == "pyserial_unavailable":
                    warnings.append({"code": "pyserial_unavailable"})
            elif (
                getattr(owner, "room_station_degraded", False) is True
                or getattr(room, "last_error", None)
            ):
                warnings.append({"code": "room_usb_unavailable"})
        if not ready:
            warnings.append({"code": "runtime_unavailable"})
        return JSONResponse(
            {
                "mode": settings.mode,
                "runtime_ready": ready,
                "physical_acceptance_pass": False,
                "warnings": warnings,
            },
            status_code=200 if ready else 503,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_request(request, exc):
        # FastAPI's default errors echo rejected inputs. Nonfinite numbers
        # and escaped Unicode surrogates then crash JSONResponse itself.
        # Keep useful field diagnostics without serializing rejected values.
        def safe(value: str) -> str:
            return value.encode("utf-8", "backslashreplace").decode("utf-8")

        errors = [
            {
                "type": error["type"],
                "loc": [
                    safe(value) if isinstance(value, str) else value
                    for value in error["loc"]
                ],
                "msg": safe(error["msg"]),
            }
            for error in exc.errors()
        ]
        return JSONResponse(status_code=422, content={"detail": errors})

    @app.exception_handler(InputPermissionSaveError)
    async def input_permission_save_error(request, exc):
        return JSONResponse(
            status_code=503, content={"detail": "Input permissions could not be saved"},
        )

    @app.exception_handler(OperationError)
    async def operation_error(request, exc):
        return JSONResponse(status_code=409, content={"error": str(exc)})

    @app.exception_handler(HeadError)
    async def head_error(request, exc):
        return JSONResponse(status_code=503, content={"error": str(exc)})

    @app.exception_handler(TimeoutError)
    async def deadline_error(request, exc):
        return JSONResponse(
            status_code=503,
            content={"error": str(exc) or "Hardware deadline exceeded"},
        )

    @app.exception_handler(ValueError)
    async def invalid_input(request, exc):
        return JSONResponse(status_code=400, content={"error": str(exc)})

    def coordinator():
        return app.state.runtime.coordinator

    def _pet_voice_monitor_ready(runtime_owner) -> bool:
        pet = getattr(runtime_owner, "pet", None)
        return getattr(pet, "voice_monitor_ready", False) is True

    def _voice_turn_generations(runtime_owner):
        return getattr(runtime_owner, "_voice_turn_generations", None)

    def requested_tool_context(request: Request, robot_id: str):
        # The Xiaozhi read-only tool explicitly marks its own requests.
        # Background UI/status polling must not become conversation history.
        if request.headers.get("x-desk-robot-tool-receipt") != "1":
            return None
        # The tool bearer authorizes the bounded Mac route, but it is not proof
        # that this HTTP request came from the active Xiaozhi voice turn.
        authorization = request.headers.get("authorization", "")
        scheme, separator, credential = authorization.partition(" ")
        if (scheme.lower() != "bearer" or not separator
                or not credential.isascii()
                or not secrets.compare_digest(credential, app.state.tool_token)):
            return None
        try:
            configured_device = settings.robot(robot_id).device_id
        except KeyError:
            return None
        receipt_id = request.headers.get("x-desk-robot-tool-receipt-id", "")
        issued_text = request.headers.get("x-desk-robot-tool-receipt-at-us", "")
        device_id = request.headers.get("x-desk-robot-tool-receipt-device", "")
        bridge_session_id = request.headers.get("x-desk-robot-bridge-session", "")
        generation_text = request.headers.get(
            "x-desk-robot-tool-receipt-generation", ""
        )
        signature = request.headers.get("x-desk-robot-tool-receipt-signature", "")
        if (
            not configured_device
            or device_id != configured_device
            or not valid_bridge_session_id(bridge_session_id)
            or len(receipt_id) != 32
            or any(char not in "0123456789abcdef" for char in receipt_id)
            or len(signature) != 64
            or any(char not in "0123456789abcdef" for char in signature)
            or not 1 <= len(issued_text) <= 19
            or not issued_text.isascii()
            or not issued_text.isdigit()
            or not 1 <= len(generation_text) <= 19
            or not generation_text.isascii()
            or not generation_text.isdigit()
        ):
            return None
        issued_us = int(issued_text)
        generation = int(generation_text)
        if generation > 0x7fffffffffffffff:
            return None
        # Both the local tool signer and this API run on the same Mac host, so
        # monotonic timestamps make receipt freshness immune to NTP/wall shifts.
        now_us = time.monotonic_ns() // 1000
        age_us = now_us - issued_us
        if age_us < 0 or age_us > _TOOL_RECEIPT_MAX_AGE_US:
            return None
        try:
            signing_token = secret(settings.speech_bridge_token_env)
        except ValueError:
            return None
        if secrets.compare_digest(signing_token, app.state.tool_token):
            return None
        scope = getattr(request, "scope", None)
        if not isinstance(scope, Mapping):
            return None
        raw_query_bytes = scope.get("query_string")
        body_sha256 = scope.get("desk_robot_raw_body_sha256")
        if (
            not isinstance(raw_query_bytes, (bytes, bytearray))
            or type(body_sha256) is not str
            or len(body_sha256) != 64
            or any(char not in "0123456789abcdef" for char in body_sha256)
        ):
            return None
        try:
            raw_query = bytes(raw_query_bytes).decode("ascii")
        except UnicodeDecodeError:
            return None
        expected = hmac.new(
            signing_token.encode("utf-8"),
            tool_receipt_message(
                robot_id,
                device_id,
                bridge_session_id,
                generation,
                request.method,
                request.url.path,
                raw_query,
                body_sha256,
                issued_us,
                receipt_id,
            ),
            hashlib.sha256,
        ).hexdigest()
        if not secrets.compare_digest(signature, expected):
            return None

        runtime_owner = app.state.runtime
        visual = getattr(runtime_owner, "multimodal", None)
        epochs = getattr(visual, "_turn_epoch", None)
        source_generations = _voice_turn_generations(runtime_owner)
        listener = getattr(runtime_owner, "voice_events", None)
        listener_epoch = getattr(listener, "_event_generation", None)
        # Mac camera epochs cancel local work; they are NOT signed Xiaozhi
        # voice generations. The active authenticated server stream must
        # independently own the exact signed generation before any read.
        if (
            not isinstance(epochs, dict)
            or type(epochs.get(robot_id)) is not int
            or not isinstance(source_generations, dict)
            or type(source_generations.get(robot_id)) is not int
            or source_generations[robot_id] != generation
            or getattr(listener, "monitor_ready", False) is not True
            or getattr(listener, "bridge_session_id", None) != bridge_session_id
            or type(listener_epoch) is not int
            or listener_epoch < 0
            or not _pet_voice_monitor_ready(runtime_owner)
        ):
            return None

        # Every signed bridge request is a one-shot provenance receipt.
        # Prune only expired IDs and fail closed without evicting unexpired IDs.
        now = time.monotonic()
        for old_id, expires_at in tuple(consumed_tool_receipts.items()):
            if expires_at <= now:
                consumed_tool_receipts.pop(old_id, None)
        if receipt_id in consumed_tool_receipts:
            return None
        if len(consumed_tool_receipts) >= _TOOL_RECEIPT_MAX_REPLAY_ENTRIES:
            return None
        consumed_tool_receipts[receipt_id] = now + _TOOL_RECEIPT_REPLAY_TTL_S
        return visual, epochs[robot_id], generation, listener, listener_epoch, robot_id

    def current_tool_context(owner, robot_id: str, message: str) -> None:
        """Reject a completed tool result if EITHER independent turn moved."""
        runtime_owner = app.state.runtime
        if not isinstance(owner, tuple) or len(owner) != 6:
            raise HTTPException(409, message)
        visual, mac_epoch, source_generation, listener, listener_epoch, owner_robot_id = owner
        epochs = getattr(visual, "_turn_epoch", None)
        source_generations = _voice_turn_generations(runtime_owner)
        if (
            owner_robot_id != robot_id
            or getattr(runtime_owner, "multimodal", None) is not visual
            or not isinstance(epochs, dict)
            or type(mac_epoch) is not int
            or epochs.get(robot_id) != mac_epoch
            or not isinstance(source_generations, dict)
            or type(source_generation) is not int
            or source_generations.get(robot_id) != source_generation
            or getattr(runtime_owner, "voice_events", None) is not listener
            or getattr(listener, "monitor_ready", False) is not True
            or type(listener_epoch) is not int
            or getattr(listener, "_event_generation", None) != listener_epoch
            or not _pet_voice_monitor_ready(runtime_owner)
        ):
            raise HTTPException(409, message)

    def remember_tool_context(
        owner, robot_id: str, kind: str, summary: str | None, *, aux_receipt=None,
    ) -> bool:
        if owner is None:
            return False
        current_tool_context(owner, robot_id, "Voice tool result superseded")
        visual = owner[0]
        if aux_receipt is not None:
            return visual.hub.remember_tool(
                robot_id, kind, None, aux_receipt["received_at"], aux_receipt=aux_receipt,
            )
        visual.hub.remember_tool(robot_id, kind, summary, time.monotonic())
        return True

    def native_pet_speech_policy(robot_id: str) -> dict:
        """One Mac operator policy owner; missing pet state fails closed.

        Minimal connector/HTTP test runtimes can lack autonomous pet state.
        More importantly, an unavailable Mac pet owner must NEVER imply
        permission for model-initiated physical speaker output.
        """
        pet = getattr(app.state.runtime, "pet", None)
        state = None
        snap_fn = getattr(pet, "state_snapshot", None)
        if callable(snap_fn):
            try:
                state = snap_fn(robot_id)
            except KeyError:
                state = None
        else:
            states = getattr(pet, "states", None)
            state = states.get(robot_id) if isinstance(states, Mapping) else None
        ready = (settings.mode != "hardware"
                 or getattr(pet, "voice_monitor_ready", False) is True)
        coord = getattr(app.state.runtime, "coordinator", None)
        stop_state_fn = getattr(coord, "host_stop_state", None)
        host_stop = None
        if callable(stop_state_fn):
            try:
                host_stop = stop_state_fn(robot_id)
            except (KeyError, RuntimeError, ValueError):
                host_stop = None
        if isinstance(host_stop, Mapping):
            body_safety_active = bool(
                host_stop.get("robot_blocked")
                or host_stop.get("local_fault_latched")
                or host_stop.get("stop_unconfirmed")
                or host_stop.get("stop_pending")
            )
            body_safety_ready = not body_safety_active
            tracker = getattr(coord, "_stop_confirmations", None)
            gens = getattr(tracker, "generation", None)
            gen_val = gens.get(robot_id) if isinstance(gens, Mapping) else None
            body_safety_generation = gen_val if type(gen_val) is int else None
        elif settings.mode == "hardware":
            body_safety_active = True
            body_safety_ready = False
            body_safety_generation = None
        else:
            body_safety_active = False
            body_safety_ready = True
            body_safety_generation = None
        is_quiet = getattr(pet, "is_quiet", None)
        if state is None or not callable(is_quiet):
            return {
                "pet_autonomy_enabled": False,
                "pet_quiet": True,
                "voice_monitor_ready": False,
                "body_safety_active": body_safety_active,
                "body_safety_ready": body_safety_ready,
                "body_safety_generation": body_safety_generation,
            }
        return {
            # Mac VAD loss independently suppresses *all* native speaker
            # output; pause/quiet remain separate operator-owned settings.
            "voice_monitor_ready": ready,
            "body_safety_active": body_safety_active,
            "body_safety_ready": body_safety_ready,
            "body_safety_generation": body_safety_generation,
            "pet_autonomy_enabled": state.enabled is True and ready and body_safety_ready,
            "pet_quiet": is_quiet(robot_id) is not False,
        }

    register_robot_status_routes(
        app, settings, authorize=authorize, coordinator=coordinator,
        requested_tool_context=requested_tool_context,
        remember_tool_context=remember_tool_context,
        current_tool_context=current_tool_context,
    )

    register_spatial_pose_route(
        app,
        operator=operator,
        coordinator=coordinator,
        authorize=authorize,
        settings=settings,
        spatial=lambda: getattr(app.state.runtime, "spatial", None),
        motion_ready=require_runtime_ready,
    )

    register_dock_routes(
        app, settings, authorize=authorize, operator=operator, coordinator=coordinator,
    )

    # Raw JPEG preview is an operator action, never a privilege granted by
    # the read-only Xiaozhi model/tool token. Conversed visual facts have
    # separately consented, bounded /v1/pet/* routes.
    @app.get("/v1/robots/{robot_id}/camera.jpg", dependencies=[Depends(operator)])
    async def camera(robot_id: str):
        coordinator().robot(robot_id)
        head = coordinator().heads.get(robot_id)
        snapshot = getattr(head, "snapshot", None)
        if not callable(snapshot):
            raise HTTPException(503, "Robot camera unavailable")
        return Response(
            await _bounded_head_reply(
                snapshot(), seconds=_CAMERA_PREVIEW_TIMEOUT_S,
                timeout_message="Robot camera preview deadline exceeded",
            ),
            media_type="image/jpeg",
            headers={"Cache-Control": "no-store"},
        )

    @app.post("/v1/robots/{robot_id}/enable",
              dependencies=[Depends(operator), Depends(require_runtime_ready)])
    async def enable(robot_id: str):
        return await coordinator().operator_arm(robot_id)

    @app.post("/v1/robots/{robot_id}/move", dependencies=[Depends(operator)], status_code=202)
    async def move(
        robot_id: str, request: CommandRequest, http_request: Request, defer_on_voice: bool = False,
    ):
        await require_runtime_ready(http_request)
        coord = coordinator()
        if defer_on_voice and coord.voice_blocks_motion():
            return coord.defer_motion(
                robot_id, "manual",
                submit_fn=lambda: coord.manual(robot_id, request.command),
            ).data()
        return coord.manual(robot_id, request.command).data()

    @app.post("/v1/robots/{robot_id}/explore",
              dependencies=[Depends(operator), Depends(require_runtime_ready)], status_code=202)
    async def explore(robot_id: str, defer_on_voice: bool = False):
        if app.state.runtime.pet.is_quiet(robot_id):
            raise OperationError("Quiet mode blocks exploration")
        coord = coordinator()
        if defer_on_voice and coord.voice_blocks_motion():
            return coord.defer_motion(
                robot_id, "exploration",
                submit_fn=lambda: coord.explore(robot_id),
                consent_check=lambda: (
                    not app.state.runtime.pet.is_quiet(robot_id)
                    and coord.robot(robot_id).motion_enabled
                ),
            ).data()
        return coord.explore(robot_id).data()

    if settings.virtual_interactive and settings.mode == "simulation":
        @app.post("/v1/robots/{robot_id}/pickup/preview", dependencies=[Depends(operator)])
        async def preview_placement(
            robot_id: str, request: PlacementPreview, http_request: Request,
        ):
            """Inspect both candidates in one virtual view without submitting a job."""
            await require_runtime_ready(http_request)
            query = f"{request.color} {request.target}" if request.color else request.target
            evidence = await coordinator().preview_placement(
                robot_id, query, request.destination.target,
            )
            return {"request": request.model_dump(exclude_unset=True), **evidence}

    # A spoken key/candy request may consume ONE recent operator-granted
    # permit; the model cannot mint or extend that permit itself.
    @app.post("/v1/robots/{robot_id}/pickup", dependencies=[Depends(authorize)], status_code=202)
    async def pickup(
        robot_id: str, request: PickupRequest, http_request: Request, defer_on_voice: bool = False,
    ):
        await require_runtime_ready(http_request)
        coord = coordinator()
        selection = request.model_dump(exclude_unset=True)
        if defer_on_voice and coord.voice_blocks_motion():
            coord.require_pickup_color(request.color)
            return coord.defer_motion(
                robot_id, "pickup",
                submit_fn=lambda: coord.pickup(robot_id, **selection),
            ).data()
        pickup_async = getattr(coord, "pickup_async", None)
        job = (
            await pickup_async(robot_id, **selection)
            if callable(pickup_async)
            else coord.pickup(robot_id, **selection)
        )
        return job.data()

    async def stop_native_pet_speech(robot_id: str):
        """Interrupt the one existing Xiaozhi speaker, never a second TTS."""
        if settings.mode != "hardware":
            return
        conversation = getattr(app.state.runtime, "conversation", None)
        speaker = getattr(conversation, "speaker", None)
        operator_stop = getattr(speaker, "operator_stop", None)
        robot = settings.robot(robot_id)
        if not robot.device_id:
            # The WROOM has already been stopped and pet initiative revoked.
            # But no authenticated XIAO target means we cannot certify the
            # speaker STOP. A successful HTTP 200 would silently hide audio
            # that could still be playing on an unknown or previous head.
            raise HeadError("XIAO speech STOP unconfirmed: no device identity")
        if not callable(operator_stop):
            raise HeadError("XIAO speech STOP unconfirmed: operator stop unavailable")
        await _bounded_cleanup(
            operator_stop(robot), seconds=2.5,
            message="XIAO speech interruption unconfirmed",
        )

    def _caller_is_operator(credentials: HTTPAuthorizationCredentials | None) -> bool:
        # Direct in-process Python calls pass FastAPI's Depends(security) default.
        if not isinstance(credentials, HTTPAuthorizationCredentials):
            return True
        return (
            credentials.credentials.isascii()
            and token_matches(credentials.credentials, app.state.operator_token)
        )

    async def stop_pet_and_audio(
        robot_id: str, *, quiet: bool, explicit_recovery: bool = True,
    ):
        """Stop body, pet initiative, and native speaker concurrently.

        Cleanup must run despite previous failures. Crucially, a slow or
        blocked WROOM STOP must never delay urgent XIAO speaker interruption,
        while a failed WROOM STOP stays the primary failure over secondary
        pet or speaker cleanup failures.
        """
        async def _stop_pet():
            operation = (
                app.state.runtime.pet.set_quiet(robot_id, True)
                if quiet else app.state.runtime.pet.pause(robot_id)
            )
            return await _bounded_cleanup(
                operation, seconds=_PET_SHUTDOWN_TIMEOUT_S,
                message="Pet pause timeout; speaker STOP still required",
            )

        coord = coordinator()
        tracked_stop = getattr(coord, "_tracked_stop", None)
        body_stop = (
            coord.stop(robot_id)
            if (explicit_recovery or not callable(tracked_stop))
            else tracked_stop(robot_id, explicit_recovery=False)
        )
        body_res, pet_res, audio_res = await asyncio.gather(
            body_stop,
            _stop_pet(),
            stop_native_pet_speech(robot_id),
            return_exceptions=True,
        )
        failures: list[tuple[str, BaseException]] = []
        for stage, outcome in (
            ("WROOM STOP", body_res),
            ("pet pause", pet_res),
            ("XIAO speech STOP", audio_res),
        ):
            if isinstance(outcome, BaseException):
                failures.append((stage, outcome))
        if failures:
            primary = failures[0][1]
            for stage, secondary in failures[1:]:
                primary.add_note(
                    f"Additional {stage} failure: {type(secondary).__name__}"
                )
            raise primary
        return body_res, pet_res

    @app.post("/v1/robots/{robot_id}/stop", dependencies=[Depends(authorize)])
    async def stop(
        robot_id: str,
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
    ):
        coordinator().robot(robot_id)
        acknowledgement, _ = await stop_pet_and_audio(
            robot_id, quiet=False, explicit_recovery=_caller_is_operator(credentials),
        )
        return acknowledgement

    @app.get("/v1/pet/{robot_id}", dependencies=[Depends(authorize)])
    async def pet_status(robot_id: str):
        require_configured_robot(settings, robot_id)
        coordinator().robot(robot_id)
        return app.state.runtime.pet.status(robot_id)

    @app.post("/v1/pet/{robot_id}/start",
              dependencies=[Depends(operator), Depends(require_runtime_ready)])
    async def pet_start(robot_id: str):
        coordinator().robot(robot_id)
        return app.state.runtime.pet.start(robot_id)

    @app.post("/v1/pet/{robot_id}/pause", dependencies=[Depends(authorize)])
    async def pet_pause(robot_id: str):
        coordinator().robot(robot_id)
        _, result = await stop_pet_and_audio(
            robot_id, quiet=False, explicit_recovery=False,
        )
        return result

    @app.post("/v1/pet/{robot_id}/quiet", dependencies=[Depends(operator)])
    async def pet_quiet(robot_id: str, request: QuietRequest):
        coordinator().robot(robot_id)
        if request.quiet:
            _, result = await stop_pet_and_audio(
                robot_id, quiet=True, explicit_recovery=True,
            )
            return result
        return await app.state.runtime.pet.set_quiet(robot_id, False)

    @app.post("/v1/pet/{robot_id}/deep-focus", dependencies=[Depends(operator)])
    async def pet_deep_focus(robot_id: str, request: DeepFocusRequest):
        coordinator().robot(robot_id)

        async def interrupt() -> None:
            pet_res, audio_res = await asyncio.gather(
                _bounded_cleanup(
                    app.state.runtime.pet.interrupt(robot_id),
                    seconds=_PET_SHUTDOWN_TIMEOUT_S,
                    message="Pet interrupt timeout during deep-focus",
                ),
                stop_native_pet_speech(robot_id),
                return_exceptions=True,
            )
            for outcome in (pet_res, audio_res):
                if isinstance(outcome, BaseException):
                    raise outcome

        return await app.state.runtime.pet.set_deep_focus(
            robot_id, request.active, interrupt=interrupt,
        )

    @app.post("/v1/pet/{robot_id}/sound-event", dependencies=[Depends(authorize)])
    async def pet_sound_event(
        robot_id: str,
        request: SoundEventRequest,
        credentials: HTTPAuthorizationCredentials | None = Depends(security),
    ):
        coordinator().robot(robot_id)
        if "\x00" in request.description:
            raise HTTPException(400, "Invalid sound event description")
        source_role = "operator" if _caller_is_operator(credentials) else "tool"
        now = time.monotonic()
        cutoff = now - sound_event_window_s
        for key in list(sound_event_buckets):
            fresh = [stamp for stamp in sound_event_buckets[key] if stamp > cutoff]
            if fresh:
                sound_event_buckets[key] = fresh
            else:
                sound_event_buckets.pop(key, None)
        bucket_key = (robot_id, source_role)
        if (bucket_key not in sound_event_buckets
                and len(sound_event_buckets) >= sound_event_max_buckets):
            return {
                "robot_id": robot_id,
                "kind": request.kind,
                "admitted": False,
                "rate_limited": True,
                "safety_latch_cleared": False,
            }
        bucket = sound_event_buckets.setdefault(bucket_key, [])
        if len(bucket) >= sound_event_limit:
            return {
                "robot_id": robot_id,
                "kind": request.kind,
                "admitted": False,
                "rate_limited": True,
                "safety_latch_cleared": False,
            }
        bucket.append(now)
        desc = " ".join(request.description.split()) or f"{request.kind} detected"
        admitted = await app.state.runtime.pet.observe_sound_event(
            robot_id, request.kind, description=desc,
        )
        return {
            "robot_id": robot_id,
            "kind": request.kind,
            "admitted": bool(admitted),
            "safety_latch_cleared": False,
        }

    apply_memory_mutation = create_memory_mutation_owner(app, settings)
    register_memory_routes(app, settings, operator=operator, apply_mutation=apply_memory_mutation)

    register_native_omni_routes(
        app, settings, authorize=authorize, coordinator=coordinator,
        native_pet_speech_policy=native_pet_speech_policy,
        apply_mutation=apply_memory_mutation,
    )

    @app.get("/v1/pet/{robot_id}/vision-status", dependencies=[Depends(authorize)])
    async def vision_status(robot_id: str):
        require_configured_robot(settings, robot_id)
        coordinator().robot(robot_id)
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None:
            return {"robot_id": robot_id, "available": False,
                    "physical_vad_video_sync_verified": False}
        return visual.status(robot_id)

    @app.post("/v1/pet/{robot_id}/look", dependencies=[Depends(authorize)])
    async def vision_question(
        robot_id: str, request: VisionQuestion, http_request: Request,
    ):
        """One authenticated real camera plus local VLM tool invocation.

        This endpoint has no body movement or charger permission. Tool token
        cannot use it to obtain operator-only movement permissions.
        """
        coordinator().robot(robot_id)
        visual = getattr(app.state.runtime, "multimodal", None)
        if visual is None:
            raise OperationError("No physically connected multimodal vision runtime")
        marked_receipt = http_request.headers.get("x-desk-robot-tool-receipt") == "1"
        voice_turn_gen: int | None = None
        if marked_receipt:
            owner = requested_tool_context(http_request, robot_id)
            current_tool_context(owner, robot_id, "Voice visual tool receipt missing or superseded")
            generations = _voice_turn_generations(app.state.runtime)
            if isinstance(generations, Mapping):
                gen_val = generations.get(robot_id)
                if type(gen_val) is int and gen_val >= 0:
                    voice_turn_gen = gen_val

            def turn_is_current() -> bool:
                try:
                    current_tool_context(owner, robot_id, "Voice visual tool superseded")
                except HTTPException:
                    return False
                return True

        try:
            if not marked_receipt:
                return await visual.look(robot_id, request.question)
            # The owner must remain valid inside the VLM path, before it
            # publishes a visual receipt, not just after the HTTP response.
            kwargs: dict[str, object] = {"turn_is_current": turn_is_current}
            if voice_turn_gen is not None:
                kwargs["voice_turn_generation"] = voice_turn_gen
            answer = await visual.look(
                robot_id, request.question, **kwargs,
            )
            current_tool_context(owner, robot_id, "Voice visual tool superseded")
            return answer
        except RuntimeError as exc:
            # A newer human utterance can cancel a slow previous visual
            # answer. Return an explicit conflict, never old model text.
            raise OperationError(str(exc)) from exc

    register_readonly_context_routes(
        app, settings, authorize=authorize, coordinator=coordinator,
        requested_tool_context=requested_tool_context,
        current_tool_context=current_tool_context,
        native_pet_speech_policy=native_pet_speech_policy,
    )

    register_readonly_planner_routes(
        app, settings, authorize=authorize,
        requested_tool_context=requested_tool_context,
        current_tool_context=current_tool_context,
    )

    register_voice_context_route(
        app, settings, authorize=authorize,
        requested_tool_context=requested_tool_context,
        remember_tool_context=remember_tool_context,
        current_tool_context=current_tool_context,
    )

    @app.post("/v1/pet/{robot_id}/share", dependencies=[Depends(operator)])
    async def pet_share(robot_id: str, request: PeerShareRequest):
        # Operator authorizes a single text-only copy, never movement.
        # Missing or unapproved source events do not reach another robot.
        try:
            return await app.state.runtime.pet.share_with_peer(
                robot_id, request.to_robot, request.event_id
            )
        except KeyError as exc:
            raise HTTPException(404, "Robot not found") from exc

    @app.post("/v1/pet/{robot_id}/interrupt", dependencies=[Depends(authorize)])
    async def pet_interrupt(robot_id: str):
        coordinator().robot(robot_id)
        return await app.state.runtime.pet.interrupt(robot_id)

    @app.get("/v1/robots/{robot_id}/jobs/latest-pickup",
             dependencies=[Depends(authorize)])
    async def latest_pickup(robot_id: str, request: Request):
        """Read the Mac job owner after a head WiFi reconnect.

        A per-WebSocket remembered ID is not durable. Only jobs for this
        robot and pickup kind are visible; no job means no inferred success.
        This endpoint cannot submit, permit or retry a physical action.
        """
        try:
            settings.robot(robot_id)
        except KeyError as exc:
            raise HTTPException(404, "Robot not found") from exc
        owner = requested_tool_context(request, robot_id)
        if request.headers.get("x-desk-robot-tool-receipt") == "1":
            current_tool_context(owner, robot_id, "Voice tool receipt missing or superseded")
        job = latest_pickup_job(coordinator().jobs.values(), robot_id)
        if job is None:
            remember_tool_context(
                owner, robot_id, "pickup_status",
                "No Mac pickup job recorded; no grasp verified",
            )
            return {
                "robot_id": robot_id, "available": False,
                "physical_grasp_verified": False,
            }
        loss = any(event.startswith("object_lost:") for event in job.events)
        hold_note = (
            "object_lost: fresh jaw contact low; hold unverified; no retry; "
            if loss else ""
        )
        if job.state not in ("queued", "running"):
            remember_tool_context(
                owner, robot_id, "pickup_status",
                f"{hold_note}pickup job {job.id[:24]} state={job.state}; "
                "physical grasp requires separate trial evidence",
            )
        return {"available": True, **job.data()}

    @app.get("/v1/jobs/{job_id}", dependencies=[Depends(authorize)])
    async def job(job_id: str):
        if job_id not in coordinator().jobs:
            raise HTTPException(404, "Job not found")
        return coordinator().jobs[job_id].data()

    @app.get("/v1/robots/{robot_id}/deferred/{request_id}", dependencies=[Depends(authorize)])
    async def deferred_status(robot_id: str, request_id: str):
        try:
            settings.robot(robot_id)
            return coordinator().deferred_request(robot_id, request_id).data()
        except KeyError as exc:
            raise HTTPException(404, "Deferred motion request not found") from exc

    @app.post("/v1/conversation", dependencies=[Depends(operator), Depends(require_runtime_ready)])
    async def conversation(request: ChatRequest, http_request: Request):
        nonlocal group_request_active
        if group_request_active:
            raise HTTPException(409, "A conversation request is already active")
        group_request_active = True
        try:
            # Validate first. Human conversation preempts any robot's spontaneous
            # speech, including a robot not in the requested peer subset.
            for robot_id in request.robot_ids:
                settings.robot(robot_id)  # preserve unknown-ID 404, not coordinator's 409
            # A hardware group needs a distinct peer-text sharing grant.
            # Otherwise the second model never receives the first reply,
            # even though the endpoint reports a completed conversation.
            sharing_generation = settings.fleet_sharing_consent_generation
            if settings.mode == "hardware" and not settings.fleet_text_sharing_enabled:
                raise HTTPException(
                    409, "Enable fleet peer text sharing consent before group dialogue"
                )
            runtime = app.state.runtime
            owner = runtime.conversation
            stop_generation = owner.stop_generation

            async def check_startup() -> None:
                await require_runtime_ready(http_request)
                if (app.state.runtime is not runtime or runtime.conversation is not owner
                        or owner.stop_generation != stop_generation):
                    raise HTTPException(409, "Conversation startup superseded by STOP")
                if owner.active is not None and not owner.active.done():
                    raise HTTPException(409, "A conversation is already active")

            active = owner.active
            if active is not None and not active.done():
                if active is not owner.pending_social_owner or active.cancelling():
                    raise HTTPException(409, "A conversation is already active")
                # stop() fences late model tokens synchronously. Only our own
                # cancellation may advance the generation during this handoff.
                stop_generation += 1
                await owner.stop()
                await check_startup()
                if not active.cancelled():
                    raise HTTPException(409, "Social dialogue release unconfirmed")
            for robot in settings.robots:
                await runtime.pet.interrupt(robot.id)
                await check_startup()
            # Preemption awaits can allow revocation and immediate regrant.
            # An older request must not inherit a newer consent epoch.
            if ((settings.mode == "hardware" and not settings.fleet_text_sharing_enabled)
                    or settings.fleet_sharing_consent_generation != sharing_generation):
                raise HTTPException(409, "Fleet peer text sharing consent changed during startup")
            run_stop_generation = owner.stop_generation
            try:
                transcript = await owner.run(
                    request.robot_ids, request.topic, request.utterances
                )
            except (httpx.HTTPError, OllamaStreamProviderError) as exc:
                raise HTTPException(503, "Conversation backend unavailable") from exc
            except asyncio.CancelledError:
                interrupted = owner.consume_interrupted_run(
                    expected_stop_generation=run_stop_generation,
                )
                if (
                    interrupted is None
                    or getattr(owner, "closed", False)
                    or owner.speaker_stop_unconfirmed
                    or getattr(app.state.runtime, "_close_task", None) is not None
                    or await http_request.is_disconnected()
                ):
                    raise
                current = asyncio.current_task()
                if current is not None and current.cancelling():
                    current.uncancel()
                return {
                    "mode": settings.mode,
                    "status": "interrupted",
                    "interrupted": True,
                    "stop_reason": "conversation_stop",
                    "transcript": interrupted["transcript"],
                    "sent_segments": interrupted["sent_segments"],
                    "physical_playback_verified": False,
                }
        except KeyError as exc:
            raise HTTPException(404, "Robot not found") from exc
        except RuntimeError as exc:
            raise HTTPException(409, str(exc)) from exc
        finally:
            group_request_active = False
        return {
            "mode": settings.mode,
            "transcript": transcript,
            "physical_playback_verified": False,
        }

    @app.post("/v1/conversation/stop", dependencies=[Depends(authorize)])
    async def stop_conversation():
        owner = app.state.runtime.conversation
        # An idle group STOP must not invalidate an unrelated pet's speech or feedback.
        if group_request_active or owner.active is not None or owner.speaker_stop_unconfirmed:
            await owner.stop()
        speaker = getattr(owner, "speaker", None)
        if getattr(speaker, "lease_retirement_uncertain", False) is True:
            return {"stopped": True, "speaker_release_unconfirmed": True}
        return {"stopped": True}

    register_pet_routes(
        app,
        runtime,
        None,
        settings=settings,
        operator=operator,
        authorize=authorize,
        requested_tool_context=requested_tool_context,
        current_tool_context=current_tool_context,
        apply_mutation=apply_memory_mutation,
    )

    async def apply_permissions(
        robot_id: str,
        *,
        camera_enabled: bool | None = None,
        mic_enabled: bool | None = None,
        motion_enabled: bool | None = None,
        host_audio_cues_enabled: bool | None = None,
    ) -> dict[str, object]:
        active_rt = app.state.runtime
        robot = settings.robot(robot_id)
        media = getattr(active_rt, "virtual_media", None)
        await active_rt.apply_owner_permissions(
            robot_id, camera_enabled=camera_enabled, mic_enabled=mic_enabled,
            motion_enabled=motion_enabled,
            host_audio_cues_enabled=host_audio_cues_enabled,
        )
        media_status = (
            media.status(robot_id, vision_model=settings.local_vision_model)
            if media is not None
            else {
                "camera_enabled": bool(settings.camera_enabled),
                **audio_permission_fields(settings),
                **({"mic_available": None} if settings.mode == "hardware" else {}),
            }
        )
        return {
            "robot_id": robot_id,
            "camera_enabled": bool(settings.camera_enabled),
            **audio_permission_fields(settings),
            "motion_enabled": bool(robot.motion_enabled),
            "motion_resets_on_restart": True,
            "quiet": bool(active_rt.pet.is_quiet(robot_id)),
            "media": media_status,
        }

    register_virtual_ui_routes(
        app,
        settings,
        operator=operator,
        stop_pet_and_audio=stop_pet_and_audio,
        apply_permissions=apply_permissions,
    )
    return app
