"""Comprueba conexiones de integraciones y devuelve identidad sin credenciales.

Ningún token, refresh token ni secreto OAuth se incluye en la respuesta. Las
cadenas de error se limpian y se enmascaran los secretos usados por si un
proveedor o una excepción los devolvieran por accidente.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import requests

from aura.dates_es import get_zone
from aura.github_integration import GitHubClient
from aura.google_readonly import GoogleReadOnlyClient
from aura.integration_oauth import refresh_if_expiring
from aura.integrations import (
    NOTION_API,
    NOTION_VERSION,
    IntegrationError,
    _request,
    list_notion_data_sources,
    list_ticktick_projects,
    search_notion_pages,
)

SERVICES = (
    "notion", "ticktick", "gmail", "google_calendar",
    "microsoft_calendar", "github",
)
LABELS = {
    "notion": "Notion",
    "ticktick": "TickTick",
    "gmail": "Gmail",
    "google_calendar": "Google Calendar",
    "microsoft_calendar": "Microsoft Calendar",
    "github": "GitHub",
}


def _clean(value: Any, used_secrets: tuple[str, ...] = ()) -> str:
    text = " ".join(str(value or "").split())[:320]
    for secret in used_secrets:
        if isinstance(secret, str) and len(secret.strip()) >= 4:
            text = text.replace(secret.strip(), "••••")
    return text


def _result(ok: bool, *, identity: str = "", detail: str = "",
            error: str = "", used_secrets: tuple[str, ...] = ()) -> dict[str, Any]:
    return {
        "ok": bool(ok),
        "identity": _clean(identity, used_secrets),
        "detail": _clean(detail, used_secrets),
        "error": _clean(error, used_secrets),
    }


def _enabled(settings: Any, service: str) -> bool:
    try:
        integrations = settings.get("integrations", {}) or {}
    except Exception:
        return False
    return isinstance(integrations, dict) and integrations.get(service) is True


def _notion_workspace(token: str) -> str:
    """Nombre del espacio de trabajo del bot de Notion, si la API lo expone."""
    session = requests.Session()
    session.headers.update({
        "Authorization": f"Bearer {token}",
        "Notion-Version": NOTION_VERSION,
    })
    try:
        data = _request(session, "Notion", "GET", NOTION_API + "/users/me")
    except Exception:
        return ""
    if not isinstance(data, dict):
        return ""
    bot = data.get("bot")
    workspace = bot.get("workspace_name") if isinstance(bot, dict) else ""
    return str(workspace or data.get("name") or "")


def check_integration(service: str, settings: Any, secrets: Any) -> dict[str, Any]:
    """Prueba la conexión guardada de ``service`` y devuelve su identidad."""
    if service not in SERVICES:
        return _result(False, error="La integración solicitada no es válida.")
    label = LABELS[service]
    if not _enabled(settings, service):
        return _result(False, error=f"{label} no está conectada.")

    used_secrets: list[str] = []

    def _secret(name: str) -> str:
        value = secrets.get_integration_secret(name)
        value = str(value or "").strip()
        if value:
            used_secrets.append(value)
        return value

    def _oauth_token(name: str) -> str:
        token = _secret(name)
        if not token:
            return ""
        refreshed = refresh_if_expiring(name, secrets)
        refreshed = str(refreshed or "").strip()
        if refreshed and refreshed not in used_secrets:
            used_secrets.append(refreshed)
        return refreshed or token

    try:
        if service == "github":
            token = _secret("github")
            if not token:
                return _result(
                    False,
                    error="Falta el token guardado de GitHub. Vuelve a conectar la cuenta.",
                )
            info = GitHubClient(token).validate()
            login = str(info.get("login") or "").strip()
            name = str(info.get("name") or "").strip()
            identity = f"@{login}" + (f" · {name}" if name else "")
            return _result(
                True,
                identity=identity,
                detail="Token válido · cuenta verificada en GitHub.",
                used_secrets=tuple(used_secrets),
            )

        if service == "notion":
            token = _secret("notion")
            if not token:
                return _result(
                    False,
                    error="Falta el token guardado de Notion. Vuelve a conectar la cuenta.",
                )
            pages = search_notion_pages(token)
            sources = list_notion_data_sources(token)
            workspace = _notion_workspace(token).strip()
            identity = f"Notion · {workspace}" if workspace else "Cuenta de Notion"
            if pages or sources:
                detail = (f"{len(pages)} página(s) y {len(sources)} "
                          "base(s) accesibles.")
            else:
                detail = ("Token válido; comparte al menos una página o base "
                          "con la integración.")
            return _result(
                True,
                identity=identity,
                detail=detail,
                used_secrets=tuple(used_secrets),
            )

        if service == "ticktick":
            token = _oauth_token("ticktick")
            if not token:
                return _result(
                    False,
                    error="Falta la autorización guardada de TickTick. Vuelve a conectar la cuenta.",
                )
            projects = list_ticktick_projects(token)
            return _result(
                True,
                identity="Cuenta de TickTick",
                detail=f"{len(projects)} lista(s) de tareas accesibles.",
                used_secrets=tuple(used_secrets),
            )

        if service == "gmail":
            token = _oauth_token("gmail")
            if not token:
                return _result(
                    False,
                    error="Falta la autorización guardada de Gmail. Vuelve a conectar la cuenta.",
                )
            count, _messages = GoogleReadOnlyClient(token).unread_mail(limit=1)
            return _result(
                True,
                identity="Cuenta de Google · Gmail",
                detail=(f"Solo lectura · {count} correo(s) sin leer "
                        "(estimación de Gmail)."),
                used_secrets=tuple(used_secrets),
            )

        if service == "google_calendar":
            token = _oauth_token("google_calendar")
            if not token:
                return _result(
                    False,
                    error="Falta la autorización guardada de Google Calendar. Vuelve a conectar la cuenta.",
                )
            try:
                zone = get_zone(str(settings.get("timezone") or "America/Santiago"))
            except Exception:
                zone = timezone.utc
            now = datetime.now(zone)
            events = GoogleReadOnlyClient(token).upcoming_events(
                start=now, end=now + timedelta(hours=24), limit=1)
            return _result(
                True,
                identity="Cuenta de Google · Calendar",
                detail=("Solo lectura · con eventos en las próximas 24 h."
                        if events else
                        "Solo lectura · sin eventos en las próximas 24 h."),
                used_secrets=tuple(used_secrets),
            )

        if service == "microsoft_calendar":
            token = _oauth_token("microsoft_calendar")
            if not token:
                return _result(
                    False,
                    error="Falta la autorización guardada de Microsoft Calendar. Vuelve a conectar la cuenta.",
                )
            return _result(
                True,
                identity="Cuenta de Microsoft · Calendar",
                detail="Solo lectura · autorización guardada (sin consulta remota).",
                used_secrets=tuple(used_secrets),
            )
    except (IntegrationError, ValueError) as exc:
        message = str(exc).strip() or f"No se pudo comprobar la conexión con {label}."
        return _result(False, error=message, used_secrets=tuple(used_secrets))
    except Exception:
        return _result(
            False,
            error=f"No se pudo comprobar la conexión con {label}. Inténtalo otra vez.",
            used_secrets=tuple(used_secrets),
        )
    return _result(False, error="La integración solicitada no es válida.")
