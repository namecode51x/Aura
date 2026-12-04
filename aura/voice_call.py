"""Continuous hands-free voice-call session state."""

from __future__ import annotations

from enum import Enum
import time
from typing import Callable


class CallState(str, Enum):
    INACTIVE = "inactive"
    WAITING = "waiting"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    PAUSED = "paused"


class VoiceCallSession:
    """Owns the small state machine for a natural voice conversation.

    It deliberately does not touch hardware or providers; AuraApp coordinates
    the existing microphone, wake-word and TTS implementations.
    """

    def __init__(self, on_state: Callable[[CallState], None] | None = None):
        self.state = CallState.INACTIVE
        self._on_state = on_state or (lambda _state: None)
        self.started_at: float | None = None
        self.last_user_turn_at: float | None = None
        self.last_speaking_at: float | None = None
        self.turn_count = 0

    def _set(self, state: CallState) -> None:
        self.state = state
        self._on_state(state)

    def start(self) -> bool:
        if self.state not in (CallState.INACTIVE,):
            return False
        now = time.monotonic()
        self.started_at = now
        self.last_user_turn_at = now
        self.last_speaking_at = None
        self.turn_count = 0
        self._set(CallState.LISTENING)
        return True

    def pause(self) -> bool:
        if self.state == CallState.INACTIVE or self.state == CallState.PAUSED:
            return False
        self._set(CallState.PAUSED)
        return True

    def resume(self) -> bool:
        if self.state != CallState.PAUSED:
            return False
        self._set(CallState.LISTENING)
        return True

    def end(self) -> bool:
        if self.state == CallState.INACTIVE:
            return False
        self.started_at = None
        self._set(CallState.INACTIVE)
        return True

    def begin_turn(self) -> bool:
        if self.state not in (CallState.LISTENING, CallState.WAITING):
            return False
        self._set(CallState.THINKING)
        return True

    def user_turn(self) -> None:
        self.turn_count += 1
        self.last_user_turn_at = time.monotonic()

    def begin_speaking(self) -> bool:
        if self.state == CallState.PAUSED or self.state == CallState.INACTIVE:
            return False
        self._set(CallState.SPEAKING)
        return True

    def finish_speaking(self) -> bool:
        if self.state != CallState.SPEAKING:
            return False
        self.last_speaking_at = time.monotonic()
        self._set(CallState.LISTENING)
        return True

    def barge_in(self) -> bool:
        if self.state not in (CallState.SPEAKING, CallState.THINKING):
            return False
        self.last_user_turn_at = time.monotonic()
        self._set(CallState.LISTENING)
        return True

    def idle_seconds(self, now: float | None = None) -> float:
        if self.last_user_turn_at is None:
            return 0.0
        current = time.monotonic() if now is None else now
        return max(0.0, current - self.last_user_turn_at)

