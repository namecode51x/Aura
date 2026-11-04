"""Explicit deletion of local conversation or complete memory data."""

from __future__ import annotations

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    db = context.data.get("database")
    store = context.data.get("memory_store")
    if db is None or store is None:
        return SkillResult(False, [], "La memoria local no está disponible.",
                           "memory_unavailable")
    scope = arguments["scope"]
    removed_messages = db.wipe_messages()
    removed_facts = 0
    if scope == "memoria completa":
        removed_facts = store.wipe()
    brain = context.data.get("brain")
    conversation = getattr(brain, "conversation", None)
    if conversation is not None:
        conversation.clear()
    if db.message_stats()["total"] != 0:
        return SkillResult(
            False, [], "No pude verificar que el historial quedara vacío.",
            "verification_failed")
    remaining = [item for item in store.items(active_only=True)
                 if item.kind != "task_rule"]
    if scope == "memoria completa" and remaining:
        return SkillResult(
            False, [], "No pude verificar que todos los recuerdos quedaran vacíos.",
            "verification_failed")
    evidence = [
        f"mensajes eliminados={removed_messages}",
        f"recuerdos eliminados={removed_facts}",
        f"alcance={scope}",
    ]
    return SkillResult(
        True, evidence,
        ("Borré el historial de conversaciones." if scope == "historial"
         else "Borré el historial y los recuerdos guardados."),
        verified=True)
