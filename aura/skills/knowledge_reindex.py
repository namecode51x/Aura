"""On-demand incremental indexing of user-approved folders."""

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
    context.progress("milestone", "revisando tus carpetas aprobadas")
    try:
        report = _index(context).reindex()
    except Exception as exc:
        return SkillResult(False, [], "No pude indexar: " + str(exc),
                           "reindex_error")
    evidence = [
        f"folders={report.folders}",
        f"indexed={report.indexed}",
        f"updated={report.updated}",
        f"removed={report.removed}",
        f"unchanged={report.unchanged}",
        f"skipped={sum(report.skip_reasons.values())}",
        f"bytes={report.bytes_indexed}",
        f"seconds={report.elapsed:.2f}",
    ]
    return SkillResult(True, evidence, report.summary(), verified=True)
