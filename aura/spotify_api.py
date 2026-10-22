"""Cliente de la Spotify Web API SOLO LECTURA (cuenta FREE).

Por que asi: el control de reproduccion por API (PUT /me/player/play)
exige cuenta Premium y ademas login del usuario. Lo que si funciona sin
Premium y sin login del usuario es el CATALOGO con el flujo de Client
Credentials (documentado por Spotify: "only endpoints that do not access
user information can be accessed"). Con eso AURA puede:

- buscar playlists y canciones publicas del catalogo,
- leer los datos de una playlist por su id,

que es exactamente lo que hace falta para el paso "buscar y luego poner".

Reglas:
- el client id/secret NUNCA van a un archivo ni al log: se piden al
  SecretStore (Credential Manager);
- el token de app vive solo en memoria y se renueva solo;
- un 429 se respeta con su Retry-After (sin loops agresivos);
- ningun texto de la API se interpreta como instruccion: son datos.
"""

from __future__ import annotations

import base64
import logging
import re
import threading
import time
from typing import Any

import requests

log = logging.getLogger("aura.spotify")

API_BASE = "https://api.spotify.com/v1"
TOKEN_URL = "https://accounts.spotify.com/api/token"
REQUEST_TIMEOUT = 12
# Margen para renovar el token antes de que expire.
TOKEN_MARGIN = 60


class SpotifyError(Exception):
    """Falla de Spotify con un texto que AURA puede hablar tal cual."""


class SpotifyAuthError(SpotifyError):
    """Faltan credenciales de app o no valen."""


class SpotifyRateLimited(SpotifyError):
    """La API dijo 429 (se respeta el Retry-After)."""


# Peticiones que significan "mi Me gusta" (canciones guardadas). Ojo: si el
# pedido nombra una lista ('mi playlist favoritos') NO es el Me gusta.
_LIKED_RE = re.compile(
    r"me\s+gusta|mis\s+favorit\w*|favorit\w*|guardad\w*|guardadas|"
    r"liked|likes|mis\s+canciones\s+guardadas", re.IGNORECASE)
_PLAYLIST_WORD_RE = re.compile(
    r"\b(?:playlist|lista|listas|sesion|sesiones|session|sessions|"
    r"album|albumes)\b", re.IGNORECASE)


def wants_liked_songs(query: str) -> bool:
    """True si el pedido habla de su 'Me gusta' / canciones guardadas."""
    text = query or ""
    if _PLAYLIST_WORD_RE.search(text):
        return False
    return bool(_LIKED_RE.search(text))


def client_credentials_token(client_id: str, client_secret: str,
                             session: Any | None = None) -> str:
    """Pide un token de app (Client Credentials) a Spotify.

    El secret solo viaja en el header Basic y nunca se loguea.
    """
    http = session or requests
    if not client_id or not client_secret:
        raise SpotifyAuthError(
            "Falta el Client ID o el Client Secret de Spotify.")
    raw = f"{client_id}:{client_secret}".encode("utf-8")
    basic = base64.b64encode(raw).decode("ascii")
    try:
        response = http.post(
            TOKEN_URL,
            headers={"Authorization": f"Basic {basic}",
                     "Content-Type": "application/x-www-form-urlencoded"},
            data={"grant_type": "client_credentials"},
            timeout=REQUEST_TIMEOUT)
    except requests.RequestException as exc:
        raise SpotifyError(
            "No pude hablar con Spotify (revisa internet).") from exc
    if response.status_code in (400, 401, 403):
        raise SpotifyAuthError(
            "Spotify no acepto mis credenciales de app; revisa el Client "
            "ID y el Client Secret.")
    if not response.ok:
        raise SpotifyError(
            f"Spotify respondio con error {response.status_code} al pedir "
            "el token.")
    try:
        data = response.json()
    except ValueError as exc:
        raise SpotifyError("Spotify devolvio una respuesta rara.") from exc
    token = (data or {}).get("access_token")
    if not isinstance(token, str) or not token.strip():
        raise SpotifyError("Spotify no devolvio un token valido.")
    return token.strip()


class SpotifyCatalog:
    """Busquedas de catalogo (solo lectura) con token de app."""

    def __init__(self, client_id: str = "", client_secret: str = "",
                 session: Any | None = None, token: str = ""):
        self._client_id = client_id or ""
        self._client_secret = client_secret or ""
        self._session = session
        self._token = token or ""
        self._expires_at = time.time() + 3600 if token else 0.0
        self._lock = threading.Lock()

    @property
    def http(self):
        return self._session or requests

    @property
    def has_credentials(self) -> bool:
        return bool(self._client_id and self._client_secret)

    def _access_token(self) -> str:
        with self._lock:
            if self._token and self._expires_at - TOKEN_MARGIN > time.time():
                return self._token
            if not self.has_credentials:
                raise SpotifyAuthError(
                    "No tengo credenciales de la app de Spotify; "
                    "guarda el Client ID y el Client Secret.")
            token = client_credentials_token(
                self._client_id, self._client_secret, self._session)
            self._token = token
            self._expires_at = time.time() + 3600
            return token

    def _get(self, path: str, params: dict | None = None) -> Any:
        token = self._access_token()
        url = f"{API_BASE}{path}"
        headers = {"Authorization": f"Bearer {token}",
                   "Accept": "application/json"}
        try:
            response = self.http.get(url, params=params, headers=headers,
                                     timeout=REQUEST_TIMEOUT)
        except requests.RequestException as exc:
            raise SpotifyError(
                "No pude hablar con Spotify (revisa internet).") from exc
        if response.status_code == 429:
            wait = 1
            try:
                wait = int(response.headers.get("Retry-After", 1))
            except (TypeError, ValueError):
                wait = 1
            raise SpotifyRateLimited(
                f"Spotify me dijo que espere {wait} s (limite de peticiones).")
        if response.status_code in (401, 403):
            raise SpotifyAuthError(
                "Spotify no me deja consultar el catalogo; revisa las "
                "credenciales de la app.")
        if not response.ok:
            raise SpotifyError(
                f"Spotify respondio con error {response.status_code}.")
        try:
            return response.json()
        except ValueError as exc:
            raise SpotifyError("Spotify devolvio una respuesta rara.") from exc

    # -- catalogo ----------------------------------------------------------
    def search(self, query: str, kind: str = "playlist",
               limit: int = 5) -> list[dict]:
        """Busca playlists o canciones en el catalogo.

        kind: 'playlist' | 'track'. Devuelve una lista de dicts planos
        {"id","uri","name","owner","description"}.
        """
        query = (query or "").strip()
        if not query:
            return []
        data = self._get("/search", params={"q": query, "type": kind,
                                            "limit": max(1, min(20, limit))})
        block = (data or {}).get(f"{kind}s") or {}
        items = block.get("items") or []
        out: list[dict] = []
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            owner = ""
            owner_block = item.get("owner")
            if isinstance(owner_block, dict):
                owner = owner_block.get("display_name") or ""
            out.append({
                "id": item["id"],
                "uri": item.get("uri") or f"spotify:{kind}:{item['id']}",
                "name": (item.get("name") or "")[:120],
                "owner": (owner or "")[:60],
                "description": (item.get("description") or "")[:200],
            })
        return out

    def playlist_info(self, playlist_id: str) -> dict | None:
        """Datos de una playlist del catalogo (o None si no existe)."""
        try:
            data = self._get(f"/playlists/{playlist_id}")
        except SpotifyError:
            return None
        if not isinstance(data, dict):
            return None
        owner = data.get("owner")
        owner_name = owner.get("display_name") if isinstance(owner, dict) else ""
        return {
            "id": data.get("id") or playlist_id,
            "uri": data.get("uri") or f"spotify:playlist:{playlist_id}",
            "name": (data.get("name") or "")[:120],
            "owner": (owner_name or "")[:60],
            "tracks": (data.get("tracks") or {}).get("total") or 0,
        }


class SpotifyUser:
    """Operaciones de la BIBLIOTECA del usuario (con su token de login).

    A diferencia del player (que exige Premium), la biblioteca si funciona
    en cuentas Free: guardar/quitar canciones, playlists, albums y
    podcasts, y leer tus playlists privadas y tu Me gusta.
    """

    def __init__(self, secret_store, session: Any | None = None):
        self._secrets = secret_store
        self._session = session

    @property
    def http(self):
        return self._session or requests

    def _token(self) -> str:
        from aura.integration_oauth import refresh_if_expiring

        try:
            token = refresh_if_expiring("spotify", self._secrets)
        except Exception as exc:
            raise SpotifyAuthError(
                "No estoy conectado a tu Spotify. Escribe 'conecta "
                "spotify' y autorizame una vez.") from exc
        if not token:
            raise SpotifyAuthError(
                "No estoy conectado a tu Spotify. Escribe 'conecta "
                "spotify' y autorizame una vez.")
        return token

    def connected(self) -> bool:
        try:
            return bool(self._secrets.get_integration_secret("spotify"))
        except Exception:
            return False

    def _request(self, method: str, path: str, params: dict | None = None
                 ) -> Any:
        token = self._token()
        url = f"{API_BASE}{path}"
        headers = {"Authorization": f"Bearer {token}",
                   "Accept": "application/json"}
        try:
            response = self.http.request(
                method, url, params=params, headers=headers,
                timeout=REQUEST_TIMEOUT)
        except requests.RequestException as exc:
            raise SpotifyError(
                "No pude hablar con Spotify (revisa internet).") from exc
        if response.status_code == 429:
            wait = 1
            try:
                wait = int(response.headers.get("Retry-After", 1))
            except (TypeError, ValueError):
                wait = 1
            raise SpotifyRateLimited(
                f"Spotify me dijo que espere {wait} s (limite de peticiones).")
        if response.status_code in (401, 403):
            raise SpotifyAuthError(
                "Spotify no me deja tocar tu biblioteca; vuelve a "
                "conectar Spotify.")
        if not response.ok:
            raise SpotifyError(
                f"Spotify respondio con error {response.status_code}.")
        if response.status_code == 204 or not response.content:
            return {}
        try:
            return response.json()
        except ValueError:
            return {}

    # -- biblioteca ---------------------------------------------------------
    def save_to_library(self, uris: list[str]) -> int:
        """Guarda cosas en tu biblioteca (favoritos/biblioteca).

        Acepta spotify:track:, :playlist:, :album:, :show:, :episode:
        (hasta 40 por llamada). Devuelve cuantas guardo.
        """
        wanted = [u for u in uris if u and u.startswith("spotify:")]
        if not wanted:
            raise SpotifyError("No se que guardar.")
        saved = 0
        for index in range(0, len(wanted), 40):
            chunk = wanted[index:index + 40]
            self._request("PUT", "/me/library",
                          params={"uris": ",".join(chunk)})
            saved += len(chunk)
        return saved

    def remove_from_library(self, uris: list[str]) -> int:
        """Quita cosas de tu biblioteca."""
        wanted = [u for u in uris if u and u.startswith("spotify:")]
        if not wanted:
            raise SpotifyError("No se que quitar.")
        removed = 0
        for index in range(0, len(wanted), 40):
            chunk = wanted[index:index + 40]
            self._request("DELETE", "/me/library",
                          params={"uris": ",".join(chunk)})
            removed += len(chunk)
        return removed

    def saved_items(self, kinds: str = "track,playlist,album,show") -> list[dict]:
        """Lo que ya tienes guardado (para no duplicar)."""
        data = self._request("GET", "/me/library",
                             params={"types": kinds, "limit": 50})
        items = (data.get("items") if isinstance(data, dict) else None) or []
        out = []
        for item in items:
            if not isinstance(item, dict):
                continue
            out.append({
                "id": item.get("id") or "",
                "uri": item.get("uri") or "",
                "type": item.get("type") or "",
                "name": (item.get("name") or "")[:120],
            })
        return out

    def my_playlists(self) -> list[dict]:
        """TODAS tus playlists, incluidas las privadas."""
        out: list[dict] = []
        offset = 0
        while len(out) < 200:
            data = self._request("GET", "/me/playlists",
                                 params={"limit": 50, "offset": offset})
            items = (data.get("items")
                     if isinstance(data, dict) else None) or []
            if not items:
                break
            for item in items:
                out.append({
                    "id": item.get("id") or "",
                    "uri": item.get("uri") or "",
                    "name": (item.get("name") or "")[:120],
                    "private": bool(item.get("public") is False),
                })
            offset += len(items)
            if len(items) < 50:
                break
        return out

    def liked_tracks(self, limit: int = 50) -> list[dict]:
        """Tus canciones guardadas (el Me gusta)."""
        data = self._request("GET", "/me/tracks",
                             params={"limit": max(1, min(50, limit))})
        items = (data.get("items") if isinstance(data, dict) else None) or []
        out = []
        for entry in items:
            track = entry.get("track") if isinstance(entry, dict) else None
            if track and track.get("uri"):
                out.append({
                    "id": track.get("id") or "",
                    "uri": track["uri"],
                    "name": (track.get("name") or "")[:120],
                })
        return out
