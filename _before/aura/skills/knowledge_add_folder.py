"""Approve one folder for the local knowledge index (typed confirmation)."""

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
    raw = str(arguments["path"]).strip()
    try:
        record = _index(context).add_folder(raw)
    except Exception as exc:
        return SkillResult(False, [], str(exc) or "No pude aprobar esa carpeta.",
                           "add_folder_error")
    exists = (record["path"] in
              [r["path"] for r in _index(context).folders()])
    if not exists:                          # pragma: no cover - readback guard
        return SkillResult(False, [], "La carpeta no quedó registrada.",
                           "add_folder_unverified")
    summary = (f"Carpeta aprobada: {record['path']}. Ya quedó en el índice; "
               "di «re-indexa» para indexar sus archivos.")
    return SkillResult(True, [f"folder={record['path']}"], summary,
                       verified=True)
