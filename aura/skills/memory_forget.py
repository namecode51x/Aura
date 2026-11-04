"""Explicit deletion of one memory item after the locked written phrase."""

from __future__ import annotations

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    store = context.data.get("memory_store")
    item_id = int(arguments["item_id"])
    item = next((entry for entry in store.items(active_only=True)
                 if entry.id == item_id), None) if store is not None else None
    if item is None:
        return SkillResult(
            False, [], f"El recuerdo #{item_id} ya no existe.",
            "memory_not_found")
    removed = store.delete(item_id)
    remains = any(entry.id == item_id
                  for entry in store.items(active_only=True))
    if not removed or remains:
        return SkillResult(
            False, [], "No pude verificar el borrado del recuerdo.",
            "verification_failed")
    return SkillResult(
        True, [f"recuerdo #{item_id} eliminado: {item.content}"],
        "Olvidé el recuerdo solicitado.", verified=True)
