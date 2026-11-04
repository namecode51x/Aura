"""Confirmed create/correct operations for persistent user memories."""

from __future__ import annotations

import time

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    store = context.data.get("memory_store")
    if store is None:
        return SkillResult(False, [], "La memoria local no está disponible.",
                           "memory_unavailable")
    action = arguments["action"]
    content = arguments["content"]
    try:
        if action == "save":
            item_id, created = store.remember(content)
            result = ("recuerdo guardado" if created
                      else "el recuerdo ya existía")
        else:
            item_id = arguments.get("item_id")
            if item_id is None:
                return SkillResult(
                    False, [], "Para corregir, necesito el ID del recuerdo.",
                    "missing_item_id")
            if not store.edit(item_id, content, source="user_correction"):
                return SkillResult(
                    False, [], f"No existe el recuerdo #{item_id}.",
                    "memory_not_found")
            result = "recuerdo corregido"
    except ValueError as exc:
        return SkillResult(False, [], str(exc), "invalid_memory")

    item = next((entry for entry in store.items(active_only=True)
                 if entry.id == item_id), None)
    if item is None:
        return SkillResult(
            False, [], "No pude verificar el recuerdo guardado.",
            "verification_failed")
    evidence = [f"recuerdo #{item.id}: {item.content}",
                f"origen={item.source or 'user'}",
                "fecha=" + time.strftime(
                    "%Y-%m-%d", time.localtime(item.updated_at))]
    return SkillResult(True, evidence, f"Quedó {result} en tu memoria.",
                       verified=True)
