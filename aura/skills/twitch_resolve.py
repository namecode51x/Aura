"""Verify current livestream status on Twitch and Kick without opening a browser."""

from urllib.parse import urlparse

from aura import social_resolvers
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    app = context.data.get("app")
    if app is None:
        return SkillResult(False, [], "El estado de streamers no está disponible.",
                           "app_unavailable")
    name = arguments["name"]
    action = arguments.get("action", "status")
    platform = arguments.get("platform", "auto")
    aliases = context.data.get("aliases")

    if action in {"watch", "unwatch"}:
        if platform not in {"auto", "twitch"}:
            return SkillResult(
                False, [], "La vigilancia automática todavía solo está "
                "disponible para Twitch.", "watch_platform_unsupported")
        name = (aliases.resolve(name, "twitch") or name
                if aliases is not None else name)
        if action == "unwatch":
            stopped = app.unwatch_twitch(name)
            if stopped:
                return SkillResult(
                    True, [], f"Dejaré de vigilar a {stopped} en Twitch.",
                    verified=True)
            return SkillResult(
                False, [], f"No estaba vigilando a {name} en Twitch.",
                "not_watched")
        return _watch_twitch(name, app, context)

    if action != "status":
        if platform == "kick":
            return SkillResult(
                False, [], "Kick permite comprobar el estado, pero esta acción "
                "solo está implementada para Twitch.", "kick_action_unsupported")
        return _resolve_twitch_action(name, action, app, aliases, context)

    platforms = ("twitch", "kick") if platform == "auto" else (platform,)
    results: list[tuple[str, social_resolvers.Resolution | str]] = []
    for service in platforms:
        if context.cancel_event.is_set():
            return SkillResult(False, [], "Acción cancelada.", "cancelled")
        query = name
        if aliases is not None:
            query = aliases.resolve(name, service) or name
        context.progress("milestone", f"consultando {service.title()}")
        try:
            if service == "twitch":
                credentials = app.secrets.get_twitch_app_client()
                if (not isinstance(credentials, (tuple, list))
                        or len(credentials) != 2
                        or not all(isinstance(value, str)
                                   for value in credentials)):
                    credentials = ("", "")
                resolver = social_resolvers.TwitchResolver(
                    *credentials)
                result = resolver.resolve(query, "status")
            else:
                credentials = app.secrets.get_kick_app_client()
                if (not isinstance(credentials, (tuple, list))
                        or len(credentials) != 2
                        or not all(isinstance(value, str)
                                   for value in credentials)):
                    credentials = ("", "")
                resolver = social_resolvers.KickResolver(
                    *credentials)
                result = resolver.resolve(query)
        except social_resolvers.ResolverError as exc:
            result = str(exc)
        results.append((service, result))

    return _format_status_results(name, results)


def _watch_twitch(name: str, app, context: SkillContext) -> SkillResult:
    context.progress("milestone", "buscando el canal en Twitch")
    credentials = app.secrets.get_twitch_app_client()
    resolver = social_resolvers.TwitchResolver(*(credentials or ("", "")))
    try:
        result = resolver.resolve(name, "status")
    except social_resolvers.ResolverError as exc:
        return SkillResult(False, [], str(exc), "twitch_lookup_failed")
    if result.status == "needs_credentials":
        return SkillResult(False, [], result.detail, "credentials_missing")
    if result.status not in {"live", "offline"} or not result.platform_id:
        return _result(app, result, "status")
    login = urlparse(result.url).path.strip("/")
    try:
        app.watch_twitch(
            login, result.title, result.platform_id,
            currently_live=result.status == "live")
    except (ValueError, social_resolvers.ResolverError) as exc:
        return SkillResult(False, [], str(exc), "watch_failed")
    state = "ya está en directo" if result.status == "live" else "no está en directo"
    return SkillResult(
        True, [], f"{result.title} {state}. Te avisaré por Aura cuando "
        "empiece el próximo directo.",
        verified=True)


def _resolve_twitch_action(name: str, action: str, app, aliases,
                           context: SkillContext) -> SkillResult:
    query = (aliases.resolve(name, "twitch") or name
             if aliases is not None else name)
    credentials = app.secrets.get_twitch_app_client()
    resolver = social_resolvers.TwitchResolver(*(credentials or ("", "")))
    try:
        result = resolver.resolve(query, action)
    except social_resolvers.ResolverError as exc:
        return SkillResult(False, [], str(exc), "twitch_lookup_failed")
    return _result(app, result, action)


def _format_status_results(
    name: str,
    results: list[tuple[str, social_resolvers.Resolution | str]],
) -> SkillResult:
    lines = []
    verified = False
    failures = []
    live = False
    for platform, result in results:
        label = "Twitch" if platform == "twitch" else "Kick"
        if isinstance(result, str):
            lines.append(f"{label}: no pude verificarlo ({result})")
            failures.append(platform)
            continue
        if result.status == "needs_credentials":
            lines.append(
                f"{label}: no se consultó; falta configurar sus credenciales "
                "de desarrollador en Aura.")
            failures.append(platform)
        elif result.status == "not_found":
            lines.append(f"{label}: no encontré ese canal.")
            verified = verified or result.verified
        elif result.status == "live":
            lines.append(f"{label}: {result.detail}")
            verified = verified or result.verified
            live = True
        elif result.status == "offline":
            lines.append(f"{label}: {result.detail}")
            verified = verified or result.verified
        else:
            lines.append(f"{label}: {result.detail}")
            failures.append(platform)
    if not verified:
        hint = (" Guarda las credenciales de las plataformas que quieras "
                "consultar en Personalización avanzada → Plataformas de "
                "streaming.")
        return SkillResult(
            False, [], f"No pude verificar el estado de «{name}».\n"
            + "\n".join(lines) + hint, "credentials_or_lookup_failed")
    summary = f"Estado actual de «{name}»:\n" + "\n".join(lines)
    if failures:
        summary += "\nEl resultado es parcial: no pude comprobar todas las plataformas."
    return SkillResult(True, [], summary, verified=True)


def _result(app, result, action: str) -> SkillResult:
    if result.status == "ambiguous":
        return SkillResult(
            False, list(result.alternatives), result.detail
            + " Opciones: " + "; ".join(result.alternatives),
            "ambiguous_channel", verified=result.verified)
    if result.status == "needs_credentials":
        return SkillResult(False, [], result.detail, "credentials_missing")
    opened_urls = []
    if (action in {"channel", "clips", "vod"} and result.url
            and result.status not in {"offline", "live"}):
        try:
            app._open_verified_platform_url(result.url)
            opened_urls.append(result.url)
        except (OSError, ValueError, social_resolvers.ResolverError) as exc:
            return SkillResult(False, [],
                               f"{result.detail} No pude abrir el enlace: {exc}",
                               "open_failed", verified=result.verified)
    if result.status == "not_found" and action not in {"channel", "clips", "vod"}:
        return SkillResult(False, [], result.detail, "not_found")
    return SkillResult(
        result.status in {"live", "offline", "resolved", "not_found"},
        opened_urls, result.detail,
        None if result.status in {"live", "offline", "resolved", "not_found"}
        else result.status,
        verified=result.verified)
