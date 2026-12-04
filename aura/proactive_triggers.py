"""Small, explicit proactive triggers (Part B).

Every trigger is a plugin with a manifest, can only read data the app already
owns, and is evaluated from the single scheduled tick (never from a loop).
The module is imported lazily by :mod:`aura.proactive`, so an idle app never
pays for it.

Allowed sources only:
    reminders      local tasks synced from TickTick/Notion (no network)
    background     results the app explicitly reports (research/sync/plan)
    integration    completion signals with real evidence reported by the app
    gmail_vip      optional read-only metadata poll with VIP rules
    briefing       scheduled daily summary from structured data
    return_away    idle-duration based greeting (GetLastInputInfo only)
    wellness       optional timer-based nudges with strict limits

Forbidden by construction: screen pixels, window titles, keystrokes,
microphone audio, browsing history. No trigger can declare those as inputs.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Callable, Iterable

from aura import sanitize

log = logging.getLogger("aura.proactive.triggers")

PRIORITIES = ("urgent", "normal", "low")
PRIORITY_ORDER = {name: index for index, name in enumerate(PRIORITIES)}
SOON_MINUTES = 30
_DAY = re.compile(r"^\s*(\d{1,2}):(\d{2})\s*$")


@dataclass(frozen=True)
class TriggerManifest:
    name: str
    label_es: str
    priority: str
    cooldown_seconds: float
    enabled_by_default: bool
    reads: tuple[str, ...]
    description: str
    speak_by_default: bool = True

    def public_dict(self) -> dict[str, Any]:
        return {
            "name": self.name, "label": self.label_es,
            "priority": self.priority,
            "cooldown_seconds": self.cooldown_seconds,
            "enabled_by_default": self.enabled_by_default,
            "reads": list(self.reads),
            "description": self.description,
            "speak_by_default": self.speak_by_default,
        }


TRIGGERS: dict[str, TriggerManifest] = {
    "reminders": TriggerManifest(
        name="reminders", label_es="Recordatorios y fechas límite",
        priority="urgent", cooldown_seconds=1800.0, enabled_by_default=True,
        reads=("tasks",),
        description="Tareas locales/TickTick/Notion que vencen o están vencidas.",
    ),
    "background_results": TriggerManifest(
        name="background_results", label_es="Resultados de trabajos en segundo plano",
        priority="normal", cooldown_seconds=60.0, enabled_by_default=True,
        reads=("events",),
        description="Investigaciones o sincronizaciones que Aura misma terminó.",
    ),
    "integration_signals": TriggerManifest(
        name="integration_signals",
        label_es="Señales de integraciones (con evidencia)",
        priority="normal", cooldown_seconds=60.0, enabled_by_default=True,
        reads=("integrations",),
        description="Sólo con evidencia real: fallos repetidos o confirmaciones.",
    ),
    "screen_context": TriggerManifest(
        name="screen_context", label_es="Comentarios de pantalla autorizados",
        priority="low", cooldown_seconds=60.0, enabled_by_default=True,
        reads=("screen_watch",),
        description="Comentarios breves solo durante el vigía autorizado.",
    ),
    "gmail_vip": TriggerManifest(
        name="gmail_vip", label_es="Correos VIP (opcional)",
        priority="normal", cooldown_seconds=600.0, enabled_by_default=False,
        reads=("gmail_metadata",),
        description="Sólo remitente y asunto de reglas VIP; nunca el cuerpo.",
    ),
    "daily_briefing": TriggerManifest(
        name="daily_briefing", label_es="Resumen diario",
        priority="normal", cooldown_seconds=3600.0, enabled_by_default=True,
        reads=("tasks", "calendar", "gmail_metadata", "weather_optional"),
        description="Tareas de hoy, conteos de Gmail/Calendar y clima si hay proveedor.",
    ),
    "return_away": TriggerManifest(
        name="return_away", label_es="Saludo al volver",
        priority="low", cooldown_seconds=900.0, enabled_by_default=True,
        reads=("idle_seconds",),
        description="Sólo la duración de inactividad; nunca la actividad.",
    ),
    "wellness": TriggerManifest(
        name="wellness", label_es="Pausas y enfoque (opcional)",
        priority="low", cooldown_seconds=3600.0, enabled_by_default=False,
        reads=("timers",),
        description="Avisos por tiempo desde el inicio o la última pausa.",
    ),
}


@dataclass
class Candidate:
    """One proactive message candidate produced by a trigger."""

    trigger: str
    key: str
    text: str
    priority: str = "normal"
    expires_in: float = 1800.0
    speak: bool = True
    offer: str | None = None
    action: dict[str, Any] | None = None
    dedupe_state: str = ""
    untrusted_text: bool = False
    sensitive: bool = False
    check_in: bool = False
    item: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.priority not in PRIORITIES:
            self.priority = "normal"
        self.text = " ".join((self.text or "").split())[:240]
        self.expires_in = max(30.0, float(self.expires_in))


@dataclass
class TriggerContext:
    now: float
    tasks: list[dict[str, Any]]
    presence_idle: float | None
    presence_fullscreen: bool
    user_name: str
    settings: dict[str, Any]


def _local(now: float) -> datetime:
    return datetime.fromtimestamp(now)


def parse_hhmm(value: str, default: tuple[int, int]) -> tuple[int, int]:
    match = _DAY.match(str(value or ""))
    if not match:
        return default
    hour, minute = int(match.group(1)), int(match.group(2))
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        return default
    return hour, minute


def _day_key(now: float) -> str:
    return _local(now).strftime("%Y-%m-%d")


def _greeting(hour: int) -> str:
    if hour < 12:
        return "Buenos días"
    if hour < 19:
        return "Buenas tardes"
    return "Buenas noches"


def _due_epoch(task: dict[str, Any]) -> float | None:
    raw = task.get("due_utc")
    if not raw:
        return None
    try:
        return datetime.fromisoformat(str(raw).replace("Z", "+00:00")).timestamp()
    except (TypeError, ValueError):
        return None


def _task_dicts(tasks: Iterable[Any]) -> list[dict[str, Any]]:
    """Accept plain dicts or aura.tasks.Task-like objects."""
    out: list[dict[str, Any]] = []
    for task in tasks or []:
        if isinstance(task, dict):
            item = dict(task)
        else:
            item = {
                "id": getattr(task, "id", None),
                "title": getattr(task, "title", ""),
                "due_utc": getattr(task, "due_utc", None),
                "has_time": getattr(task, "has_time", False),
                "status": getattr(task, "status", "pending"),
                "due_display": getattr(task, "due_display", "") or "",
            }
        if item.get("status", "pending") != "pending":
            continue
        if not item.get("title"):
            continue
        out.append(item)
    return out


class ReminderTrigger:
    manifest = TRIGGERS["reminders"]

    def candidates(self, ctx: TriggerContext) -> list[Candidate]:
        out: list[Candidate] = []
        soon_limit = ctx.now + SOON_MINUTES * 60
        for task in ctx.tasks:
            due = _due_epoch(task)
            if due is None:
                continue
            title = sanitize.safe_title(str(task.get("title") or ""))
            if not title:
                continue
            task_id = task.get("id")
            if due <= ctx.now:
                bucket = "overdue"
                when = str(task.get("due_display") or "").strip()
                if when:
                    text = f"Se te pasó «{title}»: venció {sanitize.safe_title(when)}."
                else:
                    text = f"Se te pasó «{title}»."
                priority = "urgent"
            elif due <= soon_limit:
                bucket = "soon"
                minutes = max(1, int(round((due - ctx.now) / 60)))
                text = f"En {minutes} minuto{'s' if minutes != 1 else ''} te toca «{title}»."
                priority = "urgent" if minutes <= 10 else "normal"
            else:
                continue
            offer = "¿Lo muevo para mañana?" if task_id is not None else None
            out.append(Candidate(
                trigger=self.manifest.name,
                key=f"task:{task_id}:{bucket}:{int(due)}",
                text=text,
                priority=priority,
                expires_in=2 * 3600,
                offer=offer,
                action=({"type": "reschedule", "task_id": task_id,
                         "days": 1} if task_id is not None else None),
                dedupe_state=bucket,
                untrusted_text=True,
                item={"task_id": task_id, "title": title,
                      "due_display": task.get("due_display") or ""},
            ))
        return out


class BriefingTrigger:
    manifest = TRIGGERS["daily_briefing"]

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self._delivered_day = ""

    @property
    def time_hhmm(self) -> tuple[int, int]:
        return parse_hhmm(str(self.config.get("time") or "08:00"), (8, 0))

    def candidates(self, ctx: TriggerContext) -> list[Candidate]:
        hour, minute = self.time_hhmm
        local = _local(ctx.now)
        scheduled = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        if local < scheduled:
            return []
        day = _day_key(ctx.now)
        if self._delivered_day == day:
            return []
        today = [task for task in ctx.tasks if _is_today(task, ctx.now)]
        overdue = [task for task in ctx.tasks
                   if (_due_epoch(task) or 0) and (_due_epoch(task) or 0) < ctx.now
                   and not _is_today(task, ctx.now)]
        name = (ctx.user_name or "").strip()
        greeting = _greeting(local.hour) + (f", {sanitize.safe_title(name)}" if name else "")
        parts = [f"{greeting}."]
        if today:
            parts.append(f"Tienes {len(today)} tarea{'s' if len(today) != 1 else ''} para hoy.")
            first = sanitize.safe_title(str(today[0].get("title") or ""))
            if first:
                parts.append(f"La primera: «{first}».")
        else:
            parts.append("Hoy no tienes tareas pendientes en la lista.")
        if overdue:
            parts.append(f"Y {len(overdue)} vencida{'s' if len(overdue) != 1 else ''} de antes.")
        weather = ctx.settings.get("weather_summary")
        if isinstance(weather, str) and weather.strip():
            parts.append(sanitize.clean_external_text(weather, 90))
        personal_data = False
        google_provider = ctx.settings.get("google_briefing_provider")
        if callable(google_provider):
            try:
                google_summary = google_provider()
            except Exception:
                google_summary = None
            if isinstance(google_summary, str) and google_summary.strip():
                if google_summary == "__pending__":
                    return []
                parts.append(sanitize.clean_external_text(google_summary, 180))
                personal_data = True
        return [Candidate(
            trigger=self.manifest.name,
            key=f"briefing:{day}",
            text=" ".join(parts),
            priority="normal",
            expires_in=4 * 3600,
            dedupe_state=day,
            untrusted_text=True,
            item={"personal_data": personal_data},
        )]

    def mark_delivered(self, now: float) -> None:
        self._delivered_day = _day_key(now)


def _is_today(task: dict[str, Any], now: float) -> bool:
    due = _due_epoch(task)
    if due is None:
        return False
    return _local(due).date() == _local(now).date()


class AwayReturnTrigger:
    manifest = TRIGGERS["return_away"]

    def __init__(self) -> None:
        self._was_away = False
        self._away_at = 0.0

    def candidates(self, ctx: TriggerContext,
                   away_threshold: float) -> list[Candidate]:
        idle = ctx.presence_idle
        if idle is None:
            return []
        if idle >= away_threshold:
            if not self._was_away:
                # GetLastInputInfo gives the duration, so report the real time
                # away instead of counting from the first evaluation tick.
                self._away_at = ctx.now - max(0.0, float(idle))
            self._was_away = True
            return []
        if not self._was_away:
            return []
        self._was_away = False
        minutes = max(1, int((ctx.now - self._away_at) / 60))
        name = sanitize.safe_title((ctx.user_name or "").strip())
        hello = f"Buenas{', ' + name if name else ''}."
        return [Candidate(
            trigger=self.manifest.name,
            key=f"away:{_day_key(ctx.now)}:{int(self._away_at)}",
            text=f"{hello} Estuviste fuera como {minutes} minuto"
                 f"{'s' if minutes != 1 else ''}; sigo por aquí.",
            priority="low",
            expires_in=900,
            dedupe_state=str(minutes // 5),
        )]

    @property
    def was_away(self) -> bool:
        return self._was_away


class WellnessTrigger:
    manifest = TRIGGERS["wellness"]

    def __init__(self, config: dict[str, Any] | None = None) -> None:
        self.config = dict(config or {})
        self._last_at: float | None = None
        self._sent_day = ""
        self._sent_count = 0

    @property
    def interval_seconds(self) -> float:
        try:
            minutes = float(self.config.get("interval_minutes", 90))
        except (TypeError, ValueError):
            minutes = 90.0
        return max(30.0, minutes) * 60.0

    @property
    def max_per_day(self) -> int:
        try:
            value = int(self.config.get("max_per_day", 3))
        except (TypeError, ValueError):
            value = 3
        return max(1, min(6, value))

    def candidates(self, ctx: TriggerContext) -> list[Candidate]:
        idle = ctx.presence_idle
        if idle is None or idle >= 600:
            self._last_at = None
            return []
        if self._last_at is None:
            self._last_at = ctx.now
            return []
        day = _day_key(ctx.now)
        if self._sent_day != day:
            self._sent_day = day
            self._sent_count = 0
        if self._sent_count >= self.max_per_day:
            return []
        last = self._last_at if self._last_at is not None else ctx.now
        if ctx.now - last < self.interval_seconds:
            return []
        self._last_at = ctx.now
        self._sent_count += 1
        return [Candidate(
            trigger=self.manifest.name,
            key=f"wellness:{day}:{self._sent_count}",
            text="Veo que sigues con actividad. ¿Necesitas algo?",
            priority="low",
            expires_in=1800,
            dedupe_state=str(self._sent_count),
            check_in=True,
        )]


class GmailVipTrigger:
    """Optional read-only metadata check. Never reads bodies, never acts."""

    manifest = TRIGGERS["gmail_vip"]

    def __init__(self, config: dict[str, Any] | None = None,
                 provider: Callable[[], list[dict[str, Any]]] | None = None,
                 clock: Callable[[], float] = time.time) -> None:
        self.config = dict(config or {})
        self.provider = provider
        self._clock = clock
        self._last_check = 0.0
        self.last_error = ""

    @property
    def interval_seconds(self) -> float:
        try:
            minutes = float(self.config.get("interval_minutes", 15))
        except (TypeError, ValueError):
            minutes = 15.0
        return max(10.0, minutes) * 60.0

    @property
    def rules(self) -> list[str]:
        rules = self.config.get("vip_rules") or []
        if isinstance(rules, str):
            rules = [rules]
        return [str(rule).strip() for rule in rules if str(rule).strip()][:30]

    def candidates(self, ctx: TriggerContext) -> list[Candidate]:
        if not self.provider or not self.rules:
            return []
        if ctx.now - self._last_check < self.interval_seconds:
            return []
        self._last_check = ctx.now
        try:
            messages = self.provider() or []
        except Exception as exc:             # network/auth: stay quiet + honest
            self.last_error = f"{type(exc).__name__}"
            log.info("gmail vip check failed: %s", self.last_error)
            return []
        out: list[Candidate] = []
        lowered = [rule.casefold() for rule in self.rules]
        for message in messages[:20]:
            sender = sanitize.safe_title(str(message.get("sender") or ""))
            subject = sanitize.safe_title(str(message.get("subject") or ""))
            haystack = f"{sender} {subject}".casefold()
            if not sender and not subject:
                continue
            if not any(rule in haystack for rule in lowered):
                continue
            message_id = str(message.get("id") or f"{sender}:{subject}")[:80]
            text = f"Te llegó un correo de {sender}."
            if subject:
                text += f" Asunto: «{subject}»."
            out.append(Candidate(
                trigger=self.manifest.name,
                key=f"mail:{message_id}",
                text=text,
                priority="normal",
                expires_in=3600,
                dedupe_state=message_id,
                untrusted_text=True,
                sensitive=True,              # audit stores no subject/body
                speak=False,                 # notification by default
                item={"sender": sender, "subject": subject},
            ))
            if len(out) >= 3:
                break
        return out


def build_triggers(settings: dict[str, Any],
                   gmail_provider: Callable[[], list[dict[str, Any]]] | None = None
                   ) -> dict[str, Any]:
    """Instantiate the enabled plugins. Lazy-imported by the manager."""
    triggers_cfg = dict(settings.get("triggers") or {})
    return {
        "reminders": ReminderTrigger(),
        "daily_briefing": BriefingTrigger(triggers_cfg.get("daily_briefing")),
        "return_away": AwayReturnTrigger(),
        "wellness": WellnessTrigger(triggers_cfg.get("wellness")),
        "gmail_vip": GmailVipTrigger(triggers_cfg.get("gmail_vip"),
                                     provider=gmail_provider),
    }


def digest_candidates(items: list[Candidate]) -> Candidate | None:
    """Batch low-priority items into one short digest (never spoken one by one)."""
    usable = [item for item in items if item.text][:4]
    if not usable:
        return None
    if len(usable) == 1:
        return usable[0]
    parts = [f"{len(usable)} cosas menores:"]
    for item in usable:
        parts.append(f"· {sanitize.clean_external_text(item.text, 70)}")
    return Candidate(
        trigger="digest",
        key="digest:" + ":".join(item.key for item in usable),
        text=" ".join(parts),
        priority="low",
        speak=any(item.speak for item in usable),
        expires_in=min(item.expires_in for item in usable),
        dedupe_state="|".join(sorted(item.dedupe_state for item in usable)),
        item={"digest": [item.key for item in usable],
              "triggers": sorted({item.trigger for item in usable}),
              "children": {item.key: item.dedupe_state for item in usable}},
    )


def next_briefing_seconds(config: dict[str, Any], now: float,
                          delivered_day: str) -> float | None:
    hour, minute = parse_hhmm(str(config.get("time") or "08:00"), (8, 0))
    local = _local(now)
    scheduled = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if local >= scheduled:
        if delivered_day != _day_key(now):
            return 0.0
        scheduled = scheduled + timedelta(days=1)
    return max(0.0, (scheduled - local).total_seconds())
