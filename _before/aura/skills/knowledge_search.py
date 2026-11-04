"""Search the local knowledge index (results are quoted evidence, data only)."""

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
    context.progress("milestone", "buscando en el índice local")
    index = _index(context)
    try:
        hits = index.search(arguments["query"],
                            limit=int(arguments.get("limit", 8)))
    except Exception as exc:
        # El detalle técnico va a la bitácora; al usuario, solo el hecho.
        return SkillResult(False, [],
                           "La búsqueda local falló: " + str(exc),
                           "search_error")
    if not hits:
        return SkillResult(
            True, [], "Sin resultados para esa búsqueda.", verified=True)
    lines = [hit.evidence_line() for hit in hits]
    summary = f"Encontré {len(lines)} resultado(s) en el índice local."
    return SkillResult(True, lines, summary, verified=True)
