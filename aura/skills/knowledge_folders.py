"""List user-approved knowledge folders (read-only)."""

from __future__ import annotations

from datetime import datetime

from aura.knowledge import KnowledgeIndex, default_db_path
from aura.skill_registry import SkillContext, SkillResult


def _index(context: SkillContext) -> KnowledgeIndex:
    instance = context.data.get("knowledge_index")
    return instance if isinstance(instance, KnowledgeIndex) else \
        KnowledgeIndex(default_db_path())


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    records = _index(context).folders()
    if not records:
        return SkillResult(
            True, [], "Todavía no aprobaste ninguna carpeta.", verified=True)
    evidence = []
    for record in records:
        last = record["last_indexed"]
        last_text = (datetime.fromtimestamp(last).strftime("%d %b %Y %H:%M")
                     if last else "sin indexar aún")
        evidence.append(f'{record["path"]} ({record["files"]} archivos; '
                        f"última indexación: {last_text})")
    summary = (f"Tienes {len(records)} carpeta(s) aprobada(s) "
               f"con {sum(r['files'] for r in records)} archivo(s) indexado(s).")
    return SkillResult(True, evidence, summary, verified=True)
