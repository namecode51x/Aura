"""Revierte la última pasada tras la confirmación escrita del SkillExecutor."""

from __future__ import annotations

from aura import ordenar_core
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    result = ordenar_core.deshacer(arguments.get("carpeta"))
    return SkillResult(bool(result["ok"]), [result["texto"]], result["texto"],
                       error=None if result["ok"] else "undo_failed",
                       verified=bool(result["verified"]))
