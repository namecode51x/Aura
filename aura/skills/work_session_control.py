"""Start an Aura work session; its configured app closures require consent."""

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    app = context.data.get("app")
    if app is None:
        return SkillResult(False, [], "El modo trabajo no está disponible.",
                           "app_unavailable")
    started, summary = app._work_session(
        arguments["mode"], confirmed=True, report=False)
    return SkillResult(started, [f"mode={arguments['mode']}"] if started else [],
                       summary, None if started else "work_session_unavailable",
                       verified=started)
