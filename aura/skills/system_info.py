"""Small, local-only system information skill."""

from __future__ import annotations

import platform

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")

    context.progress("milestone", "leyendo datos del equipo")
    system = platform.system()
    release = platform.release()
    machine = platform.machine()
    evidence = [f"system={system}", f"release={release}", f"architecture={machine}"]
    return SkillResult(
        success=True,
        evidence=evidence,
        summary=f"Este equipo usa {system} {release} ({machine}).",
        verified=True,
    )
