"""Datos de la ventana «Tareas de hoy» (HUD) y el guion que Aura dice en voz alta.

Módulo puro: sin red, sin Qt, sin Electron. El controlador le pasa las tareas
REALES leídas de TickTick y recibe (a) el payload JSON con el que Electron
dibuja la ventana y (b) el texto hablado, que solo se usa si el usuario no
pidió silencio («no las leas»).

Solo se muestran campos que TickTick devolvió de verdad (título, notas,
fecha y hora). Nada de prioridades, listas ni estados inventados.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone as dt_timezone
from typing import Any, Iterable

# día pedido -> desplazamientos (en días desde hoy) que entran en la ventana
HUD_DAYS: dict[str, tuple[int, ...]] = {
    "today": (0,),
    "tomorrow": (1,),
    "day_after_tomorrow": (2,),
    "today_tomorrow": (0, 1),
}
LABELS = {
    "today": "HOY",
    "tomorrow": "MAÑANA",
    "day_after_tomorrow": "PASADO MAÑANA",
    "today_tomorrow": "HOY Y MAÑANA",
}
SPOKEN_DAY = {
    "today": "hoy",
    "tomorrow": "mañana",
    "day_after_tomorrow": "pasado mañana",
    "today_tomorrow": "hoy y mañana",
}
READ_MODES = ("read", "silent")

MAX_TASKS = 60          # tope de filas que viajan a la ventana
MAX_SPOKEN = 8          # tareas que Aura lee en voz alta antes de «y N más»
MAX_TITLE = 200
MAX_NOTES = 240

_WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado",
             "domingo")
_MONTHS = ("enero", "febrero", "marzo", "abril", "mayo", "junio", "julio",
           "agosto", "septiembre", "octubre", "noviembre", "diciembre")


def _clean(text: Any, limit: int) -> str:
    return " ".join(str(text or "").split())[:limit]


def _parse_due(value: Any) -> datetime | None:
    """ISO de TickTick -> datetime con zona (UTC si venía sin zona)."""
    if not value:
        return None
    try:
        due = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    if due.tzinfo is None:
        due = due.replace(tzinfo=dt_timezone.utc)
    return due


def date_label(day: date) -> str:
    """«jueves, 17 de diciembre» (sin depender del locale del sistema)."""
    return f"{_WEEKDAYS[day.weekday()]}, {day.day} de {_MONTHS[day.month - 1]}"


def build_payload(tasks: Iterable[Any], day: str, zone: Any,
                  now: datetime | None = None,
                  read: str = "") -> dict[str, Any] | None:
    """Payload JSON de la ventana, o None si `day` no tiene ventana.

    Entran las tareas pendientes con fecha en los días pedidos. Si el día
    incluye hoy también entran las ATRASADAS (fecha anterior a hoy), marcadas
    aparte: es lo que muestra la vista «Hoy» de TickTick. Las tareas sin
    fecha nunca entran.
    """
    offsets = HUD_DAYS.get(day)
    if offsets is None:
        return None
    local_now = (now or datetime.now(zone)).astimezone(zone)
    today = local_now.date()
    targets = {today + timedelta(days=offset) for offset in offsets}
    include_overdue = 0 in offsets

    rows: list[tuple[tuple, dict[str, Any]]] = []
    for task in tasks:
        if getattr(task, "status", "pending") != "pending":
            continue
        title = _clean(getattr(task, "title", ""), MAX_TITLE)
        due = _parse_due(getattr(task, "due_utc", None))
        if not title or due is None:
            continue
        local = due.astimezone(zone)
        local_day = local.date()
        overdue = local_day < today
        if overdue and not include_overdue:
            continue
        if not overdue and local_day not in targets:
            continue
        has_time = bool(getattr(task, "has_time", False))
        row = {
            "id": _clean(getattr(task, "id", ""), 64),
            "title": title,
            "notes": _clean(getattr(task, "description", ""), MAX_NOTES),
            "time": local.strftime("%H:%M") if has_time else None,
            "allDay": not has_time,
            "dayOffset": (local_day - today).days,
            "dueEpochMs": int(due.timestamp() * 1000),
            "overdue": overdue,
        }
        # atrasadas primero; dentro de cada día, «todo el día» y luego horas
        sort_key = (local_day, 1 if has_time else 0,
                    local.strftime("%H:%M") if has_time else "",
                    title.casefold())
        rows.append((sort_key, row))
    rows.sort(key=lambda item: item[0])
    ordered = [row for _key, row in rows]
    offset = local_now.utcoffset() or timedelta(0)
    return {
        "day": day,
        "label": LABELS[day],
        "dateLabel": date_label(today + timedelta(days=offsets[0])),
        "generatedAt": int(local_now.timestamp() * 1000),
        "timezone": str(getattr(zone, "key", "") or ""),
        "zoneOffsetMinutes": int(offset.total_seconds() // 60),
        "read": read if read in READ_MODES else "read",
        "overdueCount": sum(1 for row in ordered if row["overdue"]),
        "total": len(ordered),
        "truncated": max(0, len(ordered) - MAX_TASKS),
        "tasks": ordered[:MAX_TASKS],
    }


def spoken_brief(payload: dict[str, Any]) -> str:
    """Lo que Aura dice al abrir la ventana (el motor de voz normaliza horas).

    Las horas van como «a las 09:00»: el normalizador de voz solo las convierte
    bien con ese giro (suelto, «09:00» se pronunciaría «nueve:cero»).
    """
    day = str(payload.get("day") or "today")
    word = SPOKEN_DAY.get(day, "hoy")
    tasks = list(payload.get("tasks") or [])
    due = [task for task in tasks if not task.get("overdue")]
    overdue_count = int(payload.get("overdueCount") or 0)
    multi_day = len(HUD_DAYS.get(day, (0,))) > 1
    # `total` cuenta todo lo real aunque el tope de filas haya recortado la
    # lista que viaja a la ventana
    due_total = max(len(due),
                    int(payload.get("total") or len(tasks)) - overdue_count)

    if not due:
        parts = [f"No tienes tareas pendientes para {word} en TickTick."]
    else:
        noun = ("una tarea pendiente" if due_total == 1
                else f"{due_total} tareas pendientes")
        parts = [f"Para {word} tienes {noun}."]

    spoken = due[:MAX_SPOKEN]
    for index, task in enumerate(spoken):
        if len(due) == 1:
            lead = "Es"
        elif index == 0:
            lead = "Primero,"
        elif index == len(spoken) - 1 and len(due) <= MAX_SPOKEN:
            lead = "Y por último,"
        else:
            lead = "Luego,"
        when = ""
        if task.get("time"):
            when = f", a las {task['time']}"
        elif task.get("allDay"):
            when = ", todo el día"
        if multi_day and task.get("dayOffset") == 1:
            when = ", mañana" + (when.replace(", ", " ", 1)
                                 if task.get("time") else "")
        parts.append(f"{lead} {task['title']}{when}.")
    if len(due) > MAX_SPOKEN:
        parts.append(
            f"Y {len(due) - MAX_SPOKEN} más, que puedes ver en la ventana.")
    if overdue_count:
        parts.append("Además, tienes una tarea atrasada." if overdue_count == 1
                     else f"Además, tienes {overdue_count} tareas atrasadas.")
    return " ".join(parts)
