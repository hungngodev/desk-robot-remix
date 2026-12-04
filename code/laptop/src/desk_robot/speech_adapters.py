"""Local model and head-speaker adapters used by Conversation."""

from __future__ import annotations

import base64
import json
import uuid
from collections.abc import Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Callable

import httpx

from .config import RobotConfig, Settings, secret
from .proactive_brain import PROACTIVE_DEFAULT_TOOLS, PROACTIVE_EXTENDED_TOOLS
from .streamed_ollama import ollama_speech_segments


def _reject_nonfinite_json(token: str) -> object:
    raise ValueError(f"Non-finite JSON constant: {token}")


def _unique_json_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    out: dict[str, object] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError(f"Duplicate JSON key: {key}")
        out[key] = value
    return out


def validate_head_drain_receipt(
    robot: RobotConfig,
    receipt: object,
    expected_generation: int | None,
) -> dict:
    """Verify current generation-bound head PCM drain without claiming acoustic stop."""
    if (
        not isinstance(receipt, dict)
        or receipt.get("device_id") != robot.device_id
        or receipt.get("interrupted") is not True
        or receipt.get("head_flush_requested") is not True
        or receipt.get("head_flush_acknowledged") is not True
        or receipt.get("head_queue_drained") is not True
        or type(receipt.get("queued_pcm_samples")) is not int
        or receipt["queued_pcm_samples"] != 0
        or type(receipt.get("flush_generation")) is not int
        or receipt["flush_generation"] < 0
        or (expected_generation is not None and receipt["flush_generation"] != expected_generation)
    ):
        raise RuntimeError("Xiaozhi speaker head drain unconfirmed")
    return receipt


class OllamaChat:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client

    async def reply(self, history: list[dict]) -> str:
        response = await self.client.post(
            self.settings.ollama_url.rstrip("/") + "/api/chat",
            json={
                "model": self.settings.ollama_model,
                "messages": history,
                "stream": False,
                "think": False,
                "options": {"num_predict": 100},
            },
            timeout=60,
        )
        response.raise_for_status()
        text = response.json()["message"]["content"].strip()
        if not text or len(text) > 2000:
            raise RuntimeError("Ollama returned empty or oversized speech")
        return text

    @staticmethod
    def _validate_proactive_decision(
        raw: object,
        *,
        action_enum: Sequence[str],
        tool_enum: Sequence[str],
    ) -> dict:
        if not isinstance(raw, str) or not 1 <= len(raw) <= 1200:
            raise RuntimeError("Invalid proactive decision response")
        try:
            value = json.loads(
                raw,
                parse_constant=_reject_nonfinite_json,
                object_pairs_hook=_unique_json_pairs,
            )
        except ValueError as exc:
            raise RuntimeError("Malformed proactive model decision") from exc
        if (
            not isinstance(value, dict)
            or set(value)
            not in (
                {"action", "text", "tool"},
                {"action", "text", "tool", "mood"},
            )
            or type(value.get("mood", "none")) is not str
            or value.get("mood", "none")
            not in {
                "none",
                "neutral",
                "happy",
                "thinking",
                "surprised",
            }
            # A JSON array or object here is unhashable and would
            # otherwise escape the validated decision boundary as
            # TypeError, bypassing the caller's ordinary model fallback.
            or type(value["action"]) is not str
            or value["action"] not in action_enum
            or type(value["tool"]) is not str
            or value["tool"] not in tool_enum
            or not isinstance(value["text"], str)
            or len(value["text"]) > 200
            or (
                value["action"] == "speak"
                and (not value["text"].strip() or value["tool"] != "none")
            )
            or (
                value["action"] == "inspect"
                and (
                    value["tool"] == "none"
                    or value["text"].strip()
                    or value.get("mood", "none") != "none"
                )
            )
            or (value["action"] == "silence" and (value["tool"] != "none" or value["text"].strip()))
        ):
            raise RuntimeError("Invalid proactive model decision envelope")
        return value

    async def proactive_decision(
        self,
        history: list[dict],
        *,
        tools: Sequence[str] | None = None,
    ) -> dict:
        """Reuse Ollama native JSON Schema decoding for speak/silence/inspect."""
        if tools is None:
            allowed = list(PROACTIVE_DEFAULT_TOOLS)
        else:
            if (
                not isinstance(tools, Sequence)
                or isinstance(tools, (str, bytes))
                or any(type(t) is not str or t not in PROACTIVE_EXTENDED_TOOLS for t in tools)
            ):
                raise ValueError("Unsupported proactive tool list")
            allowed = list(dict.fromkeys(tools))
        action_enum = ["silence", "speak", "inspect"] if allowed else ["silence", "speak"]
        tool_enum = ["none", *allowed]
        schema = {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": action_enum},
                "text": {"type": "string", "maxLength": 200},
                "tool": {"type": "string", "enum": tool_enum},
                "mood": {
                    "type": "string",
                    "enum": ["none", "neutral", "happy", "thinking", "surprised"],
                },
            },
            "required": ["action", "text", "tool"],
            "additionalProperties": False,
        }
        response = await self.client.post(
            self.settings.ollama_url.rstrip("/") + "/api/chat",
            json={
                "model": self.settings.ollama_model,
                "messages": history,
                "format": schema,
                "stream": False,
                "think": False,
                "options": {"num_predict": 140, "temperature": 0},
            },
            timeout=15,
        )
        response.raise_for_status()
        return self._validate_proactive_decision(
            response.json()["message"]["content"],
            action_enum=action_enum,
            tool_enum=tool_enum,
        )

    async def readonly_tool_plan(self, history: list[dict]) -> str:
        """Reuse the existing Mac Ollama process with constrained read-only JSON.

        This is only a text classification request. It has no access to the
        head, camera bytes, motion permit or job executor. Actual tools still
        run through the single authenticated Xiaozhi/Mac tool bridge.
        """
        routes = [
            "look",
            "status",
            "power-status",
            "aux-status",
            "latest-pickup",
            "interaction-context",
            "voice-context",
        ]
        schema = {
            "type": "object",
            "properties": {
                "tools": {
                    "type": "array",
                    "maxItems": 3,
                    "items": {
                        "type": "object",
                        "properties": {
                            "route": {"type": "string", "enum": routes},
                        },
                        "required": ["route"],
                        "additionalProperties": False,
                    },
                },
            },
            "required": ["tools"],
            "additionalProperties": False,
        }
        response = await self.client.post(
            self.settings.ollama_url.rstrip("/") + "/api/chat",
            json={
                "model": self.settings.ollama_model,
                "messages": history,
                "format": schema,
                "stream": False,
                "think": False,
                "options": {"num_predict": 128, "temperature": 0},
            },
            timeout=4,
        )
        response.raise_for_status()
        reply = response.json()["message"]["content"]
        if not isinstance(reply, str) or not 1 <= len(reply) <= 1200:
            raise RuntimeError("Invalid bounded Ollama read-only plan")
        return reply

    async def stream_reply(self, history: list[dict]):
        """Speak the first sentence before Ollama finishes the entire reply."""
        async with self.client.stream(
            "POST",
            self.settings.ollama_url.rstrip("/") + "/api/chat",
            json={
                "model": self.settings.ollama_model,
                "messages": history,
                "stream": True,
                "think": False,
                "options": {"num_predict": 100},
            },
            timeout=60,
        ) as response:
            response.raise_for_status()
            async for segment in ollama_speech_segments(response.aiter_lines()):
                yield segment


class KokoroHeadSpeaker:
    """Native Kokoro HTTP -> upstream Xiaozhi audio conversion -> the chosen physical head."""

    supports_permission_checks = True
    supports_passive_speech_budget = True

    def __init__(
        self,
        settings: Settings,
        client: httpx.AsyncClient,
        *,
        require_head_drain_receipt: bool = False,
    ):
        if type(require_head_drain_receipt) is not bool:
            raise ValueError("Head drain receipt policy must be a boolean")
        self.settings, self.client = settings, client
        self.supports_head_drain_receipt = require_head_drain_receipt
        self._lease_context: ContextVar[str | None] = ContextVar(
            f"xiaozhi_lease_{id(self)}",
            default=None,
        )

    async def _bridge(self, route: str, payload: dict):
        response = await self.client.post(
            self.settings.speech_bridge_url.rstrip("/") + route,
            headers={"Authorization": f"Bearer {secret(self.settings.speech_bridge_token_env)}"},
            json=payload,
            timeout=90,
        )
        response.raise_for_status()
        return response.json()

    @asynccontextmanager
    async def session(self, robots, *, passive: bool = False):
        if type(passive) is not bool:
            raise RuntimeError("Passive speaker mode must be a boolean")
        ids = [r.device_id for r in robots]
        if (
            not 1 <= len(ids) <= 5
            or any(not isinstance(device, str) or not device for device in ids)
            or len(set(ids)) != len(ids)
        ):
            raise RuntimeError("Configure distinct Xiaozhi device identities for the session")

        def matches(receipt, enabled: bool) -> bool:
            return (
                isinstance(receipt, dict)
                and receipt.get("device_ids") == sorted(ids)
                and receipt.get("enabled") is enabled
                and type(receipt.get("expires_in_seconds")) is int
                and (
                    receipt["expires_in_seconds"] > 0
                    if enabled
                    else receipt["expires_in_seconds"] == 0
                )
                and (not passive or receipt.get("passive") is True)
            )

        # Generate before the request: an uncertain timeout can only
        # release this exact grant, never a successor's matching device IDs.
        lease_id = uuid.uuid4().hex
        grant_request = {
            "device_ids": ids,
            "enabled": True,
            "lease_id": lease_id,
        }
        if passive:
            grant_request["passive"] = True
        release_request = {
            "device_ids": ids,
            "enabled": False,
            "lease_id": lease_id,
        }
        if passive:
            release_request["passive"] = True
        try:
            # The bridge may have applied a lease even when its grant
            # response times out or the caller is cancelled. Relinquish
            # that uncertain floor before propagating the original error.
            granted = await self._bridge("/session", grant_request)
        except BaseException as exc:
            # The bridge rejects these requests before installing a lease.
            # A 409 may belong to another active speaker with identical IDs;
            # releasing by device ID would incorrectly stop that session.
            rejected = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {
                400,
                401,
                403,
                404,
                409,
                422,
            }
            if not rejected:
                try:
                    await self._bridge("/session", release_request)
                except Exception:
                    pass
            raise
        if not matches(granted, True) or granted.get("lease_id") != lease_id:
            # A damaged or misdirected receipt cannot prove lease authority.
            try:
                await self._bridge("/session", release_request)
            except Exception:
                pass
            raise RuntimeError("Xiaozhi speaker session grant identity unconfirmed")
        context_token = self._lease_context.set(lease_id)
        try:
            yield
        finally:
            try:
                released = await self._bridge("/session", release_request)
                if not matches(released, False) or released.get("lease_id") != lease_id:
                    raise RuntimeError("Xiaozhi speaker session release unconfirmed")
            finally:
                self._lease_context.reset(context_token)

    async def _confirmed_flush_request(
        self,
        robot: RobotConfig,
        **intent: bool,
    ) -> dict:
        """Verify exact authenticated head STOP request and optional drain."""
        receipt = await self._bridge(
            "/interrupt",
            {"device_id": robot.device_id, **intent},
        )
        if (
            not isinstance(receipt, dict)
            or receipt.get("device_id") != robot.device_id
            or receipt.get("interrupted") is not True
            or receipt.get("head_flush_requested") is not True
        ):
            raise RuntimeError("Xiaozhi STOP request unconfirmed")
        if self.supports_head_drain_receipt:
            validate_head_drain_receipt(robot, receipt, None)
        return receipt

    async def interrupt(self, robot: RobotConfig):
        """Human barge invalidates audio but never changes persistent quiet."""
        return await self._confirmed_flush_request(robot)

    async def monitor_lost(self, robot: RobotConfig):
        """Cancel native output on VAD monitor loss without changing consent."""
        return await self._confirmed_flush_request(
            robot,
            monitor_unavailable=True,
        )

    async def operator_stop(self, robot: RobotConfig):
        """Explicit operator revoke, separate from momentary human barge."""
        return await self._confirmed_flush_request(
            robot,
            revoke_initiative=True,
        )

    async def say(
        self,
        robot: RobotConfig,
        text: str,
        *,
        permission_check: Callable[[], bool] | None = None,
    ):
        lease_id = self._lease_context.get()
        if lease_id is None:
            raise RuntimeError("No owned Xiaozhi speaker lease for speech")
        # A revoked utterance must not occupy the one shared speech floor
        # while Kokoro performs potentially long synthesis. Recheck again
        # after synthesis and after the bridge transport below.
        if permission_check is not None and not permission_check():
            raise RuntimeError("Speech permission revoked before synthesis")
        response = await self.client.post(
            self.settings.kokoro_url.rstrip("/") + "/v1/audio/speech",
            json={
                "model": "kokoro",
                "input": text,
                "voice": robot.voice,
                "response_format": "wav",
                "speed": 1,
                "stream": False,
            },
            timeout=60,
        )
        response.raise_for_status()
        if not response.content.startswith(b"RIFF") or len(response.content) > 10_000_000:
            raise RuntimeError("Kokoro did not return bounded WAV audio")
        # Kokoro synthesis can take 60 seconds. An opt-out during synthesis
        # must not become a private utterance when the WAV is finally ready.
        if permission_check is not None and not permission_check():
            raise RuntimeError("Speech permission revoked during synthesis")
        result = await self._bridge(
            "/speak",
            {
                "device_id": robot.device_id,
                "lease_id": lease_id,
                "text": text,
                "wav_base64": base64.b64encode(response.content).decode(),
            },
        )
        # Permission can change while the bridge is sending queued Opus.
        # The conversation owner catches this failure and requests physical
        # decoder STOP before releasing the shared speaker floor.
        if permission_check is not None and not permission_check():
            raise RuntimeError("Speech permission revoked during transmission")
        if (
            not isinstance(result, dict)
            or result.get("device_id") != robot.device_id
            or result.get("transmitted") is not True
            or result.get("physical_playback_verified") is not False
        ):
            # A bridge receipt without the selected identity or with a
            # fabricated acoustic ACK cannot certify this robot received
            # its queued Opus. The session owner will request STOP.
            raise RuntimeError("Speech transmission receipt missing matching head identity")
