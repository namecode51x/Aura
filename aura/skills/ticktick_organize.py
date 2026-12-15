"""Organiza tus tareas de TickTick SOLO cuando tú lo pides.

Qué hace:
    - overview: lee todas tus tareas y las muestra por lista con su fecha.
    - plan: propone una organización determinista por fecha — Vencidas,
      Hoy, Esta semana, Sin fecha — y muestra los movimientos ANTES de
      hacer nada.
    - apply: ejecuta ese plan: crea las listas que falten (Vencidas, Hoy,
      Esta semana, Sin fecha) y mueve las tareas pendientes. Las tareas
      COMPLETADAS no se tocan nunca, y las que ya están en su lista
      correcta tampoco se mueven.

Guardas honestas:
    - Riesgo 2 con confirmación escrita: mover tus tareas es un cambio
      real en TickTick y siempre pregunta antes.
    - Tope de 80 movimientos por aplicación; si algo falla, se detiene y
      reporta lo logrado.
    - El plan se recalcula en el apply con datos frescos: nunca aplica un
      plan viejo sobre un TickTick que ya cambió.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from aura.skill_registry import SkillContext, SkillResult

TARGET_LISTS = {
    "vencidas": "Vencidas",
    "hoy": "Hoy",
    "semana": "Esta semana",
    "sin_fecha": "Sin fecha",
}
MAX_MOVES = 80
REQUEST_TIMEOUT = 15


class TickTickOrganizeError(RuntimeError):
    """Fallo esperado, listo para el usuario."""


def _parse_due(due_utc: str | None) -> datetime | None:
    raw = str(due_utc or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def _bucket_for(due_local: datetime | None, today, week_end) -> str | None:
    if due_local is None:
        return "sin_fecha"
    day = due_local.date()
    if day < today:
        return "vencidas"
    if day == today:
        return "hoy"
    if day <= week_end:
        return "semana"
    return None


def build_plan(tasks, name_of_list, today) -> list[dict]:
    """Movimientos propuestos: pendientes que no estén en su lista ideal."""
    week_end = today + timedelta(days=7)
    moves: list[dict] = []
    for task in tasks:
        if task.status == "completed":
            continue
        due = _parse_due(task.due_utc)
        tz = ZoneInfo("UTC")
        due_local = due.astimezone(tz) if due else None
        bucket = _bucket_for(due_local, today, week_end)
        if bucket is None:
            continue
        target = TARGET_LISTS[bucket]
        current = name_of_list(task.list_id)
        if current == target:
            continue
        moves.append({
            "task_id": task.id,
            "title": task.title[:100],
            "from": current or "sin lista",
            "to": target,
        })
        if len(moves) >= MAX_MOVES:
            break
    return moves


def _adapter(context: SkillContext):
    adapter = context.data.get("ticktick_adapter")
    if adapter is not None:
        return adapter
    secrets = context.data.get("secrets")
    if secrets is None:
        raise TickTickOrganizeError(
            "No tengo acceso al almacén de claves.")
    try:
        token = secrets.get_integration_secret("ticktick")
    except Exception as exc:
        raise TickTickOrganizeError(
            "No pude leer la clave de TickTick del Credential Manager."
        ) from exc
    if not token:
        raise TickTickOrganizeError(
            "TickTick no está conectado: usa «conecta ticktick» primero.")
    from aura.integrations import TickTickAdapter

    settings = context.data.get("settings")
    timezone_name = "America/Santiago"
    project_id = ""
    if settings is not None:
        try:
            timezone_name = str(settings.get("timezone")
                                or timezone_name)
            project_id = str(settings.get("ticktick_project_id") or "")
        except Exception:
            pass
    return TickTickAdapter(token, project_id,
                           timezone_name=timezone_name)


def _fetch(adapter):
    tasks = adapter.list_tasks()
    projects = {str(p.get("id")): str(p.get("name") or "")
                for p in adapter.projects() if p.get("id")}
    return tasks, projects


def _today(context: SkillContext):
    settings = context.data.get("settings")
    timezone_name = "America/Santiago"
    if settings is not None:
        try:
            timezone_name = str(settings.get("timezone") or timezone_name)
        except Exception:
            pass
    return datetime.now(ZoneInfo(timezone_name)).date()


def _grouped_evidence(tasks, projects) -> list[str]:
    by_list: dict[str, list] = {}
    for task in tasks:
        name = projects.get(str(task.list_id), "Sin lista")
        by_list.setdefault(name, []).append(task)
    lines: list[str] = []
    for name in sorted(by_list):
        pending = [t for t in by_list[name] if t.status != "completed"]
        done = len(by_list[name]) - len(pending)
        lines.append(f"- {name}: {len(pending)} pendiente(s)"
                     + (f", {done} completada(s)" if done else ""))
        for task in pending[:8]:
            when = f" [{task.due_utc[:10]}]" if task.due_utc else ""
            lines.append(f"    · {task.title[:80]}{when}")
        if len(pending) > 8:
            lines.append(f"    · …y {len(pending) - 8} más")
    return lines


def _apply_moves(adapter, moves, project_ids: dict[str, str],
                 progress=None) -> tuple[list[str], str | None]:
    created: list[str] = []
    lines: list[str] = []
    id_by_name = {name: pid for pid, name in project_ids.items()}
    for target in dict.fromkeys(move["to"] for move in moves):
        if target in id_by_name:
            continue
        data = adapter._call("POST", "/project",
                             json={"name": target, "kind": "TASK"})
        new_id = str((data or {}).get("id") or "")
        if not new_id:
            raise TickTickOrganizeError(
                f"No pude crear la lista «{target}».")
        project_ids[new_id] = target
        id_by_name[target] = new_id
        created.append(target)
    if created:
        lines.append("- listas creadas: " + ", ".join(created))
    done = 0
    for move in moves:
        try:
            adapter._call("POST", f"/task/{move['task_id']}",
                          json={"id": move["task_id"],
                                "projectId": id_by_name[move["to"]]})
        except Exception as exc:
            return (lines, f"moví {done} de {len(moves)}; me detuve en "
                    f"«{move['title']}» ({str(exc)[:150]})")
        lines.append(f"- «{move['title']}»: {move['from']} → {move['to']}")
        done += 1
        if progress is not None:
            progress(detail=f"movida {done}/{len(moves)}")
    return lines, None


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    action = str(arguments.get("action") or "overview").strip().lower()
    if action not in ("overview", "plan", "apply"):
        return SkillResult(
            False, [], "Acción no soportada: usa overview, plan o apply.",
            "invalid_action")
    try:
        adapter = _adapter(context)
        tasks, projects = _fetch(adapter)
    except TickTickOrganizeError as exc:
        return SkillResult(False, [], str(exc), "ticktick_error")
    except Exception as exc:
        return SkillResult(
            False, [],
            f"No pude leer tus tareas de TickTick ({str(exc)[:150]}).",
            "ticktick_error")
    name_of_list = lambda list_id: projects.get(str(list_id), "")  # noqa: E731

    if action == "overview":
        lines = _grouped_evidence(tasks, projects)
        if not lines:
            return SkillResult(
                True, [], "No vi tareas pendientes en tu TickTick.",
                verified=True)
        return SkillResult(
            True, lines,
            f"{len(tasks)} tarea(s) leídas de TickTick, por lista. Dime "
            "«organiza mis tareas» y te muestro el plan antes de mover "
            "nada.",
            verified=True)

    today = context.data.get("today") or _today(context)
    moves = build_plan(tasks, name_of_list, today)
    if action == "plan":
        if not moves:
            return SkillResult(
                True, [],
                "Tus tareas ya están organizadas por fecha: no movería "
                "nada.", verified=True)
        lines = [f"- «{move['title']}»: {move['from']} → {move['to']}"
                 for move in moves[:25]]
        if len(moves) > 25:
            lines.append(f"- …y {len(moves) - 25} movimiento(s) más")
        return SkillResult(
            True, lines,
            f"Plan de organización: {len(moves)} movimiento(s) a las "
            "listas Vencidas / Hoy / Esta semana / Sin fecha. Las "
            "completadas no se tocan. Dime «aplica el plan» para "
            "ejecutarlo (pedirá confirmación escrita).",
            verified=True)

    if not moves:
        return SkillResult(
            True, [],
            "Tus tareas ya están organizadas por fecha: no moví nada.",
            verified=True)
    lines, failure = _apply_moves(adapter, moves, dict(projects),
                                  progress=context.progress_callback)
    if failure:
        return SkillResult(False, lines,
                           f"Organización parcial: {failure}. "
                           "El resto quedó como estaba.",
                           "ticktick_error")
    return SkillResult(
        True, lines,
        f"Listo: {len(moves)} tarea(s) organizadas por fecha en "
        "Vencidas / Hoy / Esta semana / Sin fecha. Verifica tu TickTick.",
        verified=True)
