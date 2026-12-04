"""Vista previa de organización; no mueve archivos."""

from __future__ import annotations

from aura import ordenar_core
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    result = ordenar_core.planificar(
        arguments.get("carpeta"), bool(arguments.get("por_fecha", False)))
    return SkillResult(bool(result["ok"]), [result["texto"]], result["texto"],
                       error=None if result["ok"] else "preview_failed",
                       verified=bool(result["verified"]))
