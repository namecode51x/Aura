"""Comandos de voz/chat que encienden las capacidades de OpenJarvis en AURA.

El parser es deliberadamente determinista (sin IA): si el texto encaja, se
ejecuta; si no, AURA sigue su camino normal (router → cerebro). Así el usuario
puede decir cosas como:

    «jarvis, organízame la carpeta de descargas»      -> agente con tools
    «investiga a fondo la ley de IA de la UE»         -> deep research
    «qué skills tienes»                                -> catálogo
    «usa la skill web-summarize con https://...»       -> skill puntual
    «indexa la carpeta D:\\Proyectos en mi conocimiento» -> memoria
    «busca en mi conocimiento sobre Vyncs»             -> retrieval local
    «permisos de jarvis»                               -> estado de permisos
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Dict, Optional
from urllib.parse import urlparse

# ---------------------------------------------------------------------------
# Tipos de comando
# ---------------------------------------------------------------------------

STATUS = "status"
AGENTS = "agents"
SKILLS = "skills"
SKILL_RUN = "skill_run"
KNOWLEDGE_INDEX = "knowledge_index"
KNOWLEDGE_SEARCH = "knowledge_search"
RESEARCH = "research"
AGENT = "agent"
GRANTS = "grants"
HELP = "help"

KIND_LABELS = {
    STATUS: "estado de Jarvis",
    AGENTS: "agentes disponibles",
    SKILLS: "catálogo de skills",
    SKILL_RUN: "ejecutar skill",
    KNOWLEDGE_INDEX: "indexar conocimiento",
    KNOWLEDGE_SEARCH: "buscar en el conocimiento",
    RESEARCH: "investigación profunda",
    AGENT: "modo agente",
    GRANTS: "permisos de Jarvis",
    HELP: "ayuda de Jarvis",
}


@dataclass(frozen=True)
class JarvisCommand:
    kind: str
    payload: str = ""
    arguments: Dict[str, Any] = field(default_factory=dict)


# ---------------------------------------------------------------------------
# Patrones (tolerantes a acentos, en minúsculas)
# ---------------------------------------------------------------------------

_ACCENT = {
    "a": "[aá]", "e": "[eé]", "i": "[ií]", "o": "[oó]", "u": "[uú]",
}


def _word(text: str) -> str:
    """Convierte 'investigacion' en un patrón tolerante a acentos."""
    out = []
    for char in text:
        out.append(_ACCENT.get(char, re.escape(char)))
    return "".join(out)


def _rx(pattern: str, flags: int = re.IGNORECASE | re.UNICODE) -> re.Pattern:
    return re.compile(pattern, flags)


_RX_STATUS = _rx(
    r"^(?:"
    r"(?:estado|status|diagn[oó]stico|informe)\s+(?:de\s+|del\s+)?jarvis"
    r"|jarvis\s+(?:status|estado|diagn[oó]stico)"
    r"|capacidades\s+(?:de\s+)?jarvis"
    r")\s*[.!?]*$"
)

_RX_AGENTS = _rx(
    r"^(?:"
    r"(?:qu[eé]|cu[aá]les)\s+agentes\s+(?:tienes|hay)"
    r"|lista(?:me)?\s+los\s+agentes(?:\s+de\s+jarvis)?"
    r"|agentes\s+(?:de\s+)?jarvis"
    r")\s*[.!?]*$"
)

_RX_SKILLS = _rx(
    r"^(?:"
    r"(?:qu[eé]|cu[aá]les|lista(?:me)?)\s+(?:skills|habilidades)"
    r"(?:\s+(?:tienes|hay|de\s+jarvis))?"
    r"|(?:skills|habilidades)\s+(?:de\s+)?jarvis"
    r"|cat[aá]logo\s+de\s+skills"
    r")\s*[.!?]*$"
)

_RX_SKILL_RUN = _rx(
    r"^(?:usa|usar|ejecuta|ejecutar|corre|lanza)\s+"
    r"(?:la\s+|el\s+)?(?:skill|habilidad)\s+"
    r"(?P<name>[\w\-./]+)"
    r"(?:\s+(?:con|para|sobre|en|usando)\s*|\s*:\s*|\s+)?"
    r"(?P<args>.*)$"
)

_RX_INDEX = _rx(
    r"^indexa(?:r)?\s+"
    r"(?:la\s+carpeta\s+|el\s+archivo\s+|el\s+documento\s+|la\s+ruta\s+|esto:?\s*)?"
    r"(?P<path>.+?)"
    r"(?:\s+en\s+(?:mi|el|tu)\s+conocimiento)?"
    r"\s*[.!?]*$"
)

_RX_SEARCH = _rx(
    r"^(?:"
    r"busca(?:me)?\s+en\s+(?:mi|el)\s+conocimiento(?:\s+(?:sobre|de|acerca\s+de))?\s*:?\s*"
    r"|qu[eé]\s+s[eé]\s+en\s+(?:mi|el)\s+conocimiento(?:\s+(?:sobre|de))?\s*:?\s*"
    r"|consulta\s+(?:mi|el)\s+conocimiento(?:\s+(?:sobre|de))?\s*:?\s*"
    r")(?P<query>.+)$"
)

_RX_RESEARCH = _rx(
    r"^(?:"
    r"investiga\s+a\s+fondo(?:\s+(?:sobre|de|acerca\s+de))?"
    r"|investiga(?:ci[oó]n)?\s+profund[aó]?\b(?:\s+(?:sobre|de|acerca\s+de))?"
    r"|haz(?:me)?\s+una\s+investigaci[oó]n\s+profunda(?:\s+(?:sobre|de))?"
    r")\s*:?\s*(?P<topic>.+)$"
)

_RX_AGENT = _rx(
    r"^(?:"
    r"modo\s+agente(?:\s*:\s*|\s+)?"
    r"|agente(?:\s*:\s*|\s+)"
    r"|jarvis(?:\s*[:,]\s*|\s+)"
    r"|usa\s+el\s+agente(?:\s+para)?\s+"
    r"|delega\s+(?:a\s+)?jarvis(?:\s+que)?\s+"
    r"|que\s+jarvis\s+"
    r")(?P<task>.+)$"
)

_RX_GRANT_TERMINAL = _rx(
    r"^(?:permite|autoriza|dale\s+permiso\s+a)\s+(?:a\s+)?jarvis\s+"
    r"(?:para\s+)?(?:usar\s+)?(?:la\s+)?(?:terminal|consola|shell|comandos)"
    r"\s*[.!?]*$"
)

_RX_GRANT_FILES = _rx(
    r"^(?:permite|autoriza|dale\s+permiso\s+a)\s+(?:a\s+)?jarvis\s+"
    r"(?:para\s+)?(?:escribir|crear|modificar|editar)\s+archivos"
    r"\s*[.!?]*$"
)

_RX_REVOKE = _rx(
    r"^(?:revoca|quita|apaga)\s+(?:los\s+)?permisos\s+(?:de\s+)?jarvis"
    r"\s*[.!?]*$"
)

_RX_GRANTS_STATUS = _rx(
    r"^(?:permisos\s+(?:de\s+)?jarvis|qu[eé]\s+puede\s+hacer\s+jarvis\s+en\s+mi\s+pc)"
    r"\s*[.!?]*$"
)

_RX_HELP = _rx(
    r"^(?:"
    r"ayuda\s+(?:de\s+|con\s+)?jarvis"
    r"|comandos\s+(?:de\s+)?jarvis"
    r"|qu[eé]\s+puede\s+hacer\s+jarvis"
    r"|c[oó]mo\s+uso\s+(?:a\s+)?jarvis"
    r")\s*[.!?]*$"
)


# ---------------------------------------------------------------------------
# Utilidades
# ---------------------------------------------------------------------------

def _clean_path(raw: str) -> str:
    value = (raw or "").strip().strip("\"'“”")
    value = re.sub(r"^(?:la\s+carpeta|el\s+archivo|la\s+ruta)\s+", "",
                   value, flags=re.IGNORECASE)
    return value.strip().strip(".!,;:").strip()


def looks_like_path(value: str) -> bool:
    candidate = (value or "").strip().strip("\"'")
    if not candidate:
        return False
    if re.match(r"^[a-zA-Z]:[\\/]", candidate):
        return True
    if candidate.startswith(("\\\\", "/", "./", "../", "~", "%")):
        return True
    return False


def looks_like_url(value: str) -> bool:
    try:
        parsed = urlparse((value or "").strip())
    except Exception:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def skill_arguments(skill_name: str, raw_args: str) -> Dict[str, Any]:
    """Convierte el texto libre en el contexto que esperan las skills.

    Admite ``clave=valor`` explícito y, si no, rellena las claves habituales
    (url/path/query/topic...) para que las plantillas de OpenJarvis resuelvan.
    """
    text = (raw_args or "").strip()
    arguments: Dict[str, Any] = {}
    leftovers = []
    for token in re.split(r"\s+", text):
        if "=" in token:
            key, _, value = token.partition("=")
            key = key.strip().lower()
            if key and value:
                arguments[key] = value.strip().strip("\"'")
                continue
        leftovers.append(token)
    free = " ".join(leftovers).strip().strip("\"'")
    if not free:
        return arguments

    if looks_like_url(free):
        arguments.setdefault("url", free)
    elif looks_like_path(free):
        arguments.setdefault("path", free)
        arguments.setdefault("directory", free)
        arguments.setdefault("file_path", free)
    else:
        for key in ("query", "topic", "text", "input", "intent", "context",
                    "notes_content", "content"):
            arguments.setdefault(key, free)

    # Claves primarias por skill (las plantillas usan nombres concretos).
    primary = {
        "web-summarize": "url",
        "pdf-summarize": "pdf_path",
        "compare-docs": "file_a",
        "meeting-notes": "transcript_path",
        "todo-from-notes": "notes_path",
        "knowledge-extract": "file_path",
        "code-lint": "file_path",
        "code-test-gen": "file_path",
        "security-scan": "file_path",
        "data-analyze": "data_path",
        "dependency-audit": "project_path",
        "file-organizer": "directory",
        "file-deduplicator": "directory",
        "search-and-index": "directory",
        "backup-files": "source",
        "translate-doc": "file_path",
        "topic-research": "topic",
        "email-draft": "intent",
        "calendar-prep": "event_title",
        "daily-digest": "date",
    }.get((skill_name or "").strip().lower())
    if primary and primary not in arguments:
        arguments[primary] = free
    # Compatibilidad amplia: las plantillas también aceptan estas variantes.
    for key in ("url", "path", "file_path", "directory", "source", "topic",
                "query", "pdf_path", "transcript_path", "notes_path",
                "data_path", "project_path", "file_a", "file_b"):
        arguments.setdefault(key, free)
    return arguments


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------

def parse_command(text: str) -> Optional[JarvisCommand]:
    """Devuelve el comando Jarvis si el texto lo pide; si no, ``None``."""
    raw = (text or "").strip()
    if not raw:
        return None
    # Quita el "Aura," si viene, y también un "oye jarvis".
    raw = re.sub(r"^\s*(?:hey|oye|hola)\s+", "", raw, flags=re.IGNORECASE)
    raw = re.sub(r"^\s*aura\s*[,;:]\s*", "", raw, flags=re.IGNORECASE)

    if _RX_STATUS.match(raw):
        return JarvisCommand(STATUS)
    if _RX_AGENTS.match(raw):
        return JarvisCommand(AGENTS)
    if _RX_SKILLS.match(raw):
        return JarvisCommand(SKILLS)
    if _RX_HELP.match(raw):
        return JarvisCommand(HELP)
    if _RX_GRANTS_STATUS.match(raw):
        return JarvisCommand(GRANTS, payload="status")
    if _RX_REVOKE.match(raw):
        return JarvisCommand(GRANTS, payload="revoke")
    if _RX_GRANT_TERMINAL.match(raw):
        return JarvisCommand(GRANTS, payload="shell")
    if _RX_GRANT_FILES.match(raw):
        return JarvisCommand(GRANTS, payload="files")

    match = _RX_SKILL_RUN.match(raw)
    if match:
        name = match.group("name").strip()
        arguments = skill_arguments(name, match.group("args"))
        return JarvisCommand(SKILL_RUN, payload=name, arguments=arguments)

    match = _RX_INDEX.match(raw)
    if match:
        path = _clean_path(match.group("path"))
        if path:
            return JarvisCommand(KNOWLEDGE_INDEX, payload=path)

    match = _RX_SEARCH.match(raw)
    if match:
        query = match.group("query").strip().strip(".!,;:")
        if query:
            return JarvisCommand(KNOWLEDGE_SEARCH, payload=query)

    match = _RX_RESEARCH.match(raw)
    if match:
        topic = match.group("topic").strip().strip(".!,;:")
        if topic:
            return JarvisCommand(RESEARCH, payload=topic)

    match = _RX_AGENT.match(raw)
    if match:
        task = match.group("task").strip().strip(".!,;:")
        if task:
            return JarvisCommand(AGENT, payload=task)

    return None


HELP_LINES = [
    "Modo Jarvis (agente con herramientas de verdad):",
    "  «jarvis, <tarea>» o «modo agente <tarea>»",
    "  «investiga a fondo <tema>» (investigación multi-paso)",
    "",
    "Skills (catálogo agentskills.io incluido):",
    "  «qué skills tienes»",
    "  «usa la skill web-summarize con https://...»",
    "",
    "Conocimiento local (índice en tu disco):",
    "  «indexa la carpeta D:\\Proyectos en mi conocimiento»",
    "  «busca en mi conocimiento sobre <tema>»",
    "",
    "Permisos:",
    "  «permite a jarvis usar la terminal»",
    "  «permite a jarvis escribir archivos»",
    "  «revoca los permisos de jarvis»",
    "",
    "Diagnóstico: «estado de jarvis», «lista los agentes», «permisos de jarvis»",
]


__all__ = [
    "AGENT",
    "AGENTS",
    "GRANTS",
    "HELP",
    "HELP_LINES",
    "JarvisCommand",
    "KIND_LABELS",
    "KNOWLEDGE_INDEX",
    "KNOWLEDGE_SEARCH",
    "RESEARCH",
    "SKILL_RUN",
    "SKILLS",
    "STATUS",
    "looks_like_path",
    "looks_like_url",
    "parse_command",
    "skill_arguments",
]
