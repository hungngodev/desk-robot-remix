"""One rolling allowance for group dialogue, independent of session lifetime."""

import math
import time
from collections import deque
from collections.abc import Callable

_GROUP_WINDOW_S = 300.0


def group_utterance_limit(group_size: int) -> int:
    if type(group_size) is not int or not 2 <= group_size <= 5:
        raise ValueError("Choose two to five distinct robots")
    return max(6, 2 * group_size)


class RollingGroupBudget:
    """Count attempted logical utterances, not individual audio chunks.

    Owned by the single Mac Conversation instance on its event loop. A new
    topic, participant list or cancellation never resets the allowance.
    Calls are synchronous and must stay on the owning event loop.

    Uses ``time.monotonic`` intentionally so the five-minute rolling quota
    measures conservative awake host time rather than resetting across sleep.
    """

    def __init__(self, clock: Callable[[], float] = time.monotonic):
        self._clock = clock
        self._attempts: deque[float] = deque()
        self._last_now: float | None = None

    def _sample_and_expire(self) -> float:
        try:
            sample = self._clock()
            if type(sample) not in (int, float):
                raise ValueError
            now = float(sample)
        except Exception:
            raise RuntimeError("Invalid fleet dialogue clock") from None
        if (
            not math.isfinite(now)
            or now < 0
            or (self._last_now is not None and now < self._last_now)
        ):
            raise RuntimeError("Invalid fleet dialogue clock")
        self._last_now = now
        while self._attempts and now - self._attempts[0] >= _GROUP_WINDOW_S:
            self._attempts.popleft()
        return now

    def remaining(self, group_size: int) -> int:
        limit = group_utterance_limit(group_size)
        self._sample_and_expire()
        return max(0, limit - len(self._attempts))

    def claim(self, group_size: int) -> None:
        limit = group_utterance_limit(group_size)
        now = self._sample_and_expire()
        if len(self._attempts) >= limit:
            raise RuntimeError("Rolling fleet dialogue budget exhausted")
        self._attempts.append(now)
