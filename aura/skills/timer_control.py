"""Create and cancel local timers with a spoken notification."""

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    app = context.data.get("app")
    if app is None:
        return SkillResult(False, [], "El temporizador no está disponible.",
                           "app_unavailable")
    scheduler = app._reminder_scheduler()
    if arguments["action"] == "cancel":
        count = scheduler.cancel(arguments.get("timer_id", ""))
        message = ("Temporizador cancelado." if count == 1 else
                   f"Cancelé {count} temporizador(es)." if count else
                   "No hay un temporizador pendiente con ese identificador.")
        return SkillResult(bool(count), [f"cancelled={count}"], message,
                           None if count else "timer_not_found",
                           verified=bool(count))
    if "delay_seconds" not in arguments:
        return SkillResult(False, [], "Indica cuánto tiempo debe esperar.",
                           "missing_delay")
    seconds = arguments["delay_seconds"]
    title = arguments.get("title", "").strip() or "temporizador"
    timer_id = scheduler.schedule(seconds, title)
    return SkillResult(
        True, [f"timer_id={timer_id}", f"delay_seconds={seconds}"],
        f"Listo, te aviso en {seconds} segundos: {title}. "
        f"Identificador: {timer_id}.", verified=True)
