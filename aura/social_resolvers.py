"""Verified Twitch, YouTube, and TikTok lookup helpers.

Platform links are opened only when they come from the platform API/feed or a
real web-search result. Fallbacks are fixed platform search pages, never
guessed channel or profile URLs.
"""

from __future__ import annotations

import difflib
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from urllib.parse import quote_plus, urlparse

import requests

from aura.launcher import normalize

TWITCH_TOKEN_URL = "https://id.twitch.tv/oauth2/token"
TWITCH_API = "https://api.twitch.tv/helix"
KICK_TOKEN_URL = "https://id.kick.com/oauth/token"
KICK_API = "https://api.kick.com/public/v1"
YOUTUBE_API = "https://www.googleapis.com/youtube/v3"
YOUTUBE_FEED = "https://www.youtube.com/feeds/videos.xml"
YOUTUBE_SEARCH = "https://www.youtube.com/results?search_query="
TWITCH_SEARCH = "https://www.twitch.tv/search?term="
TIKTOK_USER_SEARCH = "https://www.tiktok.com/search/user?q="
BING_RSS = "https://www.bing.com/search?format=rss&q="
REQUEST_TIMEOUT = 12


class ResolverError(RuntimeError):
    """Expected, user-safe lookup failure."""


@dataclass(frozen=True)
class Resolution:
    status: str
    title: str
    url: str
    detail: str
    alternatives: tuple[str, ...] = ()
    verified: bool = False
    platform_id: str = ""


@dataclass(frozen=True)
class YouTubeVideo:
    video_id: str
    title: str
    channel_id: str
    channel_title: str
    published_at: str = ""

    @property
    def url(self) -> str:
        return f"https://www.youtube.com/watch?v={self.video_id}"


def _request_json(response) -> dict:
    if response.status_code == 429:
        raise ResolverError("El servicio está limitando las consultas; "
                            "espera un momento y vuelve a intentarlo.")
    if response.status_code in (401, 403):
        raise ResolverError("El servicio rechazó las credenciales guardadas; "
                            "revísalas en la configuración.")
    if response.status_code != 200:
        raise ResolverError(
            f"El servicio respondió con el código {response.status_code}.")
    try:
        data = response.json()
    except (ValueError, TypeError) as exc:
        raise ResolverError("El servicio devolvió una respuesta inválida.") from exc
    if not isinstance(data, dict):
        raise ResolverError("El servicio devolvió una respuesta inválida.")
    return data


def _safe_platform_url(url: str, hosts: set[str]) -> str:
    try:
        parsed = urlparse(url)
        hostname = (parsed.hostname or "").lower()
        port = parsed.port
    except ValueError as exc:
        raise ResolverError("El servicio devolvió un enlace inválido.") from exc
    if (parsed.scheme != "https" or parsed.username or parsed.password
            or port not in (None, 443) or parsed.fragment
            or hostname not in hosts):
        raise ResolverError("El servicio devolvió un enlace que no pertenece "
                            "a la plataforma esperada.")
    return parsed.geturl()


def _best_matches(query: str, candidates: list[tuple[str, str, str]]
                  ) -> tuple[tuple[str, str, str] | None,
                             tuple[str, ...], float]:
    needle = normalize(query)
    scored: list[tuple[float, tuple[str, str, str]]] = []
    for candidate in candidates:
        title, identity, _url = candidate
        score = max(
            difflib.SequenceMatcher(None, needle, normalize(title)).ratio(),
            difflib.SequenceMatcher(None, needle, normalize(identity)).ratio(),
            1.0 if needle in {normalize(title), normalize(identity)} else 0.0,
        )
        scored.append((score, candidate))
    scored.sort(key=lambda item: (-item[0], normalize(item[1][0])))
    if not scored or scored[0][0] < 0.48:
        return None, (), 0.0
    best_score, best = scored[0]
    alternatives = tuple(
        candidate[0] for score, candidate in scored[1:4]
        if best_score - score <= 0.12)
    return best, alternatives, best_score


class TwitchResolver:
    def __init__(self, client_id: str, client_secret: str,
                 session=requests) -> None:
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.session = session
        self._token = ""
        self._token_expires_at = 0.0

    def resolve(self, name: str, action: str = "live") -> Resolution:
        if not self.client_id or not self.client_secret:
            return Resolution(
                "needs_credentials", name, "", "Para resolver canales de "
                "Twitch necesito el Client ID y Client Secret de una "
                "aplicación de Twitch. Puedes guardarlos con «guarda "
                "credenciales de Twitch ID SECRET».")
        query = name.strip()
        if not query:
            raise ResolverError("Dime el nombre del canal de Twitch.")
        token = self._access_token()
        data = self._get("/search/channels", token, {
            "query": query, "first": 10,
        })
        rows = data.get("data")
        if not isinstance(rows, list):
            raise ResolverError("Twitch devolvió una lista de canales inválida.")
        candidates = []
        by_title: dict[str, dict] = {}
        for row in rows:
            if not isinstance(row, dict):
                continue
            display = str(row.get("display_name") or "").strip()
            login = str(row.get("broadcaster_login") or "").strip()
            user_id = str(row.get("id") or "").strip()
            if (not display or not re.fullmatch(r"\d{1,20}", user_id)
                    or not re.fullmatch(r"[A-Za-z0-9_]{1,25}", login)):
                continue
            if login.casefold() in by_title:
                continue
            url = f"https://www.twitch.tv/{login}"
            try:
                url = _safe_platform_url(url, {"www.twitch.tv"})
            except ResolverError:
                continue
            candidates.append((display, login, url))
            by_title[login.casefold()] = row
        best, alternatives, score = _best_matches(query, candidates)
        if best is None or score < 0.62:
            return Resolution(
                "not_found", query,
                TWITCH_SEARCH + quote_plus(query),
                f"No pude confirmar un canal de Twitch llamado «{query}». "
                "Te dejo la búsqueda oficial para que elijas.")
        if alternatives:
            return Resolution(
                "ambiguous", best[0], "",
                "Encontré varios canales parecidos. ¿Cuál buscas?",
                (best[0], *alternatives), verified=True)

        row = by_title[best[1].casefold()]
        user_id = str(row["id"])
        if action == "channel":
            return Resolution("resolved", best[0], best[2],
                              f"Canal de Twitch verificado: {best[0]}.",
                              verified=True)
        if action in {"clips", "vod"}:
            path = "/clips" if action == "clips" else "/videos"
            params = {"broadcaster_id": user_id, "first": 5}
            if action == "vod":
                params["type"] = "archive"
            items = self._get(path, token, params).get("data")
            if not isinstance(items, list):
                raise ResolverError("Twitch devolvió una lista de videos inválida.")
            urls = []
            for item in items:
                if isinstance(item, dict):
                    link = item.get("url")
                    try:
                        urls.append(_safe_platform_url(
                            str(link or ""),
                            {"www.twitch.tv", "clips.twitch.tv"}))
                    except ResolverError:
                        continue
            if urls:
                return Resolution(
                    "resolved", best[0], urls[0],
                    f"Encontré {'clips' if action == 'clips' else 'VODs'} "
                    f"recientes de {best[0]}.", verified=True)
            return Resolution(
                "offline", best[0], best[2],
                f"No encontré {'clips' if action == 'clips' else 'VODs'} "
                f"recientes de {best[0]}. El canal sí está verificado.",
                verified=True)

        return self.stream_status(user_id, best[0], best[1], token=token)

    def stream_status(self, user_id: str, title: str, login: str,
                      *, token: str = "") -> Resolution:
        if not re.fullmatch(r"\d{1,20}", user_id):
            raise ResolverError("El identificador del canal de Twitch no es válido.")
        if not re.fullmatch(r"[A-Za-z0-9_]{1,25}", login):
            raise ResolverError("El nombre de acceso del canal no es válido.")
        access_token = token or self._access_token()
        stream_data = self._get(
            "/streams", access_token, {"user_id": user_id})
        streams = stream_data.get("data")
        if not isinstance(streams, list):
            raise ResolverError("Twitch devolvió un estado de directo inválido.")
        live = streams[0] if isinstance(streams, list) and streams else None
        url = _safe_platform_url(
            f"https://www.twitch.tv/{login}", {"www.twitch.tv"})
        if isinstance(live, dict):
            viewers = live.get("viewer_count")
            try:
                viewers = max(0, int(viewers))
            except (TypeError, ValueError):
                viewers = None
            detail = f"{title} está en vivo"
            if viewers is not None:
                detail += f" con {viewers} espectadores"
            return Resolution(
                "live", title, url, detail + ".",
                verified=True, platform_id=user_id)
        return Resolution(
            "offline", title, url,
            f"{title} no está en vivo. El canal está confirmado.",
            verified=True, platform_id=user_id)

    def _access_token(self) -> str:
        if self._token and time.monotonic() < self._token_expires_at:
            return self._token
        try:
            response = self.session.post(
                TWITCH_TOKEN_URL,
                data={"client_id": self.client_id,
                      "client_secret": self.client_secret,
                      "grant_type": "client_credentials"},
                timeout=REQUEST_TIMEOUT, allow_redirects=False)
        except requests.RequestException as exc:
            raise ResolverError("No pude conectar con Twitch. Revisa internet.") from exc
        data = _request_json(response)
        token = data.get("access_token")
        if not isinstance(token, str) or not token.strip():
            raise ResolverError("Twitch no devolvió un token válido.")
        self._token = token.strip()
        try:
            expires_in = max(60, int(data.get("expires_in", 3600)))
        except (TypeError, ValueError):
            expires_in = 3600
        refresh_margin = min(60, max(5, expires_in // 10))
        self._token_expires_at = time.monotonic() + expires_in - refresh_margin
        return self._token

    def _get(self, path: str, token: str, params: dict) -> dict:
        try:
            response = self.session.get(
                TWITCH_API + path, params=params,
                headers={"Client-Id": self.client_id,
                         "Authorization": "Bearer " + token},
                timeout=REQUEST_TIMEOUT, allow_redirects=False)
        except requests.RequestException as exc:
            raise ResolverError("No pude consultar Twitch. Revisa internet.") from exc
        return _request_json(response)


class KickResolver:
    """Resolve a Kick channel and its live status using Kick's public API."""

    def __init__(self, client_id: str, client_secret: str,
                 session=requests) -> None:
        self.client_id = (client_id or "").strip()
        self.client_secret = (client_secret or "").strip()
        self.session = session
        self._token = ""
        self._token_expires_at = 0.0

    def resolve(self, name: str) -> Resolution:
        if not self.client_id or not self.client_secret:
            return Resolution(
                "needs_credentials", name, "",
                "Kick necesita un Client ID y Client Secret de una app "
                "de desarrollador guardados en Aura.")
        slug = self._slug(name)
        if not slug:
            raise ResolverError("Dime el nombre o slug del canal de Kick.")
        token = self._access_token()
        try:
            response = self.session.get(
                f"{KICK_API}/channels",
                params={"slug": slug},
                headers={"Authorization": f"Bearer {token}"},
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise ResolverError(
                "No pude consultar Kick. Revisa internet.") from exc
        data = self._response_json(response)
        rows = data.get("data")
        if not isinstance(rows, list):
            raise ResolverError("Kick devolvió una lista de canales inválida.")
        channel = next(
            (row for row in rows
             if isinstance(row, dict)
             and str(row.get("slug", "")).casefold() == slug.casefold()),
            None,
        )
        url = f"https://kick.com/{slug}"
        if channel is None:
            return Resolution(
                "not_found", name, url,
                f"No encontré un canal de Kick con el slug «{slug}».",
                verified=True,
            )
        title = str(channel.get("slug") or slug)
        stream = channel.get("stream")
        if stream is None:
            return Resolution(
                "offline", title, url,
                f"{title} no está en directo en Kick. El canal está confirmado.",
                verified=True,
            )
        if not isinstance(stream, dict):
            raise ResolverError("Kick devolvió el estado del canal inválido.")
        if stream.get("is_live") is True:
            detail = f"{title} está en directo en Kick"
            viewers = stream.get("viewer_count")
            if isinstance(viewers, int) and not isinstance(viewers, bool) and viewers >= 0:
                detail += f" con {viewers} espectadores"
            stream_title = channel.get("stream_title")
            if isinstance(stream_title, str) and stream_title.strip():
                detail += f". Título: {stream_title.strip()[:180]}"
            return Resolution("live", title, url, detail + ".", verified=True)
        if stream.get("is_live") is not False:
            raise ResolverError("Kick no confirmó si el canal está en directo.")
        return Resolution(
            "offline", title, url,
            f"{title} no está en directo en Kick. El canal está confirmado.",
            verified=True,
        )

    @staticmethod
    def _slug(name: str) -> str:
        value = (name or "").strip()
        if not value:
            return ""
        if "://" in value:
            parsed = urlparse(value)
            if parsed.scheme != "https" or parsed.hostname not in {
                    "kick.com", "www.kick.com"}:
                raise ResolverError("El enlace proporcionado no es de Kick.")
            value = parsed.path.strip("/").split("/", 1)[0]
        value = value.removeprefix("@").strip()
        value = re.sub(r"\s+", "-", value.casefold())
        if not re.fullmatch(r"[a-z0-9_-]{1,25}", value):
            raise ResolverError(
                "El canal de Kick debe ser un slug válido de hasta 25 caracteres.")
        return value

    def _access_token(self) -> str:
        if self._token and time.monotonic() < self._token_expires_at:
            return self._token
        try:
            response = self.session.post(
                KICK_TOKEN_URL,
                data={
                    "grant_type": "client_credentials",
                    "client_id": self.client_id,
                    "client_secret": self.client_secret,
                },
                timeout=REQUEST_TIMEOUT,
                allow_redirects=False,
            )
        except requests.RequestException as exc:
            raise ResolverError(
                "No pude conectar con el servicio de autenticación de Kick.") from exc
        data = self._response_json(response)
        token = data.get("access_token")
        if not isinstance(token, str) or not token.strip():
            raise ResolverError("Kick no devolvió un token de aplicación válido.")
        self._token = token.strip()
        try:
            expires_in = max(60, int(data.get("expires_in", 3600)))
        except (TypeError, ValueError):
            expires_in = 3600
        self._token_expires_at = time.monotonic() + max(30, expires_in - 60)
        return self._token

    @staticmethod
    def _response_json(response) -> dict:
        if response.status_code == 429:
            raise ResolverError(
                "Kick está limitando las consultas; inténtalo en un momento.")
        if response.status_code in (401, 403):
            raise ResolverError(
                "Kick rechazó sus credenciales. Comprueba el Client ID y "
                "Client Secret guardados.")
        if response.status_code != 200:
            raise ResolverError(
                f"Kick respondió con el código HTTP {response.status_code}.")
        try:
            data = response.json()
        except (ValueError, TypeError) as exc:
            raise ResolverError(
                "Kick devolvió una respuesta inválida.") from exc
        if not isinstance(data, dict):
            raise ResolverError("Kick devolvió una respuesta inválida.")
        return data


class YouTubeResolver:
    def __init__(self, api_key: str = "", session=requests) -> None:
        self.api_key = (api_key or "").strip()
        self.session = session

    def resolve(self, query: str, action: str = "video") -> Resolution:
        query = query.strip()
        if not query:
            raise ResolverError("Dime el nombre del canal, artista o video.")
        if not self.api_key:
            fallback_query = (
                "último video " + query if action == "latest_video" else query)
            return Resolution(
                "search_fallback", query,
                YOUTUBE_SEARCH + quote_plus(fallback_query),
                "No tengo una clave de YouTube Data API para verificar el "
                "resultado. Abrí una búsqueda real de YouTube para que "
                "elijas; no adiviné un canal ni un video.")
        if action in {"channel", "latest_video"}:
            channel = self._search(query, "channel")
            if not channel:
                return self._not_found(query, "channel")
            item = channel[0]
            channel_id = str(
                (item.get("id") or {}).get("channelId") or "").strip()
            title = str((item.get("snippet") or {}).get("title") or "").strip()
            if (not re.fullmatch(r"UC[A-Za-z0-9_-]{20,30}", channel_id)
                    or not title):
                raise ResolverError("YouTube devolvió un canal incompleto.")
            if action == "channel":
                url = f"https://www.youtube.com/channel/{channel_id}"
                return Resolution("resolved", title, url,
                                  f"Canal de YouTube verificado: {title}.",
                                  verified=True)
            latest = self._latest_from_feed(channel_id, title)
            if latest is None:
                return Resolution(
                    "no_videos", title, "",
                    f"El canal {title} está verificado, pero no pude "
                    "confirmar un video reciente en su feed.",
                    verified=True)
            video_id, video_title = latest
            url = f"https://www.youtube.com/watch?v={video_id}"
            return Resolution(
                "resolved", video_title, url,
                f"Último video publicado por {title}: {video_title}.",
                verified=True)
        results = self._search(query, "video")
        if not results:
            return self._not_found(query, "video")
        candidates = []
        for item in results:
            video_id = str((item.get("id") or {}).get("videoId") or "").strip()
            snippet = item.get("snippet") or {}
            title = str(snippet.get("title") or "").strip()
            if not video_id or not title or not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id):
                continue
            url = f"https://www.youtube.com/watch?v={video_id}"
            candidates.append((title, str(snippet.get("channelTitle") or ""), url))
        best, alternatives, score = _best_matches(query, candidates)
        if best is None:
            return self._not_found(query, "video")
        if alternatives and score < 0.95:
            return Resolution("ambiguous", best[0], "",
                              "Encontré videos parecidos. ¿Cuál quieres?",
                              (best[0], *alternatives), verified=True)
        return Resolution("resolved", best[0], best[2],
                          f"Resultado verificado de YouTube: {best[0]}.",
                          verified=True)

    def search_videos(self, query: str, limit: int = 5) -> list[YouTubeVideo]:
        query = (query or "").strip()
        if not query:
            raise ResolverError("Dime qué tema quieres buscar en YouTube.")
        if not self.api_key:
            raise ResolverError(
                "Para buscar videos necesito una clave de YouTube Data API. "
                "Puedes guardarla con «guarda la clave de youtube ...».")
        if type(limit) is not int or not 1 <= limit <= 5:
            raise ResolverError("El límite de videos debe estar entre 1 y 5.")

        videos = []
        seen = set()
        for item in self._search(query, "video", max_results=limit):
            video_id = str((item.get("id") or {}).get("videoId") or "").strip()
            snippet = item.get("snippet") or {}
            title = str(snippet.get("title") or "").strip()
            channel_id = str(snippet.get("channelId") or "").strip()
            channel_title = str(snippet.get("channelTitle") or "").strip()
            if (not re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id)
                    or not title or not channel_title
                    or not re.fullmatch(r"UC[A-Za-z0-9_-]{20,30}",
                                        channel_id)
                    or video_id in seen):
                continue
            seen.add(video_id)
            videos.append(YouTubeVideo(
                video_id=video_id,
                title=title[:300],
                channel_id=channel_id,
                channel_title=channel_title[:200],
                published_at=str(snippet.get("publishedAt") or "")[:40],
            ))
        return videos

    def _search(self, query: str, kind: str, *,
                max_results: int = 5) -> list[dict]:
        params = {
            "part": "snippet", "q": query, "type": kind,
            "maxResults": max(1, min(5, max_results)),
            "key": self.api_key,
        }
        if kind == "video":
            params["order"] = "relevance"
        try:
            response = self.session.get(
                YOUTUBE_API + "/search", params=params,
                timeout=REQUEST_TIMEOUT, allow_redirects=False)
        except requests.RequestException as exc:
            raise ResolverError("No pude conectar con YouTube. Revisa internet.") from exc
        if response.status_code == 400:
            raise ResolverError("YouTube rechazó la clave o la consulta; "
                                "revisa la API key y su cuota.")
        data = _request_json(response)
        items = data.get("items")
        if not isinstance(items, list):
            raise ResolverError("YouTube devolvió una lista de resultados inválida.")
        return [item for item in items if isinstance(item, dict)]

    def _latest_from_feed(self, channel_id: str,
                          channel_title: str) -> tuple[str, str] | None:
        if not re.fullmatch(r"UC[A-Za-z0-9_-]{20,30}", channel_id):
            raise ResolverError("El identificador del canal de YouTube no es válido.")
        try:
            response = self.session.get(
                YOUTUBE_FEED, params={"channel_id": channel_id},
                timeout=REQUEST_TIMEOUT, allow_redirects=False)
        except requests.RequestException as exc:
            raise ResolverError("No pude consultar el feed de YouTube.") from exc
        if response.status_code != 200:
            raise ResolverError(
                f"El feed de YouTube respondió con código {response.status_code}.")
        try:
            root = ET.fromstring(response.content)
        except (ET.ParseError, TypeError) as exc:
            raise ResolverError("El feed de YouTube no tiene un formato válido.") from exc
        ns = {"atom": "http://www.w3.org/2005/Atom",
              "yt": "http://www.youtube.com/xml/schemas/2015"}
        for entry in root.findall("atom:entry", ns):
            entry_channel = entry.findtext("yt:channelId", default="", namespaces=ns)
            video_id = entry.findtext("yt:videoId", default="", namespaces=ns)
            title = entry.findtext("atom:title", default="", namespaces=ns)
            if (entry_channel == channel_id and video_id
                    and re.fullmatch(r"[A-Za-z0-9_-]{6,20}", video_id)):
                return video_id, title.strip() or f"Video de {channel_title}"
        return None

    @staticmethod
    def _not_found(query: str, kind: str) -> Resolution:
        fallback_query = ("canal " if kind == "channel" else "") + query
        return Resolution(
            "not_found", query, YOUTUBE_SEARCH + quote_plus(fallback_query),
            f"No pude confirmar ese {kind} en los resultados. Te dejo "
            "la búsqueda real de YouTube.")


class TikTokResolver:
    def __init__(self, session=requests) -> None:
        self.session = session

    def resolve(self, name: str) -> Resolution:
        query = name.strip()
        if not query:
            raise ResolverError("Dime el nombre o usuario de TikTok.")
        try:
            response = self.session.get(
                BING_RSS + quote_plus(f"site:tiktok.com/@ {query}"),
                headers={"User-Agent": "AuraDesktop/1.0"},
                timeout=REQUEST_TIMEOUT, allow_redirects=False)
        except requests.RequestException as exc:
            raise ResolverError("No pude buscar perfiles de TikTok. "
                                "Revisa internet.") from exc
        if response.status_code == 429:
            raise ResolverError("El buscador está limitando las consultas; "
                                "inténtalo más tarde.")
        if len(response.content or b"") > 1_000_000:
            raise ResolverError("El buscador devolvió demasiados datos.")
        candidates: list[tuple[str, str, str]] = []
        try:
            root = ET.fromstring(response.content) if response.status_code == 200 else None
        except (ET.ParseError, TypeError):
            root = None
        if root is not None:
            for item in root.findall("./channel/item"):
                title = (item.findtext("title") or "").strip()
                link = (item.findtext("link") or "").strip()
                try:
                    link = _safe_platform_url(link, {"www.tiktok.com"})
                except ResolverError:
                    continue
                path = urlparse(link).path
                match = re.fullmatch(r"/@([A-Za-z0-9._]{2,24})/?", path)
                parsed = urlparse(link)
                if match and not parsed.query and not parsed.fragment:
                    candidates.append((title or "@" + match.group(1),
                                       match.group(1), link))
        best, alternatives, score = _best_matches(query, candidates)
        if best is not None and score >= 0.72:
            if alternatives:
                return Resolution(
                    "ambiguous", best[0], "",
                    "Encontré varios perfiles parecidos. ¿Cuál buscas?",
                    (best[0], *alternatives), verified=True)
            return Resolution("resolved", best[0], best[2],
                              f"Perfil de TikTok encontrado en una búsqueda "
                              f"web: {best[0]}.", verified=True)
        return Resolution(
            "search_fallback", query,
            TIKTOK_USER_SEARCH + quote_plus(query),
            f"No pude verificar con certeza el perfil de «{query}». "
            "Abrí la búsqueda oficial de usuarios de TikTok.")


# -- webs por nombre ---------------------------------------------------------
# Servicios que viven en la web: si el usuario los pide por nombre y no son
# una app de su allowlist, lo correcto es abrir SU SITIO (verificado en
# vivo), nunca responder que «no está registrada».
WEB_SERVICES = frozenset({
    "amazon", "aliexpress", "canva", "chatgpt", "claude", "crunchyroll",
    "deezer", "disney", "dribbble", "drive", "duolingo", "ebay", "facebook",
    "gemini", "github", "gitlab", "gmail", "google", "grok", "hbo",
    "hotmail", "instagram", "linkedin", "maps", "mercadolibre", "netflix",
    "notion", "outlook", "perplexity", "pinterest", "prime video", "reddit",
    "shein", "soundcloud", "spotify", "stack overflow", "stackoverflow",
    "steam", "telegram", "temu", "tiktok", "todoist", "twitch", "twitter",
    "vimeo", "whatsapp", "x", "youtube",
})

_SERVICE_WORD_RE = re.compile(
    r"\b(?:pagina|paginas|web|sitio|portal|oficial|el|la|los|las|de|del)\b")
_DOMAIN_TOKEN_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,62}$")


def match_web_service(alias: str) -> str | None:
    """Nombre canónico del servicio web pedido por nombre, o None.

    «abre la web de TikTok», «abre chatgpt» o «abre Netflix app» caen aquí:
    el alias se normaliza (sin acentos ni muletillas de página/web) y si es
    una marca conocida se devuelve en forma canónica para `_open_site`.
    """
    candidate = " ".join(_SERVICE_WORD_RE.split(normalize(alias)))
    candidate = candidate.strip()
    if candidate in WEB_SERVICES:
        return candidate
    return None


def domain_guess_candidates(name: str) -> list[str]:
    """Dominios plausibles para un nombre simple de sitio, mejores primero.

    Solo tokens cortos alfanuméricos («shein» -> shein.com); cada candidato
    se verifica EN VIVO antes de abrirse, así que un fallo de DNS solo
    cuesta una comprobación y nunca una URL inventada.
    """
    token = (name or "").strip().lower()
    if not _DOMAIN_TOKEN_RE.match(token):
        return []
    return [f"{token}.com", f"{token}.org", f"{token}.net"]
