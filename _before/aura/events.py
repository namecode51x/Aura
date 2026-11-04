"""In-process, thread-safe progress events for live narration.

Design constraints (lightness budget):
    - No threads, no timers, no polling: the emitting thread calls the
      subscribers directly. Subscriber exceptions never reach the skill.
    - The bus keeps only a bounded recent-events ring for the UI status line;
      it never stores full payloads of private content.
    - Events carry a ``verified`` flag. Narration may only claim success after
      a verified event; templates for finished work require it.

The event payload is deliberately tiny (a short factual ``detail`` line, no
raw payloads). External text (task titles, email subjects, page names) must be
sanitized with :mod:`aura.sanitize` before it lands in a spoken line; the bus
itself does not sanitize because it also feeds the local activity log/UI.
"""

from __future__ import annotations

import itertools
import logging
import threading
import time
from dataclasses import dataclass, field, replace
from typing import Any, Callable, Iterable, Mapping

log = logging.getLogger("aura.events")

# Event kinds emitted by the plan executor and by skills.
TASK_STARTED = "task_started"
MILESTONE = "milestone"
FINDING = "finding"
WAITING = "waiting"
STEP_DONE = "step_done"
STEP_FAILED = "step_failed"
TASK_DONE = "task_done"
TASK_FAILED = "task_failed"

KINDS = (
    TASK_STARTED, MILESTONE, FINDING, WAITING,
    STEP_DONE, STEP_FAILED, TASK_DONE, TASK_FAILED,
)

_TERMINAL = frozenset({TASK_DONE, TASK_FAILED})
_BOUNDED_RING = 40


@dataclass(frozen=True)
class WorkEvent:
    """One factual progress event.

    ``detail`` is a short human-readable line ("leyendo tu Notion",
    "encontré 2 notas"). ``untrusted`` marks details built from external text
    so the narrator sanitizes them before speaking.
    """

    kind: str
    task_id: str
    skill: str = ""
    detail: str = ""
    verified: bool = False
    ok: bool | None = None
    expected_seconds: float = 0.0
    duration_seconds: float = 0.0
    untrusted: bool = False
    at: float = field(default_factory=time.time)
    facts: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown work event kind: {self.kind!r}")

    def with_task(self, task_id: str) -> "WorkEvent":
        return replace(self, task_id=task_id)


Subscribe = Callable[[WorkEvent], None]


class EventBus:
    """Thread-safe fan-out of :class:`WorkEvent` objects.

    Subscribers run on the emitting thread, so they must stay cheap and
    non-blocking. The narrator schedules its speech off-thread; the UI just
    puts items in its own queue.
    """

    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._lock = threading.RLock()
        self._subscribers: dict[int, Subscribe] = {}
        self._seq = itertools.count(1)
        self._recent: list[WorkEvent] = []
        self._active: dict[str, WorkEvent] = {}
        self._clock = clock

    # -- subscription -----------------------------------------------------
    def subscribe(self, callback: Subscribe) -> int:
        if not callable(callback):
            raise TypeError("subscriber must be callable")
        with self._lock:
            token = next(self._seq)
            self._subscribers[token] = callback
            return token

    def unsubscribe(self, token: int) -> None:
        with self._lock:
            self._subscribers.pop(token, None)

    def clear(self) -> None:
        with self._lock:
            self._subscribers.clear()
            self._recent.clear()
            self._active.clear()

    # -- emission ---------------------------------------------------------
    def emit(self, event: WorkEvent) -> WorkEvent:
        """Publish ``event`` to every subscriber; never raises to the caller."""
        if not isinstance(event, WorkEvent):
            raise TypeError("emit() expects a WorkEvent")
        with self._lock:
            subscribers = tuple(self._subscribers.values())
            self._recent.append(event)
            del self._recent[:-_BOUNDED_RING]
            if event.kind == TASK_STARTED:
                self._active[event.task_id] = event
            elif event.kind in _TERMINAL:
                self._active.pop(event.task_id, None)
            elif event.task_id in self._active:
                self._active[event.task_id] = event
        for callback in subscribers:
            try:
                callback(event)
            except Exception:               # a bad listener must not break work
                log.warning("work event subscriber failed", exc_info=True)
        return event

    def emit_kind(self, kind: str, task_id: str, **kwargs: Any) -> WorkEvent:
        return self.emit(WorkEvent(kind=kind, task_id=task_id, **kwargs))

    # -- state ------------------------------------------------------------
    def recent(self, limit: int = 12) -> list[WorkEvent]:
        with self._lock:
            return list(self._recent[-max(1, limit):])

    def active_tasks(self) -> list[WorkEvent]:
        with self._lock:
            return list(self._active.values())

    @property
    def subscriber_count(self) -> int:
        with self._lock:
            return len(self._subscribers)


class EventScope:
    """Convenience emitter bound to one task/skill (used by skills).

    ``verified`` is passed through untouched: a skill that cannot prove its
    success emits milestones with ``verified=False`` and the narrator will
    avoid any "done" wording for them.
    """

    def __init__(self, bus: EventBus, task_id: str, skill: str = "") -> None:
        self._bus = bus
        self.task_id = task_id
        self.skill = skill

    def emit(self, kind: str, detail: str = "", *,
             verified: bool = False, ok: bool | None = None,
             expected_seconds: float = 0.0, duration_seconds: float = 0.0,
             untrusted: bool = False,
             facts: Mapping[str, Any] | None = None) -> WorkEvent | None:
        if self._bus is None:
            return None
        return self._bus.emit(WorkEvent(
            kind=kind, task_id=self.task_id, skill=self.skill,
            detail=detail, verified=bool(verified), ok=ok,
            expected_seconds=float(expected_seconds or 0.0),
            duration_seconds=float(duration_seconds or 0.0),
            untrusted=bool(untrusted), facts=dict(facts or {}),
        ))

    def milestone(self, detail: str, **kwargs: Any) -> WorkEvent | None:
        return self.emit(MILESTONE, detail, **kwargs)

    def finding(self, detail: str, **kwargs: Any) -> WorkEvent | None:
        return self.emit(FINDING, detail, **kwargs)


def emit_best_effort(bus: EventBus | None, kind: str, task_id: str,
                     detail: str = "", **kwargs: Any) -> None:
    """Module-level helper for call sites that may not have a scope yet."""
    if bus is None:
        return
    try:
        bus.emit(WorkEvent(kind=kind, task_id=task_id, detail=detail,
                           **kwargs))
    except Exception:                       # pragma: no cover - safety net
        log.debug("best-effort event failed", exc_info=True)


def recent_kinds(events: Iterable[WorkEvent]) -> list[str]:
    return [event.kind for event in events]
