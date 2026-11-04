"""Resolve YouTube channels/videos with Data API and verified RSS feeds."""

from aura import social_resolvers
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    app = context.data.get("app")
    if app is None:
        return SkillResult(False, [], "YouTube no está disponible en este momento.",
                           "app_unavailable")
    context.progress("milestone", "buscando el canal o video en YouTube")
    try:
        query = arguments["query"]
        store = context.data.get("aliases")
        if store is not None:
            query = store.resolve(query, "youtube") or query
        result = social_resolvers.YouTubeResolver(
            app.secrets.get_key("youtube") or "").resolve(
                query, arguments.get("action", "video"))
    except social_resolvers.ResolverError as exc:
        return SkillResult(False, [], str(exc), "youtube_lookup_failed")
    if result.url:
        try:
            app._open_verified_platform_url(result.url)
        except (OSError, ValueError, social_resolvers.ResolverError) as exc:
            return SkillResult(False, [],
                               f"{result.detail} No pude abrir el enlace: {exc}",
                               "open_failed", verified=result.verified)
    return SkillResult(
        result.status in {"resolved", "search_fallback", "not_found"},
        [result.url] if result.url else [], result.detail,
        None if result.status in {"resolved", "search_fallback", "not_found"}
        else result.status,
        verified=result.verified)
