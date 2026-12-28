"""Authenticated virtual head JSON-RPC 2.0 MCP wire exchange.

Mirrors the default read-only MCP tool surface registered in
`code/firmware/head/overlay/robot_bridge.cc` (without
`CONFIG_DESK_ROBOT_DIRECT_MOTION_TOOLS`): only `self.pet.get_sensory_state` and
`self.robot.status` are advertised. Direct bench motion tools and raw
device-only stop remain excluded from the regular tool list.
"""
from __future__ import annotations

import asyncio
import json
import secrets
from collections.abc import Mapping
from typing import Any

from .json_strict import loads_strict

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "desk-robot-virtual-head"
SERVER_VERSION = "0.1.0"

_PARSE_ERROR = -32700
_INVALID_REQUEST = -32600
_METHOD_NOT_FOUND = -32601
_INVALID_PARAMS = -32602
_UNAUTHORIZED = -32001
_STALE_BOOT = -32002
_TOOL_ERROR = -32010

_READ_ONLY_TOOLS: tuple[dict[str, object], ...] = (
    {
        "name": "self.pet.get_sensory_state",
        "description": (
            "Read the current WROOM cliff safety, front and floor ranges, touch, "
            "IMU, battery and accessory observations. Values may be unavailable "
            "or physically unqualified. Never interpret status as motor permission, "
            "charging proof or proof of a camera sighting."
        ),
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "self.robot.status",
        "description": "Read body status; does not renew the arm lease.",
        "inputSchema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
)
_READ_ONLY_TOOL_NAMES = frozenset(str(spec["name"]) for spec in _READ_ONLY_TOOLS)


def _jsonrpc_error(
    req_id: str | int | None, code: int, message: str,
) -> str:
    return json.dumps(
        {
            "jsonrpc": "2.0",
            "id": req_id,
            "error": {"code": code, "message": message},
        },
        ensure_ascii=True,
        separators=(",", ":"),
    )


def _jsonrpc_result(req_id: str | int, result: Mapping[str, object]) -> str:
    return json.dumps(
        {"jsonrpc": "2.0", "id": req_id, "result": dict(result)},
        ensure_ascii=True,
        separators=(",", ":"),
    )


class VirtualMcpHead:
    """In-process authenticated MCP JSON-RPC 2.0 adapter around a head transport."""

    def __init__(self, head: Any, *, token: str, boot_id: int = 1) -> None:
        if type(token) is not str or not token or not token.isascii():
            raise ValueError("VirtualMcpHead requires a non-empty ASCII bearer token")
        if type(boot_id) is not int or boot_id < 1:
            raise ValueError("boot_id must be a positive integer")
        self._head = head
        self._token = token
        self._boot_id = boot_id

    @property
    def boot_id(self) -> int:
        return self._boot_id

    def rotate_boot(self) -> int:
        """Advance boot_id to simulate a head restart and fence stale callers."""
        self._boot_id += 1
        return self._boot_id

    def _authorized(self, token: str | None) -> bool:
        return (
            type(token) is str
            and bool(token)
            and token.isascii()
            and secrets.compare_digest(token, self._token)
        )

    async def handle_jsonrpc(
        self,
        raw_message: str,
        *,
        token: str | None,
        boot_id: int,
    ) -> str:
        """Handle one raw JSON-RPC 2.0 request frame with auth and boot fencing."""
        try:
            payload = loads_strict(raw_message)
        except (ValueError, TypeError, RecursionError):
            return _jsonrpc_error(None, _PARSE_ERROR, "Parse error")
        if not isinstance(payload, Mapping):
            return _jsonrpc_error(None, _INVALID_REQUEST, "Invalid Request")
        req_id = payload.get("id")
        if type(req_id) not in (str, int) or (type(req_id) is str and not req_id):
            return _jsonrpc_error(None, _INVALID_REQUEST, "Request id must be string or integer")
        if payload.get("jsonrpc") != "2.0":
            return _jsonrpc_error(req_id, _INVALID_REQUEST, "jsonrpc must be '2.0'")
        if not self._authorized(token):
            return _jsonrpc_error(req_id, _UNAUTHORIZED, "Unauthorized")
        if type(boot_id) is not int or boot_id != self._boot_id:
            return _jsonrpc_error(req_id, _STALE_BOOT, "Stale head boot_id")
        method = payload.get("method")
        if type(method) is not str:
            return _jsonrpc_error(req_id, _INVALID_REQUEST, "Missing method")
        params = payload.get("params")
        if params is None:
            params = {}
        elif not isinstance(params, Mapping):
            return _jsonrpc_error(req_id, _INVALID_PARAMS, "params must be an object")

        if method == "initialize":
            return _jsonrpc_result(
                req_id,
                {
                    "protocolVersion": PROTOCOL_VERSION,
                    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
                    "capabilities": {"tools": {}},
                },
            )
        if method == "tools/list":
            return _jsonrpc_result(req_id, {"tools": [dict(spec) for spec in _READ_ONLY_TOOLS]})
        if method == "tools/call":
            return await self._handle_tool_call(req_id, params)
        return _jsonrpc_error(req_id, _METHOD_NOT_FOUND, f"Method not found: {method}")

    async def _handle_tool_call(
        self, req_id: str | int, params: Mapping[str, object],
    ) -> str:
        name = params.get("name")
        if type(name) is not str or name not in _READ_ONLY_TOOL_NAMES:
            return _jsonrpc_error(req_id, _METHOD_NOT_FOUND, f"Tool not available: {name}")
        raw_args = params.get("arguments")
        if raw_args is None:
            args: Mapping[str, object] = {}
        elif isinstance(raw_args, Mapping):
            args = raw_args
        else:
            return _jsonrpc_error(req_id, _INVALID_PARAMS, "Tool arguments must be an object")
        if args:
            return _jsonrpc_error(req_id, _INVALID_PARAMS, f"Unexpected arguments for {name}")
        status_fn = getattr(self._head, "status", None)
        if not callable(status_fn):
            return _jsonrpc_error(req_id, _TOOL_ERROR, "Head status unavailable")
        try:
            body = await status_fn()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            return _jsonrpc_error(req_id, _TOOL_ERROR, str(exc)[:160])
        if not isinstance(body, Mapping):
            return _jsonrpc_error(req_id, _TOOL_ERROR, "Malformed head status reply")
        serialized = json.dumps(
            {
                **dict(body),
                "boot_id": self._boot_id,
                "motor_authorized": False,
                "pickup_authorized": False,
            },
            ensure_ascii=True,
            separators=(",", ":"),
        )
        return _jsonrpc_result(
            req_id,
            {
                "content": [{"type": "text", "text": serialized}],
                "isError": False,
            },
        )
