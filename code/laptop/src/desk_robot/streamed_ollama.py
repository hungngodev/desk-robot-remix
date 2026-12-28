"""Bounded Ollama NDJSON to speakable incremental sentence chunks.

Reuse the existing Ollama /api/chat stream instead of waiting for every token.
The caller owns Xiaozhi session and cancellation; no audio or motion transport
is created here. Fragments are never treated as machine commands.
"""
from __future__ import annotations

import asyncio
import re
import unicodedata
from collections.abc import AsyncIterable, AsyncIterator

from .json_strict import loads_strict

_NAME_ABBREVIATIONS = re.compile(r"\b(?:(?i:Mr|Mrs|Ms|Dr|Prof|TS|ThS|GS|PGS)|TP)\.\Z")
_END = re.compile(r"""(?:[.!?。！？]+|…+)["'”’»」』）)\]}]*""")


class OllamaStreamProviderError(RuntimeError):
    """Ollama reported a service failure after accepting the HTTP stream."""


class _SpeechSegment(str):
    """Speak trimmed text, but retain the original gap before it for turn history."""

    def __new__(cls, raw: str):
        left_trimmed = raw.lstrip()
        segment = super().__new__(cls, left_trimmed.rstrip())
        segment.separator = raw[:len(raw) - len(left_trimmed)]
        return segment


def join_spoken_segments(segments: list[str]) -> str:
    """Other streaming adapters supply whole phrases with an implicit space."""
    parts = []
    for segment in segments:
        if parts:
            parts.append(segment.separator if isinstance(segment, _SpeechSegment) else " ")
        parts.append(segment)
    return "".join(parts)


def _first_speech_char(text: str) -> int | None:
    """Letters, numbers and symbols (including emoji) can carry an utterance."""
    return next(
        (index for index, char in enumerate(text) if unicodedata.category(char)[0] in "LNS"),
        None,
    )


def has_speech_content(text: str) -> bool:
    """True when text contains at least one speakable letter, number, or symbol."""
    return isinstance(text, str) and _first_speech_char(text) is not None


def _cut(buffer: str, target: int, first_speech: int | None) -> tuple[str, str] | None:
    if first_speech is None:
        return None
    # Keep closing quotes with the sentence even across frames. A final mark
    # needs one more character (or validated EOF); ASCII periods can be decimals.
    for mark in _END.finditer(buffer, first_speech):
        end = mark.end()
        if end == len(buffer):
            break
        if not buffer[end].isspace() and buffer[mark.start()] not in "。！？":
            continue
        if mark[0] == "." and _NAME_ABBREVIATIONS.search(buffer, 0, end):
            continue
        return buffer[:end], buffer[end:]
    # A run-on can split before an abbreviation but not between it and the name.
    # The preceding sentence's gap is neither a word nor part of the TTS budget.
    start = len(buffer) - len(buffer.lstrip())
    if len(buffer) >= start + target:
        for end in range(
            min(len(buffer) - 1, start + target), max(first_speech, start + target // 2), -1,
        ):
            if ((buffer[end] in " \n" or buffer.startswith("\r\n", end))
                    and not buffer[end - 1].isspace()
                    and not _NAME_ABBREVIATIONS.search(buffer, 0, end)):
                return buffer[:end], buffer[end:]
    return None


async def ollama_speech_segments(
    lines: AsyncIterable[str], *, max_total: int = 2000, target: int = 150
) -> AsyncIterator[str]:
    """Convert actual Ollama JSON chunks to bounded TTS segments.

    Requires a proper done marker. On truncated/invalid streams it fails
    rather than claiming a complete spoken turn. Partial already-spoken audio
    can only be stopped by the outer Xiaozhi owner.
    """
    if not 30 <= target <= 300 or not 1 <= max_total <= 5000:
        raise ValueError("Invalid streaming speech limits")
    buffered = ""
    first_speech: int | None = None
    count = 0
    emitted = False
    done = False
    async for line in lines:
        # HTTPX can deliver buffered lines, including blanks after done, without yielding.
        await asyncio.sleep(0)
        if not line.strip():
            continue
        if done:
            raise RuntimeError("Ollama streaming data after done marker")
        try:
            packet = loads_strict(line)
        except (ValueError, TypeError) as exc:
            raise RuntimeError("Malformed Ollama streaming frame") from exc
        if not isinstance(packet, dict):
            raise RuntimeError("Ollama streaming frame must be an object")
        if error := packet.get("error"):
            error_type = OllamaStreamProviderError if isinstance(error, str) else RuntimeError
            raise error_type("Ollama streaming provider error")
        if "done" in packet and type(packet["done"]) is not bool:
            raise RuntimeError("Ollama streaming completion marker invalid")
        # done=True means the HTTP stream ended, not necessarily that the
        # model finished its sentence. A token-budget/length stop must never
        # be promoted into a complete peer turn, even if it carries text.
        # Older Ollama streams omit done_reason; explicit reasons must be stop.
        if packet.get("done") is True and "done_reason" in packet:
            reason = packet["done_reason"]
            if type(reason) is not str or reason != "stop":
                raise RuntimeError("Ollama streaming stopped before normal completion")
        message = packet.get("message", {})
        if not isinstance(message, dict):
            raise RuntimeError("Ollama streaming message invalid")
        # Scheduling belongs to the Mac conversation owner, not the model.
        # Reject foreign provider control metadata before yielding any words.
        scheduling_fields = {"scheduling", "functionResponseScheduling",
                             "function_response_scheduling"}
        if scheduling_fields.intersection(packet) or scheduling_fields.intersection(message):
            raise RuntimeError("Ollama streaming foreign scheduling metadata rejected")
        # The speech channel owns assistant words, NOT tool output or
        # untrusted user/system frames. A model tool request needs the
        # separately authorized completed-tool path before speech synthesis.
        if ("role" in message and message["role"] != "assistant"
                or message.get("tool_calls")):
            raise RuntimeError("Ollama streaming non-assistant/tool frame rejected")
        fragment = message.get("content", "")
        if not isinstance(fragment, str):
            raise RuntimeError("Ollama streaming content invalid")
        count += len(fragment)
        if count > max_total:
            raise RuntimeError("Ollama streaming response exceeds speech limit")
        try:
            fragment.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise RuntimeError("Ollama streaming content is not valid UTF-8") from exc
        if first_speech is None:
            # Scan new text only; a long punctuation prefix may span many frames.
            if (speech := _first_speech_char(fragment)) is not None:
                first_speech = len(buffered) + speech
        buffered += fragment
        if packet.get("done") is True:
            # Hold all remaining speech until EOF validates the terminal frame.
            # Earlier nonterminal sentences still stream incrementally.
            done = True
            continue
        while (piece := _cut(buffered, target, first_speech)) is not None:
            sentence, buffered = piece
            first_speech = _first_speech_char(buffered)
            emitted = True
            yield _SpeechSegment(sentence)
    if not done:
        raise RuntimeError("Ollama streaming response ended without done marker")
    while (piece := _cut(buffered, target, first_speech)) is not None:
        sentence, buffered = piece
        first_speech = _first_speech_char(buffered)
        emitted = True
        yield _SpeechSegment(sentence)
    if first_speech is not None:
        yield _SpeechSegment(buffered)
    elif not emitted:
        raise RuntimeError("Ollama returned empty streamed speech")
