"""Read-only summary of the connected GitHub account.

Shows recent repositories, unread notifications, and issues or pull requests
assigned to the user. It never writes on GitHub. Titles and descriptions come
from third parties and are treated as data, never instructions.
"""

from __future__ import annotations

from aura import github_integration, sanitize
from aura.skill_registry import SkillContext, SkillResult

MAX_ITEMS = 20
SECTIONS = ("todo", "repos", "issues", "notificaciones")
NOT_CONNECTED = (
    "GitHub no está conectado. Conéctalo en Ajustes > GitHub o escribe "
    "«github token <token>» en el chat."
)


def _clean(value: object, limit: int = 160) -> str:
    return sanitize.clean_external_text(str(value or ""), limit)


def _client(context: SkillContext):
    app = context.data.get("app")
    if app is None or not hasattr(app, "_github_client"):
        return None
    try:
        return app._github_client()
    except Exception:
        return None


def _repos_lines(client, limit: int) -> list[str]:
    repos = client.repos(limit)
    if not repos:
        return ["No veo repositorios en esta cuenta."]
    lines = ["Repositorios recientes:"]
    for repo in repos:
        visibility = "privado" if repo["private"] else "público"
        language = (f" · {_clean(repo['language'], 40)}"
                    if repo["language"] else "")
        lines.append(
            f"- {_clean(repo['full_name'], 120)} ({visibility}{language})")
    return lines


def _notifications_lines(client, limit: int) -> list[str]:
    try:
        notes = client.notifications(limit=limit)
    except github_integration.IntegrationError:
        return ["No pude leer las notificaciones; comprueba que el token "
                "tenga permiso de notificaciones."]
    if not notes:
        return ["No tienes notificaciones sin leer."]
    lines = [f"Notificaciones sin leer ({len(notes)}):"]
    for note in notes:
        title = _clean(note["title"], 140) or "(sin título)"
        kind = _clean(note["type"], 30)
        repo = _clean(note["repository"], 100)
        lines.append(f"- [{kind}] {repo}: {title}")
    return lines


def _issues_lines(client, limit: int) -> list[str]:
    issues = client.issues(limit=limit)
    if not issues:
        return ["No tienes issues ni pull requests abiertos asignados."]
    lines = ["Issues y pull requests asignados:"]
    for item in issues:
        kind = "PR" if item["is_pull_request"] else "Issue"
        title = _clean(item["title"], 140) or "(sin título)"
        repo = _clean(item["repository"], 100)
        lines.append(f"- {kind} #{item['number']} · {repo}: {title}")
    return lines


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    client = _client(context)
    if client is None:
        return SkillResult(False, [], NOT_CONNECTED, "github_not_connected")
    section = str(arguments.get("section") or "todo").strip().lower()
    if section not in SECTIONS:
        return SkillResult(
            False, [], "Sección de GitHub no válida.", "invalid_section")
    try:
        limit = int(arguments.get("limit") or 8)
    except (TypeError, ValueError):
        limit = 8
    limit = max(1, min(limit, MAX_ITEMS))
    context.progress("milestone", "consultando GitHub")
    lines: list[str] = []
    try:
        if section in {"todo", "repos"}:
            lines.extend(_repos_lines(client, limit))
        if section in {"todo", "notificaciones"}:
            lines.extend(_notifications_lines(client, limit))
        if section in {"todo", "issues"}:
            lines.extend(_issues_lines(client, limit))
    except github_integration.IntegrationError as exc:
        return SkillResult(False, [], str(exc), "github_error")
    text = "\n".join(lines)
    return SkillResult(True, lines, text, verified=True)
