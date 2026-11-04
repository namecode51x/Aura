"""Read-only lookup of Aura's local, user-controlled memory."""

from __future__ import annotations

import time

from aura.recall import ConversationRecall
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    store = context.data.get("memory_store")
    if store is None:
        return SkillResult(False, [], "La memoria local no está disponible.",
                           "memory_unavailable")
    query = arguments["query"].strip()
    scope = arguments["scope"]
    limit = min(20, int(arguments.get("limit", 10)))
    evidence: list[str] = []

    if scope in ("facts", "all"):
        items = (store.matching_items(query, include_inferred=True)
                 if query else store.items(active_only=True))
        for item in items[:limit]:
            date = time.strftime("%Y-%m-%d", time.localtime(item.updated_at))
            status = "aprobado" if item.approved else "inferido"
            origin = item.source or "origen no registrado"
            evidence.append(
                f"[{date}; {status}; origen: {origin}; id: {item.id}] "
                f"{item.content}")

    if scope in ("actions", "all"):
        actions = (store.relevant_actions(query, limit=limit) if query
                   else store.recent_actions(limit=limit))
        evidence.extend(
            f"[{time.strftime('%Y-%m-%d', time.localtime(action.ts))}; "
            f"acción confirmada] {action.summary}"
            for action in actions)

    if scope in ("conversations", "all") and query:
        db = context.data.get("database")
        if db is not None:
            recalls = ConversationRecall(db).context_lines(
                query, limit=min(limit, 6), budget_chars=1800,
                exclude_recent=0)
            evidence.extend("[conversación] " + line for line in recalls)

    if not evidence:
        return SkillResult(True, ["Búsqueda local completada; sin coincidencias."],
                           "No encontré recuerdos coincidentes.", verified=True)
    return SkillResult(
        True, evidence[:limit],
        f"Encontré {min(len(evidence), limit)} resultado(s) en tu memoria local.",
        verified=True)
