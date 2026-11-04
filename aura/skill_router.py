"""Fast intent gate for routing actionable requests to registered skills."""

from __future__ import annotations

import re
from unicodedata import combining, normalize


_WAKE_PREFIX = re.compile(r"^(?:(?:oye|hey)\s+)?aura\b[\s,;:!.¿?]*",
                          re.IGNORECASE)
_ACTION_PREFIX = re.compile(
    r"^(?:abre|abrime|abri|abrir|entra|ingresa|ve\s+a|muestra|pon|ponme|mete|metele|"
    r"reproduce|skip|busca|buscame|investiga|resume|resumeme|traduce|crea|"
    r"agrega|anade|indexa|ejecuta|apaga(?:lo|la)?|reinicia|suspende|"
    r"hiberna|bloquea|cierra|sube|baja|silencia|cancela|programa|"
    r"configura|haz|hace|avisa(?:me)?|notifica|vigila|monitoriza|"
    r"monitorea|revisa|comprueba|dime\s+si|quiero\s+que|necesito\s+que|puedes\s+|"
    r"podrias\s+|me\s+puedes)\b",
    re.IGNORECASE,
)
_LIVE_STATUS_ACTION = re.compile(
    r"^(?:(?:puedes|podrias)\s+)?"
    r"(?:revisa(?:r|me)?|comprueba|verifica|confirma|averigua|"
    r"dime|consulta|checa|chequea|busca|investiga|ver)\s+"
    r"(?:(?:por favor)\s+)?(?:si\s+|que\s+)?",
    re.IGNORECASE,
)
_PLATFORM_NAMES = r"twitch(?:\s*(?:o|y)\s*kick)?|kick(?:\s*(?:o|y)\s*twitch)?"
_PLATFORM_FIRST_STATUS = re.compile(
    rf"\s+(?:(?:est[aá]|anda|sigue)\s+)?(?:en\s+)?"
    rf"(?P<platforms>{_PLATFORM_NAMES})\s+"
    r"(?:streameando|transmitiendo|haciendo\s+(?:stream|directo)|"
    r"(?:en\s+)?(?:live|directo|vivo))\s*[?.!,;]*$",
    re.IGNORECASE,
)
_STATUS_FIRST_STATUS = re.compile(
    rf"\s+(?:(?:est[aá]|anda|sigue)\s+)?"
    r"(?P<verb>streameando|transmitiendo|haciendo\s+(?:stream|directo)|"
    r"(?:en\s+)?(?:live|directo|vivo))"
    rf"(?:\s+(?:en|por)\s+(?P<platforms>{_PLATFORM_NAMES}))?"
    r"(?:\s+ahora)?\s*[?.!,;]*$",
    re.IGNORECASE,
)


def _plain(text: str) -> str:
    normalized = normalize("NFKD", text.casefold())
    return "".join(char for char in normalized if not combining(char))


def match_twitch_live_status(text: str) -> str | None:
    """Compatibility helper for checking a stream on either platform."""
    match = match_stream_status(text)
    if match is None:
        return None
    return match[0]


def match_stream_status(text: str) -> tuple[str, str] | None:
    """Extract a streamer name and the requested platform(s) from a live check."""
    value = (text or "").strip()
    value = _WAKE_PREFIX.sub("", value, count=1).lstrip()
    value = re.sub(r"\s+(?:por favor|porfa|bro)\s*[?.!]*$", "", value,
                   flags=re.IGNORECASE)
    action = _LIVE_STATUS_ACTION.match(value)
    if action is None:
        return None
    rest = value[action.end():]
    status = _PLATFORM_FIRST_STATUS.search(rest)
    if status is None:
        status = _STATUS_FIRST_STATUS.search(rest)
    if status is None:
        return None

    channel = rest[:status.start()].strip(" \t,;:¿?¡!.\"'“”")
    channel = re.sub(r"^(?:el|la)\s+streamer\s+", "", channel,
                     flags=re.IGNORECASE)
    channel = re.sub(r"\s+(?:streamer|youtuber)$", "", channel,
                     flags=re.IGNORECASE)
    channel = re.sub(r"\s+(?:est[aá]|anda|sigue)$", "", channel,
                     flags=re.IGNORECASE)
    channel = channel.strip()
    if not channel:
        return None
    platform_text = status.groupdict().get("platforms") or ""
    platforms = {value.casefold() for value in re.findall(
        r"twitch|kick", platform_text, flags=re.IGNORECASE)}
    platform = next(iter(platforms)) if len(platforms) == 1 else "auto"
    return channel, platform


def should_route_to_agent(text: str) -> bool:
    """Route imperative/action requests to bounded tool calling, not chat.

    The deterministic command router runs first. This gate preserves the
    existing streaming chat path for ordinary conversation.
    """
    value = _plain((text or "").strip())
    value = _WAKE_PREFIX.sub("", value, count=1).lstrip()
    if not value:
        return False
    if _ACTION_PREFIX.match(value):
        return True
    return bool(
        re.search(r"\b(?:en directo|en vivo|haciendo directo|haga directo|live)\b", value)
        and re.search(r"\b(?:twitch|streamer|esta|cuando|si|live)\b", value)
    )
