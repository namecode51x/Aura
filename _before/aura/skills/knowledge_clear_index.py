"""Wipe the whole local knowledge index (typed confirmation; docs untouched)."""

from __future__ import annotations

from aura.knowledge import KnowledgeIndex, default_db_path
from aura.skill_registry import SkillContext, SkillResult


def _index(context: SkillContext) -> KnowledgeIndex:
    instance = context.data.get("knowledge_index")
    return instance if isinstance(instance, KnowledgeIndex) else \
        KnowledgeIndex(default_db_path())


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    index = _index(context)
    try:
        removed = index.clear()
        after = index.stats()
    except Exception as exc:
        return SkillResult(False, [], "No pude borrar el índice: " + str(exc),
                           "clear_error")
    if after["docs"] != 0 or after["folders"] != 0:
        return SkillResult(False, [], "El índice no quedó vacío.",
                           "clear_unverified")
    return SkillResult(
        True,
        [f"docs_removed={removed}"],
        f"Índice por completo vaciado ({removed} documento(s)). "
        "Tus archivos quedan intactos.",
        verified=True,
    )
