"""Create an issue on a repository of the connected GitHub account.

The manifest requires written confirmation (risk 2) before this skill runs.
"""

from __future__ import annotations

from aura import github_integration
from aura.skill_registry import SkillContext, SkillResult

NOT_CONNECTED = (
    "GitHub no está conectado. Conéctalo en Ajustes > GitHub o escribe "
    "«github token <token>» en el chat."
)


def _client(context: SkillContext):
    app = context.data.get("app")
    if app is None or not hasattr(app, "_github_client"):
        return None
    try:
        return app._github_client()
    except Exception:
        return None


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    client = _client(context)
    if client is None:
        return SkillResult(False, [], NOT_CONNECTED, "github_not_connected")
    repo = str(arguments.get("repo") or "").strip()
    title = str(arguments.get("title") or "").strip()
    body = str(arguments.get("body") or "").strip()
    if not repo or not title:
        return SkillResult(
            False, [], "El issue necesita repositorio y título.",
            "invalid_arguments")
    context.progress("milestone", "creando el issue en GitHub")
    try:
        created = client.create_issue(repo, title, body)
    except github_integration.IntegrationError as exc:
        return SkillResult(False, [], str(exc), "github_error")
    summary = (
        f"Creé el issue #{created['number']} en {created['repository']}: "
        f"{created['title']} — {created['html_url']}")
    return SkillResult(
        True, [created["html_url"], f"#{created['number']}"], summary,
        verified=True)
