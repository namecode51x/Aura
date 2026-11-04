"""Switch focus to an existing app window."""

from aura import window_control
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    success, message = window_control.activate_window(arguments["name"])
    return SkillResult(success, [], message,
                       None if success else "window_not_found",
                       verified=success)
