"""Persistent, presence-gated execution for registered Aura skills."""

from __future__ import annotations

import ctypes
import json
import logging
import math
import os
import re
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from aura import skill_registry

log = logging.getLogger("aura.work_queue")

SAFE_AUTONOMOUS_SKILLS = frozenset({
    "deep_research", "knowledge_search", "knowledge_folders",
    "system_info", "web_search", "web_fetch",
    "news_briefing", "social_research", "telegram_inbox",
})
_SECRET_FIELD = re.compile(
    r"(?:api[_-]?key|access[_-]?token|refresh[_-]?token|secret|password|"
    r"credential|authorization|script)", re.IGNORECASE)
_SECRET_VALUE = re.compile(
    r"(?i)\b(?:tvly-[A-Za-z0-9_-]*|gsk_[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{8,}|"
    r"gh[pousr]_[A-Za-z0-9_]{8,}|Bearer\s+\S+)\b")
_MAX_QUEUED = 100
_MAX_ROUTINES = 20
_MAX_ATTEMPTS = 3
_HARD_HOURLY_CAP = 4
_HARD_DAILY_CAP = 12


@dataclass(frozen=True)
class WorkJob:
    job_id: int
    skill_id: str
    routine_name: str
    status: str
    action_summary: str
    risk_level: int
    priority: int
    next_run_at: float
    repeat_seconds: int | None
    attempts: int
    run_count: int
    last_error: str
    result_summary: str
    arguments: dict[str, Any]

    @classmethod
    def from_row(cls, row) -> "WorkJob":
        return cls(
            job_id=int(row["id"]),
            skill_id=str(row["skill_id"]),
            routine_name=str(row["routine_name"] or ""),
            status=str(row["status"]),
            action_summary=str(row["action_summary"]),
            risk_level=int(row["risk_level"]),
            priority=int(row["priority"]),
            next_run_at=float(row["next_run_at"]),
            repeat_seconds=(int(row["repeat_seconds"])
                            if row["repeat_seconds"] is not None else None),
            attempts=int(row["attempts"]),
            run_count=int(row["run_count"]),
            last_error=str(row["last_error"]),
            result_summary=str(row["result_summary"]),
            arguments=json.loads(row["arguments_json"]),
        )


@dataclass(frozen=True)
class WorkReturnReport:
    detail: str
    spoken: str
    continuity: str = ""
    continuity_spoken: str = ""


@dataclass(frozen=True)
class RoutinePreview:
    name: str
    skill_id: str
    skill_name: str
    action_summary: str
    repeat_seconds: int
    network_domains: tuple[str, ...]


def _contains_secret(value: Any) -> bool:
    if isinstance(value, dict):
        return any(_SECRET_FIELD.search(str(key)) or _contains_secret(item)
                   for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return any(_contains_secret(item) for item in value)
    return isinstance(value, str) and bool(_SECRET_VALUE.search(value))


def _safe_text(value: Any, limit: int = 4000) -> str:
    text = str(value or "")
    text = _SECRET_VALUE.sub("***", text)
    return text[:limit]


def _awake_ac() -> bool:
    """Prevent sleep only while on AC power; returns whether it succeeded."""
    if os.name != "nt":
        return False
    try:
        class _PowerStatus(ctypes.Structure):
            _fields_ = [
                ("ACLineStatus", ctypes.c_byte),
                ("BatteryFlag", ctypes.c_byte),
                ("BatteryLifePercent", ctypes.c_byte),
                ("SystemStatusFlag", ctypes.c_byte),
                ("BatteryLifeTime", ctypes.c_uint32),
                ("BatteryFullLifeTime", ctypes.c_uint32),
            ]

        kernel32 = ctypes.windll.kernel32
        status = _PowerStatus()
        get_status = kernel32.GetSystemPowerStatus
        get_status.argtypes = [ctypes.POINTER(_PowerStatus)]
        get_status.restype = ctypes.c_int
        if not get_status(ctypes.byref(status)) or status.ACLineStatus != 1:
            return False
        set_state = kernel32.SetThreadExecutionState
        set_state.argtypes = [ctypes.c_uint]
        set_state.restype = ctypes.c_uint
        return bool(set_state(0x80000000 | 0x00000001))
    except (AttributeError, OSError, ctypes.ArgumentError):
        log.warning("could not request awake state", exc_info=True)
        return False


def _awake_release() -> None:
    if os.name != "nt":
        return
    try:
        set_state = ctypes.windll.kernel32.SetThreadExecutionState
        set_state.argtypes = [ctypes.c_uint]
        set_state.restype = ctypes.c_uint
        if not set_state(0x80000000):
            log.warning("could not release awake state")
    except (AttributeError, OSError, ctypes.ArgumentError):
        log.warning("could not release awake state", exc_info=True)


class AutonomousWorkQueue:
    """Runs explicitly queued skills only while Aura is AUSENTE-TRABAJANDO."""

    def __init__(
        self,
        database: Any,
        executor: skill_registry.SkillExecutor,
        *,
        settings: Any = None,
        context_provider: Callable[[], dict[str, Any]] | None = None,
        audit: Callable[[str, str], None] | None = None,
        awake_ac: Callable[[], bool] = _awake_ac,
        awake_release: Callable[[], None] = _awake_release,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._db = database
        self._executor = executor
        self._settings = settings
        self._context_provider = context_provider or (lambda: {})
        self._audit_callback = audit
        self._awake_ac = awake_ac
        self._awake_release = awake_release
        self._clock = clock
        self._monotonic = monotonic
        self._condition = threading.Condition(threading.RLock())
        self._thread: threading.Thread | None = None
        self._shutdown = False
        self._away = False
        self._current_job_id: int | None = None
        self._current_cancel: threading.Event | None = None
        self._current_cancel_terminal = False
        self._recover_interrupted()
        self._thread = threading.Thread(
            target=self._run, name="aura-autonomous-work", daemon=True)
        self._thread.start()

    def enqueue(self, skill_id: str, arguments: dict[str, Any], *,
                priority: int = 0,
                repeat_seconds: int | None = None,
                routine_name: str | None = None,
                start_after_seconds: int | None = None) -> WorkJob:
        manifest = self._executor.registry.get(skill_id)
        validated = self._executor.registry.validate_arguments(
            skill_id, arguments)
        if _contains_secret(validated):
            raise ValueError(
                "La cola no guarda claves, credenciales, scripts ni tokens.")
        if type(priority) is not int or priority not in range(4):
            raise ValueError("La prioridad debe ser un entero entre 0 y 3.")
        if repeat_seconds is not None:
            if (type(repeat_seconds) is not int
                    or not 3600 <= repeat_seconds <= 30 * 86400):
                raise ValueError(
                    "Una tarea recurrente debe repetirse entre 1 hora y 30 días.")
            if manifest.risk_level >= 2 or manifest.confirmation_required \
                    or manifest.confirmation_locked:
                raise ValueError(
                    "Las acciones que requieren aprobación no pueden repetirse.")
        if routine_name is not None:
            routine_name = self._validate_routine_name(routine_name)
            if skill_id not in SAFE_AUTONOMOUS_SKILLS:
                raise ValueError(
                    "La skill no está aprobada para rutinas autónomas.")
            if repeat_seconds is None:
                raise ValueError("Una rutina debe tener una recurrencia.")
            if start_after_seconds != repeat_seconds:
                raise ValueError(
                    "La primera ejecución de una rutina debe esperar su intervalo.")
        elif start_after_seconds is not None:
            raise ValueError(
                "El inicio diferido solo está disponible para rutinas.")
        payload = json.dumps(validated, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"))
        if len(payload) > 8192:
            raise ValueError("Los argumentos de la tarea superan 8 KB.")

        risk = int(manifest.risk_level)
        needs_approval = (
            risk >= 2 or manifest.confirmation_required
            or manifest.confirmation_locked
            or skill_id not in SAFE_AUTONOMOUS_SKILLS)
        status = "awaiting_approval" if needs_approval else "queued"
        reason = ""
        if risk >= 2:
            reason = "riesgo 2 o 3: requiere aprobación escrita al regresar"
        elif manifest.confirmation_required or manifest.confirmation_locked:
            reason = "la skill exige confirmación escrita"
        elif skill_id not in SAFE_AUTONOMOUS_SKILLS:
            reason = "no tiene presupuesto autónomo verificado"
        now = self._clock()
        budget = self._budget_for(skill_id, manifest.timeout_seconds)
        safe_args = skill_registry.redact(validated)
        action_summary = (
            f"{manifest.name} · argumentos "
            f"{json.dumps(safe_args, ensure_ascii=False, sort_keys=True)}")
        with self._condition:
            active = self._db.query_one(
                "SELECT COUNT(*) AS count FROM autonomous_jobs "
                "WHERE status IN ('queued', 'running', 'awaiting_approval', "
                "'approval_pending', 'paused')")
            if int(active["count"]) >= _MAX_QUEUED:
                raise ValueError("La cola alcanzó su máximo de 100 tareas.")
            if routine_name is not None:
                self._ensure_routine_name_available(routine_name)
            job_id = self._db.execute(
                "INSERT INTO autonomous_jobs "
                "(skill_id, routine_name, arguments_json, action_summary, risk_level, "
                "priority, status, budget_json, repeat_seconds, next_run_at, "
                "created_at, updated_at, last_error) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (skill_id, routine_name or "", payload, action_summary, risk,
                 priority, status, json.dumps(budget, sort_keys=True),
                 repeat_seconds, now + (start_after_seconds or 0),
                 now, now, reason))
            self._audit("queued", job_id, skill_id, status)
            self._condition.notify_all()
        return self.get_job(job_id)

    def preview_routine(self, name: str, skill_id: str,
                        arguments: dict[str, Any],
                        repeat_seconds: int) -> RoutinePreview:
        clean_name = self._validate_routine_name(name)
        if type(repeat_seconds) is not int or not 3600 <= repeat_seconds <= 30 * 86400:
            raise ValueError(
                "La recurrencia debe estar entre 1 hora y 30 días.")
        if skill_id not in SAFE_AUTONOMOUS_SKILLS:
            raise ValueError(
                "La skill no está aprobada para rutinas autónomas.")
        manifest = self._executor.registry.get(skill_id)
        validated = self._executor.registry.validate_arguments(
            skill_id, arguments)
        if _contains_secret(validated):
            raise ValueError(
                "Las rutinas no guardan claves, credenciales, scripts ni tokens.")
        payload = json.dumps(validated, ensure_ascii=False, sort_keys=True,
                             separators=(",", ":"))
        if len(payload) > 8192:
            raise ValueError("Los argumentos de la rutina superan 8 KB.")
        with self._condition:
            self._ensure_routine_name_available(clean_name)
        safe_args = skill_registry.redact(validated)
        summary = (
            f"{manifest.name} · argumentos "
            f"{json.dumps(safe_args, ensure_ascii=False, sort_keys=True)}")
        return RoutinePreview(
            clean_name, skill_id, manifest.name, summary, repeat_seconds,
            tuple(manifest.network_domains))

    def create_routine(self, name: str, skill_id: str,
                       arguments: dict[str, Any],
                       repeat_seconds: int) -> WorkJob:
        preview = self.preview_routine(
            name, skill_id, arguments, repeat_seconds)
        return self.enqueue(
            preview.skill_id, arguments, repeat_seconds=preview.repeat_seconds,
            routine_name=preview.name,
            start_after_seconds=preview.repeat_seconds)

    def list_routines(self, limit: int = 50) -> list[WorkJob]:
        bounded = max(1, min(int(limit), 100))
        rows = self._db.query(
            "SELECT * FROM autonomous_jobs WHERE routine_name != '' "
            "ORDER BY CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 "
            "WHEN 'paused' THEN 2 ELSE 3 END, created_at DESC LIMIT ?",
            (bounded,))
        return [WorkJob.from_row(row) for row in rows]

    def routine_catalog(self) -> list[dict[str, Any]]:
        catalog = []
        for skill_id in sorted(SAFE_AUTONOMOUS_SKILLS):
            manifest = self._executor.registry.get(skill_id)
            catalog.append({
                "skill_id": skill_id,
                "name": manifest.name,
                "description": manifest.description,
                "parameters": manifest.parameters,
                "network_domains": list(manifest.network_domains),
            })
        return catalog

    def routine_snapshot(self) -> dict[str, Any]:
        routines = []
        for job in self.list_routines():
            runs = self._db.query(
                "SELECT started_at, completed_at, status, error_code "
                "FROM autonomous_job_runs WHERE job_id=? "
                "ORDER BY started_at DESC, id DESC LIMIT 5",
                (job.job_id,))
            routines.append({
                "job_id": job.job_id,
                "name": job.routine_name,
                "skill_id": job.skill_id,
                "action_summary": job.action_summary,
                "risk_level": job.risk_level,
                "status": job.status,
                "next_run_at": job.next_run_at,
                "repeat_seconds": job.repeat_seconds,
                "run_count": job.run_count,
                "last_error": job.last_error,
                "result_summary": job.result_summary,
                "runs": [{
                    "started_at": float(run["started_at"]),
                    "completed_at": (float(run["completed_at"])
                                     if run["completed_at"] is not None else None),
                    "status": str(run["status"]),
                    "error_code": str(run["error_code"] or ""),
                } for run in runs],
            })
        return {
            "paused": self.is_paused(),
            "routines": routines,
            "skills": self.routine_catalog(),
        }

    def pause_routine(self, job_id: int) -> WorkJob:
        with self._condition:
            job = self.get_job(job_id)
            if not job.routine_name:
                raise ValueError("Ese trabajo no es una rutina.")
            if job.status == "paused":
                return job
            if job.status == "running":
                raise ValueError(
                    "La rutina está ejecutándose; pausa de nuevo cuando termine.")
            if job.status != "queued":
                raise ValueError("Esa rutina ya no está activa.")
            self._db.execute(
                "UPDATE autonomous_jobs SET status='paused', updated_at=? "
                "WHERE id=? AND status='queued'",
                (self._clock(), job.job_id))
            self._audit("routine_paused", job.job_id, job.skill_id, "paused")
            self._condition.notify_all()
            return self.get_job(job.job_id)

    def resume_routine(self, job_id: int) -> WorkJob:
        with self._condition:
            job = self.get_job(job_id)
            if not job.routine_name:
                raise ValueError("Ese trabajo no es una rutina.")
            if job.status == "queued":
                return job
            if job.status != "paused":
                raise ValueError("Esa rutina no está pausada.")
            self._db.execute(
                "UPDATE autonomous_jobs SET status='queued', updated_at=? "
                "WHERE id=? AND status='paused'",
                (self._clock(), job.job_id))
            self._audit("routine_resumed", job.job_id, job.skill_id, "queued")
            self._condition.notify_all()
            return self.get_job(job.job_id)

    def delete_routine(self, job_id: int) -> WorkJob:
        now = self._clock()
        with self._condition:
            job = self.get_job(job_id)
            if not job.routine_name:
                raise ValueError("Ese trabajo no es una rutina.")
            if job.status == "running" and self._current_cancel is not None:
                if self._current_job_id == job.job_id:
                    self._current_cancel.set()
                    self._current_cancel_terminal = True
            status = "cancelled" if job.status in ("queued", "paused") else job.status
            completed_at = now if status == "cancelled" else job.next_run_at
            self._db.execute(
                "UPDATE autonomous_jobs SET routine_name='', repeat_seconds=NULL, "
                "status=?, updated_at=?, completed_at=CASE WHEN ?='cancelled' "
                "THEN ? ELSE completed_at END, last_error='' WHERE id=?",
                (status, now, status, completed_at, job.job_id))
            self._audit("routine_deleted", job.job_id, job.skill_id, status)
            self._condition.notify_all()
            return self.get_job(job.job_id)

    def set_away(self, away: bool) -> None:
        with self._condition:
            self._away = bool(away)
            if not away and self._current_cancel is not None:
                self._current_cancel.set()
            elif away and not self._is_paused():
                self._executor.reset_stop()
            self._condition.notify_all()

    def pause_all(self) -> bool:
        """Pause queued work; an already-running skill is allowed to finish."""
        with self._condition:
            if self._is_paused():
                return False
            now = self._clock()
            self._db.execute(
                "INSERT INTO autonomous_work_control(singleton, paused, changed_at) "
                "VALUES(1, 1, ?) ON CONFLICT(singleton) DO UPDATE SET "
                "paused=1, changed_at=excluded.changed_at", (now,))
            self._audit("paused_all", self._current_job_id or 0, "", "paused")
            self._condition.notify_all()
            return True

    def resume_all(self) -> bool:
        """Resume queued work; presence and the autonomous-work setting still gate it."""
        with self._condition:
            if not self._is_paused():
                return False
            now = self._clock()
            self._db.execute(
                "INSERT INTO autonomous_work_control(singleton, paused, changed_at) "
                "VALUES(1, 0, ?) ON CONFLICT(singleton) DO UPDATE SET "
                "paused=0, changed_at=excluded.changed_at", (now,))
            self._executor.reset_stop()
            self._audit("resumed_all", self._current_job_id or 0, "", "queued")
            self._condition.notify_all()
            return True

    def is_paused(self) -> bool:
        return self._is_paused()

    def emergency_stop(self) -> None:
        now = self._clock()
        with self._condition:
            self._db.execute(
                "INSERT INTO autonomous_work_control(singleton, paused, changed_at) "
                "VALUES(1, 1, ?) ON CONFLICT(singleton) DO UPDATE SET "
                "paused=1, changed_at=excluded.changed_at", (now,))
            if self._current_cancel is not None:
                self._current_cancel.set()
                self._current_cancel_terminal = True
            self._executor.emergency_stop()
            self._audit("kill_switch", self._current_job_id or 0, "", "paused")
            self._condition.notify_all()

    def resume(self) -> bool:
        with self._condition:
            if not self._away:
                return False
            now = self._clock()
            self._db.execute(
                "INSERT INTO autonomous_work_control(singleton, paused, changed_at) "
                "VALUES(1, 0, ?) ON CONFLICT(singleton) DO UPDATE SET "
                "paused=0, changed_at=excluded.changed_at", (now,))
            self._executor.reset_stop()
            self._condition.notify_all()
            return True

    def shutdown(self, timeout: float = 5.0) -> None:
        with self._condition:
            self._shutdown = True
            if self._current_cancel is not None:
                self._current_cancel.set()
            self._condition.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout=max(0.1, timeout))
            if thread.is_alive():
                raise RuntimeError(
                    "La cola autónoma no se detuvo dentro del plazo.")

    def get_job(self, job_id: int) -> WorkJob:
        row = self._db.query_one(
            "SELECT * FROM autonomous_jobs WHERE id=?", (int(job_id),))
        if row is None:
            raise ValueError(f"No existe la tarea de trabajo {job_id}.")
        return WorkJob.from_row(row)

    def list_jobs(self, limit: int = 20) -> list[WorkJob]:
        bounded = max(1, min(int(limit), 100))
        rows = self._db.query(
            "SELECT * FROM autonomous_jobs ORDER BY "
            "CASE status WHEN 'running' THEN 0 WHEN 'queued' THEN 1 "
            "WHEN 'awaiting_approval' THEN 2 WHEN 'approval_pending' THEN 3 "
            "ELSE 4 END, priority DESC, created_at DESC LIMIT ?",
            (bounded,))
        return [WorkJob.from_row(row) for row in rows]

    def approval_inbox(self, limit: int = 20) -> list[WorkJob]:
        bounded = max(1, min(int(limit), 100))
        rows = self._db.query(
            "SELECT * FROM autonomous_jobs WHERE status='awaiting_approval' "
            "ORDER BY priority DESC, created_at LIMIT ?", (bounded,))
        return [WorkJob.from_row(row) for row in rows]

    def begin_approval(self, job_id: int) -> WorkJob:
        with self._condition:
            job = self.get_job(job_id)
            if job.status != "awaiting_approval":
                raise ValueError("Ese trabajo no está esperando aprobación.")
            self._db.execute(
                "UPDATE autonomous_jobs SET status='approval_pending', "
                "updated_at=?, last_error='' WHERE id=?",
                (self._clock(), job.job_id))
            self._audit("approval_requested", job.job_id, job.skill_id,
                        "approval_pending")
            return self.get_job(job.job_id)

    def finish_approval(self, job_id: int, status: str,
                        summary: str = "") -> None:
        mapped = {
            "completed": "completed",
            "awaiting_approval": "awaiting_approval",
            "declined": "cancelled",
            "cancelled": "cancelled",
            "rejected": "awaiting_approval",
            "expired": "awaiting_approval",
            "failed": "awaiting_approval",
            "denied": "awaiting_approval",
            "blocked": "awaiting_approval",
            "disabled": "awaiting_approval",
            "unverified": "awaiting_approval",
        }.get(status, "awaiting_approval")
        now = self._clock()
        safe_summary = _safe_text(summary)
        with self._condition:
            self._db.execute(
                "UPDATE autonomous_jobs SET status=?, updated_at=?, "
                "completed_at=?, last_error=?, result_summary=? WHERE id=? "
                "AND status='approval_pending'",
                (mapped, now, now if mapped == "completed" else None,
                 "" if mapped == "completed" else safe_summary,
                 safe_summary, int(job_id)))
            self._audit("approval_" + mapped, int(job_id), "", mapped)
            self._condition.notify_all()

    def cancel(self, job_id: int) -> WorkJob:
        now = self._clock()
        with self._condition:
            job = self.get_job(job_id)
            if job.status == "running":
                if self._current_job_id == job.job_id \
                        and self._current_cancel is not None:
                    self._current_cancel.set()
                    self._current_cancel_terminal = True
            elif job.status in (
                    "queued", "awaiting_approval", "approval_pending"):
                self._db.execute(
                    "UPDATE autonomous_jobs SET status='cancelled', "
                    "updated_at=?, completed_at=?, last_error='' WHERE id=?",
                    (now, now, job.job_id))
                if job.status == "approval_pending":
                    self._executor.cancel_pending()
                self._audit("cancelled", job.job_id, job.skill_id, "cancelled")
            else:
                raise ValueError("Ese trabajo ya terminó y no se puede cancelar.")
            self._condition.notify_all()
        return self.get_job(job.job_id)

    def status_summary(self) -> str:
        counts = self._db.query_one(
            "SELECT "
            "SUM(CASE WHEN status='queued' THEN 1 ELSE 0 END) AS queued, "
            "SUM(CASE WHEN status='running' THEN 1 ELSE 0 END) AS running, "
            "SUM(CASE WHEN status='awaiting_approval' THEN 1 ELSE 0 END) "
            "AS approvals, SUM(CASE WHEN status='paused' AND "
            "routine_name != '' THEN 1 ELSE 0 END) AS paused_routines "
            "FROM autonomous_jobs")
        if counts is None:
            return "La cola autónoma todavía no tiene tareas."
        paused = self._is_paused()
        paused_routines = int(counts["paused_routines"] or 0)
        paused_text = (f", {paused_routines} rutinas pausadas"
                       if paused_routines else "")
        return (f"Cola autónoma: {int(counts['queued'] or 0)} en espera, "
                f"{int(counts['running'] or 0)} en curso, "
                f"{int(counts['approvals'] or 0)} por aprobar"
                f"{paused_text}"
                f"{'; pausa de emergencia activa' if paused else ''}.")

    def completed_since(self, since: float, limit: int = 10) -> list[WorkJob]:
        rows = self._db.query(
            "SELECT * FROM autonomous_jobs WHERE completed_at >= ? "
            "AND status='completed' ORDER BY completed_at DESC LIMIT ?",
            (float(since), max(1, min(int(limit), 50))))
        return [WorkJob.from_row(row) for row in rows]

    def build_return_report(self, since: float) -> WorkReturnReport:
        """Summarize persisted queue outcomes since the last away transition."""
        start = float(since)
        if not math.isfinite(start):
            raise ValueError("La fecha de inicio del informe no es válida.")

        run_counts = self._db.query(
            "SELECT status, COUNT(*) AS count FROM autonomous_job_runs "
            "WHERE started_at >= ? GROUP BY status", (start,))
        counts_by_status = {
            str(row["status"]): int(row["count"]) for row in run_counts}
        runs = self._db.query(
            "SELECT r.job_id, r.started_at, r.status, j.skill_id "
            "FROM autonomous_job_runs r JOIN autonomous_jobs j "
            "ON j.id=r.job_id WHERE r.started_at >= ? "
            "ORDER BY r.started_at DESC, r.id DESC LIMIT 100", (start,))
        completed = [row for row in runs if row["status"] == "completed"]
        failed = [row for row in runs if row["status"] in (
            "failed", "blocked", "cancelled")]
        completed_count = counts_by_status.get("completed", 0)
        failed_count = sum(counts_by_status.get(status, 0)
                           for status in ("failed", "blocked", "cancelled"))

        pending = self._db.query(
            "SELECT id AS job_id, skill_id, status, arguments_json "
            "FROM autonomous_jobs "
            "WHERE status IN ('queued', 'awaiting_approval', "
            "'approval_pending', 'running') ORDER BY priority DESC, id")
        approvals = [row for row in pending
                     if row["status"] in ("awaiting_approval",
                                          "approval_pending")]
        queued = [row for row in pending if row["status"] == "queued"]
        running = [row for row in pending if row["status"] == "running"]

        sections = [
            ("Completadas", completed_count, completed),
            ("Fallidas o detenidas", failed_count, failed),
            ("Esperan aprobación", len(approvals), approvals),
            ("Siguen en cola", len(queued), queued),
            ("En curso al volver", len(running), running),
        ]
        detail_lines = ["Informe de trabajo durante tu ausencia:"]
        for label, count, rows in sections:
            if not count:
                continue
            unit = "ejecución" if label in (
                "Completadas", "Fallidas o detenidas") else "trabajo"
            if count != 1:
                unit = ("ejecuciones" if label in (
                    "Completadas", "Fallidas o detenidas") else "trabajos")
            detail_lines.append(f"- {label}: {count} {unit}.")

        detail_count = 0
        for label, _count, rows in sections:
            if not rows:
                continue
            seen: set[int] = set()
            for row in rows:
                job_id = int(row["job_id"])
                if job_id in seen:
                    continue
                seen.add(job_id)
                detail_lines.append(
                    f"  {label}: #{job_id} ({str(row['skill_id'])[:64]}).")
                detail_count += 1
                if detail_count >= 20:
                    break
            if detail_count >= 20:
                break

        if detail_count >= 20:
            detail_lines.append(
                "- Se muestran hasta 20 trabajos; la cola conserva el detalle.")

        if len(detail_lines) == 1:
            detail_lines.append(
                "- No se registraron ejecuciones ni trabajos pendientes.")
        detail_lines.append(
            "El detalle se basa en los estados y ejecuciones guardados en SQLite.")
        detail = "\n".join(detail_lines)
        completed_label = (
            "tarea completada" if completed_count == 1
            else "tareas completadas")
        failed_label = (
            "tarea fallida o detenida" if failed_count == 1
            else "tareas fallidas o detenidas")
        approval_label = (
            "tarea por aprobar" if len(approvals) == 1
            else "tareas por aprobar")
        pending_count = len(queued) + len(running)
        pending_label = (
            "tarea pendiente o en curso" if pending_count == 1
            else "tareas pendientes o en curso")
        continuity, continuity_spoken = self._continuity_text(pending)
        if continuity:
            detail += "\nContinuidad: " + continuity
        spoken = (
            f"Resumen: {completed_count} {completed_label}, "
            f"{failed_count} {failed_label}, {len(approvals)} "
            f"{approval_label} y {pending_count} {pending_label}.")
        return WorkReturnReport(
            detail=detail, spoken=spoken, continuity=continuity,
            continuity_spoken=continuity_spoken)

    def _continuity_text(self, pending: list[Any]) -> tuple[str, str]:
        if not pending:
            return "", ""
        status_order = {
            "running": 0,
            "queued": 1,
            "awaiting_approval": 2,
            "approval_pending": 3,
        }
        row = min(
            pending,
            key=lambda item: (
                status_order.get(str(item["status"]), 4),
                -int(item["job_id"])))
        job_id = int(row["job_id"])
        skill_id = str(row["skill_id"])[:64]
        try:
            label = self._executor.registry.get(skill_id).name
        except (KeyError, ValueError):
            label = skill_id
        arguments = json.loads(row["arguments_json"])
        topic = next((arguments.get(key) for key in
                      ("question", "query", "topic", "title", "task")
                      if isinstance(arguments.get(key), str)
                      and arguments.get(key).strip()), "")
        topic = re.sub(r"\s+", " ", _safe_text(topic, 120)).strip()
        if topic:
            topic = f" sobre «{topic}»"
        status = str(row["status"])
        if status in ("awaiting_approval", "approval_pending"):
            state_text = "espera tu aprobación escrita"
        elif status == "running":
            state_text = "figuraba en curso"
        else:
            state_text = "sigue en la cola"
        detail = (f"El trabajo #{job_id} de {label}{topic} {state_text}. "
                  "No lo reanudé automáticamente.")
        spoken = (f"Quedó pendiente una tarea de {label}; "
                  "no la reanudé.")
        return detail, spoken

    def _recover_interrupted(self) -> None:
        now = self._clock()
        with self._condition:
            running = self._db.query(
                "SELECT id, skill_id, risk_level FROM autonomous_jobs "
                "WHERE status IN ('running', 'approval_pending')")
            for row in running:
                state = "queued" if int(row["risk_level"]) == 0 \
                    else "awaiting_approval"
                reason = "interrumpida al cerrar Aura; requiere revisión"
                self._db.execute(
                    "UPDATE autonomous_jobs SET status=?, updated_at=?, "
                    "next_run_at=?, last_error=? WHERE id=?",
                    (state, now, now, reason, int(row["id"])))
                self._audit("recovered", int(row["id"]),
                            str(row["skill_id"]), state)
            self._db.execute(
                "INSERT OR IGNORE INTO autonomous_work_control"
                "(singleton, paused, changed_at) VALUES(1, 0, ?)", (now,))

    def _budget_for(self, skill_id: str, timeout_seconds: float) -> dict[str, Any]:
        config = {}
        if self._settings is not None:
            config = self._settings.get("autonomous_work") or {}
        max_seconds = min(
            70.0 if skill_id == "deep_research" else 60.0,
            float(timeout_seconds))
        configured = config.get("max_task_seconds", max_seconds)
        if (isinstance(configured, (int, float))
                and not isinstance(configured, bool)
                and math.isfinite(float(configured))):
            max_seconds = min(max_seconds, max(1.0, float(configured)))
        if skill_id == "deep_research":
            return {
                "max_llm_calls": self._bounded_setting(
                    config.get("max_llm_calls"), 8, 8),
                "max_tokens": self._bounded_setting(
                    config.get("max_tokens"), 14000, 14000),
                "max_seconds": max_seconds,
                "per_call_tokens": 700,
            }
        return {
            "max_llm_calls": 0,
            "max_tokens": 0,
            "max_seconds": max_seconds,
            "max_skill_calls": 1,
        }

    def _run(self) -> None:
        while True:
            with self._condition:
                if self._shutdown:
                    return
                delay = self._wait_before_next_job()
                if delay is None:
                    self._condition.wait()
                    continue
                if delay > 0:
                    self._condition.wait(timeout=delay)
                    continue
                row = self._next_job()
                if row is None:
                    self._condition.wait()
                    continue
                job_id = int(row["id"])
                cancel = threading.Event()
                now = self._clock()
                self._db.execute(
                    "UPDATE autonomous_jobs SET status='running', "
                    "attempts=attempts+1, run_count=run_count+1, "
                    "updated_at=?, started_at=? WHERE id=? AND status='queued'",
                    (now, now, job_id))
                run_id = self._db.execute(
                    "INSERT INTO autonomous_job_runs "
                    "(job_id, started_at, status) VALUES (?, ?, 'running')",
                    (job_id, now))
                self._current_job_id = job_id
                self._current_cancel = cancel
                self._current_cancel_terminal = False
                self._audit("started", job_id, str(row["skill_id"]), "running")
            self._execute_job(row, run_id, cancel)

    def _execute_job(self, row, run_id: int,
                     cancel: threading.Event) -> None:
        job_id = int(row["id"])
        skill_id = str(row["skill_id"])
        result_status = "failed"
        error_code = ""
        summary = ""
        awake = False
        try:
            manifest = self._executor.registry.get(skill_id)
            risk = int(manifest.risk_level)
            if (risk >= 2 or manifest.confirmation_required
                    or manifest.confirmation_locked
                    or skill_id not in SAFE_AUTONOMOUS_SKILLS):
                result_status = "awaiting_approval"
                summary = "Esta skill requiere revisión y confirmación escrita."
                return
            if cancel.is_set():
                result_status = "cancelled"
                return
            budget = json.loads(row["budget_json"])
            deadline = self._monotonic() + float(budget["max_seconds"])
            base_context = self._context_provider()
            context_data = dict(base_context)
            context_data["autonomous_budget"] = dict(budget)
            keep_awake = self._keep_awake_enabled()
            if keep_awake:
                awake = bool(self._awake_ac())
                if not awake:
                    log.info("keep-awake skipped; AC power unavailable")
            outcome = self._executor.request(
                skill_id, json.loads(row["arguments_json"]),
                context_data=context_data,
                request_text=f"trabajo autónomo #{job_id}",
                _plan_deadline=deadline,
                cancel_event=cancel,
            )
            result_status = outcome.status
            summary = outcome.result.summary if outcome.result else outcome.summary
            error_code = (outcome.result.error or ""
                          if outcome.result is not None else outcome.status)
        except skill_registry.SkillValidationError as exc:
            log.warning("queued skill became invalid: job=%s skill=%s",
                        job_id, skill_id, exc_info=True)
            result_status = "blocked"
            summary = str(exc)
            error_code = "invalid_skill"
        except Exception as exc:
            log.exception("autonomous job failed: id=%s skill=%s",
                          job_id, skill_id)
            result_status = "failed"
            summary = "La tarea falló; el detalle está en el log local."
            error_code = type(exc).__name__
        finally:
            if awake:
                self._awake_release()
            with self._condition:
                self._finish_job(
                    job_id, run_id, result_status,
                    _safe_text(summary), _safe_text(error_code),
                    cancel.is_set(), self._current_cancel_terminal)
                self._current_job_id = None
                self._current_cancel = None
                self._current_cancel_terminal = False
                self._condition.notify_all()

    def _finish_job(self, job_id: int, run_id: int, result: str,
                    summary: str, error_code: str,
                    cancelled: bool, cancel_terminal: bool = False) -> None:
        now = self._clock()
        job = self.get_job(job_id)
        status = result
        next_run = now
        attempts = job.attempts
        last_error = ""
        completed_at: float | None = None
        if result == "completed":
            if job.repeat_seconds:
                status = "queued"
                next_run = now + job.repeat_seconds
                attempts = 0
                completed_at = now
            else:
                status = "completed"
                completed_at = now
        elif result in ("unverified", "awaiting_approval",
                        "confirmation_required"):
            status = "awaiting_approval"
            last_error = summary or "requiere revisión escrita"
        elif result == "cancelled":
            if cancel_terminal:
                status = "cancelled"
                completed_at = now
            else:
                status = ("queued" if job.risk_level == 0
                          else "awaiting_approval")
                last_error = ("interrumpida; revisar antes de reanudar"
                              if job.risk_level else "")
        elif result in ("denied", "disabled", "blocked", "expired"):
            status = "blocked"
            last_error = summary
        elif result in ("failed", "timeout") and attempts < _MAX_ATTEMPTS:
            status = "queued"
            delay = 3600 if "rate_limit" in error_code.casefold() \
                or "429" in error_code else min(300, 60 * (2 ** (attempts - 1)))
            next_run = now + delay
            last_error = summary or error_code or "falló; reintento acotado"
        else:
            status = "failed"
            completed_at = now
            last_error = summary or error_code or "falló tras intentos acotados"
        if (cancelled and not cancel_terminal and job.risk_level > 0
                and result == "cancelled"):
            status = "awaiting_approval"
        self._db.execute(
            "UPDATE autonomous_job_runs SET completed_at=?, status=?, "
            "error_code=? WHERE id=?",
            (now, status, error_code[:80], run_id))
        self._db.execute(
            "UPDATE autonomous_jobs SET status=?, next_run_at=?, attempts=?, "
            "updated_at=?, completed_at=?, last_error=?, result_summary=? "
            "WHERE id=?",
            (status, next_run, attempts, now, completed_at, last_error,
             summary, job_id))
        self._audit("finished", job_id, job.skill_id, status)

    def _next_job(self):
        return self._db.query_one(
            "SELECT * FROM autonomous_jobs WHERE status='queued' "
            "AND next_run_at <= ? ORDER BY priority DESC, created_at, id "
            "LIMIT 1", (self._clock(),))

    def _wait_before_next_job(self) -> float | None:
        if (not self._away or self._is_paused() or self._shutdown
                or not self._enabled()):
            return None
        row = self._db.query_one(
            "SELECT MIN(next_run_at) AS due FROM autonomous_jobs "
            "WHERE status='queued'")
        if row is None or row["due"] is None:
            return None
        now = self._clock()
        delay = max(0.0, float(row["due"]) - now)
        delay = max(delay, self._budget_delay(now))
        return delay

    def _budget_delay(self, now: float) -> float:
        config = {}
        if self._settings is not None:
            config = self._settings.get("autonomous_work") or {}
        hourly = self._bounded_setting(
            config.get("max_hourly_runs"), _HARD_HOURLY_CAP,
            _HARD_HOURLY_CAP)
        daily = self._bounded_setting(
            config.get("max_daily_runs"), _HARD_DAILY_CAP,
            _HARD_DAILY_CAP)
        delay = 0.0
        for seconds, cap in ((3600.0, hourly), (86400.0, daily)):
            rows = self._db.query(
                "SELECT started_at FROM autonomous_job_runs "
                "WHERE started_at > ? ORDER BY started_at DESC LIMIT ?",
                (now - seconds, cap))
            if len(rows) >= cap:
                delay = max(delay, float(rows[-1]["started_at"]) + seconds - now)
        return max(0.0, delay)

    def _is_paused(self) -> bool:
        row = self._db.query_one(
            "SELECT paused FROM autonomous_work_control WHERE singleton=1")
        return bool(row and row["paused"])

    @staticmethod
    def _validate_routine_name(name: str) -> str:
        if not isinstance(name, str):
            raise ValueError("El nombre de la rutina debe ser texto.")
        clean = " ".join(name.split())
        if (not 1 <= len(clean) <= 60
                or any(ord(character) < 32 for character in clean)
                or _contains_secret(clean)):
            raise ValueError(
                "El nombre debe tener entre 1 y 60 caracteres y no incluir "
                "credenciales.")
        return clean

    def _ensure_routine_name_available(self, name: str) -> None:
        rows = self._db.query(
            "SELECT routine_name, status FROM autonomous_jobs "
            "WHERE routine_name != ''")
        active = [row for row in rows if row["status"] in (
            "queued", "running", "paused", "awaiting_approval",
            "approval_pending")]
        if len(active) >= _MAX_ROUTINES:
            raise ValueError("Ya hay 20 rutinas activas o pausadas.")
        if any(str(row["routine_name"]).casefold() == name.casefold()
               for row in rows):
            raise ValueError(
                "Ya existe una rutina guardada con ese nombre; "
                "elimínala antes de reutilizarlo.")

    def _keep_awake_enabled(self) -> bool:
        if self._settings is None:
            return False
        config = self._settings.get("autonomous_work") or {}
        return config.get("keep_awake") is True

    def _enabled(self) -> bool:
        if self._settings is None:
            return True
        config = self._settings.get("autonomous_work") or {}
        return config.get("enabled", True) is not False

    @staticmethod
    def _bounded_setting(value: Any, ceiling: int, default: int) -> int:
        if type(value) is not int:
            value = default
        return max(1, min(ceiling, value))

    def _audit(self, action: str, job_id: int, skill_id: str,
               status: str) -> None:
        detail = json.dumps({
            "job_id": int(job_id), "skill_id": skill_id[:64],
            "status": status[:40],
        }, ensure_ascii=False, sort_keys=True)
        if self._audit_callback is not None:
            try:
                self._audit_callback("autonomous_work_" + action, detail)
                return
            except Exception:
                log.exception("autonomous work audit callback failed")
        try:
            self._db.audit("autonomous_work_" + action, detail)
        except Exception:
            log.exception("autonomous work audit write failed")
