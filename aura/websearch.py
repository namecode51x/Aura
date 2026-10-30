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
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import requests

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36 AuraResearch/1.0"
)
#: Proveedores de búsqueda SIN clave. La búsqueda abierta por scraping
#: (DuckDuckGo HTML, Bing, instancias públicas de SearXNG) responde con
#: captcha/202/bloqueo desde muchas redes, así que no se usa. Estos dos
#: devuelven resultados reales y sus URLs se pueden leer con ``fetch``.
WIKI_ENDPOINT = "https://{lang}.wikipedia.org/w/api.php"
WIKI_LANGS = ("es", "en")
DDG_INSTANT = "https://api.duckduckgo.com/"
ALLOWED_PORTS = {None, 80, 443}
MAX_REDIRECTS = 4
DEFAULT_TIMEOUT = 12.0
DEFAULT_MAX_BYTES = 2_000_000
DEFAULT_MAX_CHARS = 12_000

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


@dataclass(frozen=True)
class SearchResult:
    url: str
    title: str
    snippet: str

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
            response = getter.get(
                endpoint,
                params={"action": "query", "list": "search",
                        "srsearch": query, "format": "json",
                        "srlimit": max(1, min(limit, 10)), "srprop": "snippet",
                        "utf8": 1},
                headers={"User-Agent": USER_AGENT,
                         "Accept-Language": "es,en;q=0.8"},
                timeout=timeout,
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
    check_url(DDG_INSTANT)
    try:
        response = getter.get(
            DDG_INSTANT,
            params={"q": query, "format": "json", "no_html": 1},
            headers={"User-Agent": USER_AGENT}, timeout=timeout,
        )
        if response.status_code != 200:
            return None
        payload = response.json()
    except (requests.RequestException, ValueError):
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


def search(query: str, *, limit: int = 5, timeout: float = 10.0,
           session: requests.Session | None = None) -> list[SearchResult]:
    """Busca en la web con proveedores sin clave.

    Orden: DuckDuckGo Instant Answer (si hay respuesta directa) y Wikipedia
    (español, luego inglés). Devuelve solo URLs públicas que ``fetch`` puede
    leer; si no hay nada, lanza WebError en vez de inventar resultados.
    """
    query = (query or "").strip()
    if not query:
        raise WebError("sin_consulta", "Falta el tema a buscar.")
    limit = max(1, min(int(limit), 8))
    getter = session or requests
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
                       "No encontré resultados utilizables en la web.")
    return results[:limit]


# -- lectura de una página --------------------------------------------------
def fetch(url: str, *, timeout: float = DEFAULT_TIMEOUT,
          max_bytes: int = DEFAULT_MAX_BYTES,
          max_chars: int = DEFAULT_MAX_CHARS,
          session: requests.Session | None = None) -> Page:
    """Descarga una página pública y devuelve su texto (dato no confiable)."""
    current = check_url(url)
    getter = session or requests
    for _hop in range(MAX_REDIRECTS + 1):
        check_url(current)                 # también en cada salto
        try:
            response = getter.get(
                current,
                headers={"User-Agent": USER_AGENT,
                         "Accept-Language": "es,en;q=0.8"},
                timeout=timeout, allow_redirects=False, stream=True,
            )
        except requests.RequestException as exc:
            raise WebError("red", "No pude descargar esa página.") from exc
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
