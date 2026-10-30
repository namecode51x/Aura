"""Resumen diario con datos reales: tus tareas pendientes de Aura.

Reutiliza lo que ya existe (``aura.tasks.TaskStore`` y, con cerebro, el mismo
cliente LLM de la app) en vez de crear otro briefing. Solo lee: no escribe,
no mueve nada y no manda avisos.
"""

from __future__ import annotations

from aura.skill_registry import SkillContext, SkillResult
from aura.skill_runtime import runtime_from

MAX_ITEMS = 15

_SYSTEM = (
    "Eres Aura. Resume en 3 o 4 frases, en español, lo que la persona tiene "
    "pendiente hoy a partir de esta lista real de tareas. No inventes tareas "
    "ni fechas que no estén en la lista. Si la lista está vacía, dilo."
)


def _client(context: SkillContext):
    injected = context.data.get("llm_client")
    if injected is not None:
        return injected
    from aura import config, llm, secrets

    return llm.LLMClient(secrets.SecretStore(), config.Settings())


def _pending_lines(context: SkillContext) -> list[str]:
    runtime = runtime_from(context)
    try:
        pending = runtime.task_store.list_pending()
    except Exception:
        return []
    lines: list[str] = []
    for task in pending[:MAX_ITEMS]:
        due = getattr(task, "due_display", "") or ""
        lines.append(f"- {task.title}" + (f" ({due})" if due else ""))
    return lines


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")

    lines = _pending_lines(context)
    if not lines:
        return SkillResult(True, ["0 tareas pendientes."],
                           "Hoy no tienes tareas pendientes en Aura.",
                           verified=True)

    context.progress("milestone", "preparando el resumen diario")
    listing = "\n".join(lines)
    brain = _client(context)
    try:
        has_brain = bool(brain.has_brain()) if brain else False
    except Exception:
        has_brain = False

    if has_brain:
        try:
            digest, _meta = brain.chat(
                [{"role": "system", "content": _SYSTEM},
                 {"role": "user",
                  "content": "Tareas pendientes reales de Aura:\n" + listing}],
                temperature=0.3, max_tokens=400, timeout=45.0,
            )
            digest = (digest or "").strip()
        except Exception:
            digest = ""
    else:
        digest = ""

    if digest:
        return SkillResult(True, lines + [digest],
                           "Resumen diario: " + digest, verified=True)
    # Sin cerebro (o cerebro caído): se entrega la lista real, sin adornos.
    return SkillResult(
        True, lines,
        f"Tienes {len(lines)} tarea(s) pendiente(s). " + listing.replace("\n", " "),
        verified=True)
