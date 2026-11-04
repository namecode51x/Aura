"""Reuse Aura's existing Windows media-key and SMTC controls."""

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    app = context.data.get("app")
    if app is None:
        return SkillResult(False, [], "El control multimedia no está disponible.",
                           "app_unavailable")
    kind = arguments["action"]
    if kind not in {"play", "pause", "next", "prev", "volume_up",
                    "volume_down", "mute"}:
        return SkillResult(False, [], "Esa tecla multimedia no está permitida.",
                           "invalid_action")
    success, message = app._media_action(kind, report=False)
    return SkillResult(success, [f"action={kind}"] if success else [],
                       message, None if success else "media_action_failed",
                       verified=success)
