"""Opt-in, context-aware hydration check-ins; no medical targets or quotas."""

from __future__ import annotations

import logging
import math
import re
import threading
import time
from datetime import date, datetime, time as wall_time, timedelta
from typing import Callable

from aura.dates_es import get_zone

log = logging.getLogger("aura.hydration")

_TIME = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d$")
RECENT_INTAKE_SECONDS = 75 * 60
MAX_PROMPTS_PER_DAY = 6
MIN_PROMPTS_PER_DAY = 3
MAX_LATE_SECONDS = 20 * 60


def validate_config(value: dict) -> dict:
    if not isinstance(value, dict):
        raise ValueError("La configuración de hidratación no es válida.")
    enabled = value.get("enabled", False)
    wake_time = value.get("wake_time", "08:00")
    sleep_time = value.get("sleep_time", "22:00")
    prompts = value.get("prompts_per_day", 4)
    interval = value.get("interval_minutes", 180)
    days = value.get("days", list(range(7)))
    goal = value.get("daily_goal_glasses", 6)
    paused_until = value.get("paused_until", 0)
    if type(enabled) is not bool:
        raise ValueError("El estado de los recordatorios debe ser sí o no.")
    if not isinstance(wake_time, str) or not _TIME.fullmatch(wake_time):
        raise ValueError("La hora de inicio debe tener formato HH:MM.")
    if not isinstance(sleep_time, str) or not _TIME.fullmatch(sleep_time):
        raise ValueError("La hora de término debe tener formato HH:MM.")
    if type(prompts) is not int or not MIN_PROMPTS_PER_DAY <= prompts <= MAX_PROMPTS_PER_DAY:
        raise ValueError("Elige entre 3 y 6 momentos sugeridos al día.")
    if type(interval) is not int or not 15 <= interval <= 360:
        raise ValueError("El intervalo debe ser de 15 a 360 minutos.")
    if (not isinstance(days, (list, tuple)) or not days
            or any(type(day) is not int or day not in range(7) for day in days)
            or len(set(days)) != len(days)):
        raise ValueError("Elige uno o más días válidos de la semana.")
    if type(goal) is not int or not 1 <= goal <= 30:
        raise ValueError("La meta diaria debe ser de 1 a 30 vasos.")
    if (type(paused_until) not in {int, float} or not math.isfinite(paused_until)
            or paused_until < 0):
        raise ValueError("La pausa de hidratación no es válida.")
    start = datetime.strptime(wake_time, "%H:%M")
    end = datetime.strptime(sleep_time, "%H:%M")
    active_hours = (end - start).total_seconds() / 3600
    if not 6 <= active_hours <= 18:
        raise ValueError(
            "El horario debe cubrir entre 6 y 18 horas del mismo día.")
    return {
        "enabled": enabled,
        "wake_time": wake_time,
        "sleep_time": sleep_time,
        "prompts_per_day": prompts,
        "interval_minutes": interval,
        "days": sorted(days),
        "daily_goal_glasses": goal,
        "paused_until": float(paused_until),
    }


class HydrationCoach:
    """Schedules one gentle check-in at a time around the user's waking day.

    Check-ins are evenly distributed within the configured daytime window.
    Recent intake, long inactivity, a missed window, or a quiet presence state
    suppresses that checkpoint instead of creating a catch-up notification.
    """

    def __init__(self, db, settings, *, notify: Callable[[str], bool],
                 can_notify: Callable[[], bool],
                 clock: Callable[[], float] = time.time,
                 timer_factory=None, shared_scheduler: bool = False) -> None:
        self.db = db
        self.settings = settings
        self._notify = notify
        self._can_notify = can_notify
        self._clock = clock
        self._timer_factory = timer_factory or threading.Timer
        self._shared_scheduler = bool(shared_scheduler)
        self._lock = threading.RLock()
        self._timer = None
        self._started = False
        self._closed = False

    def start(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._started = True
        self._arm()

    def reload(self) -> None:
        self._arm()

    def record_intake(self) -> None:
        now = self._clock()
        local_date = datetime.fromtimestamp(
            now, get_zone(self._timezone_name())).date().isoformat()
        self.db.execute(
            "INSERT INTO hydration_events "
            "(event_type, occurred_at, local_date, checkpoint) "
            "VALUES ('intake', ?, ?, NULL)", (now, local_date))
        self._arm()

    def snapshot(self) -> dict:
        now = self._clock()
        local_date = datetime.fromtimestamp(
            now, get_zone(self._timezone_name())).date().isoformat()
        config = validate_config(self.settings.get("hydration", {}) or {})
        count = self.db.query_one(
            "SELECT COUNT(*) AS count FROM hydration_events "
            "WHERE event_type='intake' AND local_date=?", (local_date,))
        history = []
        for offset in range(6, -1, -1):
            day = datetime.fromtimestamp(
                now, get_zone(self._timezone_name())).date() - timedelta(days=offset)
            label = day.isoformat()
            row = self.db.query_one(
                "SELECT COUNT(*) AS count FROM hydration_events "
                "WHERE event_type='intake' AND local_date=?", (label,))
            history.append({"localDate": label,
                            "count": int(row["count"]) if row else 0})
        last = self.db.query_one(
            "SELECT occurred_at FROM hydration_events "
            "WHERE event_type='intake' ORDER BY occurred_at DESC LIMIT 1")
        upcoming = self._next_checkpoint(now) if config["enabled"] else None
        return {
            **config,
            "checkInsToday": int(count["count"]) if count else 0,
            "lastIntakeAt": float(last["occurred_at"]) if last else None,
            "nextPromptAt": upcoming[2] if upcoming else None,
            "intervalMinutes": config["interval_minutes"],
            "days": config["days"],
            "dailyGoalGlasses": config["daily_goal_glasses"],
            "pausedUntil": config["paused_until"],
            "historyWeek": history,
        }

    def pause_for_two_hours(self) -> dict:
        config = dict(self.settings.get("hydration", {}) or {})
        config["paused_until"] = self._clock() + 2 * 3600
        self.settings.set("hydration", validate_config(config))
        self.reload()
        return self.snapshot()

    def next_due(self) -> float | None:
        config = self._config()
        if not config["enabled"]:
            return None
        now = self._clock()
        if config["paused_until"] > now:
            return config["paused_until"]
        upcoming = self._next_checkpoint(now)
        return upcoming[2] if upcoming else None

    def process_due(self) -> None:
        config = self._config()
        if not config["enabled"]:
            return
        now = self._clock()
        if config["paused_until"] > now:
            return
        zone = get_zone(self._timezone_name())
        today = datetime.fromtimestamp(now, zone).date()
        due_items = []
        for offset in range(7):
            day = today - timedelta(days=offset)
            if day.weekday() not in config["days"]:
                continue
            local_date = day.isoformat()
            for index, due in enumerate(self._checkpoint_times(day, config)):
                if due > now:
                    continue
                exists = self.db.query_one(
                    "SELECT 1 FROM hydration_events "
                    "WHERE local_date=? AND checkpoint=? LIMIT 1",
                    (local_date, index))
                if exists is None:
                    due_items.append((local_date, index, due))
        due_items.sort(key=lambda item: item[2])
        # Older unhandled checkpoints become stale; at most the latest one can
        # be offered, so a resumed PC never receives a backlog.
        for item in due_items[:-1]:
            self._deliver_checkpoint(*item)
        if due_items:
            self._deliver_checkpoint(*due_items[-1])

    def close(self) -> None:
        with self._lock:
            self._closed = True
            timer = self._timer
            self._timer = None
        if timer is not None:
            timer.cancel()

    def _timezone_name(self) -> str:
        return str(self.settings.get("timezone", "America/Santiago"))

    def _config(self) -> dict:
        return validate_config(self.settings.get("hydration", {}) or {})

    def _checkpoint_times(self, day: date, config: dict) -> list[float]:
        zone = get_zone(self._timezone_name())
        wake = datetime.combine(
            day, wall_time.fromisoformat(config["wake_time"]), tzinfo=zone)
        sleep = datetime.combine(
            day, wall_time.fromisoformat(config["sleep_time"]), tzinfo=zone)
        first = wake + timedelta(minutes=config["interval_minutes"])
        last = sleep - timedelta(minutes=15)
        span = (last - first).total_seconds()
        if span < 0:
            return []
        result = []
        checkpoint = first
        while checkpoint <= last:
            result.append(checkpoint.timestamp())
            checkpoint += timedelta(minutes=config["interval_minutes"])
        return result

    def _next_checkpoint(self, now: float) -> tuple[str, int, float] | None:
        config = self._config()
        if not config["enabled"]:
            return None
        zone = get_zone(self._timezone_name())
        current_date = datetime.fromtimestamp(now, zone).date()
        for day_offset in range(8):
            day = current_date + timedelta(days=day_offset)
            if day.weekday() not in config["days"]:
                continue
            local_date = day.isoformat()
            for index, due in enumerate(self._checkpoint_times(day, config)):
                if due <= now:
                    continue
                exists = self.db.query_one(
                    "SELECT 1 FROM hydration_events "
                    "WHERE local_date=? AND checkpoint=? LIMIT 1",
                    (local_date, index))
                if exists is None:
                    return local_date, index, due
        return None

    def _arm(self) -> None:
        with self._lock:
            if self._closed or not self._started:
                return
            if self._shared_scheduler:
                return
            if self._timer is not None:
                self._timer.cancel()
                self._timer = None
            try:
                upcoming = self._next_checkpoint(self._clock())
            except (TypeError, ValueError):
                log.exception("hydration schedule is invalid")
                return
            if upcoming is None:
                return
            delay = max(0.1, upcoming[2] - self._clock())
            timer = self._timer_factory(
                delay, lambda item=upcoming: self._wake(*item))
            timer.daemon = True
            self._timer = timer
            timer.start()

    def _wake(self, local_date: str, index: int, due: float) -> None:
        with self._lock:
            self._timer = None
            if self._closed:
                return
        try:
            self._deliver_checkpoint(local_date, index, due)
        finally:
            self._arm()

    def _deliver_checkpoint(self, local_date: str, index: int,
                            due: float) -> None:
        now = self._clock()
        if due > now:
            return
        if now - due > MAX_LATE_SECONDS:
            self.db.execute(
                "INSERT OR IGNORE INTO hydration_events "
                "(event_type, occurred_at, local_date, checkpoint) "
                "VALUES ('skipped_stale', ?, ?, ?)",
                (now, local_date, index))
            return
        if self.db.query_one(
                "SELECT 1 FROM hydration_events "
                "WHERE local_date=? AND checkpoint=? LIMIT 1",
                (local_date, index)) is not None:
            return
        recent = self.db.query_one(
            "SELECT 1 FROM hydration_events WHERE event_type='intake' "
            "AND occurred_at>? AND occurred_at<=? LIMIT 1",
            (now - RECENT_INTAKE_SECONDS, now))
        if recent is not None:
            event_type = "skipped_recent"
        else:
            try:
                available = bool(self._can_notify())
            except Exception:
                log.warning("hydration context check failed", exc_info=True)
                available = False
            if not available:
                event_type = "skipped_idle"
            else:
                try:
                    delivered = self._notify(
                        "Pausa amable: si te viene bien, toma un poco de "
                        "agua. No hace falta forzarte.")
                except Exception:
                    log.warning("hydration notification failed", exc_info=True)
                    delivered = False
                event_type = "prompted" if delivered else "delivery_failed"
        self.db.execute(
            "INSERT OR IGNORE INTO hydration_events "
            "(event_type, occurred_at, local_date, checkpoint) "
            "VALUES (?, ?, ?, ?)",
            (event_type, now, local_date, index))

