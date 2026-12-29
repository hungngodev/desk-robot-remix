"""Dock observations and operator motion admission for the Mac API."""
from __future__ import annotations

import asyncio

from fastapi import Depends, FastAPI, HTTPException, Request, Response

from .api_lifecycle import require_runtime_ready
from .config import Settings
from .controller import OperationError
from .dock_evidence import observe_dock_evidence
from .dock_runtime import observe_actual_dock
from .operations import bounded_head_reply
from .virtual_desk import VirtualDeskHead


def register_dock_routes(
    app: FastAPI, settings: Settings, *, authorize, operator, coordinator,
) -> None:
    @app.post("/v1/robots/{robot_id}/dock/approach",
              dependencies=[Depends(operator), Depends(require_runtime_ready)], status_code=202)
    async def dock_approach(robot_id: str):
        return coordinator().dock(robot_id).data()

    @app.get("/v1/robots/{robot_id}/dock/observe", dependencies=[Depends(authorize)])
    async def dock_observe(robot_id: str, request: Request):
        """Passive marker detection only, bounded by the original camera grant."""
        robot = coordinator().robot(robot_id)
        # Capture the generation before reading consent so an intervening
        # revoke/regrant cannot authorize an already admitted request.
        camera_grant = settings.camera_consent_generation
        if not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Camera consent required for dock observation")
        if settings.camera_consent_generation != camera_grant:
            raise HTTPException(409, "Camera grant changed during dock observation")

        def original_camera_grant_valid() -> bool:
            return (
                settings.voice_vision_tools_enabled
                and settings.camera_consent_generation == camera_grant
            )

        loop = asyncio.get_running_loop()
        observation = asyncio.create_task(observe_actual_dock(
            coordinator().heads[robot_id], robot,
            consent_valid=original_camera_grant_valid,
            require_full_provenance=settings.mode == "hardware",
        ))

        def cancel_observation() -> None:
            if not observation.done() and not observation.cancelling():
                observation.cancel()

        def revoke_observation(_settings: Settings) -> None:
            # Settings can be updated by an operator on another thread.
            loop.call_soon_threadsafe(cancel_observation)

        async def wait_for_disconnect() -> None:
            # APIIngress replays the admitted body before forwarding disconnects.
            while True:
                if (await request.receive())["type"] == "http.disconnect":
                    return

        settings.register_camera_revocation(revoke_observation)
        disconnected = asyncio.create_task(wait_for_disconnect())
        try:
            await asyncio.wait((observation, disconnected), return_when=asyncio.FIRST_COMPLETED)
        finally:
            # DetectorPool owns worker retirement. Never wait on a late diagnostic.
            cancel_observation()
            observation.add_done_callback(
                lambda task: None if task.cancelled() else task.exception()
            )
            disconnected.cancel()
            await asyncio.gather(disconnected, return_exceptions=True)

        if not settings.voice_vision_tools_enabled:
            raise HTTPException(403, "Camera consent revoked during dock observation")
        if settings.camera_consent_generation != camera_grant:
            raise HTTPException(409, "Camera grant changed during dock observation")
        if not disconnected.cancelled():
            disconnected.result()
            return Response(status_code=499)
        if observation.cancelling():
            raise asyncio.CancelledError
        result = observation.result()
        # A runtime consent denial must never become a successful diagnostic.
        if result is None or result.get("source") == "camera_consent_revoked":
            raise HTTPException(403, "Camera consent revoked during dock observation")
        # Other HOLD results are read-only diagnostic data, not motion success.
        return result

    @app.get("/v1/robots/{robot_id}/dock/ir",
             dependencies=[Depends(authorize)])
    async def dock_ir(robot_id: str):
        """Observe two independent NEC receivers, never move or charge."""
        coordinator().robot(robot_id)
        interactive = getattr(settings, "virtual_interactive", False)
        hardware = settings.mode == "hardware"
        head = coordinator().heads.get(robot_id) if hardware or interactive else None
        if not hardware and (not isinstance(head, VirtualDeskHead) or head.id != robot_id):
            return {
                "robot_id": robot_id, "available": False,
                "physical_qualified": False,
                "motor_authorized": False,
                "charging_authorized": False,
            }
        getter = getattr(head, "ir_status", None)
        if not callable(getter):
            raise OperationError("This head has no direct dual NEC receiver")
        return await bounded_head_reply(
            getter(), seconds=3.0, timeout_message="Dock IR observation timed out",
        )

    @app.get("/v1/robots/{robot_id}/dock/evidence",
             dependencies=[Depends(authorize)])
    async def dock_evidence(robot_id: str):
        """Three physical dock pin samples, never a battery charging verdict."""
        coordinator().robot(robot_id)
        if settings.mode != "hardware":
            return {
                "robot_id": robot_id, "state": "no_physical_hardware",
                "charging_verified": False, "motor_authorized": False,
                "charging_authorized": False,
            }
        head = coordinator().heads[robot_id]
        if not callable(getattr(head, "aux_status", None)):
            raise OperationError("This head has no dock auxiliary telemetry")
        return await observe_dock_evidence(head, robot_id)
