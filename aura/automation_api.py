"""Narrow command API for the desktop routine-management surface."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any


_ACTIONS = frozenset({
    "snapshot", "preview", "create", "pause", "resume", "delete",
    "pause_all", "resume_all",
})


def dispatch_routine_action(queue: Any, action: str,
                            payload: dict[str, Any] | None = None) -> dict[str, Any]:
    if queue is None:
        raise RuntimeError("La cola de rutinas no está disponible.")
    if action not in _ACTIONS:
        raise ValueError("La operación de rutinas no es válida.")
    values = payload or {}
    if not isinstance(values, dict):
        raise TypeError("Los argumentos de la rutina no son válidos.")

    if action == "snapshot":
        return {"snapshot": queue.routine_snapshot()}
    if action in ("preview", "create"):
        name = values.get("name")
        skill_id = values.get("skill_id")
        arguments = values.get("arguments")
        repeat_seconds = values.get("repeat_seconds")
        if not isinstance(name, str) or not isinstance(skill_id, str):
            raise TypeError("El nombre o la acción de la rutina no son válidos.")
        if not isinstance(arguments, dict):
            raise TypeError("Los parámetros de la rutina deben ser un objeto.")
        if type(repeat_seconds) is not int:
            raise TypeError("El intervalo de la rutina debe expresarse en segundos.")
        if action == "preview":
            preview = queue.preview_routine(
                name, skill_id, arguments, repeat_seconds)
            return {"preview": asdict(preview)}
        queue.create_routine(name, skill_id, arguments, repeat_seconds)
    elif action in ("pause", "resume", "delete"):
        job_id = values.get("job_id")
        if type(job_id) is not int or job_id < 1:
            raise TypeError("El identificador de rutina no es válido.")
        if action == "pause":
            queue.pause_routine(job_id)
        elif action == "resume":
            queue.resume_routine(job_id)
        else:
            queue.delete_routine(job_id)
    elif action == "pause_all":
        queue.pause_all()
    else:
        queue.resume_all()

    return {"snapshot": queue.routine_snapshot()}
