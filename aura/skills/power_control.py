"""Power actions backed by Aura's existing cancellable Windows executor."""

from __future__ import annotations

import time

from aura.skill_registry import SkillContext, SkillResult

_ACTIONS = {"shutdown", "restart", "sleep", "hibernate", "logoff", "lock"}


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    action = arguments["action"]
    app = context.data.get("app")
    if action not in _ACTIONS:
        return SkillResult(False, [], "Esa acción de energía no está permitida.",
                           "invalid_action")
    if app is None:
        return SkillResult(False, [], "El control de energía no está disponible.",
                           "app_unavailable")
    delay = max(30, min(int(arguments.get("delay_seconds", 30)), 2_592_000))
    app._pending_power = (time.monotonic(), action, delay)
    summary = app._power_confirm(announce=False)
    ok = bool(summary and not summary.startswith((
        "No ", "Windows no", "Ya había", "No hay", "Los comandos",
        "La confirmación")))
    return SkillResult(
        ok, [f"action={action}", f"delay_seconds={delay}"],
        summary or "Windows no confirmó la acción de energía.",
        None if ok else "power_action_failed", verified=ok)
