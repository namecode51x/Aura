"""Investigar un tema en redes y plataformas públicas (datos, no órdenes).

Una sola skill, varias plataformas: construye una consulta por plataforma
(site:youtube.com, site:tiktok.com...) sobre el buscador ya existente
(`aura.websearch`, con Tavily y respaldo limitado Wikipedia/DuckDuckGo) y
devuelve enlaces crudos agrupados. NO abre perfiles ni videos: los enlaces
se leen después con web_fetch o se resuelven con las skills de cada
plataforma, que sí verifican en vivo.
"""

from __future__ import annotations

from aura import websearch
from aura.skill_registry import SkillContext, SkillResult

_SITES = {
    "youtube": "site:youtube.com",
    "tiktok": "site:tiktok.com",
    "instagram": "site:instagram.com",
    "x": "(site:x.com OR site:twitter.com)",
    "reddit": "site:reddit.com",
    "twitch": "site:twitch.tv",
}
_DEFAULT_PLATFORMS = ("youtube", "tiktok", "x", "reddit")
_LABELS = {
    "youtube": "YouTube", "tiktok": "TikTok", "instagram": "Instagram",
    "x": "X/Twitter", "reddit": "Reddit", "twitch": "Twitch",
    "web": "Web",
}


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    topic = str(arguments["topic"]).strip()
    platforms = arguments.get("platforms") or list(_DEFAULT_PLATFORMS)
    if not isinstance(platforms, list) or not platforms:
        platforms = list(_DEFAULT_PLATFORMS)
    platforms = [str(item).strip().lower() for item in platforms]
    unknown = [item for item in platforms
               if item not in _SITES and item != "web"]
    if unknown:
        return SkillResult(
            False, [],
            "Plataforma no soportada: " + ", ".join(sorted(set(unknown)))
            + ". Válidas: " + ", ".join((*_SITES, "web")) + ".",
            "invalid_argument")
    try:
        per_platform = int(arguments.get("max_per_platform", 2))
    except (TypeError, ValueError):
        per_platform = 2
    per_platform = max(1, min(per_platform, 3))
    secret_store = context.data.get("secrets")
    if secret_store is None:
        from aura.secrets import SecretStore
        secret_store = SecretStore()
    try:
        tavily_key = secret_store.get_key("tavily")
    except Exception:
        tavily_key = None
    context.progress("milestone", "investigando en redes")
    lines: list[str] = []
    found_platforms: list[str] = []
    limited_reasons: list[str] = []
    for platform in platforms:
        query = topic if platform == "web" else f"{_SITES[platform]} {topic}"
        try:
            results = websearch.search(query, limit=per_platform,
                                       tavily_api_key=tavily_key)
        except websearch.WebError as exc:
            if exc.code == "sin_resultados":
                continue
            return SkillResult(False, [], exc.message, exc.code)
        if not results:
            continue
        found_platforms.append(_LABELS.get(platform, platform))
        for result in results:
            if result.limited:
                limited_reasons.append(result.limited_reason)
            lines.append(
                f"- [{_LABELS.get(platform, platform)}] "
                f"{result.title} — {result.url} — {result.snippet}")
    if not lines:
        return SkillResult(
            True,
            [f"Sin resultados en {', '.join(platforms)} para: {topic}"],
            f"No encontré resultados de «{topic}» en las plataformas "
            "pedidas. Prueba otra red o amplía el tema.",
            verified=True)
    summary = (f"Encontré {len(lines)} resultado(s) de "
               f"{', '.join(found_platforms)} para «{topic}». "
               "Son enlaces crudos de búsqueda, aún sin leer.")
    if limited_reasons:
        summary = ("BÚSQUEDA LIMITADA: Tavily no está disponible ("
                   + sorted(set(limited_reasons))[0]
                   + "). Usé respaldos limitados. " + summary)
    return SkillResult(True, lines, summary, verified=True)
