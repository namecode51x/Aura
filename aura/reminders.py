"""SQLite-backed user reminders and timers with one next-event timer.

Explicit reminder deliveries are intentionally independent from proactive
quotas, presence, backoff and expiry.  The app supplies the voice/context gates
and a notification callback that must confirm delivery.
"""

from __future__ import annotations

import logging
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Callable

log = logging.getLogger("aura.reminders")
MAX_DELAY_SECONDS = 2_592_000
MAX_RETRY_SECONDS = 3_600


def _timestamp(value: str) -> float | None:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return None


def _iso_utc(value: float) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace(
        "+00:00", "Z")


class ReminderScheduler:
    """Persist reminders and arm exactly one timer for the next due event."""

    def __init__(self, db, *, speak: Callable[[str], object],
                 notify: Callable[[str], object],
                 can_speak: Callable[[], bool],
                 remote_owns: Callable[[dict], bool] | None = None,
                 external_next: Callable[[], float | None] | None = None,
                 external_dispatch: Callable[[], object] | None = None,
                 clock: Callable[[], float] = time.time,
                 timer_factory=None) -> None:
        self.db = db
        self._speak = speak
        self._notify = notify
        self._can_speak = can_speak
        self._remote_owns = remote_owns or (lambda _row: False)
        self._external_next = external_next or (lambda: None)
        self._external_dispatch = external_dispatch or (lambda: None)
        self._clock = clock
        self._timer_factory = timer_factory or threading.Timer
        self._lock = threading.RLock()
        self._delivery_lock = threading.Lock()
        self._timer = None
        self._started = False
        self._closed = False

    def start(self) -> None:
        """Recover undelivered overdue items and arm the next future event."""
        with self._lock:
            if self._closed or self._started:
                return
            self._started = True
        self._deliver_due(force=True)
        self._dispatch_external()
        self._arm()

    def resume(self) -> None:
        """Re-check due items immediately after OS resume."""
        with self._lock:
            if self._closed:
                return
            self._started = True
        self._deliver_due(force=True)
        self._dispatch_external()
        self._arm()

    def refresh(self) -> None:
        """Re-evaluate the one-shot timer after a reminder or setting changes."""
        with self._lock:
            started = self._started and not self._closed
        if not started:
            return
        self._deliver_due(force=False)
        self._dispatch_external()
        self._arm()

    def _dispatch_external(self) -> None:
        try:
            self._external_dispatch()
        except Exception:
            log.warning("external reminder event dispatch failed", exc_info=True)

    def schedule(self, delay_seconds: int, title: str) -> str:
        delay = int(delay_seconds)
        if not 1 <= delay <= MAX_DELAY_SECONDS:
            raise ValueError("El intervalo debe estar entre 1 segundo y 30 días.")
        clean_title = (title or "temporizador").strip()[:500] or "temporizador"
        reminder_id = uuid.uuid4().hex
        due = self._clock() + delay
        self.db.execute(
            "INSERT INTO reminders "
            "(id, task_id, kind, title, due_utc, due_display, state, "
            "created_at, updated_at) VALUES (?, NULL, 'timer', ?, ?, ?, "
            "'pending', ?, ?)",
            (reminder_id, clean_title, _iso_utc(due), "", self._clock(),
             self._clock()))
        self.refresh()
        return reminder_id

    def cancel(self, reminder_id: str = "", *, kind: str = "timer") -> int:
        now = self._clock()
        if reminder_id:
            changed = self.db.execute_count(
                "UPDATE reminders SET state='cancelled', updated_at=? "
                "WHERE id=? AND kind=? AND state='pending'",
                (now, reminder_id, kind))
        else:
            row = self.db.query_one(
                "SELECT id FROM reminders WHERE kind=? AND state='pending' "
                "ORDER BY created_at DESC, id DESC LIMIT 1", (kind,))
            changed = 0 if row is None else self.db.execute_count(
                "UPDATE reminders SET state='cancelled', updated_at=? "
                "WHERE id=? AND state='pending'", (now, row["id"]))
        self.refresh()
        return 1 if changed else 0

    def create_task_reminder(self, task_id: int, title: str, due_utc: str,
                             due_display: str) -> str:
        """Create or update one explicit reminder for a local task."""
        due_ts = _timestamp(due_utc)
        if due_ts is None:
            raise ValueError("La fecha del recordatorio no es válida.")
        now = self._clock()
        existing = self.db.query_one(
            "SELECT id, title, due_utc, state FROM reminders "
            "WHERE task_id=? AND kind='task'", (int(task_id),))
        if existing is None:
            reminder_id = uuid.uuid4().hex
            self.db.execute(
                "INSERT INTO reminders "
                "(id, task_id, kind, title, due_utc, due_display, state, "
                "created_at, updated_at) VALUES (?, ?, 'task', ?, ?, ?, "
                "'pending', ?, ?)",
                (reminder_id, int(task_id), (title or "Recordatorio")[:500],
                 _iso_utc(due_ts), (due_display or "")[:120], now, now))
        else:
            reminder_id = str(existing["id"])
            changed = (str(existing["due_utc"]) != _iso_utc(due_ts)
                       or str(existing["title"]) != (title or "Recordatorio")[:500]
                       or str(existing["state"]) != "pending")
            self.db.execute(
                "UPDATE reminders SET title=?, due_utc=?, due_display=?, "
                "state='pending', notified_at=CASE WHEN ? THEN NULL "
                "ELSE notified_at END, retry_after=NULL, retry_count=0, "
                "last_error=NULL, updated_at=? WHERE id=?",
                ((title or "Recordatorio")[:500], _iso_utc(due_ts),
                 (due_display or "")[:120], int(changed), now, reminder_id))
        self.refresh()
        return reminder_id

    def reschedule_task_reminder(self, task_id: int, due_utc: str,
                                 due_display: str) -> bool:
        due_ts = _timestamp(due_utc)
        if due_ts is None:
            return False
        now = self._clock()
        changed = self.db.execute_count(
            "UPDATE reminders SET due_utc=?, due_display=?, notified_at=NULL, "
            "retry_after=NULL, retry_count=0, last_error=NULL, "
            "updated_at=? WHERE task_id=? AND kind='task' AND state='pending'",
            (_iso_utc(due_ts), (due_display or "")[:120], now,
             int(task_id)))
        self.refresh()
        return bool(changed)

    def complete_task_reminder(self, task_id: int) -> bool:
        changed = self.db.execute_count(
            "UPDATE reminders SET state='done', updated_at=? "
            "WHERE task_id=? AND kind='task' AND state='pending'",
            (self._clock(), int(task_id)))
        self.refresh()
        return bool(changed)

    def cancel_task_reminder(self, task_id: int) -> bool:
        changed = self.db.execute_count(
            "UPDATE reminders SET state='cancelled', updated_at=? "
            "WHERE task_id=? AND kind='task' AND state='pending'",
            (self._clock(), int(task_id)))
        self.refresh()
        return bool(changed)

    def list_pending(self, *, kind: str = "task") -> list[dict]:
        rows = self.db.query(
            "SELECT id, task_id, kind, title, due_utc, due_display, "
            "notified_at, state, created_at FROM reminders "
            "WHERE state='pending' AND kind=? "
            "ORDER BY due_utc ASC, created_at ASC, id ASC", (kind,))
        return [dict(row) for row in rows]

    def complete(self, reminder_id: str) -> bool:
        changed = self.db.execute_count(
            "UPDATE reminders SET state='done', updated_at=? "
            "WHERE id=? AND kind='task' AND state='pending'",
            (self._clock(), reminder_id))
        self.refresh()
        return bool(changed)

    def complete_latest(self) -> bool:
        """Complete the newest delivered (or already-due) pending task reminder."""
        now = self._clock()
        row = self.db.query_one(
            "SELECT id FROM reminders WHERE kind='task' AND state='pending' "
            "AND (notified_at IS NOT NULL OR due_utc<=?) "
            "ORDER BY COALESCE(notified_at, 0) DESC, due_utc DESC LIMIT 1",
            (_iso_utc(now),))
        return False if row is None else self.complete(str(row["id"]))

    def cancel_task_number(self, number: int) -> bool:
        items = self.list_pending(kind="task")
        index = int(number) - 1
        if index < 0 or index >= len(items):
            return False
        return self._set_state(str(items[index]["id"]), "cancelled")

    def complete_task_number(self, number: int) -> bool:
        items = self.list_pending(kind="task")
        index = int(number) - 1
        if index < 0 or index >= len(items):
            return False
        return self.complete(str(items[index]["id"]))

    def snooze(self, minutes: int = 10) -> dict | None:
        minutes = int(minutes)
        if not 1 <= minutes <= 1_440:
            raise ValueError("Pospón entre 1 minuto y 24 horas.")
        now = self._clock()
        row = self.db.query_one(
            "SELECT id, task_id, title, due_utc FROM reminders "
            "WHERE kind='task' AND state='pending' AND "
            "(notified_at IS NOT NULL OR due_utc<=?) "
            "ORDER BY COALESCE(notified_at, 0) DESC, due_utc DESC LIMIT 1",
            (_iso_utc(now),))
        if row is None:
            return None
        due = now + minutes * 60
        self.db.execute(
            "UPDATE reminders SET due_utc=?, due_display='', notified_at=NULL, "
            "retry_after=NULL, retry_count=0, last_error=NULL, updated_at=? "
            "WHERE id=? AND state='pending'",
            (_iso_utc(due), now, row["id"]))
        result = dict(row)
        result["due_utc"] = _iso_utc(due)
        result["snooze_minutes"] = minutes
        self.refresh()
        return result

    def _set_state(self, reminder_id: str, state: str) -> bool:
        changed = self.db.execute_count(
            "UPDATE reminders SET state=?, updated_at=? "
            "WHERE id=? AND kind='task' AND state='pending'",
            (state, self._clock(), reminder_id))
        self.refresh()
        return bool(changed)

    def _eligible(self, row: dict) -> bool:
        try:
            return not bool(self._remote_owns(row))
        except Exception:
            log.warning("could not check remote reminder ownership", exc_info=True)
            return True

    def _due_rows(self, *, force: bool) -> list[dict]:
        now = self._clock()
        rows = self.db.query(
            "SELECT id, task_id, kind, title, due_utc, due_display, "
            "notified_at, retry_after, retry_count FROM reminders "
            "WHERE state='pending' AND notified_at IS NULL ORDER BY due_utc, id")
        due = []
        for sql_row in rows:
            row = dict(sql_row)
            due_at = _timestamp(row.get("due_utc"))
            if due_at is None or due_at > now:
                continue
            retry_after = row.get("retry_after")
            if not force and retry_after is not None and float(retry_after) > now:
                continue
            if self._eligible(row):
                due.append(row)
        return due

    @staticmethod
    def _summary(rows: list[dict]) -> str:
        names = [str(row.get("title") or "recordatorio").strip()[:120]
                 for row in rows[:5]]
        if len(rows) > 5:
            names.append(f"y {len(rows) - 5} más")
        joined = "; ".join(names)
        count = len(rows)
        prefix = (f"Tienes {count} recordatorio(s) vencido(s). "
                  if count > 1 else "Tienes un recordatorio vencido. ")
        return prefix + joined + ". Di «mis recordatorios», «pospón 10 minutos» o «hecho»."

    def _deliver_due(self, *, force: bool) -> None:
        if not self._delivery_lock.acquire(blocking=False):
            return
        try:
            rows = self._due_rows(force=force)
            if not rows:
                return
            message = self._summary(rows)
            delivered = False
            try:
                if self._can_speak():
                    delivered = self._speak(message) is not False
                else:
                    delivered = self._notify(message) is True
            except Exception:
                log.warning("reminder delivery failed", exc_info=True)
            now = self._clock()
            for row in rows:
                if delivered:
                    self.db.execute(
                        "UPDATE reminders SET notified_at=?, retry_after=NULL, "
                        "last_error=NULL, updated_at=? WHERE id=? AND "
                        "state='pending' AND notified_at IS NULL",
                        (now, now, row["id"]))
                else:
                    retries = int(row.get("retry_count") or 0) + 1
                    delay = min(MAX_RETRY_SECONDS, 30 * (2 ** min(retries - 1, 7)))
                    self.db.execute(
                        "UPDATE reminders SET retry_count=?, retry_after=?, "
                        "last_error=?, updated_at=? WHERE id=? AND "
                        "state='pending' AND notified_at IS NULL",
                        (retries, now + delay, "delivery_failed", now,
                         row["id"]))
        finally:
            self._delivery_lock.release()

    def _arm(self) -> None:
        with self._lock:
            if self._closed or not self._started:
                return
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            now = self._clock()
            rows = self.db.query(
                "SELECT id, task_id, kind, due_utc, retry_after "
                "FROM reminders WHERE state='pending' AND notified_at IS NULL")
            next_at = None
            for sql_row in rows:
                row = dict(sql_row)
                if not self._eligible(row):
                    continue
                due_at = _timestamp(row.get("due_utc"))
                if due_at is None:
                    continue
                retry = row.get("retry_after")
                fire_at = max(due_at, float(retry)) if retry is not None else due_at
                if fire_at <= now:
                    fire_at = now + 0.05
                next_at = fire_at if next_at is None else min(next_at, fire_at)
            try:
                external = self._external_next()
                if external is not None:
                    external = float(external)
                    if external <= now:
                        external = now + 0.05
                    next_at = external if next_at is None else min(next_at, external)
            except Exception:
                log.warning("could not read next external reminder event", exc_info=True)
            if next_at is None:
                return
            timer = self._timer_factory(max(0.05, next_at - now), self._wake)
            timer.daemon = True
            self._timer = timer
            timer.start()

    def _wake(self) -> None:
        with self._lock:
            self._timer = None
        if self._closed:
            return
        self._dispatch_external()
        self._deliver_due(force=False)
        self._arm()

    def close(self) -> None:
        with self._lock:
            self._closed = True
            timer = self._timer
            self._timer = None
        if timer is not None:
            timer.cancel()
