"""Buscar en la web (resultados = datos no confiables)."""

from __future__ import annotations

from aura import websearch
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    query = str(arguments["query"]).strip()
    limit = int(arguments.get("limit", 5))
    context.progress("milestone", "buscando en la web")
    try:
        results = websearch.search(query, limit=limit)
    except websearch.WebError as exc:
        if exc.code == "sin_resultados":
            return SkillResult(
                True, [f"Sin resultados para: {query}"],
                f"El buscador no devolvió resultados para «{query}».", verified=True)
        return SkillResult(False, [], exc.message, exc.code)
    lines = [result.evidence_line() for result in results]
    summary = (f"Encontré {len(results)} página(s) para «{query}». "
               "No las he leído todavía."
               if results else "Sin resultados.")
    return SkillResult(True, lines, summary, verified=True)
