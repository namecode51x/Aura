"""Soft-close an installed application after mandatory confirmation."""

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    app = context.data.get("app")
    if app is None:
        return SkillResult(False, [], "El control de aplicaciones no está disponible.",
                           "app_unavailable")
    ok, summary = app._close_app(arguments["name"], report=False)
    return SkillResult(ok, [f"app={arguments['name']}"] if ok else [],
                       summary, None if ok else "close_failed",
                       verified=ok)
