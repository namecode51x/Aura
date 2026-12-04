"""Aplica el plan exacto tras la confirmación escrita del SkillExecutor."""

from __future__ import annotations

from aura import ordenar_core
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    result = ordenar_core.aplicar(
        arguments.get("carpeta"), str(arguments["plan_id"]),
        bool(arguments.get("por_fecha", False)),
        cancelado=context.cancel_event)
    return SkillResult(bool(result["ok"]), [result["texto"]], result["texto"],
                       error=None if result["ok"] else "organize_failed",
                       verified=bool(result["verified"]))
