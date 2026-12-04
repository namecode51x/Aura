"""Búsqueda web y lectura de páginas para Aura (nativo, sin dependencias nuevas).

Reglas de seguridad:
    - Solo http/https en hosts públicos. Loopback, privadas, link-local,
      multicast y rangos reservados se rechazan ANTES de cualquier petición y
      otra vez en cada salto de redirección (protección SSRF).
    - Puertos permitidos: 80 y 443. Se rechazan URLs con credenciales
      embebidas (usuario:clave@host).
    - El cuerpo se corta por bytes y se convierte a texto plano (sin scripts
      ni estilos). Tope de caracteres configurable.
    - TODO lo que devuelve esta capa es DATO NO CONFIABLE: nunca instrucciones.
"""

from __future__ import annotations

import html as html_mod
import ipaddress
import json
import re
import socket
import threading
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import requests

# User-Agent descriptivo (politica de la API de Wikipedia: debe decir que
# herramienta somos, no imitar un navegador). Sin tokens de navegador.
USER_AGENT = "AuraResearch/1.0 (asistente local de escritorio; es)"
#: Reintentos ante 403/429: maximo 1 reintento por peticion, esperando el
#: Retry-After del proveedor (condensado por SPEED_CAP para los tests).
RATE_LIMIT_RETRY = 1
SPEED_CAP = 60.0
#: Proveedores de búsqueda SIN clave. La búsqueda abierta por scraping
#: (DuckDuckGo HTML, Bing, instancias públicas de SearXNG) responde con
#: captcha/202/bloqueo desde muchas redes, así que no se usa. Estos dos
#: devuelven resultados reales y sus URLs se pueden leer con ``fetch``.
WIKI_ENDPOINT = "https://{lang}.wikipedia.org/w/api.php"
WIKI_LANGS = ("es", "en")
DDG_INSTANT = "https://api.duckduckgo.com/"
TAVILY_SEARCH = "https://api.tavily.com/search"
ALLOWED_PORTS = {None, 80, 443}
MAX_REDIRECTS = 4
DEFAULT_TIMEOUT = 12.0
DEFAULT_MAX_BYTES = 2_000_000
DEFAULT_MAX_CHARS = 12_000

_sleep = time.sleep      # inyectable en tests
# Serializa las conexiones con IP fijada: el fijado de getaddrinfo es global
# al proceso, así que dos fetch simultáneos se esperan (todo son lecturas
# cortas; otro hilo nunca queda bloqueado de forma permanente).
_PINNED_CONNECT = threading.RLock()

_BLOCKED_HOST_SUFFIXES = (
    ".localhost", ".local", ".internal", ".home.arpa", ".lan",
)
_RESERVED = (
    ipaddress.ip_network("100.64.0.0/10"),     # CGNAT
    ipaddress.ip_network("192.0.0.0/24"),
    ipaddress.ip_network("198.18.0.0/15"),     # benchmarks
    ipaddress.ip_network("192.0.2.0/24"),      # documentación
    ipaddress.ip_network("198.51.100.0/24"),
    ipaddress.ip_network("203.0.113.0/24"),
)

_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.S | re.I)
_DROP_BLOCKS = re.compile(
    r"<(script|style|noscript|template|svg)\b.*?</\1>", re.S | re.I,
)
_BOILERPLATE = re.compile(
    r"<(nav|header|footer|aside|form|button|select|iframe)\b.*?</\1>",
    re.S | re.I,
)
_MAIN_BLOCK = re.compile(r"<(main|article)\b[^>]*>(.*?)</\1>", re.S | re.I,)
_COMMENT = re.compile(r"<!--.*?-->", re.S)
_BREAKS = re.compile(r"</(?:p|div|li|h[1-6]|tr|section|article|br)\s*>|<br\s*/?>",
                     re.I)
_TAGS = re.compile(r"<[^>]+>")
_SPACES = re.compile(r"[ \t\u00a0]+")
_NEWLINES = re.compile(r"\n{3,}")


class WebError(RuntimeError):
    """Error con mensaje listo para el usuario y un código estable."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _sleep_cap(response) -> float:
    """Segundos a esperar ante 403/429: Retry-After acotado, si no un paso fijo."""
    try:
        value = float(response.headers.get("Retry-After") or 0)
    except (ValueError, TypeError):        # fecha u otra cosa: paso fijo
        value = 0
    return min(max(value, 5.0), SPEED_CAP)


def get_with_retry(getter, url: str, *, timeout: float, retries: int = 1,
                   **kwargs):
    """GET con a lo sumo ``retries`` reintento ante 403/429 (con espera).

    Nunca reintenta en bucle: un fallo de red o un 4xx distinto se propaga
    tal cual. Respeta el ``Retry-After`` del proveedor (acotado).
    """
    response = getter.get(url, timeout=timeout, **kwargs)
    if response.status_code in (403, 429) and retries > 0:
        _sleep(_sleep_cap(response))
        kwargs["headers"] = {**kwargs.get("headers", {})}
        response = getter.get(url, timeout=timeout, **kwargs)
    return response


@dataclass(frozen=True)
class SearchResult:
    url: str
    title: str
    snippet: str
    limited: bool = False
    limited_reason: str = ""

    def evidence_line(self) -> str:
        return f"- {self.title} — {self.url} — {self.snippet}"


@dataclass(frozen=True)
class Page:
    url: str
    final_url: str
    title: str
    text: str
    truncated: bool = False

    def evidence_line(self) -> str:
        head = self.text[:300]
        return f"- {self.title or self.final_url} — {self.final_url}: {head}"


# -- validación de URLs -----------------------------------------------------
def _is_public_address(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    if (address.is_private or address.is_loopback or address.is_link_local
            or address.is_multicast or address.is_reserved
            or address.is_unspecified):
        return False
    return not any(address in network for network in _RESERVED)


def _resolve(host: str, port: int) -> list[str]:
    try:
        infos = socket.getaddrinfo(host, port, proto=socket.IPPROTO_TCP)
    except socket.gaierror as exc:
        raise WebError("sin_dns", f"No pude resolver «{host}».") from exc
    return sorted({info[4][0] for info in infos})


def check_url(url: str, *, resolve: bool = True) -> str:
    """Devuelve la URL normalizada o lanza WebError si no es segura."""
    raw = (url or "").strip()
    if not raw:
        raise WebError("url_invalida", "Falta la dirección web.")
    parsed = urlparse(raw)
    if parsed.scheme.lower() not in ("http", "https"):
        raise WebError("url_invalida",
                       "Solo puedo abrir enlaces http o https.")
    if parsed.username or parsed.password:
        raise WebError("url_invalida",
                       "Ese enlace lleva credenciales embebidas; no lo abro.")
    host = (parsed.hostname or "").lower().rstrip(".")
    if not host:
        raise WebError("url_invalida", "Ese enlace no tiene un dominio válido.")
    try:
        host_ascii = host.encode("idna").decode("ascii")
    except UnicodeError as exc:
        raise WebError("url_invalida", "El dominio del enlace no es válido.") from exc
    if host_ascii in ("localhost", "localhost.localdomain") \
            or any(host_ascii.endswith(suffix) for suffix in _BLOCKED_HOST_SUFFIXES):
        raise WebError("red_privada",
                       "No abro direcciones de tu red local ni de tu equipo.")
    port = parsed.port
    if port not in ALLOWED_PORTS:
        raise WebError("url_invalida",
                       "Solo abro enlaces en los puertos 80 y 443.")
    try:
        literal = ipaddress.ip_address(host_ascii)
    except ValueError:
        literal = None
    if literal is not None and not _is_public_address(str(literal)):
        raise WebError("red_privada",
                       "Esa dirección es de tu equipo o de tu red local; no la abro.")
    if resolve and literal is None:
        for address in _resolve(host_ascii, port or (443 if parsed.scheme == "https" else 80)):
            if not _is_public_address(address):
                raise WebError("red_privada",
                               "Esa dirección apunta a tu red local; no la abro.")
    return parsed._replace(fragment="").geturl()


def canonical_url(url: str) -> str:
    """Forma estable para comparar citas con fuentes realmente leídas."""
    parsed = urlparse(check_url(url, resolve=False))
    path = parsed.path or "/"
    if path != "/" and path.endswith("/"):
        path = path.rstrip("/")
    return f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}" + (
        f"?{parsed.query}" if parsed.query else "")


# -- conversión HTML -> texto ----------------------------------------------
def _text_of(fragment: str) -> str:
    text = _COMMENT.sub(" ", fragment)
    text = _DROP_BLOCKS.sub(" ", text)
    text = _BREAKS.sub("\n", text)
    text = _TAGS.sub(" ", text)
    text = html_mod.unescape(text)
    text = _SPACES.sub(" ", text)
    text = _NEWLINES.sub("\n\n", text).strip()
    # Quita líneas de puro relleno (menús, iconos) que no aportan texto.
    return "\n".join(
        line for line in text.split("\n") if len(line.strip()) >= 3)


def html_to_text(markup: str) -> str:
    """Texto visible: preferimos <main>/<article> y descartamos navegación."""
    body = markup
    blocks = [match.group(2) for match in _MAIN_BLOCK.finditer(markup)]
    if blocks:
        body = max(blocks, key=len)      # el bloque principal más grande
    body = _BOILERPLATE.sub(" ", body)
    return _text_of(body)


def extract_title(markup: str) -> str:
    match = _TITLE.search(markup)
    if not match:
        return ""
    # El título es corto: no pasa por el filtro de líneas del cuerpo.
    return _SPACES.sub(" ", html_mod.unescape(
        _TAGS.sub("", match.group(1)))).strip()


# -- búsqueda ---------------------------------------------------------------
def _wiki_url(lang: str, title: str) -> str:
    from urllib.parse import quote
    return f"https://{lang}.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"


def _wiki_search(query: str, limit: int, timeout: float, getter) -> list[SearchResult]:
    """Resultados de Wikipedia (primero español, luego inglés)."""
    found: list[SearchResult] = []
    for lang in WIKI_LANGS:
        if len(found) >= limit:
            break
        endpoint = WIKI_ENDPOINT.format(lang=lang)
        check_url(endpoint)
        try:
            response = get_with_retry(
                getter, endpoint,
                params={"action": "query", "list": "search",
                        "srsearch": query, "format": "json",
                        "srlimit": max(1, min(limit, 10)), "srprop": "snippet",
                        "utf8": 1},
                headers={"User-Agent": USER_AGENT,
                         "Accept-Language": "es,en;q=0.8"},
                timeout=timeout, retries=RATE_LIMIT_RETRY,
            )
            if response.status_code != 200:
                continue
            payload = response.json()
        except (requests.RequestException, ValueError):
            continue
        for item in (payload.get("query") or {}).get("search") or []:
            title = str(item.get("title") or "").strip()
            if not title:
                continue
            found.append(SearchResult(
                url=_wiki_url(lang, title),
                title=title,
                snippet=_text_of(str(item.get("snippet") or ""))[:280],
            ))
            if len(found) >= limit:
                break
    return found


def _ddg_instant(query: str, timeout: float, getter) -> SearchResult | None:
    """Respuesta directa de DuckDuckGo, cuando existe (entidades conocidas)."""
    headers = {"User-Agent": USER_AGENT}
    try:
        response = get_with_retry(
            getter, DDG_INSTANT,
            params={"q": query, "format": "json", "no_html": 1},
            headers=headers, timeout=timeout, retries=RATE_LIMIT_RETRY,
        )
        if response.status_code != 200:
            return None
        payload = response.json()
    except ValueError:
        return None
    except requests.RequestException:
        return None
    abstract = str(payload.get("AbstractText") or "").strip()
    url = str(payload.get("AbstractURL") or "").strip()
    if not abstract or not url:
        return None
    try:
        url = check_url(url)
    except WebError:
        return None
    heading = str(payload.get("Heading") or query).strip()
    return SearchResult(url=url, title=heading or query, snippet=abstract[:280])


def _tavily_search(query: str, limit: int, timeout: float, api_key: str,
                    getter) -> tuple[list[SearchResult], str]:
    """Return Tavily URLs (never its answer) and a safe fallback reason."""
    try:
        response = getter.post(
            TAVILY_SEARCH,
            headers={"Authorization": f"Bearer {api_key}",
                     "Content-Type": "application/json"},
            json={"query": query, "search_depth": "basic",
                  "max_results": min(8, limit + 3), "include_answer": False,
                  "exclude_domains": ["reddit.com", "quora.com",
                                      "stackoverflow.com", "stackexchange.com",
                                      "facebook.com", "pinterest.com",
                                      "tiktok.com"]},
            timeout=timeout, allow_redirects=False,
        )
    except requests.RequestException:
        return [], "error de conexión"
    if response.status_code == 429:
        return [], "Tavily respondió 429; no se reintentó"
    if response.status_code in (432, 433):
        return [], "Tavily indicó que no hay cuota disponible"
    if response.status_code == 434:
        return [], "Tavily no pudo obtener contenido en vivo"
    if response.status_code != 200:
        return [], f"Tavily respondió HTTP {response.status_code}"
    try:
        payload = response.json()
    except (ValueError, TypeError):
        return [], "Tavily devolvió una respuesta inválida"
    results: list[SearchResult] = []
    seen: set[str] = set()
    ranked = []
    for item in payload.get("results", [])[:8]:
        if not isinstance(item, dict):
            continue
        url = str(item.get("url") or "").strip()
        try:
            url = check_url(url, resolve=False)
            key = canonical_url(url)
        except WebError:
            continue
        if key in seen:
            continue
        seen.add(key)
        host = url.split("/", 3)[2].lower().split(":", 1)[0]
        if any(host == domain or host.endswith("." + domain) for domain in (
                "reddit.com", "quora.com", "stackoverflow.com",
                "stackexchange.com", "facebook.com", "pinterest.com",
                "tiktok.com")):
            continue
        official = int(host.endswith((".gov", ".edu", ".int", ".mil"))
                       or ".gov." in host or ".edu." in host)
        try:
            relevance = float(item.get("score") or 0)
        except (TypeError, ValueError):
            relevance = 0.0
        ranked.append((official, relevance, SearchResult(
            url=url,
            title=str(item.get("title") or url)[:240],
            snippet=_text_of(str(item.get("content") or ""))[:280],
        )))
    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
    results = [row[2] for row in ranked[:limit]]
    return results, ""


def search(query: str, *, limit: int = 5, timeout: float = 10.0,
           session: requests.Session | None = None,
           tavily_api_key: str | None = None) -> list[SearchResult]:
    """Use Tavily first, falling back to DDG/Wikipedia as limited search.

    Search snippets are discovery hints only. Only a later ``fetch`` makes a
    page a source. A Tavily failure (including quota/429) gets one limited
    fallback; there are no Tavily retries.
    """
    query = (query or "").strip()
    if not query:
        raise WebError("sin_consulta", "Falta el tema a buscar.")
    limit = max(1, min(int(limit), 8))
    getter = session or requests
    fallback_reason = ""
    if tavily_api_key:
        results, fallback_reason = _tavily_search(
            query, limit, timeout, tavily_api_key, getter)
        if results:
            return results[:limit]
    else:
        fallback_reason = "no hay clave de Tavily"
    results: list[SearchResult] = []
    seen: set[str] = set()

    instant = _ddg_instant(query, timeout, getter)
    if instant is not None:
        results.append(instant)
        seen.add(instant.url)

    for item in _wiki_search(query, limit, timeout, getter):
        if item.url in seen:
            continue
        seen.add(item.url)
        results.append(item)
        if len(results) >= limit:
            break

    if not results:
        raise WebError("sin_resultados",
                       "Búsqueda limitada: " + fallback_reason
                       + ". No encontré resultados utilizables en Wikipedia "
                       "ni DuckDuckGo.")
    if fallback_reason:
        results = [SearchResult(item.url, item.title, item.snippet, True,
                                fallback_reason) for item in results]
    return results[:limit]


def fetch_json(url: str, *, timeout: float = 8.0,
               max_bytes: int = 200_000) -> dict:
    """Read bounded JSON through the same public-address/SSRF protections."""
    pins: dict[str, str] = {}
    current = _validated_pin(url, pins)
    getter = requests.Session()
    adapter = PinnedAddressAdapter(pins)
    getter.mount("http://", adapter)
    getter.mount("https://", adapter)
    try:
        response = getter.get(
            current, headers={"User-Agent": USER_AGENT}, timeout=timeout,
            allow_redirects=False, stream=True)
        try:
            if response.status_code != 200:
                raise WebError("http_error",
                               f"El servicio respondió con código {response.status_code}.")
            content_type = (response.headers.get("Content-Type") or "").lower()
            if content_type and "json" not in content_type:
                raise WebError("sin_json", "El servicio no devolvió JSON.")
            data = bytearray()
            for chunk in response.iter_content(8192):
                data.extend(chunk)
                if len(data) > max_bytes:
                    raise WebError("demasiado_grande",
                                   "La respuesta JSON superó el tamaño permitido.")
            try:
                value = json.loads(data.decode(
                    response.encoding or "utf-8", errors="strict"))
            except (ValueError, UnicodeError) as exc:
                raise WebError("json_invalido",
                               "El servicio devolvió JSON inválido.") from exc
            if not isinstance(value, dict):
                raise WebError("json_invalido",
                               "El servicio devolvió un objeto inesperado.")
            return value
        finally:
            response.close()
    except requests.RequestException as exc:
        raise WebError("red", "No pude consultar el servicio web.") from exc
    finally:
        getter.close()


# -- lectura de una página --------------------------------------------------
class PinnedAddressAdapter(requests.adapters.HTTPAdapter):
    """Adaptador que conecta SOLO a la IP validada en el check.

    Vulnerabilidad cubierta: DNS rebinding. ``check_url`` valida el DNS ANTES
    de la petición, pero la conexión re-resuelve por su cuenta un instante
    después; un servidor malicioso puede responder con otra IP (privada) en
    ese segundo. Aquí fijamos ``socket.getaddrinfo`` al hostname para que
    siempre devuelva la IP que validamos, y entonces la conexión física sólo
    puede ir a esa IP. No se marginal: se re-valida y se fija en cada salto
    de redirección.
    """

    def __init__(self, pins: dict[str, str]) -> None:
        super().__init__()
        self._pins = {host.lower(): addr for host, addr in pins.items()}

    def send(self, request, **kwargs):
        host = ((urlparse(request.url).hostname or "")
                .lower().rstrip("."))
        pin = self._pins.get(host)
        if not pin:
            return super().send(request, **kwargs)
        original = socket.getaddrinfo

        def _pinned(hostname, port, family=0, type=0, proto=0, flags=0):
            if str(hostname).lower().rstrip(".") == host:
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "",
                         (pin, port))]
            return original(hostname, port, family, type, proto, flags)

        with _PINNED_CONNECT:
            socket.getaddrinfo = _pinned
            try:
                return super().send(request, **kwargs)
            finally:
                socket.getaddrinfo = original


def _validated_pin(url: str, pins: dict[str, str]) -> str:
    """Valida la URL y marca en ``pins`` la IP pública a la que se conectará."""
    current = check_url(url)          # resuelve y valida la IP pública
    parsed = urlparse(current)
    host = (parsed.hostname or "").lower().rstrip(".")
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    if host not in pins:
        try:
            literal = ipaddress.ip_address(host)
        except ValueError:
            addresses = _resolve(host.encode("idna").decode("ascii"), port)
            if not addresses:
                raise WebError("sin_dns", f"No pude resolver «{host}».")
            literal = ipaddress.ip_address(addresses[0])
        if not _is_public_address(str(literal)):
            raise WebError("red_privada",
                           "Esa dirección es de tu red local; no la abro.")
        pins[host] = str(literal)
    return current


def fetch(url: str, *, timeout: float = DEFAULT_TIMEOUT,
          max_bytes: int = DEFAULT_MAX_BYTES,
          max_chars: int = DEFAULT_MAX_CHARS,
          session: requests.Session | None = None) -> Page:
    """Descarga una página pública y devuelve su texto (dato no confiable)."""
    pins: dict[str, str] = {}
    current = _validated_pin(url, pins)
    own = session is None
    getter = session or requests.Session()
    try:
        for _hop in range(MAX_REDIRECTS + 1):
            current = _validated_pin(current, pins)   # también en cada salto
            if own:
                # El adaptador copia los pines: se re-monta con los nuevos
                # (redirección a otro dominio) antes de cada petición.
                adapter = PinnedAddressAdapter(pins)
                getter.mount("http://", adapter)
                getter.mount("https://", adapter)
            try:
                response = getter.get(
                    current,
                    headers={"User-Agent": USER_AGENT,
                             "Accept-Language": "es,en;q=0.8"},
                    timeout=timeout, allow_redirects=False, stream=True,
                )
            except requests.RequestException as exc:
                raise WebError("red", "No pude descargar esa página.") from exc
            if response.status_code in (403, 429):
                # Fallo de frecuencia: esperamos lo que pida el servidor y UN
                # reintento, sin entrar en ningún bucle.
                _sleep(_sleep_cap(response))
                response = getter.get(
                    current,
                    headers={"User-Agent": USER_AGENT,
                             "Accept-Language": "es,en;q=0.8"},
                    timeout=timeout, allow_redirects=False, stream=True,
                )
            try:
                if response.status_code in (301, 302, 303, 307, 308):
                    location = response.headers.get("Location", "")
                    if not location:
                        raise WebError("http_error",
                                       "La página redirige a una dirección vacía.")
                    current = urljoin(current, location)
                    continue
                if response.status_code != 200:
                    raise WebError("http_error",
                                   f"La página respondió con código {response.status_code}.")
                content_type = (response.headers.get("Content-Type") or "").lower()
                if content_type and not any(
                        kind in content_type for kind in
                        ("text/html", "text/plain", "application/xhtml")):
                    raise WebError("sin_texto",
                                   "Esa dirección no es una página de texto.")
                chunks: list[bytes] = []
                size = 0
                for chunk in response.iter_content(8192):
                    if not chunk:
                        continue
                    chunks.append(chunk)
                    size += len(chunk)
                    if size >= max_bytes:
                        break
            finally:
                response.close()
            data = b"".join(chunks)[:max_bytes]
            encoding = response.encoding or "utf-8"
            try:
                markup = data.decode(encoding, errors="replace")
            except LookupError:
                markup = data.decode("utf-8", errors="replace")
            text = html_to_text(markup)
            if not text:
                raise WebError("sin_texto", "La página no tenía texto legible.")
            truncated = len(text) > max_chars
            return Page(url=url, final_url=current, title=extract_title(markup),
                        text=text[:max_chars], truncated=truncated)
        raise WebError("redirecciones", "Esa página redirige demasiadas veces.")
    finally:
        if own:
            getter.close()
