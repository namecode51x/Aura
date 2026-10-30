"""Remove an approved folder (and its indexed docs) on typed confirmation."""

from __future__ import annotations

from pathlib import Path

from aura.knowledge import KnowledgeIndex, default_db_path
from aura.skill_registry import SkillContext, SkillResult


def _index(context: SkillContext) -> KnowledgeIndex:
    instance = context.data.get("knowledge_index")
    return instance if isinstance(instance, KnowledgeIndex) else \
        KnowledgeIndex(default_db_path())


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    raw = str(arguments["path"]).strip()
    try:
        index = _index(context)
        removed = index.remove_folder(raw)
        resolved = Path(raw).expanduser().resolve()
        still = [r for r in index.folders()
                 if Path(r["path"]).resolve() == resolved]
    except Exception as exc:
        return SkillResult(False, [], "No pude quitar la carpeta: " + str(exc),
                           "remove_folder_error")
    if removed and not still:
        summary = f"Carpeta quitada del índice: {raw}. Tus archivos quedan intactos."
    elif removed:
        return SkillResult(False, [], "La carpeta no se quitó por completo.",
                           "remove_folder_unverified")
    else:
        summary = "Esa carpeta no estaba aprobada; no quité nada."
    return SkillResult(True, [f"folder={resolved}", f"removed={removed}"],
                       summary, verified=True)
