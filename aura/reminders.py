"""Lightweight in-process timer/reminder scheduler owned by the app process."""

from __future__ import annotations

import threading
import uuid


class ReminderScheduler:
    def __init__(self, notify) -> None:
        self._notify = notify
        self._lock = threading.Lock()
        self._timers: dict[str, tuple[str, threading.Timer]] = {}

    def schedule(self, delay_seconds: int, title: str) -> str:
        if not 1 <= int(delay_seconds) <= 2_592_000:
            raise ValueError("El intervalo debe estar entre 1 segundo y 30 días.")
        reminder_id = uuid.uuid4().hex[:8]
        timer = threading.Timer(
            int(delay_seconds), self._fire, args=(reminder_id,))
        timer.daemon = True
        with self._lock:
            self._timers[reminder_id] = (title, timer)
        timer.start()
        return reminder_id

    def cancel(self, reminder_id: str = "") -> int:
        with self._lock:
            if reminder_id:
                selected = [self._timers.pop(reminder_id, None)]
            else:
                latest = next(reversed(self._timers), None)
                selected = [self._timers.pop(latest)] if latest else []
        cancelled = 0
        for item in selected:
            if item is not None:
                item[1].cancel()
                cancelled += 1
        return cancelled

    def _fire(self, reminder_id: str) -> None:
        with self._lock:
            item = self._timers.pop(reminder_id, None)
        if item is not None:
            self._notify(item[0])
