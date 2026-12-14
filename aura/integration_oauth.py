"""OAuth endpoints used by Aura's local account integrations."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode, urlsplit

import requests

from aura.integrations import IntegrationError

REQUEST_TIMEOUT = 15
NOTION_OAUTH_VERSION = "2026-03-11"
NOTION_AUTHORIZE_URL = "https://api.notion.com/v1/oauth/authorize"
NOTION_TOKEN_URL = "https://api.notion.com/v1/oauth/token"
TICKTICK_AUTHORIZE_URL = "https://ticktick.com/oauth/authorize"
TICKTICK_TOKEN_URL = "https://ticktick.com/oauth/token"
SPOTIFY_AUTHORIZE_URL = "https://accounts.spotify.com/authorize"
SPOTIFY_TOKEN_URL = "https://accounts.spotify.com/api/token"
YOUTUBE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
YOUTUBE_TOKEN_URL = "https://oauth2.googleapis.com/token"
MICROSOFT_TOKEN_URL = (
    "https://login.microsoftonline.com/common/oauth2/v2.0/token")
# Lo justo para que AURA toque TU biblioteca: buscar en el catalogo,
# guardar/quitar cosas de tus favoritos y leer tus playlists privadas.
# (El control del REPRODUCTOR por API exige Premium: eso lo hace AURA
# contra el cliente de escritorio, no la API.)
SPOTIFY_SCOPES = (
    "user-library-modify user-library-read user-follow-modify "
    "playlist-modify-public playlist-modify-private "
    "user-read-playback-state"
)
YOUTUBE_SCOPES = "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.force-ssl"
GOOGLE_SCOPES = {
    "gmail": "https://www.googleapis.com/auth/gmail.metadata",
    "google_calendar": "https://www.googleapis.com/auth/calendar.readonly",
    "google_drive": "https://www.googleapis.com/auth/drive.readonly",
    "youtube": YOUTUBE_SCOPES,
}


class OAuthError(IntegrationError):
    """An OAuth error safe to show in AURA's local UI."""


def authorization_url(service: str, client_id: str,
                      redirect_uri: str, state: str) -> str:
    service = str(service or "").strip().lower()
    if service == "notion":
        endpoint = NOTION_AUTHORIZE_URL
        params = {
            "owner": "user",
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "state": state,
        }
    elif service == "ticktick":
        endpoint = TICKTICK_AUTHORIZE_URL
        params = {
            "client_id": client_id,
            "scope": "tasks:read tasks:write",
            "state": state,
            "redirect_uri": redirect_uri,
            "response_type": "code",
        }
    elif service == "spotify":
        endpoint = SPOTIFY_AUTHORIZE_URL
        params = {
            "client_id": client_id,
            "response_type": "code",
            "redirect_uri": redirect_uri,
            "scope": SPOTIFY_SCOPES,
            "state": state,
        }
    elif service in {"gmail", "google_calendar", "google_drive", "youtube"}:
        endpoint = YOUTUBE_AUTHORIZE_URL
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": GOOGLE_SCOPES.get(service, YOUTUBE_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
            "state": state,
        }
    else:
        raise ValueError("integracion desconocida")
    return f"{endpoint}?{urlencode(params)}"

def exchange_code(service: str, client_id: str, client_secret: str,
                  code: str, redirect_uri: str) -> dict[str, Any]:
    service = str(service or "").strip().lower()
    if service == "notion":
        response = _post_token(
            NOTION_TOKEN_URL, service, client_id, client_secret,
            json={"grant_type": "authorization_code", "code": code,
                  "redirect_uri": redirect_uri},
            headers={"Notion-Version": NOTION_OAUTH_VERSION})
    elif service == "ticktick":
        response = _post_token(
            TICKTICK_TOKEN_URL, service, client_id, client_secret,
            data={"grant_type": "authorization_code", "code": code,
                  "redirect_uri": redirect_uri})
    elif service == "spotify":
        response = _post_token(
            SPOTIFY_TOKEN_URL, service, client_id, client_secret,
            data={"grant_type": "authorization_code", "code": code,
                  "redirect_uri": redirect_uri})
    elif service in {"gmail", "google_calendar", "google_drive", "youtube"}:
        response = _post_token(
            YOUTUBE_TOKEN_URL, service, client_id, client_secret,
            data={"grant_type": "authorization_code", "code": code,
                  "redirect_uri": redirect_uri})
    else:
        raise ValueError("integracion desconocida")
    return _validate_tokens(response, service)


def start_broker_flow(broker_url: str, broker_key: str, flow_id: str,
                      local_state: str, redirect_uri: str) -> str:
    """Ask Aura's hosted broker to build a TickTick authorization URL."""
    if len((broker_key or "").strip()) < 32:
        raise OAuthError("La clave del servicio de Aura no es válida.")
    endpoint = _broker_endpoint(broker_url, "v1/start")
    try:
        response = requests.post(
            endpoint,
            json={"flow_id": flow_id, "local_state": local_state,
                  "redirect_uri": redirect_uri},
            headers={"Authorization": f"Bearer {broker_key}"},
            timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise OAuthError(
            "No se pudo contactar el servicio seguro de autorización de Aura."
        ) from exc
    data = _broker_json(response, "iniciar la autorización")
    authorize_url = data.get("authorize_url")
    if not isinstance(authorize_url, str):
        raise OAuthError("El servicio de Aura devolvió una respuesta inválida.")
    parsed = urlsplit(authorize_url)
    if (parsed.scheme != "https" or parsed.hostname != "ticktick.com"
            or parsed.path != "/oauth/authorize"):
        raise OAuthError("El servicio de Aura devolvió un enlace inválido.")
    return authorize_url


def _broker_endpoint(base_url: str, path: str) -> str:
    from urllib.parse import urlsplit

    value = (base_url or "").strip().rstrip("/")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError as exc:
        raise OAuthError("La dirección del servicio de Aura no es válida.") \
            from exc
    if (parsed.scheme != "https" or not parsed.hostname
            or parsed.username or parsed.password or parsed.query
            or parsed.fragment or (port is not None
                                  and not 1 <= port <= 65535)):
        raise OAuthError("La dirección del servicio de Aura no es válida.")
    return f"{value}/{path}"


def _broker_json(response, action: str) -> dict[str, Any]:
    if not response.ok:
        if response.status_code == 503:
            raise OAuthError(
                "El servicio seguro de Aura aún no está configurado.")
        raise OAuthError(
            f"No se pudo {action} (HTTP {response.status_code}).")
    try:
        data = response.json()
    except ValueError as exc:
        raise OAuthError(
            "El servicio de Aura devolvió una respuesta inválida.") from exc
    if not isinstance(data, dict):
        raise OAuthError("El servicio de Aura devolvió una respuesta inválida.")
    return data


def refresh_access_token(service: str, client_id: str, client_secret: str,
                         refresh_token: str) -> dict[str, Any]:
    payload = {"grant_type": "refresh_token", "refresh_token": refresh_token}
    if service == "notion":
        response = _post_token(
            NOTION_TOKEN_URL, service, client_id, client_secret, json=payload,
            headers={"Notion-Version": NOTION_OAUTH_VERSION})
    elif service == "ticktick":
        response = _post_token(
            TICKTICK_TOKEN_URL, service, client_id, client_secret,
            data=payload)
    elif service == "spotify":
        response = _post_token(
            SPOTIFY_TOKEN_URL, service, client_id, client_secret,
            data=payload)
    elif service in {"youtube", "gmail", "google_calendar"}:
        response = _post_token(
            YOUTUBE_TOKEN_URL, service, client_id, client_secret,
            data=payload)
    elif service == "microsoft_calendar":
        payload["scope"] = "offline_access Calendars.Read"
        response = _post_token(
            MICROSOFT_TOKEN_URL, service, client_id, "",
            data=payload)
    else:
        raise ValueError("integracion desconocida")
    return _validate_tokens(response, service)


def refresh_if_expiring(service: str, secret_store) -> str:
    """Refresh an OAuth credential shortly before expiry, if it can be refreshed."""
    access_token = secret_store.get_integration_secret(service)
    expiry = secret_store.get_integration_oauth_expiry(service)
    if not access_token:
        return ""
    if not isinstance(expiry, int) or expiry > int(time.time()) + 90:
        return access_token

    refresh_token = secret_store.get_integration_oauth_refresh(service)
    client = secret_store.get_integration_oauth_client(service)
    if not refresh_token or not client:
        raise OAuthError(
            f"{_service_name(service)}: la autorización venció; "
            "vuelve a conectar la cuenta.")
    tokens = refresh_access_token(
        service, client[0], client[1], refresh_token)
    secret_store.set_integration_oauth_tokens(
        service, tokens["access_token"],
        tokens.get("refresh_token", refresh_token),
        tokens.get("expires_in"))
    return tokens["access_token"]


def _post_token(url: str, service: str, client_id: str, client_secret: str,
                **kwargs) -> dict[str, Any]:
    try:
        if service in {"youtube", "gmail", "google_calendar"}:
            # Google's OAuth token endpoint expects these fields in the form
            # body; HTTP Basic authentication is not its documented client auth.
            data = dict(kwargs.pop("data", {}) or {})
            data["client_id"] = client_id
            if client_secret:
                data["client_secret"] = client_secret
            response = requests.post(
                url, data=data, timeout=REQUEST_TIMEOUT, **kwargs)
        elif service == "microsoft_calendar":
            data = dict(kwargs.pop("data", {}) or {})
            data["client_id"] = client_id
            data.setdefault("scope", "offline_access Calendars.Read")
            response = requests.post(
                url, data=data, timeout=REQUEST_TIMEOUT, **kwargs)
        else:
            response = requests.post(
                url, auth=(client_id, client_secret), timeout=REQUEST_TIMEOUT,
                **kwargs)
    except requests.RequestException as exc:
        raise OAuthError(
            f"{_service_name(service)}: no se pudo completar la conexión. "
            "Revisa internet e inténtalo de nuevo.") from exc
    if not response.ok:
        raise OAuthError(
            f"{_service_name(service)} rechazó la autorización "
            f"(HTTP {response.status_code}). Revisa la app OAuth y su URI "
            "de retorno.")
    try:
        data = response.json()
    except ValueError as exc:
        raise OAuthError(
            f"{_service_name(service)} devolvió una respuesta inválida.") from exc
    if not isinstance(data, dict):
        raise OAuthError(
            f"{_service_name(service)} devolvió una respuesta inválida.")
    return data


def _validate_tokens(data: dict[str, Any], service: str) -> dict[str, Any]:
    access_token = data.get("access_token")
    if not isinstance(access_token, str) or not access_token.strip():
        raise OAuthError(
            f"{_service_name(service)} no devolvió un token válido.")
    result: dict[str, Any] = {"access_token": access_token.strip()}
    refresh_token = data.get("refresh_token")
    if isinstance(refresh_token, str) and refresh_token.strip():
        result["refresh_token"] = refresh_token.strip()
    expires_in = data.get("expires_in")
    if isinstance(expires_in, int) and not isinstance(expires_in, bool):
        result["expires_in"] = max(0, expires_in)
    return result


def _service_name(service: str) -> str:
    return {"notion": "Notion", "ticktick": "TickTick",
            "spotify": "Spotify", "youtube": "YouTube",
            "gmail": "Gmail", "google_calendar": "Google Calendar",
            "microsoft_calendar": "Microsoft Calendar"}.get(service, service)
