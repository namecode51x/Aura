"""Local, read-only work-block proposals from pending tasks and calendar data."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time, timedelta
from math import inf
from typing import Any

from aura.dates_es import get_zone
from aura.sanitize import clean_external_text

WORK_START = "09:00"
WORK_END = "17:00"
FOCUS_MINUTES = 50
BREAK_MINUTES = 10
MAX_TASKS = 8
MAX_UNSCHEDULED_TITLES = 5


@dataclass(frozen=True)
class PlannedBlock:
    kind: str
    title: str
    start: datetime
    end: datetime
    all_day: bool = False
    ongoing: bool = False
    overdue: bool = False


@dataclass(frozen=True)
class DayPlan:
    target_date: date
    window_start: datetime
    window_end: datetime
    blocks: tuple[PlannedBlock, ...]
    task_count: int
    scheduled_task_count: int
    unscheduled_titles: tuple[str, ...]
    omitted_task_count: int
    is_next_day: bool


def target_date(now: datetime | None = None,
                timezone_name: str = "America/Santiago",
                *, work_end: str = WORK_END) -> date:
    zone = get_zone(timezone_name)
    local_now = _local_now(now, zone)
    end_time = _parse_clock(work_end)
    if (local_now.hour, local_now.minute) >= (end_time.hour, end_time.minute):
        return local_now.date() + timedelta(days=1)
    return local_now.date()


def build_plan(tasks: list[Any], events: list[dict[str, Any]], *,
               now: datetime | None = None,
               timezone_name: str = "America/Santiago",
               work_start: str = WORK_START, work_end: str = WORK_END,
               focus_minutes: int = FOCUS_MINUTES,
               break_minutes: int = BREAK_MINUTES,
               max_tasks: int = MAX_TASKS) -> DayPlan:
    zone = get_zone(timezone_name)
    local_now = _local_now(now, zone)
    start_clock = _parse_clock(work_start)
    end_clock = _parse_clock(work_end)
    if end_clock <= start_clock:
        raise ValueError("El fin de jornada debe ser posterior al inicio.")
    if type(focus_minutes) is not int or not 10 <= focus_minutes <= 180:
        raise ValueError("Un bloque de enfoque debe durar entre 10 y 180 minutos.")
    if type(break_minutes) is not int or not 0 <= break_minutes <= 60:
        raise ValueError("Una pausa debe durar entre 0 y 60 minutos.")
    if type(max_tasks) is not int or not 1 <= max_tasks <= 50:
        raise ValueError("El límite de tareas debe estar entre 1 y 50.")

    next_day = ((local_now.hour, local_now.minute)
                >= (end_clock.hour, end_clock.minute))
    plan_date = local_now.date() + timedelta(days=1) if next_day \
        else local_now.date()
    window_start = datetime.combine(plan_date, start_clock, tzinfo=zone)
    window_end = datetime.combine(plan_date, end_clock, tzinfo=zone)
    cursor = window_start if next_day else max(local_now, window_start)

    blocks: list[PlannedBlock] = []
    busy: list[tuple[datetime, datetime]] = []
    for event in events:
        parsed = _calendar_block(
            event, plan_date, window_start, window_end, cursor, zone)
        if parsed is None:
            continue
        block, interval = parsed
        blocks.append(block)
        busy.append(interval)
    busy = _merge_intervals(busy)

    ranked = []
    for index, task in enumerate(tasks):
        title = clean_external_text(str(_field(task, "title", "")), 140)
        if not title:
            continue
        due = _task_due(task, zone)
        due_date = due.date() if due else None
        if due is None:
            due_bucket = 4
        elif due_date < plan_date:
            due_bucket = 0
        elif due_date == plan_date:
            due_bucket = 1
        elif due_date <= plan_date + timedelta(days=7):
            due_bucket = 2
        else:
            due_bucket = 3
        try:
            priority = int(_field(task, "priority", 0) or 0)
        except (TypeError, ValueError):
            priority = 0
        created_at = _field(task, "created_at", 0) or 0
        ranked.append((
            (due_bucket, due.timestamp() if due else inf, -priority,
             float(created_at) if isinstance(created_at, (int, float)) else 0,
             index),
            task, title, due))
    ranked.sort(key=lambda item: item[0])

    scheduled = 0
    unscheduled: list[str] = []
    for position, (_rank, task, title, due) in enumerate(ranked[:max_tasks]):
        has_time = bool(_field(task, "has_time", False))
        overdue = bool(due and (
            due.date() < plan_date
            or (has_time and plan_date == local_now.date()
                and due <= local_now)))
        deadline = None
        if due and due.date() == plan_date:
            deadline = (due if has_time else window_end)
            if deadline <= cursor:
                deadline = None
        slot = _find_slot(
            cursor, timedelta(minutes=focus_minutes), busy, window_end,
            deadline=deadline)
        if slot is None:
            unscheduled.append(title)
            continue
        start, end = slot
        blocks.append(PlannedBlock(
            "task", title, start, end, overdue=overdue))
        scheduled += 1
        cursor = end

        if break_minutes and position < min(len(ranked), max_tasks) - 1:
            pause = _find_slot(
                cursor, timedelta(minutes=break_minutes), busy, window_end)
            if pause is not None:
                pause_start, pause_end = pause
                blocks.append(PlannedBlock(
                    "break", "Pausa", pause_start, pause_end))
                cursor = pause_end

    for _rank, _task, title, _due in ranked[max_tasks:]:
        unscheduled.append(title)
    shown_unscheduled = tuple(unscheduled[:MAX_UNSCHEDULED_TITLES])
    return DayPlan(
        plan_date, window_start, window_end,
        tuple(sorted(blocks, key=lambda block: (block.start, block.end))),
        len(ranked), scheduled, shown_unscheduled,
        max(0, len(unscheduled) - len(shown_unscheduled)), next_day)


def format_plan(plan: DayPlan, *, calendar_note: str = "") -> str:
    day_label = "mañana" if plan.is_next_day else "hoy"
    lines = [
        f"Propuesta local para {day_label} ({plan.target_date:%d/%m/%Y}).",
        f"Ventana asumida: {plan.window_start:%H:%M}–"
        f"{plan.window_end:%H:%M}; bloques de {FOCUS_MINUTES} min y pausas "
        f"de {BREAK_MINUTES} min.",
        "No cambié tareas ni escribí en Calendar.",
    ]
    if plan.blocks:
        lines.append("Horario sugerido:")
        for block in plan.blocks:
            if block.all_day:
                when = "Todo el día"
            else:
                when = f"{block.start:%H:%M}–{block.end:%H:%M}"
            if block.kind == "event":
                label = "Evento"
                if block.ongoing:
                    label = "Evento en curso"
            elif block.kind == "break":
                label = "Pausa"
            else:
                label = "Enfoque"
                if block.overdue:
                    label += " · vencida"
            lines.append(f"- {when} · {label}: {block.title}")
    elif plan.task_count:
        lines.append(
            "No quedan bloques disponibles en esta ventana para asignar tareas.")
    else:
        lines.append("No hay tareas pendientes para asignar.")

    if plan.unscheduled_titles:
        lines.append(
            "Sin bloque asignado por falta de tiempo: "
            + "; ".join(plan.unscheduled_titles) + ".")
    if plan.omitted_task_count:
        lines.append(
            f"Hay {plan.omitted_task_count} tarea(s) pendiente(s) adicional(es) "
            "que no mostré en este plan.")
    if calendar_note:
        lines.append(calendar_note)
    return "\n".join(lines)


def spoken_summary(plan: DayPlan, *, calendar_warning: bool = False) -> str:
    tasks = plan.scheduled_task_count
    task_label = "bloque de trabajo" if tasks == 1 else "bloques de trabajo"
    event_count = sum(block.kind == "event" for block in plan.blocks)
    event_label = "evento" if event_count == 1 else "eventos"
    if plan.task_count == 0:
        result = (f"Hay {event_count} {event_label} y no tienes tareas "
                  "pendientes." if event_count else
                  "No encontré tareas pendientes ni eventos.")
    elif tasks == 0:
        pending_label = ("tarea pendiente" if plan.task_count == 1
                         else "tareas pendientes")
        result = (
            f"Hay {plan.task_count} {pending_label}, pero no encontré "
            "bloques libres para asignarlas.")
    else:
        result = (
            f"Te propongo {tasks} {task_label} y {event_count} "
            f"{event_label}.")
    result += " No modifiqué tus tareas ni tu calendario."
    if plan.unscheduled_titles:
        result += " Dejé tareas pendientes fuera por falta de tiempo."
    if calendar_warning:
        result += " No pude leer Calendar; el plan usa tus tareas locales."
    return result


def _calendar_block(event: dict[str, Any], plan_date: date,
                    window_start: datetime, window_end: datetime,
                    cursor: datetime, zone) -> tuple[
                        PlannedBlock, tuple[datetime, datetime]] | None:
    raw_start = str(event.get("start") or "")
    raw_end = str(event.get("end") or "")
    title = clean_external_text(
        str(event.get("title") or "Evento sin título"), 140)
    try:
        if "T" not in raw_start:
            event_start_date = date.fromisoformat(raw_start[:10])
            event_end_date = (date.fromisoformat(raw_end[:10])
                              if raw_end else event_start_date + timedelta(days=1))
            if not event_start_date <= plan_date < event_end_date:
                return None
            start, end = window_start, window_end
            return (PlannedBlock(
                "event", title or "Evento sin título", start, end,
                all_day=True),
                (max(start, cursor), end))
        start = _parse_datetime(raw_start, zone)
        end = _parse_datetime(raw_end, zone)
    except (TypeError, ValueError, OverflowError):
        return None
    if end <= start or end <= cursor or start >= window_end:
        return None
    clipped_start = max(start, cursor, window_start)
    clipped_end = min(end, window_end)
    if clipped_end <= clipped_start:
        return None
    return (
        PlannedBlock(
            "event", title or "Evento sin título",
            clipped_start, clipped_end, ongoing=start < cursor),
        (clipped_start, clipped_end))


def _merge_intervals(intervals: list[tuple[datetime, datetime]]
                     ) -> list[tuple[datetime, datetime]]:
    merged: list[tuple[datetime, datetime]] = []
    for start, end in sorted(intervals):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _find_slot(cursor: datetime, duration: timedelta,
               busy: list[tuple[datetime, datetime]], window_end: datetime,
               *, deadline: datetime | None = None
               ) -> tuple[datetime, datetime] | None:
    candidate = cursor
    for start, end in busy:
        if end <= candidate:
            continue
        if candidate + duration <= start:
            break
        if start < candidate + duration and end > candidate:
            candidate = end
    finish = candidate + duration
    if finish > window_end or (deadline is not None and finish > deadline):
        return None
    return candidate, finish


def _task_due(task: Any, zone) -> datetime | None:
    raw = _field(task, "due_utc", None)
    if not raw:
        return None
    try:
        return _parse_datetime(str(raw).replace("Z", "+00:00"), zone)
    except (TypeError, ValueError, OverflowError):
        return None


def _parse_datetime(value: str, zone) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=zone)
    return parsed.astimezone(zone)


def _parse_clock(value: str) -> time:
    try:
        parsed = time.fromisoformat(value)
    except (TypeError, ValueError) as exc:
        raise ValueError("La hora debe tener formato HH:MM.") from exc
    if parsed.second or parsed.microsecond or parsed.tzinfo:
        raise ValueError("La hora debe tener formato HH:MM.")
    return parsed


def _local_now(now: datetime | None, zone) -> datetime:
    current = now or datetime.now(zone)
    if current.tzinfo is None:
        return current.replace(tzinfo=zone)
    return current.astimezone(zone)


def _field(value: Any, name: str, default: Any = None) -> Any:
    if isinstance(value, dict):
        return value.get(name, default)
    return getattr(value, name, default)
