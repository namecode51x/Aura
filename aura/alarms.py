"""SQLite-backed one-shot and recurring alarms; scheduling is owned by reminders."""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timedelta
from typing import Callable

from aura.dates_es import get_zone
from aura.reminders import _iso_utc, _timestamp

RING_SECONDS = 5 * 60
MAX_NAME = 120
_ALLOWED_TONES = {"local", "gentle", "bright", "spotify"}


class AlarmService:
    """Alarm persistence and state transitions; no private timer or polling."""

    def __init__(self, db, *, timezone_name: Callable[[], str],
                 on_ring: Callable[[dict], object], clock=None) -> None:
        import time
        self.db = db
        self._timezone_name = timezone_name
        self._on_ring = on_ring
        self._clock = clock or time.time
        self._replayed = False

    def create(self, name: str, due_at: float, *, days=(), tone="local",
               snooze_minutes=5) -> dict:
        name = self._validate_name(name)
        due_at = float(due_at)
        now = self._clock()
        if not now < due_at <= now + 366 * 86400:
            raise ValueError("La alarma debe quedar dentro del próximo año.")
        days = self._validate_days(days)
        tone = self._validate_tone(tone)
        snooze_minutes = self._validate_snooze(snooze_minutes)
        zone = get_zone(self._timezone_name())
        local = datetime.fromtimestamp(due_at, zone)
        local_time = local.strftime("%H:%M")
        if days:
            due_at = self._next_repeat(local_time, days, now, include_now=True)
        alarm_id = uuid.uuid4().hex
        self.db.execute(
            "INSERT INTO alarms (id,name,next_fire_utc,local_time,days_json,"
            "enabled,tone,snooze_minutes,ringing,ring_started_at,ring_until,"
            "last_state,last_fired_at,created_at,updated_at) "
            "VALUES (?,?,?,?,?,1,?,?,0,NULL,NULL,'scheduled',NULL,?,?)",
            (alarm_id, name, _iso_utc(due_at), local_time,
             json.dumps(days), tone, snooze_minutes, now, now))
        return self.get(alarm_id)

    def update(self, alarm_id: str, *, name: str, due_at: float, days=(),
               tone="local", snooze_minutes=5) -> dict:
        self._validate_id(alarm_id)
        name = self._validate_name(name)
        due_at = float(due_at)
        now = self._clock()
        if not now < due_at <= now + 366 * 86400:
            raise ValueError("La alarma debe quedar dentro del próximo año.")
        days = self._validate_days(days)
        tone = self._validate_tone(tone)
        snooze_minutes = self._validate_snooze(snooze_minutes)
        zone = get_zone(self._timezone_name())
        local_time = datetime.fromtimestamp(due_at, zone).strftime("%H:%M")
        if days:
            due_at = self._next_repeat(local_time, days, now, include_now=True)
        changed = self.db.execute_count(
            "UPDATE alarms SET name=?,next_fire_utc=?,local_time=?,days_json=?,"
            "tone=?,snooze_minutes=?,ringing=0,ring_started_at=NULL,"
            "ring_until=NULL,last_state='scheduled',updated_at=? WHERE id=?",
            (name, _iso_utc(due_at), local_time, json.dumps(days), tone,
             snooze_minutes, now, alarm_id))
        if not changed:
            raise ValueError("No encontré esa alarma.")
        return self.get(alarm_id)

    def get(self, alarm_id: str) -> dict:
        row = self.db.query_one("SELECT * FROM alarms WHERE id=?", (alarm_id,))
        if row is None:
            raise ValueError("No encontré esa alarma.")
        return self._public(dict(row))

    def list_all(self) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM alarms ORDER BY enabled DESC,next_fire_utc,id")
        return [self._public(dict(row)) for row in rows]

    def set_enabled(self, alarm_id: str, enabled: bool) -> dict:
        self._validate_id(alarm_id)
        if type(enabled) is not bool:
            raise ValueError("El estado de la alarma debe ser sí o no.")
        row = self.db.query_one("SELECT * FROM alarms WHERE id=?", (alarm_id,))
        if row is None:
            raise ValueError("No encontré esa alarma.")
        now = self._clock()
        due = _timestamp(row["next_fire_utc"])
        if enabled and due is not None and due <= now and not json.loads(row["days_json"]):
            raise ValueError("Edita la hora antes de volver a activar esta alarma vencida.")
        self.db.execute(
            "UPDATE alarms SET enabled=?,ringing=0,ring_started_at=NULL,"
            "ring_until=NULL,last_state=CASE WHEN ? THEN 'scheduled' ELSE 'disabled' END,"
            "updated_at=? WHERE id=?",
            (int(enabled), int(enabled), now, alarm_id))
        return self.get(alarm_id)

    def delete(self, alarm_id: str) -> bool:
        self._validate_id(alarm_id)
        return bool(self.db.execute_count("DELETE FROM alarms WHERE id=?", (alarm_id,)))

    def snooze(self, alarm_id: str) -> dict:
        self._validate_id(alarm_id)
        now = self._clock()
        row = self.db.query_one("SELECT * FROM alarms WHERE id=? AND ringing=1", (alarm_id,))
        if row is None:
            raise ValueError("No hay una alarma sonando para posponer.")
        due = now + int(row["snooze_minutes"]) * 60
        self.db.execute(
            "UPDATE alarms SET next_fire_utc=?,ringing=0,ring_started_at=NULL,"
            "ring_until=NULL,last_state='snoozed',updated_at=? WHERE id=?",
            (_iso_utc(due), now, alarm_id))
        return self.get(alarm_id)

    def stop(self, alarm_id: str) -> dict:
        self._validate_id(alarm_id)
        now = self._clock()
        row = self.db.query_one("SELECT * FROM alarms WHERE id=? AND ringing=1", (alarm_id,))
        if row is None:
            raise ValueError("No hay una alarma sonando para apagar.")
        days = self._validate_days(json.loads(row["days_json"]))
        if days:
            due = self._next_repeat(str(row["local_time"]), days, now)
            enabled = 1
        else:
            due = _timestamp(row["next_fire_utc"]) or now
            enabled = 0
        self.db.execute(
            "UPDATE alarms SET next_fire_utc=?,enabled=?,ringing=0,"
            "ring_started_at=NULL,ring_until=NULL,last_state='stopped',updated_at=? "
            "WHERE id=?",
            (_iso_utc(due), enabled, now, alarm_id))
        return self.get(alarm_id)

    def next_due(self) -> float | None:
        rows = self.db.query(
            "SELECT next_fire_utc,ringing,ring_until FROM alarms WHERE enabled=1")
        due_times = []
        for row in rows:
            raw = row["ring_until"] if row["ringing"] else row["next_fire_utc"]
            value = float(raw) if row["ringing"] and raw is not None else _timestamp(raw)
            if value is not None:
                due_times.append(value)
        return min(due_times) if due_times else None

    def replay_active(self) -> None:
        """Re-show an alarm still inside its five-minute ring window once."""
        if self._replayed:
            return
        self._replayed = True
        now = self._clock()
        rows = self.db.query(
            "SELECT * FROM alarms WHERE enabled=1 AND ringing=1 AND ring_until>?",
            (now,))
        for row in rows:
            try:
                self._on_ring(self._public(dict(row)))
            except Exception:
                pass

    def process_due(self) -> None:
        now = self._clock()
        rows = self.db.query(
            "SELECT * FROM alarms WHERE enabled=1 AND "
            "((ringing=0 AND next_fire_utc<=?) OR (ringing=1 AND ring_until<=?))",
            (_iso_utc(now), now))
        for sql_row in rows:
            row = dict(sql_row)
            if row["ringing"]:
                self._finish_missed(row, now)
                continue
            due = _timestamp(row["next_fire_utc"])
            if due is None:
                continue
            if now - due > RING_SECONDS:
                self._finish_missed(row, now)
                continue
            self.db.execute(
                "UPDATE alarms SET ringing=1,ring_started_at=?,ring_until=?,"
                "last_state='ringing',last_fired_at=?,updated_at=? WHERE id=? "
                "AND enabled=1 AND ringing=0",
                (now, now + RING_SECONDS, now, now, row["id"]))
            try:
                self._on_ring(self.get(str(row["id"])))
            except Exception:
                # The visual/notification bridge can recover the ringing state
                # from the next snapshot. The alarm remains live for five minutes.
                pass

    def _finish_missed(self, row: dict, now: float) -> None:
        days = self._validate_days(json.loads(row["days_json"]))
        if days:
            due = self._next_repeat(str(row["local_time"]), days, now)
            enabled = 1
        else:
            due = _timestamp(row["next_fire_utc"]) or now
            enabled = 0
        self.db.execute(
            "UPDATE alarms SET next_fire_utc=?,enabled=?,ringing=0,"
            "ring_started_at=NULL,ring_until=NULL,last_state='missed',updated_at=? "
            "WHERE id=?",
            (_iso_utc(due), enabled, now, row["id"]))

    def _next_repeat(self, local_time: str, days: list[int], after: float,
                     *, include_now=False) -> float:
        zone = get_zone(self._timezone_name())
        local_now = datetime.fromtimestamp(after, zone)
        hour, minute = (int(part) for part in local_time.split(":"))
        for offset in range(8):
            day = (local_now + timedelta(days=offset)).date()
            candidate = datetime(day.year, day.month, day.day, hour, minute, tzinfo=zone)
            timestamp = candidate.timestamp()
            if day.weekday() in days and (timestamp > after or (include_now and timestamp == after)):
                return timestamp
        raise ValueError("No pude calcular la próxima repetición.")

    @classmethod
    def _public(cls, row: dict) -> dict:
        return {
            "id": str(row["id"]), "name": str(row["name"]),
            "nextFireAt": _timestamp(row["next_fire_utc"]),
            "localTime": str(row["local_time"]),
            "days": json.loads(row["days_json"]),
            "enabled": bool(row["enabled"]), "tone": str(row["tone"]),
            "snoozeMinutes": int(row["snooze_minutes"]),
            "ringing": bool(row["ringing"]),
            "lastState": str(row["last_state"]),
            "lastFiredAt": row["last_fired_at"],
        }

    @staticmethod
    def _validate_name(value: str) -> str:
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > MAX_NAME:
            raise ValueError("El nombre debe tener entre 1 y 120 caracteres.")
        if any(ord(char) < 32 for char in value):
            raise ValueError("El nombre de la alarma contiene caracteres inválidos.")
        return value.strip()

    @staticmethod
    def _validate_id(value: str) -> None:
        if not isinstance(value, str) or len(value) != 32 or any(c not in "0123456789abcdef" for c in value):
            raise ValueError("El identificador de alarma no es válido.")

    @staticmethod
    def _validate_days(value) -> list[int]:
        if not isinstance(value, (list, tuple)) or any(type(day) is not int or day not in range(7) for day in value):
            raise ValueError("Los días de repetición no son válidos.")
        result = sorted(set(value))
        if len(result) != len(value):
            raise ValueError("Los días de repetición no deben duplicarse.")
        return result

    @staticmethod
    def _validate_tone(value: str) -> str:
        if value not in _ALLOWED_TONES:
            raise ValueError("El tono elegido no es válido.")
        return value

    @staticmethod
    def _validate_snooze(value: int) -> int:
        if type(value) is not int or value not in {5, 10, 15}:
            raise ValueError("Elige una posposición de 5, 10 o 15 minutos.")
        return value
