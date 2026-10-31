"""Comandos propios de Aura (chat y voz): skills e índice de conocimiento.

Reglas del módulo:
    - El nombre principal es **Aura**; "Jarvis" es solo un alias opcional que
      se reconoce al principio de la frase ("jarvis, qué skills tienes").
    - Los comandos que dan un permiso o tocan el índice (aprobar carpeta,
      quitar carpeta, borrar índice) NO se ejecutan por voz: la app pide una
      frase escrita exacta. Este módulo solo los clasifica.
    - El modo Jarvis (persona formal de mayordomo) está APAGADO por defecto.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from unicodedata import combining, normalize as _unicodedata_normalize

SKILLS = "skills"
SKILL_RUN = "skill_run"
RESEARCH = "research"
AGENT = "agent"
HELP = "help"
KNOWLEDGE_ADD = "knowledge_add"
KNOWLEDGE_SEARCH = "knowledge_search"
KNOWLEDGE_FOLDERS = "knowledge_folders"
KNOWLEDGE_REMOVE = "knowledge_remove"
KNOWLEDGE_CLEAR = "knowledge_clear"
KNOWLEDGE_REINDEX = "knowledge_reindex"
JARVIS_MODE_ON = "jarvis_mode_on"
JARVIS_MODE_OFF = "jarvis_mode_off"
JARVIS_MODE_STATUS = "jarvis_mode_status"

#: Comandos que conceden/cambian algo: exigen frase escrita, nunca solo voz.
TYPED_ONLY = frozenset({KNOWLEDGE_ADD, KNOWLEDGE_REMOVE, KNOWLEDGE_CLEAR})

JARVIS_MODE_PROMPT = (
    "Modo mayordomo ACTIVADO: trátame de «señor» con educación impecable y "
    "un tono formal y sereno, como un mayordomo de confianza. Español "
    "correcto y natural: nada de imitar acentos ni de repetir mi propia "
    "frase. Sigue siendo breve y directo; la formalidad no quita claridad. "
    "Nunca afirmes que algo está hecho sin haberlo verificado."
)


@dataclass(frozen=True)
class AuraCommand:
    kind: str
    arg: str = ""
    original: str = ""
    #: JSON literal de argumentos para ``SKILL_RUN`` (vacío = ninguno).
    payload: str = ""

    @property
    def typed_only(self) -> bool:
        return self.kind in TYPED_ONLY

    @property
    def confirmation_phrase(self) -> str:
        """Frase exacta que el usuario debe ESCRIBIR para autorizar."""
        if self.kind == KNOWLEDGE_ADD:
            return f"CONFIRMO INDEXAR {self.arg}"
        if self.kind == KNOWLEDGE_REMOVE:
            return f"CONFIRMO QUITAR {self.arg}"
        if self.kind == KNOWLEDGE_CLEAR:
            return "CONFIRMO BORRAR EL INDICE"
        return ""


def _plain(text: str) -> str:
    text = _unicodedata_normalize("NFKD", (text or "").lower())
    return " ".join("".join(ch for ch in text
                            if not combining(ch)).split())


_ALIAS = re.compile(r"^\s*(?:hey\s+|oye\s+)?(?:aura|jarvis)\b[\s,;:!.]*",
                    re.IGNORECASE)

_SKILLS = re.compile(
    r"^(?:que|cuales)\s+(?:skills|habilidades)\s+(?:tienes|hay)\b"
    r"|^lista\s+(?:tus\s+)?(?:skills|habilidades)\b"
    r"|^(?:tus|las)\s+skills\b$")

_HELP = re.compile(
    r"^(?:ayuda|comandos|que\s+puedes\s+hacer|que\s+sabes\s+hacer)\b")

#: «usa la skill web_summarize con {"url": ...}» — el JSON se lee del texto
#: ORIGINAL (las claves y los valores distinguen mayúsculas).
_SKILL_RUN_RAW = re.compile(
    r"^\s*(?:usa|usar|ejecuta|ejecutar|corre|lanza)\s+"
    r"(?:la\s+|el\s+)?(?:skill|habilidad)\s+"
    r"([\w\-./]+)\s*"
    r"(?:(?:con|usando|para|sobre)\s+|:\s*)?"
    r"(.*)$",
    re.IGNORECASE | re.DOTALL)

_RESEARCH_RAW = re.compile(
    r"^\s*(?:(?:investiga|investigar)\s+a\s+fondo|investigacion\s+profunda|"
    r"investigación\s+profunda)\s*"
    r"(?:(?:sobre|de|acerca\s+de)\s+)?(.+?)\s*$",
    re.IGNORECASE | re.DOTALL)

_AGENT_RAW = re.compile(
    r"^\s*(?:agente|modo\s+agente)\s*[:,]?\s+(.+?)\s*$",
    re.IGNORECASE | re.DOTALL)

_SEARCH = re.compile(
    r"^(?:busca|buscame|consulta)\s+en\s+(?:mi|el)\s+"
    r"(?:conocimiento|indice)(?:\s+sobre|\s+de|\s+por)?\s+(.+)$")

_FOLDERS = re.compile(
    r"^(?:que|cuales)\s+carpetas\s+(?:tengo|indexaste|hay)\b"
    r"|^carpetas\s+(?:del|en\s+el)\s+(?:indice|conocimiento)\b"
    r"|^lista\s+(?:las\s+)?carpetas\b")

#: Las rutas conservan mayúsculas: se extraen del texto ORIGINAL, no del
#: normalizado (que va en minúsculas para comparar).
_ADD_RAW = re.compile(
    r"^\s*(?:indexa|agrega|añade|aprueba)\s+(?:la\s+)?carpeta\s+(.+?)"
    r"(?:\s+(?:en|al)\s+(?:mi|el)\s+(?:conocimiento|índice))?\s*$",
    re.IGNORECASE)

_REMOVE_RAW = re.compile(
    r"^\s*(?:quita|saca|elimina)\s+(?:la\s+)?carpeta\s+(.+?)"
    r"(?:\s+del?\s+(?:índice|indice|conocimiento))?\s*$", re.IGNORECASE)

_ADD = re.compile(
    r"^(?:indexa|agrega|anade|aprueba)\s+(?:la\s+)?carpeta\s+(.+?)"
    r"(?:\s+(?:en|al)\s+(?:mi|el)\s+(?:conocimiento|indice))?$")

_REMOVE = re.compile(
    r"^(?:quita|saca|elimina)\s+(?:la\s+)?carpeta\s+(.+?)"
    r"(?:\s+del?\s+(?:indice|conocimiento))?$")

_CLEAR = re.compile(
    r"^(?:borra|limpia|vacia|elimina)\s+(?:todo\s+)?(?:el\s+)?"
    r"(?:indice)(?:\s+(?:local|de\s+conocimiento|del\s+conocimiento))?$")

_REINDEX = re.compile(
    r"^(?:re-?indexa|reindexa|indexa\s+de\s+nuevo|actualiza\s+el\s+indice)\b")

_JARVIS_OFF = re.compile(
    r"^(?:desactiva|apaga|quita|desconecta)\s+(?:el\s+)?modo\s+jarvis\b")
_JARVIS_ON = re.compile(
    r"^(?:activa|enciende|pon|prende)\s+(?:el\s+)?modo\s+jarvis\b")
_JARVIS_STATUS = re.compile(
    r"^(?:estado\s+del\s+modo\s+jarvis|modo\s+jarvis|estas\s+en\s+modo\s+jarvis)\b")


def _strip_quotes(value: str) -> str:
    return value.strip().strip("\"'«»").strip()


def parse(text: str) -> AuraCommand | None:
    """Devuelve el comando de Aura, o None si la frase no es un comando suyo."""
    raw = (text or "").strip()
    if not raw:
        return None
    body = _ALIAS.sub("", raw, count=1).strip()
    flat = _plain(body)
    if not flat:
        return None

    if _JARVIS_OFF.search(flat):
        return AuraCommand(JARVIS_MODE_OFF, "", raw)
    if _JARVIS_ON.search(flat):
        return AuraCommand(JARVIS_MODE_ON, "", raw)
    if _JARVIS_STATUS.search(flat):
        return AuraCommand(JARVIS_MODE_STATUS, "", raw)
    if _SKILLS.search(flat):
        return AuraCommand(SKILLS, "", raw)
    if _HELP.match(flat):
        return AuraCommand(HELP, "", raw)
    skill_match = _SKILL_RUN_RAW.match(body)
    if skill_match is not None:
        skill_id = skill_match.group(1).strip()
        rest = skill_match.group(2).strip()
        return AuraCommand(SKILL_RUN, skill_id, raw, rest)
    research_match = _RESEARCH_RAW.match(body)
    if research_match is not None:
        return AuraCommand(RESEARCH, _strip_quotes(research_match.group(1)),
                           raw)
    agent_match = _AGENT_RAW.match(body)
    if agent_match is not None:
        return AuraCommand(AGENT, _strip_quotes(agent_match.group(1)), raw)
    if _CLEAR.search(flat):
        return AuraCommand(KNOWLEDGE_CLEAR, "", raw)
    if _FOLDERS.search(flat):
        return AuraCommand(KNOWLEDGE_FOLDERS, "", raw)
    if _REINDEX.search(flat):
        return AuraCommand(KNOWLEDGE_REINDEX, "", raw)
    match = _SEARCH.search(body) if _SEARCH.match(flat) else None
    if match is not None:
        return AuraCommand(KNOWLEDGE_SEARCH, _strip_quotes(match.group(1)), raw)
    for pattern, raw_pattern, kind in (
            (_ADD, _ADD_RAW, KNOWLEDGE_ADD),
            (_REMOVE, _REMOVE_RAW, KNOWLEDGE_REMOVE)):
        if pattern.match(flat) is None:
            continue
        original = raw_pattern.match(body)
        value = original.group(1) if original is not None else ""
        return AuraCommand(kind, _strip_quotes(value), raw)
    return None


def persona_for(base_prompt: str | None, jarvis_mode: bool) -> str | None:
    """System prompt final: el del usuario + modo mayordomo si está activo."""
    base = (base_prompt or "").strip()
    if not jarvis_mode:
        return base_prompt
    return (base + " " + JARVIS_MODE_PROMPT).strip()
