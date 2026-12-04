"""Resumen diario con datos reales: tus tareas pendientes de Aura.

Reutiliza lo que ya existe (``aura.tasks.TaskStore`` y, con cerebro, el mismo
cliente LLM de la app) en vez de crear otro briefing. Solo lee: no escribe,
no mueve nada y no manda avisos.
"""

from __future__ import annotations

from datetime import datetime

from aura import sanitize
from aura.dates_es import get_zone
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


def _local_personal_summary(context: SkillContext) -> tuple[list[str], str, bool]:
    """Read connected Google metadata and format it locally, without an LLM."""
    app = context.data.get("app")
    secrets = context.data.get("secrets")
    if app is None or secrets is None:
        return [], "", False
    enabled = app.settings.get("integrations", {}) or {}
    if not (enabled.get("gmail") or enabled.get("google_calendar")):
        return [], "", False
    from aura.google_readonly import fetch_personal_briefing

    data = fetch_personal_briefing(
        secrets, enabled,
        timezone_name=str(app.settings.get("timezone", "America/Santiago")))
    lines: list[str] = []
    events = data.get("events", [])
    if events:
        lines.append("Próximas 24 horas en Calendar:")
        for event in events:
            start = str(event.get("start") or "")
            # Date-only events remain date-only; timed events show local time.
            try:
                parsed = datetime.fromisoformat(start.replace("Z", "+00:00"))
                if parsed.tzinfo:
                    parsed = parsed.astimezone(get_zone(str(
                        app.settings.get("timezone", "America/Santiago"))))
                start = parsed.strftime("%H:%M · %d/%m") if "T" in start else parsed.strftime("%d/%m")
            except ValueError:
                pass
            title = sanitize.clean_external_text(
                str(event.get("title") or "Evento sin título"), 180)
            lines.append(f"- {start}: {title}")
    elif enabled.get("google_calendar") and not data.get("errors"):
        lines.append("No tienes eventos en las próximas 24 horas.")

    unread = int(data.get("unread_count") or 0)
    if enabled.get("gmail"):
        lines.append(f"Gmail: {unread} correo(s) sin leer.")
        for email in data.get("emails", []):
            sender = sanitize.clean_external_text(
                str(email.get("sender") or "Remitente desconocido"), 100)
            subject = sanitize.clean_external_text(
                str(email.get("subject") or "Sin asunto"), 180)
            lines.append(
                f"- {sender} — {subject}")
    lines.extend(f"Aviso: {error}" for error in data.get("errors", []))
    note = ("Los datos de Google se leyeron solo para este resumen y se "
            "formatearon localmente; no se enviaron al proveedor de IA.")
    return lines, note, True


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")

    lines = _pending_lines(context)
    personal_lines, privacy_note, has_google = _local_personal_summary(context)
    lines.extend(personal_lines)
    if not lines:
        return SkillResult(True, ["0 tareas pendientes."],
                           "Hoy no tienes tareas pendientes en Aura.",
                           verified=True)

    # Google metadata is sensitive personal data. Never hand a briefing that
    # contains it to a cloud LLM; keep the entire mixed summary local too.
    if has_google:
        task_lines = _pending_lines(context)
        task_count = len(task_lines)
        parts = []
        if task_count:
            parts.append(f"Tienes {task_count} tarea(s) pendiente(s) en Aura.")
            parts.extend(task_lines)
        parts.extend(personal_lines)
        parts.append(privacy_note)
        summary = "\n".join(parts)
        return SkillResult(True, lines, summary, verified=True)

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
