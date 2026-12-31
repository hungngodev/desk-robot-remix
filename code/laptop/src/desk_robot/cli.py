from __future__ import annotations

import argparse
import asyncio
import errno
import json
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import stat
import subprocess
import threading
import webbrowser
from datetime import UTC, datetime
from pathlib import Path

import httpx

from .body_setup import USBReplyError
from .calibration import Calibration
from .command_framing import command_ack_matches, expected_ack
from .config import (
    ConfigurationError,
    RobotConfig,
    Settings,
    api_credentials,
    is_local_endpoint,
    load_settings,
    read_private_env,
    secret,
)
from .conversation import conversation_turns
from .memory import clean_behavior_character, validate_pet_identity
from .operations import OperationError
from .private_files import parse_private_env
from .realtime_omni_protocol import PICKUP_COLORS, pet_name_key
from .runtime import Runtime
from .serial_device import require_local_serial_device
from .startup import (
    pip_profile,
    publish_profile,
    validate_pair_files,
    validate_serve_credentials,
    validate_serve_profile,
)

ROOT = Path(__file__).resolve().parents[3]


def load_env(path: Path, *, missing_ok: bool) -> None:
    """Read generated KEY=value secrets without executing shell content."""
    for key, value in read_private_env(path, missing_ok=missing_ok).items():
        os.environ.setdefault(key, value)


def write_secrets(path: Path, settings: Settings, *, add_missing: bool = False) -> int:
    """Create credentials, or append new fleet identities without rotating any token."""
    names = set(settings.credential_env_names())
    if not all(re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", name) for name in names):
        raise ValueError("Credential environment names must be valid identifiers")
    path.parent.mkdir(parents=True, exist_ok=True)
    flags = os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW
    if not add_missing:
        flags |= os.O_EXCL
    fd = os.open(path, flags, 0o600)
    with os.fdopen(fd, "a+", encoding="utf-8") as out:
        if not stat.S_ISREG(os.fstat(out.fileno()).st_mode):
            raise ValueError("Credentials must be a regular file")
        os.fchmod(out.fileno(), 0o600)
        out.seek(0)
        content = out.read()
        existing = parse_private_env(content)
        missing = sorted(names - existing.keys())
        if missing:
            if not content:
                out.write("# Private LAN credentials; keep out of version control.\n")
            elif not content.endswith("\n"):
                out.write("\n")
            out.writelines(f"{name}={secrets.token_urlsafe(32)}\n" for name in missing)
        return len(missing)


def _configured_robot(settings: Settings, robot_id: str) -> RobotConfig:
    """Translate an operator lookup failure without changing the shared API."""
    try:
        return settings.robot(robot_id)
    except KeyError as exc:
        raise ValueError(
            "Unknown robot ID; check the configured IDs with desk-robot doctor"
        ) from exc


async def _inspect_body_and_model(
    http: httpx.AsyncClient, robot_id: str, robot: RobotConfig, selected_backend: str,
) -> dict[str, object]:
    status = await http.get(f"/v1/robots/{robot_id}/status", timeout=6)
    status.raise_for_status()
    body = status.json()
    if (not isinstance(body, dict) or body.get("robot_id") != robot_id
            or body.get("backend") != selected_backend
            or robot.motor_backend != selected_backend):
        raise ValueError("Real WROOM body or motor backend identity not confirmed")

    vision = await http.get(f"/v1/pet/{robot_id}/vision-status", timeout=6)
    vision.raise_for_status()
    model = vision.json()
    if not isinstance(model, dict) or model.get("robot_id") != robot_id:
        raise ValueError("Mac vision owner returned wrong robot identity")

    return model


async def _inspect_frame(http: httpx.AsyncClient, robot_id: str) -> tuple[int, int]:
    frame = await http.get(f"/v1/pet/{robot_id}/omni-frame", timeout=8)
    frame.raise_for_status()
    jpeg = frame.content
    headers = frame.headers
    content_type = headers.get("content-type", "").partition(";")[0].strip().lower()
    if (headers.get("x-desk-robot-id") != robot_id
            or len(headers.get_list("content-type")) != 1
            or content_type != "image/jpeg"
            or not 10 <= len(jpeg) <= 1_000_000
            or not jpeg.startswith(b"\xff\xd8")
            or not jpeg.endswith(b"\xff\xd9")):
        raise ValueError("Real live XIAO JPEG identity or format invalid")
    try:
        age = int(headers["x-desk-camera-age-ms"])
    except (KeyError, ValueError) as exc:
        raise ValueError("Live XIAO frame age missing") from exc
    if not 0 <= age <= 1000:
        raise ValueError("Live XIAO frame expired")
    try:
        receipt = int(headers["x-desk-camera-receipt-us"])
        motion = int(headers["x-desk-frame-motion-ppm"])
    except (KeyError, ValueError) as exc:
        raise ValueError("Real camera provenance metadata missing") from exc
    if receipt <= 0 or not 0 <= motion <= 1_000_000:
        raise ValueError("Real camera receipt or motion metadata invalid")

    return len(jpeg), age


async def _inspect_context(http: httpx.AsyncClient, robot_id: str) -> tuple[int, int]:
    context = await http.get(
        f"/v1/pet/{robot_id}/interaction-context", timeout=6
    )
    context.raise_for_status()
    evidence = context.json()
    if not isinstance(evidence, dict):
        raise ValueError("Multimodal source context contract invalid")
    timeline = evidence.get("current_interaction_timeline")
    if (evidence.get("robot_id") != robot_id
            or evidence.get("raw_media_included") is not False
            or evidence.get("persistent_memory_included") is not False
            or not isinstance(timeline, list)
            or not isinstance(evidence.get("model_context"), str)
            or len(evidence["model_context"]) > 400
            or evidence.get("model_context_untrusted_not_instructions")
                is not True):
        raise ValueError("Multimodal source context contract invalid")
    return len(timeline), len(evidence["model_context"])


async def _inspect_look(http: httpx.AsyncClient, robot_id: str) -> dict[str, object]:
    response = await http.post(
        f"/v1/pet/{robot_id}/look",
        json={"question": "What object is visible directly in front of me?"},
        timeout=23,
    )
    response.raise_for_status()
    seen = response.json()
    if (not isinstance(seen, dict)
            or seen.get("robot_id") != robot_id
            or seen.get("source") != "authenticated_xiao_camera_and_local_vlm"
            or type(seen.get("frames_used")) is not int
            or seen["frames_used"] < 1
            or seen.get("motor_authorized") is not False
            or seen.get("charging_authorized") is not False
            or not isinstance(seen.get("answer"), str)
            or not seen["answer"].strip()):
        raise ValueError("Local VLM evidence or actuator boundary invalid")
    return {"live_tool_tested": True, "visual_answer": seen["answer"][:300]}


async def _inspect_media(
    http: httpx.AsyncClient, robot_id: str, robot: RobotConfig,
    selected_backend: str, *, look: bool,
) -> dict[str, object]:
    model = await _inspect_body_and_model(http, robot_id, robot, selected_backend)
    jpeg_bytes, age = await _inspect_frame(http, robot_id)
    context_events, context_chars = await _inspect_context(http, robot_id)
    result: dict[str, object] = {
        "robot_id": robot_id,
        "real_head_status_received": True,
        "xiao_jpeg_received": True,
        "xiao_jpeg_bytes": jpeg_bytes,
        "mac_frame_receipt_age_ms": age,
        "camera_model_configured": model.get("multimodal_model_configured") is True,
        "live_context_events": context_events,
        "live_context_chars": context_chars,
        "live_tool_tested": False,
        "motor_armed_or_charging_verified": False,
        "camera_exposure_timing_physically_verified": False,
    }
    if look:
        result.update(await _inspect_look(http, robot_id))
    return result


async def inspect_live_media(settings: Settings, robot_id: str, *, look: bool = False,
                             client: httpx.AsyncClient | None = None,
                             base_url: str = "http://127.0.0.1:8765") -> dict[str, object]:
    """Read-only end-to-end Mac/head/vision preflight, with NO actuator permit."""
    if settings.mode != "hardware" or not settings.voice_vision_tools_enabled:
        raise ValueError("Real XIAO camera preflight requires hardware vision consent")
    robot = _configured_robot(settings, robot_id)
    if not robot.device_id:
        raise ValueError("A configured real Xiaozhi head device ID is required")
    selected_backend = robot.motor_backend
    if selected_backend not in ("stepper_28byj48", "dc_pwm_guarded"):
        raise ValueError("Live WROOM diagnosis requires a verified motor backend")

    if client is not None:
        return await _inspect_media(client, robot_id, robot, selected_backend, look=look)
    async with httpx.AsyncClient(
        base_url=base_url,
        headers={
            "Authorization": f"Bearer {secret(settings.tools_token_env)}",
            "X-Desk-Robot-Mode": settings.mode,
        },
        # The authenticated local Mac endpoint must ignore ambient proxies.
        trust_env=False,
        timeout=8,
    ) as http:
        return await _inspect_media(http, robot_id, robot, selected_backend, look=look)


async def demo(settings: Settings) -> dict[str, object]:
    if settings.mode != "simulation":
        raise ValueError("Demo requires the simulation config; it never talks to physical heads")
    participants = [r.id for r in settings.robots[:5]]
    solo = len(participants) == 1
    runtime = await Runtime.create(settings)
    try:
        robot = participants[0]
        try:
            await runtime.coordinator.operator_arm(robot)
            job = runtime.coordinator.pickup(robot, "key")
        except OperationError as exc:
            raise ValueError(str(exc)) from None
        await runtime.coordinator.tasks[job.id]
        report = {
            "mode": "simulation",
            "physical_acceptance_pass": False,
            "pickup": job.data(),
            "conversation": [],
        }
        if solo:
            report["conversation_skipped_reason"] = "single_robot"
        else:
            report["conversation"] = await runtime.conversation.run(
                participants, "Take turns describing the desk"
            )
        return report
    finally:
        await runtime.close()


async def _request_live_read(
    client: httpx.AsyncClient, args: argparse.Namespace, settings: Settings,
) -> httpx.Response:
    if settings.mode != "hardware":
        raise ValueError("Live camera tools require a physical XIAO head")
    _configured_robot(settings, args.robot)  # Validate configured robot identity.
    if args.action == "look" and not settings.voice_vision_tools_enabled:
        raise ValueError("Live vision consent is disabled in local configuration")
    if args.action == "look":
        question = args.question.strip()
        if not 3 <= len(question) <= 280:
            raise ValueError("Visual question must have 3 to 280 characters")
        result = await client.post(
            f"/v1/pet/{args.robot}/look",
            json={"question": question}, timeout=23,
        )
    elif args.action == "situation":
        result = await client.get(
            f"/v1/pet/{args.robot}/interaction-context", timeout=8,
        )
    elif args.action == "power":
        result = await client.get(
            f"/v1/pet/{args.robot}/power-status", timeout=8,
        )
    else:
        result = await client.get(
            f"/v1/pet/{args.robot}/vision-status", timeout=8,
        )
    return result


def _read_behavior_proposal(path: Path) -> dict[str, object]:
    """Read a bounded JSON behavior proposal file without following symlinks."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "r", encoding="utf-8") as handle:
        st = os.fstat(handle.fileno())
        if not stat.S_ISREG(st.st_mode):
            raise ValueError("Proposal path must be a regular file")
        raw = handle.read(65537)
    if len(raw) > 65536:
        raise ValueError("Proposal JSON exceeds 64 KiB limit")
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("Proposal JSON must be an object")
    required = {"expected_revision", "character", "preferences"}
    allowed = required | {"note", "name", "voice"}
    if not required.issubset(data.keys()) or set(data.keys()) - allowed:
        raise ValueError(
            "Proposal JSON must contain expected_revision, character, preferences"
            " (optional name, voice and note)"
        )
    return data


_PATH_ROBOT_ID = re.compile(r"[A-Za-z0-9_-]{1,40}\Z")
_PATH_INTENT_ID = re.compile(r"[A-Za-z0-9_.:-]{1,96}\Z")


def _require_path_id(value: str, label: str, pattern: re.Pattern[str]) -> str:
    if not isinstance(value, str) or ".." in value or not pattern.fullmatch(value):
        raise ValueError(f"Invalid {label}")
    return value


async def _request_pet(client: httpx.AsyncClient, args: argparse.Namespace) -> object:
    cmd = args.pet_action
    if cmd == "list":
        result = await client.get("/v1/pets", timeout=8)
    else:
        robot = _require_path_id(args.robot, "robot ID", _PATH_ROBOT_ID)
        if cmd == "show":
            result = await client.get(f"/v1/pet/{robot}/profile", timeout=8)
        elif cmd == "history":
            result = await client.get(
                f"/v1/pet/{robot}/outcomes",
                params={"since_days": args.since_days, "limit": args.limit},
                timeout=8,
            )
        elif cmd == "feedback":
            fb_body: dict[str, object] = {
                "event_id": args.event_id,
                "feedback": args.feedback,
            }
            if args.outcome_id is not None:
                fb_body["outcome_id"] = args.outcome_id
            result = await client.post(
                f"/v1/pet/{robot}/feedback",
                json=fb_body,
                timeout=8,
            )
        elif cmd == "inspect-outcome":
            outcome_id = _require_path_id(args.outcome_id, "outcome ID", _PATH_INTENT_ID)
            result = await client.get(
                f"/v1/pet/{robot}/outcomes/{outcome_id}", timeout=8,
            )
        elif cmd == "projects":
            result = await client.get(f"/v1/pet/{robot}/projects", timeout=8)
        elif cmd == "edit":
            validate_pet_identity(args.name, args.voice)
            character = args.character
            preferences = args.preference
            if character is None or preferences is None or args.name is not None:
                profile_resp = await client.get(f"/v1/pet/{robot}/profile", timeout=8)
                profile_resp.raise_for_status()
                profile = profile_resp.json()
                if not isinstance(profile, dict) or profile.get("robot_id") != robot:
                    raise ValueError("Invalid pet profile response")
                if args.name is not None and pet_name_key(profile.get("name")) in (None, "robot"):
                    raise ValueError("Invalid name in pet profile response")
                if character is None:
                    character = profile.get("character")
                    if not isinstance(character, str):
                        raise ValueError("Invalid character in pet profile response")
                if preferences is None:
                    preferences = profile.get("preferences")
                    if not isinstance(preferences, list) or not all(
                        isinstance(item, str) for item in preferences
                    ):
                        raise ValueError("Invalid preferences in pet profile response")
            character = clean_behavior_character(
                character, profile["name"] if args.name is not None else None, args.name,
            )
            proposal: dict[str, object] = {
                "expected_revision": args.expected_revision,
                "character": character,
                "preferences": preferences,
                "note": args.note,
            }
            if args.name is not None:
                proposal["name"] = args.name
            if args.voice is not None:
                proposal["voice"] = args.voice
            if args.dry_run:
                return {"robot_id": robot, "dry_run": True, "proposal": proposal}
            result = await client.post(
                f"/v1/pet/{robot}/behavior",
                json=proposal,
                timeout=8,
            )
        elif cmd == "apply":
            proposal = _read_behavior_proposal(args.file)
            result = await client.post(
                f"/v1/pet/{robot}/behavior",
                json=proposal,
                timeout=8,
            )
        elif cmd == "undo":
            result = await client.post(
                f"/v1/pet/{robot}/behavior/undo",
                json={"target_revision": args.target_revision},
                timeout=8,
            )
        elif cmd == "reset-habits":
            result = await client.post(f"/v1/pet/{robot}/habits/reset", timeout=8)
        elif cmd == "turn":
            payload: dict[str, object] = {
                "text": args.text,
                "role": args.role,
                "is_directed": not args.undirected,
            }
            if args.target is not None:
                payload["active_target"] = args.target
            if args.event_id is not None:
                payload["event_id"] = args.event_id
            result = await client.post(
                f"/v1/pet/{robot}/turn",
                json=payload,
                timeout=30,
            )
        elif cmd == "reminders":
            if args.cancel is not None:
                intent_id = _require_path_id(args.cancel, "reminder ID", _PATH_INTENT_ID)
                result = await client.delete(
                    f"/v1/pet/{robot}/reminders/{intent_id}", timeout=8,
                )
            elif args.add:
                if not (args.trigger_kind and args.trigger_query and args.message):
                    raise ValueError(
                        "reminders --add requires --trigger-kind, --trigger-query, and --message"
                    )
                payload: dict[str, object] = {
                    "trigger_kind": args.trigger_kind,
                    "trigger_query": args.trigger_query,
                    "message": args.message,
                    "max_deliveries": args.max_deliveries,
                }
                if args.due_at is not None:
                    payload["due_at"] = args.due_at
                if args.deadline_at is not None:
                    payload["deadline_at"] = args.deadline_at
                result = await client.post(
                    f"/v1/pet/{robot}/reminders", json=payload, timeout=8,
                )
            else:
                params = [("state", item) for item in (args.state or ())]
                result = await client.get(
                    f"/v1/pet/{robot}/reminders", params=params, timeout=8,
                )
        elif cmd == "context":
            result = await client.get(f"/v1/pet/{robot}/context", timeout=8)
        elif cmd == "ideas":
            if args.dismiss is not None:
                idea_id = _require_path_id(args.dismiss, "idea ID", _PATH_INTENT_ID)
                result = await client.delete(
                    f"/v1/pet/{robot}/ideas/{idea_id}", timeout=8,
                )
            elif args.add:
                result = await client.post(
                    f"/v1/pet/{robot}/ideas",
                    json={
                        "summary": args.add,
                        "context_tags": list(args.tag or ()),
                        "ttl_s": args.ttl_s,
                    },
                    timeout=8,
                )
            else:
                result = await client.get(f"/v1/pet/{robot}/ideas", timeout=8)
        elif cmd == "habits":
            if (args.key is None) != (args.value is None):
                raise ValueError("Supply --key and --value together to edit a habit")
            if args.key is not None:
                try:
                    parsed_val: object = json.loads(args.value)
                except json.JSONDecodeError:
                    parsed_val = args.value
                result = await client.post(
                    f"/v1/pet/{robot}/habits",
                    json={"key": args.key, "value": parsed_val, "source": args.source},
                    timeout=8,
                )
            else:
                result = await client.get(f"/v1/pet/{robot}/habits", timeout=8)
        elif cmd == "forget":
            result = await client.post(
                f"/v1/pet/{robot}/forget",
                json={"event_ids": list(args.event_id)},
                timeout=8,
            )
        elif cmd == "attention":
            result = await client.post(
                f"/v1/pet/{robot}/attention",
                json={
                    "idle_seconds": args.idle_seconds,
                    "app_switch_count": args.app_switch_count,
                    "focus_active": bool(args.focus_active),
                },
                timeout=8,
            )
        elif cmd == "constraints":
            if args.expected_revision is not None:
                result = await client.post(
                    f"/v1/pet/{robot}/constraints",
                    json={
                        "expected_revision": args.expected_revision,
                        "backoff_enabled": bool(args.backoff_enabled),
                        "dedup_window_s": (
                            0.0 if args.dedup_window_s is None else args.dedup_window_s
                        ),
                        "max_utterance_chars": args.max_utterance_chars,
                        "activity_interval_s": args.activity_interval_s,
                        "note": "constraints_update" if args.note is None else args.note,
                    },
                    timeout=8,
                )
            else:
                result = await client.get(f"/v1/pet/{robot}/constraints", timeout=8)
        else:
            raise ValueError(f"Unknown pet action: {cmd}")
    result.raise_for_status()
    return result.json()


async def request(args: argparse.Namespace, settings: Settings) -> object:
    mode = settings.mode
    if args.action == "power" and mode != "hardware":
        raise ValueError("Power status requires hardware mode for the WROOM fuel gauge")
    headers = {"Authorization": f"Bearer {secret(settings.coordinator_token_env)}"}
    # Explicit Mac API bearer credentials must not transit env HTTP proxies.
    async with httpx.AsyncClient(
        base_url=args.url, headers=headers, timeout=310, trust_env=False,
    ) as client:
        if mode == "simulation":
            # The default URL is shared by both modes. Verify before any robot
            # request, then bind subsequent requests to simulation at ingress.
            health = await client.get("/v1/health", timeout=5)
            health.raise_for_status()
            state = health.json()
            if (not isinstance(state, dict) or state.get("mode") != "simulation"
                    or state.get("runtime_ready") is not True):
                raise ValueError("Simulation CLI requires a ready simulation server")
        client.headers["X-Desk-Robot-Mode"] = mode
        if args.action == "pet":
            return await _request_pet(client, args)
        if args.action == "status":
            result = await client.get(f"/v1/robots/{args.robot}/status")
        elif args.action == "job":
            result = await client.get(f"/v1/jobs/{args.job}")
        elif args.action in ("look", "situation", "vision", "power"):
            result = await _request_live_read(client, args, settings)
        elif args.action == "chat":
            turns = conversation_turns(args.robots, args.turns)
            result = await client.post(
                "/v1/conversation",
                json={"robot_ids": args.robots, "topic": args.topic, "utterances": turns},
            )
        else:
            payload = {}
            if args.action == "move":
                payload["command"] = args.command
            elif args.action == "pickup":
                payload["target"] = args.target
                if args.color is not None:
                    payload["color"] = args.color
            result = await client.post(f"/v1/robots/{args.robot}/{args.action}", json=payload)
        result.raise_for_status()
        return result.json()


def _parse_bool_arg(value: str) -> bool:
    lowered = value.strip().casefold()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    raise argparse.ArgumentTypeError("Expected 'true' or 'false'")


def _add_pet_subparser(sub: argparse._SubParsersAction) -> None:
    json_parent = argparse.ArgumentParser(add_help=False)
    json_parent.add_argument(
        "--json", action="store_true", dest="pet_json", default=argparse.SUPPRESS,
        help="Emit compact machine-readable JSON",
    )
    pet = sub.add_parser(
        "pet", parents=[json_parent],
        help="Inspect pet profiles, 7-day outcomes, reminders, and reversible preferences",
    )
    pet_sub = pet.add_subparsers(dest="pet_action", required=True)
    pet_sub.add_parser("list", parents=[json_parent], help="List configured pets")
    show = pet_sub.add_parser("show", parents=[json_parent], help="Show pet profile")
    show.add_argument("robot")
    history = pet_sub.add_parser(
        "history", parents=[json_parent], help="List 7-day brief interaction outcomes",
    )
    history.add_argument("robot")
    history.add_argument("--since-days", type=float, default=7.0)
    history.add_argument("--limit", type=int, default=100)
    feedback = pet_sub.add_parser(
        "feedback", parents=[json_parent], help="Attach brief feedback to an outcome event_id",
    )
    feedback.add_argument("robot")
    feedback.add_argument("event_id")
    feedback.add_argument("feedback")
    feedback.add_argument("--outcome-id", default=None)
    inspect_out = pet_sub.add_parser(
        "inspect-outcome", parents=[json_parent],
        help="Inspect one selected outcome and its behavior revision",
    )
    inspect_out.add_argument("robot")
    inspect_out.add_argument("outcome_id")
    projects_cmd = pet_sub.add_parser(
        "projects", parents=[json_parent], help="List long-term projects for a pet",
    )
    projects_cmd.add_argument("robot")
    edit = pet_sub.add_parser(
        "edit", parents=[json_parent],
        help="Update or dry-run a reversible behavior revision",
    )
    edit.add_argument("robot")
    edit.add_argument("--expected-revision", type=int, required=True)
    edit.add_argument("--name", help="Set the pet's spoken name without changing its ID")
    edit.add_argument("--voice", help="Select an installed Kokoro voice, e.g. af_heart")
    edit.add_argument("--character", default=None)
    edit.add_argument("--preference", action="append")
    edit.add_argument("--note", default="")
    edit.add_argument("--dry-run", action="store_true")
    apply_cmd = pet_sub.add_parser(
        "apply", parents=[json_parent],
        help="Apply a JSON behavior proposal file",
    )
    apply_cmd.add_argument("robot")
    apply_cmd.add_argument("file", type=Path)
    undo = pet_sub.add_parser(
        "undo", parents=[json_parent],
        help="Revert pet behavior to a target revision",
    )
    undo.add_argument("robot")
    undo.add_argument("target_revision", type=int)
    reset_habits = pet_sub.add_parser(
        "reset-habits", parents=[json_parent],
        help="Reset learned habits while preserving character",
    )
    reset_habits.add_argument("robot")
    reminders = pet_sub.add_parser(
        "reminders", parents=[json_parent],
        help="List, add, or cancel standing reminders",
    )
    reminders.add_argument("robot")
    reminders.add_argument("--state", action="append", default=[])
    reminders.add_argument("--add", action="store_true")
    reminders.add_argument("--trigger-kind", default=None)
    reminders.add_argument("--trigger-query", default=None)
    reminders.add_argument("--message", default=None)
    reminders.add_argument("--due-at", type=float, help="Unix time for a one-shot timer")
    reminders.add_argument("--deadline-at", type=float, help="Optional expiry in Unix seconds")
    reminders.add_argument("--max-deliveries", type=int, default=1)
    reminders.add_argument("--cancel", default=None)
    turn_cmd = pet_sub.add_parser(
        "turn", parents=[json_parent],
        help="Run a single unified brain turn for a pet",
    )
    turn_cmd.add_argument("robot")
    turn_cmd.add_argument("text")
    turn_cmd.add_argument("--target", default=None)
    turn_cmd.add_argument("--event-id", default=None)
    turn_cmd.add_argument(
        "--role", choices=("human", "observation", "initiative"), default="human",
    )
    turn_cmd.add_argument("--undirected", action="store_true")
    context_cmd = pet_sub.add_parser(
        "context", parents=[json_parent],
        help="Show live bounded working context for a pet",
    )
    context_cmd.add_argument("robot")
    ideas_cmd = pet_sub.add_parser(
        "ideas", parents=[json_parent],
        help="List, add, or dismiss short-lived local ideas",
    )
    ideas_cmd.add_argument("robot")
    idea_action = ideas_cmd.add_mutually_exclusive_group()
    idea_action.add_argument("--add")
    idea_action.add_argument("--dismiss")
    ideas_cmd.add_argument("--tag", action="append", default=[])
    ideas_cmd.add_argument("--ttl-s", type=float, default=3600.0)
    habits_cmd = pet_sub.add_parser(
        "habits", parents=[json_parent],
        help="List or set learned habits for a pet",
    )
    habits_cmd.add_argument("robot")
    habits_cmd.add_argument("--key", default=None)
    habits_cmd.add_argument("--value", default=None)
    habits_cmd.add_argument("--source", default="operator")
    forget_cmd = pet_sub.add_parser(
        "forget", parents=[json_parent],
        help="Forget linked ideas, reminders, and cues for given event IDs",
    )
    forget_cmd.add_argument("robot")
    forget_cmd.add_argument("event_id", nargs="+")
    attn_cmd = pet_sub.add_parser(
        "attention", parents=[json_parent],
        help="Post advisory-only Mac attention signal for a pet",
    )
    attn_cmd.add_argument("robot")
    attn_cmd.add_argument("--idle-seconds", type=float, default=None)
    attn_cmd.add_argument("--app-switch-count", type=int, default=0)
    attn_cmd.add_argument("--focus-active", action="store_true")
    constraints_cmd = pet_sub.add_parser(
        "constraints", parents=[json_parent],
        help="Inspect or replace optional BehaviorConstraints (writes require --expected-revision)",
    )
    constraints_cmd.add_argument("robot")
    constraints_cmd.add_argument("--expected-revision", type=int, default=None)
    constraints_cmd.add_argument("--backoff-enabled", type=_parse_bool_arg, default=None)
    constraints_cmd.add_argument("--dedup-window-s", type=float, default=None)
    constraints_cmd.add_argument("--max-utterance-chars", type=int, default=None)
    constraints_cmd.add_argument("--activity-interval-s", type=float, default=None)
    constraints_cmd.add_argument("--note", default=None)


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Desk robot setup and supervised controls")
    p.add_argument("--config", type=Path, default=None)
    p.add_argument("--secrets", type=Path,
                   help="Private file (default: local.env beside --config); ignored by demo")
    p.add_argument("--url", default="http://127.0.0.1:8765")
    p.add_argument("--json", action="store_true", help="Emit compact JSON output")
    sub = p.add_subparsers(dest="action", required=True)
    _add_pet_subparser(sub)
    pair = sub.add_parser("pair", help="Prepare one Sense profile offline")
    pair.add_argument("--head-ip", required=True, help="Sense private LAN IPv4 address")
    pair.add_argument("--device-id", required=True, help="Wi-Fi station MAC (colon-separated)")
    pair.add_argument("--check-only", action="store_true", help="Validate without writing files")
    setup = sub.add_parser("setup", help="Guide local USB installation setup without arming")
    setup.add_argument("--port", required=True, help="Exact WROOM USB serial device")
    setup.add_argument(
        "--stage",
        choices=["imu", "floor", "lift", "jaw", "direction", "all"],
        default="imu",
        help="Setup stage to measure and commit over local USB (default: imu)",
    )
    setup.add_argument("--lift-min", type=int, default=None)
    setup.add_argument("--lift-max", type=int, default=None)
    setup.add_argument("--jaw-open", type=int, default=None)
    setup.add_argument("--jaw-closed", type=int, default=None)
    setup.add_argument("--jaw-sign", type=int, choices=[-1, 1], default=None)
    setup.add_argument("--jaw-max-delta", type=int, default=None)
    setup.add_argument("--jaw-baseline", type=int, default=None)
    setup.add_argument("--dir-left-mm", type=int, default=None)
    setup.add_argument("--dir-right-mm", type=int, default=None)
    setup.add_argument("--dir-rear-mm", type=int, default=None)
    setup.add_argument("--dir-fresh-ms", type=int, default=None)
    demo_help = "Simulate pickup. With two or more robots, also run a group conversation."
    sub.add_parser("demo", help=demo_help, description=demo_help)
    doctor = sub.add_parser("doctor", help="Check local and optional live read-only prerequisites")
    doctor.add_argument("--live", action="store_true",
                        help="Verify real XIAO JPEG and Mac multimodal context")
    doctor.add_argument("--look", action="store_true",
                        help="Also invoke the read-only local vision tool")
    doctor.add_argument("--robot", default=None,
                        help="Robot ID for --live or --look only (default: first configured)")
    credentials = sub.add_parser("secrets", help="Create private tokens; never prints their values")
    credentials.add_argument(
        "--add-missing",
        action="store_true",
        help="Append missing fleet tokens; preserve existing ones",
    )
    serve = sub.add_parser("serve", help="Start the coordinator for the paired Sense or --config")
    serve.add_argument("--check-only", action="store_true",
                       help="Check the local profile and credentials without contacting hardware")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8765)
    launch = sub.add_parser(
        "launch",
        help="Launch one local virtual pet with readiness checks and scoped teardown",
    )
    launch.add_argument("--host", default="127.0.0.1")
    launch.add_argument("--port", type=int, default=8765)
    launch.add_argument("--memory-dir", type=Path, default=None)
    launch.add_argument("--world", choices=("desk", "mujoco"), help="Virtual sensor backend")
    launch.add_argument("--no-browser", action="store_true")
    launch.add_argument("--check-only", action="store_true")
    launch.add_argument("--start-ollama", action="store_true")
    for action in ("status", "enable", "stop", "move", "pickup"):
        part = sub.add_parser(action)
        part.add_argument("robot")
        if action == "move":
            part.add_argument("command", help='One bounded command, e.g. "drive 15 15 100"')
        if action == "pickup":
            part.add_argument("target", choices=["key", "candy"])
            part.add_argument("color", nargs="?", choices=PICKUP_COLORS,
                              help="Requested color in the interactive simulator")
    for action in ("look", "situation", "vision", "power"):
        part = sub.add_parser(action, help=(
            "Ask the real XIAO camera and local vision model"
            if action == "look" else
            "Inspect recent private transient sensor, tool and voice context"
            if action == "situation" else
            "Read raw WROOM fuel gauge data, never verified charging"
            if action == "power" else
            "Read actual Mac camera and model diagnostics"
        ))
        part.add_argument("robot")
        if action == "look":
            part.add_argument("question")
    sub.add_parser("job").add_argument("job")
    chat = sub.add_parser("chat")
    chat.add_argument("robots", nargs="+")
    chat.add_argument("--topic", default="Say hello to each other")
    chat.add_argument("--turns", type=int, default=None, choices=range(1, 11))
    return p


def _doctor_room_station(settings: Settings) -> dict[str, str]:
    if not getattr(settings, "room_station_enabled", False):
        return {"status": "disabled"}
    port = settings.room_station_port
    try:
        if port is None:
            raise ValueError("Room station port is not configured")
        require_local_serial_device(port)
    except ValueError:
        return {
            "status": "device_unavailable",
            "next_action": (
                "Connect the room station by USB and set room_station_port to its direct "
                "/dev/ device, or disable the optional station and rerun doctor."
            ),
        }
    return {"status": "device_present_not_verified"}


def _doctor_calibration(robot: RobotConfig, *, simulation: bool) -> dict[str, object]:
    """Check declared fixture evidence; pickup owns durable expiry and admission."""
    path = robot.calibration
    if not simulation:
        return {"calibration_file_present": bool(path and path.is_file())}

    present = False
    try:
        if path is None:
            status = "missing"
        elif not stat.S_ISREG(path.stat().st_mode):
            status = "unreadable"
        else:
            present = True
            fixture = Calibration.load(path)
            if not fixture.measured:
                status = "unmeasured"
            elif (
                (not fixture.simulation_only and fixture.robot_id is None)
                or fixture.robot_id not in (None, robot.id)
                or fixture.head_device_id not in (None, robot.device_id)
            ):
                status = "identity_mismatch"
            elif fixture.expires_at is not None and datetime.now(UTC) >= fixture.expires_at:
                status = "expired"
            else:
                status = "valid"
    except FileNotFoundError:
        present = False
        status = "missing"
    except OSError:
        status = "unreadable"
    except (json.JSONDecodeError, UnicodeDecodeError):
        status = "invalid_json"
    except ValueError:
        status = "invalid_schema"
    return {"calibration_file_present": present, "simulation_fixture_status": status}


def _doctor_report(args: argparse.Namespace, settings: Settings) -> dict[str, object]:
    trials_file = settings.trials_file
    result: dict[str, object] = {
        "mode": settings.mode,
        "python_env": True,
        "ollama_installed": shutil.which("ollama") is not None,
        "ffmpeg_installed": shutil.which("ffmpeg") is not None,
        "physical_test_status": "not run",
        "trials_file": str(trials_file),
        "trials_file_present": trials_file.is_file(),
        "room_station": _doctor_room_station(settings),
        "credentials_present": all(
            os.environ.get(n)
            for n in (settings.coordinator_token_env, settings.tools_token_env)
        ),
        "robots": [
            {
                "id": r.id,
                "motion_enabled": r.motion_enabled,
                **_doctor_calibration(r, simulation=settings.mode == "simulation"),
            }
            for r in settings.robots
        ],
    }
    if not result["credentials_present"]:
        result["credentials_next_action"] = (
            "Run desk-robot with the same config and secrets options and the "
            "secrets --add-missing command, then rerun doctor. Do not share token values."
        )
    else:
        try:
            api_credentials(settings)
        except ValueError as exc:
            result["credentials_next_action"] = (
                f"{exc}. Fix the local credentials, then rerun doctor. Do not share token values."
            )
    if args.live or args.look:
        result["live_media"] = asyncio.run(inspect_live_media(
            settings, args.robot or settings.robots[0].id,
            look=args.look, base_url=args.url,
        ))
    return result


def _demo_exit_code(report: dict[str, object], settings: Settings) -> int:
    pickup = report.get("pickup")
    if not isinstance(pickup, dict) or pickup.get("state") != "succeeded":
        return 1
    result = pickup.get("result")
    if not isinstance(result, dict) or result.get("placed_visually_verified") is not True:
        return 1

    participants = [r.id for r in settings.robots[:5]]
    turns = report.get("conversation")
    if len(participants) == 1:
        skipped = report.get("conversation_skipped_reason") == "single_robot"
        return 0 if skipped and turns == [] else 1
    if not isinstance(turns, list) or len(turns) != conversation_turns(participants):
        return 1
    for index, turn in enumerate(turns):
        expected = participants[index % len(participants)]
        if not isinstance(turn, dict) or turn.get("robot_id") != expected:
            return 1
    return 0


def _status_state(value: object, robot_id: str) -> str | None:
    if not isinstance(value, dict) or value.get("robot_id") != robot_id:
        return None
    health = value.get("health")
    if not isinstance(health, dict):
        return None
    state = health.get("state")
    return state if isinstance(state, str) and state in (
        "reported", "degraded", "unverified",
    ) else None


def _status_exit_code(value: object, robot_id: str) -> int:
    state = _status_state(value, robot_id)
    if state is None:
        raise ValueError("Coordinator status response invalid; completion unconfirmed.")
    if state == "degraded":
        return 1
    if state == "unverified":
        return 2
    return 0


def _degraded_status(value: object, robot_id: str) -> bool:
    return _status_state(value, robot_id) == "degraded"


def _forward_sighup_to_sigterm(_signum: int, _frame: object) -> None:
    """Translate SIGHUP into SIGTERM so uvicorn runs graceful ASGI lifespan teardown."""
    signal.raise_signal(signal.SIGTERM)


def _run_uvicorn_server(app: object, *, host: str, port: int) -> None:
    """Run uvicorn while routing SIGHUP through clean ASGI lifespan teardown."""
    import uvicorn

    previous_sighup = None
    sighup = getattr(signal, "SIGHUP", None)
    if sighup is not None and threading.current_thread() is threading.main_thread():
        previous_sighup = signal.getsignal(sighup)
        signal.signal(sighup, _forward_sighup_to_sigterm)
    try:
        uvicorn.run(
            app, host=host, port=port, timeout_graceful_shutdown=1,
        )
    finally:
        if sighup is not None and previous_sighup is not None:
            signal.signal(sighup, previous_sighup)


def _check_port_available(host: str, port: int) -> None:
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("--port must be between 1 and 65535")
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    with socket.socket(family, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise ValueError(f"Cannot bind {host} port {port}: {exc}") from exc
            raise ValueError(
                f"Port {port} on {host} is already in use; "
                "stop the conflicting app or pass --port <other>"
            ) from exc


def _probe_local_http(url: str, *, timeout_s: float = 1.5) -> int | None:
    """Report HTTP status only, not configured model or voice readiness."""
    if not is_local_endpoint(url):
        return None
    try:
        with httpx.Client(trust_env=False, timeout=timeout_s) as client:
            return client.get(url).status_code
    except (httpx.HTTPError, OSError, TimeoutError):
        return None


async def _check_virtual_services(
    settings: Settings, model_http: int | None, speech_http: int | None,
) -> dict[str, str]:
    from .simulator import LocalVirtualSpeaker
    from .speech_adapters import LocalInferenceUnavailable, OllamaChat, runtime_http_client

    result = {"model_decision": "unavailable", "voice_synthesis": "unavailable"}
    async with runtime_http_client() as client:
        if model_http == 200 and is_local_endpoint(settings.model_endpoint.url):
            try:
                async with asyncio.timeout(45):
                    answer = await OllamaChat(settings, client).decide(
                        {"text": "Please say hello.", "role": "human"}, tools=(),
                    )
                result["model_decision"] = answer.action
            except LocalInferenceUnavailable:
                result["model_decision"] = "local_execution_unverified"
            except (httpx.HTTPError, TimeoutError, RuntimeError, ValueError):
                result["model_decision"] = "failed"
        if speech_http == 200 and is_local_endpoint(settings.kokoro_url):
            speaker = LocalVirtualSpeaker(settings, client)
            audio = await speaker.synthesize(settings.robots[0], "Hello.")
            result["voice_synthesis"] = "wav" if audio else "failed"
    return result


def _terminate_managed_procs(procs: list[subprocess.Popen]) -> None:
    for proc in reversed(procs):
        if proc.poll() is not None:
            continue
        try:
            proc.terminate()
            proc.wait(timeout=3.0)
        except subprocess.TimeoutExpired:
            proc.kill()
            try:
                proc.wait(timeout=2.0)
            except subprocess.TimeoutExpired:
                pass
        except OSError:
            pass


def _launch_virtual_pet(
    args: argparse.Namespace,
    settings: Settings,
    secrets_path: Path,
) -> dict[str, object]:
    """Check local readiness, auto-create private secrets, and serve one virtual pet."""
    if settings.mode != "simulation" or not settings.virtual_interactive:
        raise ValueError(
            "launch requires a virtual interactive simulation profile; use serve for other profiles"
        )
    if args.world is not None:
        settings.virtual_world = args.world
    world = Runtime.virtual_desk_type(settings)
    if args.check_only and settings.virtual_world == "mujoco":
        # Render a disposable desk before opening services or touching saved play.
        world().render_pet_camera()
    managed_procs: list[subprocess.Popen] = []
    browser_timer: threading.Timer | None = None
    previous_sigterm = None
    termination_requested = False
    interruptible = False

    def on_sigterm(signum: int, _frame: object) -> None:
        nonlocal termination_requested
        if termination_requested:
            return
        termination_requested = True
        if interruptible:
            raise SystemExit(128 + signum)

    try:
        try:
            if args.memory_dir is not None:
                settings.memory_dir = args.memory_dir
            added_secrets = write_secrets(secrets_path, settings, add_missing=True)
            load_env(secrets_path, missing_ok=False)
            _check_port_available(args.host, args.port)
            model_url = settings.model_endpoint_url.rstrip("/")
            model_probe_url = (
                f"{model_url}/api/tags"
                if settings.model_api_format == "ollama"
                else f"{model_url}/v1/models"
            )
            model_http = _probe_local_http(model_probe_url)
            model_status = f"http_{model_http}" if model_http else "unavailable"
            if (
                (not model_http or model_http >= 500)
                and args.start_ollama
                and is_local_endpoint(model_url)
                and settings.model_api_format == "ollama"
            ):
                ollama_bin = shutil.which("ollama")
                if ollama_bin is not None:
                    if threading.current_thread() is threading.main_thread():
                        previous_sigterm = signal.signal(signal.SIGTERM, on_sigterm)
                    # Adopt the child before allowing SIGTERM to unwind this scope.
                    proc = subprocess.Popen(
                        [ollama_bin, "serve"],
                        env={**os.environ, "OLLAMA_NO_CLOUD": "1", "OLLAMA_HOST": model_url},
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                    )
                    managed_procs.append(proc)
                    interruptible = True
                    if termination_requested:
                        raise SystemExit(128 + signal.SIGTERM)
                    model_status = "started_by_session"
            kokoro_probe = f"{settings.kokoro_url.rstrip('/')}/v1/audio/voices"
            speech_http = _probe_local_http(kokoro_probe)
            speech_status = f"http_{speech_http}" if speech_http else "unavailable"
            report: dict[str, object] = {
                "mode": settings.mode,
                "virtual_interactive": bool(settings.virtual_interactive),
                "virtual_world": settings.virtual_world,
                "robot_id": settings.robots[0].id,
                "motion_enabled": False,
                "url": f"http://{args.host}:{args.port}/ui",
                "memory_dir": str(settings.memory_dir),
                "secrets_added": added_secrets,
                "model_endpoint": model_url,
                "model_status": model_status,
                "speech_status": speech_status,
                "managed_processes_started": len(managed_procs),
                "cloud_fallback": False,
            }
            if args.check_only:
                if managed_procs:
                    # The initial probe preceded the Ollama process this session started.
                    model_http = _probe_local_http(model_probe_url)
                report.update(asyncio.run(
                    _check_virtual_services(settings, model_http, speech_http),
                ))
                return report
            from .api import create_app

            if not args.no_browser:
                browser_timer = threading.Timer(
                    0.4, webbrowser.open, args=(str(report["url"]),),
                )
                browser_timer.daemon = True
                browser_timer.start()
            _run_uvicorn_server(
                create_app(settings, local_voice=True), host=args.host, port=args.port,
            )
            return report
        finally:
            # A first or repeated signal during owned cleanup must not abandon it.
            # Keep cleanup in the outer finally even if SIGTERM interrupts this transition.
            interruptible = False
    finally:
        try:
            if browser_timer is not None:
                browser_timer.cancel()
            _terminate_managed_procs(managed_procs)
        finally:
            if previous_sigterm is not None:
                signal.signal(signal.SIGTERM, previous_sigterm)
        if termination_requested:
            raise SystemExit(128 + signal.SIGTERM)


def main() -> None:
    p = _build_parser()
    args = p.parse_args()
    if (
        args.action == "pet" and args.pet_action == "constraints"
        and args.expected_revision is None
        and any(value is not None for value in (
            args.backoff_enabled, args.dedup_window_s, args.max_utterance_chars,
            args.activity_interval_s, args.note,
        ))
    ):
        p.error("Constraint write options require --expected-revision")
    implicit_config = args.config is None
    if implicit_config:
        args.config = (
            ROOT / "config/virtual-pet.toml"
            if args.action == "launch"
            else ROOT / "config/local.toml"
        )
    if args.action == "doctor" and args.robot is not None and not (args.live or args.look):
        p.error("--robot requires --live or --look")
    if args.action == "serve" and not 0 <= args.port <= 65535:
        p.error("--port must be between 0 and 65535")
    if args.action == "launch" and not 1 <= args.port <= 65535:
        p.error("--port must be between 1 and 65535")
    exit_diagnostic = None
    try:
        if args.action == "setup":
            from .body_setup import (
                DirectionalClearanceLimits,
                JawLimits,
                LiftLimits,
                run_imu_setup,
                run_setup,
            )

            lift_args = (args.lift_min, args.lift_max)
            jaw_args = (args.jaw_open, args.jaw_closed, args.jaw_sign, args.jaw_max_delta)
            direction_flags = {
                "left_mm": args.dir_left_mm,
                "right_mm": args.dir_right_mm,
                "rear_mm": args.dir_rear_mm,
                "freshness_ms": args.dir_fresh_ms,
            }
            if args.stage != "all":
                for option_stage, values in (
                    ("lift", lift_args),
                    ("jaw", (*jaw_args, args.jaw_baseline)),
                    ("direction", direction_flags.values()),
                ):
                    if option_stage != args.stage and any(value is not None for value in values):
                        p.error(
                            f"{option_stage} options require --stage {option_stage} or --stage all"
                        )
            if args.stage == "imu":
                print(json.dumps(run_imu_setup(args.port), indent=2))
                return
            lift_limits = LiftLimits(*lift_args) if None not in lift_args else None
            jaw_limits = (
                JawLimits(*jaw_args, baseline_adc=args.jaw_baseline)
                if None not in jaw_args else None
            )
            overrides = {key: value for key, value in direction_flags.items() if value is not None}
            dir_limits = (
                DirectionalClearanceLimits(**overrides)
                if args.stage == "direction" or overrides else None
            )
            print(json.dumps(
                run_setup(
                    args.port, stage=args.stage,
                    lift_limits=lift_limits, jaw_limits=jaw_limits,
                    direction_limits=dir_limits,
                ),
                indent=2,
            ))
            return
        if args.action == "pair":
            profile, settings = pip_profile(args.head_ip, args.device_id)
            path = args.config
            credentials = args.secrets or path.with_name("local.env")
            validate_pair_files(path, credentials, settings)
            added = 0
            if not args.check_only:
                path.parent.mkdir(parents=True, exist_ok=True)
                added = write_secrets(credentials, settings, add_missing=True)
                publish_profile(path, profile)
            print(json.dumps({
                "check_only": args.check_only, "robot_id": settings.robots[0].id,
                "motion_enabled": False, "secrets_added": added,
                "physical_test_status": "not run",
            }))
            return
        try:
            settings = load_settings(args.config)
        except ConfigurationError:
            if implicit_config and args.action != "launch" and not args.config.exists():
                raise ValueError(
                    "No config/local.toml. Run desk-robot pair --help or pass --config."
                ) from None
            raise
        if args.action == "serve":
            validate_serve_profile(settings, implicit_config=implicit_config)
        if args.action == "launch":
            explicit_secrets = args.secrets is not None
            secrets_path = (
                args.secrets
                if explicit_secrets
                else args.config.resolve().with_name("local.env")
            )
            result = _launch_virtual_pet(args, settings, secrets_path)
            if args.check_only:
                if getattr(args, "json", False):
                    print(json.dumps(result, separators=(",", ":")))
                else:
                    print(json.dumps(result, indent=2))
            return
        if args.action != "demo":
            explicit_secrets = args.secrets is not None
            if not explicit_secrets:
                args.secrets = args.config.resolve().with_name("local.env")
            if args.action == "secrets":
                count = write_secrets(args.secrets, settings, add_missing=args.add_missing)
                print(f"Added {count} private credentials at {args.secrets}; values hidden")
                return
            try:
                load_env(args.secrets, missing_ok=not explicit_secrets)
            except FileNotFoundError:
                if not explicit_secrets:
                    raise
                exit_diagnostic = (
                    "Required local file unavailable. "
                    "The file specified with --secrets does not exist."
                )
            if exit_diagnostic is not None:
                p.exit(1, exit_diagnostic + "\n")
        if args.action == "serve":
            if args.check_only or settings.mode == "hardware":
                validate_serve_credentials(settings)
            if args.check_only:
                print(json.dumps({
                    "mode": settings.mode,
                    "robot_ids": [robot.id for robot in settings.robots],
                    "motion_enabled": any(robot.motion_enabled for robot in settings.robots),
                    "physical_test_status": "not run",
                }))
                return
            from .api import create_app

            # Bound request draining so a stuck API call cannot indefinitely
            # postpone lifespan cleanup and its independent WROOM STOP attempts.
            _run_uvicorn_server(create_app(settings), host=args.host, port=args.port)
            return
        exit_code = 0
        if args.action == "doctor":
            result = _doctor_report(args, settings)
        elif args.action == "demo":
            result = asyncio.run(demo(settings))
            exit_code = _demo_exit_code(result, settings)
        else:
            result = asyncio.run(request(args, settings))
            if args.action == "status":
                exit_code = _status_exit_code(result, args.robot)
            elif args.action == "stop" and not command_ack_matches(
                result, args.robot, expected_ack("halt"),
            ):
                p.exit(1, "Coordinator STOP acknowledgement invalid; completion unconfirmed.\n")
        if getattr(args, "json", False) or getattr(args, "pet_json", False):
            print(json.dumps(result, separators=(",", ":")))
        else:
            print(json.dumps(result, indent=2))
        if exit_code:
            p.exit(exit_code)
    except httpx.HTTPStatusError as exc:
        if args.action == "status" and exc.response.status_code == 503:
            try:
                result = exc.response.json()
            except ValueError:
                result = None
            if _degraded_status(result, args.robot):
                if getattr(args, "json", False) or getattr(args, "pet_json", False):
                    print(json.dumps(result, separators=(",", ":")))
                else:
                    print(json.dumps(result, indent=2))
                p.exit(1)
        p.exit(
            1,
            f"Coordinator returned HTTP {exc.response.status_code}; completion unconfirmed.\n",
        )
    except httpx.InvalidURL:
        p.exit(1, "Invalid coordinator URL\n")
    except httpx.TimeoutException:
        p.exit(1, "Coordinator request timed out; completion unconfirmed.\n")
    except httpx.HTTPError:
        p.exit(1, "Coordinator HTTP request failed; completion unconfirmed.\n")
    except sqlite3.Error:
        p.exit(1, "Private memory database unavailable. Check memory_dir permissions, "
               "free space and database integrity; preserve existing memory files.\n")
    except USBReplyError:
        exit_diagnostic = "WROOM reported an error during USB setup; check saved setup state."
    except OSError as exc:
        if args.action == "setup" and isinstance(exc, TimeoutError):
            exit_diagnostic = (
                "Local USB setup timed out; completion unconfirmed. "
                "Check the connection and saved state."
            )
        elif isinstance(exc, PermissionError):
            exit_diagnostic = (
                "Local file permission denied. Check the configured private files."
            )
        elif isinstance(exc, FileNotFoundError):
            exit_diagnostic = "Required local file unavailable. Check the configured files."
        elif isinstance(exc, (IsADirectoryError, NotADirectoryError)):
            exit_diagnostic = (
                "Local file type invalid. Check the configured files and directories."
            )
        else:
            exit_diagnostic = (
                "Local file operation failed. Check permissions and available space."
            )
    except ValueError as exc:
        p.exit(1, f"{exc}\n")
    if exit_diagnostic is not None:
        # Exit outside the handler so exception context cannot reveal paths
        # from filesystem errors or raw replies from the USB device.
        p.exit(1, exit_diagnostic + "\n")


if __name__ == "__main__":
    main()
