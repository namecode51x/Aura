"""OAuth endpoints used by the local Notion and TickTick integrations."""

from __future__ import annotations

import time
from typing import Any
from urllib.parse import urlencode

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
# Lo justo para que AURA toque TU biblioteca: buscar en el catalogo,
# guardar/quitar cosas de tus favoritos y leer tus playlists privadas.
# (El control del REPRODUCTOR por API exige Premium: eso lo hace AURA
# contra el cliente de escritorio, no la API.)
SPOTIFY_SCOPES = (
    "user-library-modify user-library-read user-follow-modify "
    "playlist-modify-public playlist-modify-private "
    "user-read-playback-state"
)


class OAuthError(IntegrationError):
    """An OAuth error safe to show in AURA's local UI."""


def authorization_url(service: str, client_id: str,
                      redirect_uri: str, state: str) -> str:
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
    else:
        raise ValueError("integracion desconocida")
    return f"{endpoint}?{urlencode(params)}"

def exchange_code(service: str, client_id: str, client_secret: str,
                  code: str, redirect_uri: str) -> dict[str, Any]:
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
    else:
        raise ValueError("integracion desconocida")
    return _validate_tokens(response, service)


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
            "spotify": "Spotify"}.get(service, service)
