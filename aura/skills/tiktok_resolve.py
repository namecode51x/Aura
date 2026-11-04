"""Find TikTok profiles in web search or open TikTok's own user search."""

from aura import social_resolvers
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    app = context.data.get("app")
    if app is None:
        return SkillResult(False, [], "TikTok no está disponible en este momento.",
                           "app_unavailable")
    context.progress("milestone", "buscando el perfil en la web")
    try:
        name = arguments["name"]
        store = context.data.get("aliases")
        if store is not None:
            name = store.resolve(name, "tiktok") or name
        result = social_resolvers.TikTokResolver().resolve(name)
    except social_resolvers.ResolverError as exc:
        return SkillResult(False, [], str(exc), "tiktok_lookup_failed")
    if result.url:
        try:
            app._open_verified_platform_url(result.url)
        except (OSError, ValueError, social_resolvers.ResolverError) as exc:
            return SkillResult(False, [],
                               f"{result.detail} No pude abrir la búsqueda: {exc}",
                               "open_failed", verified=result.verified)
    return SkillResult(
        result.status in {"resolved", "search_fallback"},
        [result.url] if result.url else [], result.detail,
        None if result.status in {"resolved", "search_fallback"}
        else result.status,
        verified=result.verified)
