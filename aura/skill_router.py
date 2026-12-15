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
_YOUTUBE_RESEARCH_REQUEST = re.compile(
    r"\b(?:youtube|youtu\.be|transcripci[oó]n|subt[ií]tulos)\b|"
    r"\b(?:video|vídeo)\b.{0,35}\b(?:dice|habla|explica|comenta|"
    r"afirma|contenido|resumen|resume|resumir|says|talks|explains|"
    r"claims|summary|summarize)\b|"
    r"\b(?:dice|habla|explica|comenta|afirma|contenido|resumen|"
    r"resume|resumir|says|talks|explains|claims|summary|summarize)\b"
    r".{0,35}\b(?:video|vídeo)\b",
    re.IGNORECASE,
)
_FACTUAL_QUESTION = re.compile(
    r"^(?:(?:explicame|explica|me\s+explicas|podrias\s+explicarme|"
    r"me\s+podrias\s+explicar|explain(?:\s+to\s+me)?|"
    r"can\s+you\s+explain|could\s+you\s+explain|cuentame|"
    r"me\s+puedes|puedes|podrias|podrias\s+decirme|"
    r"me\s+puedes\s+decir|dime|tell\s+me|can\s+you\s+tell\s+me)\s+)?"
    r"(?:que|quien(?:es)?|cuando|donde|por\s+que|como|cuanto|cuanta|"
    r"cual(?:es)?|es\s+cierto|es\s+verdad|hay\s+evidencia|existe|"
    r"what|who|when|where|why|how|which|is\s+it\s+true|"
    r"does|did|are|was|were)\b",
    re.IGNORECASE,
)
_NON_FACTUAL_QUESTION = re.compile(
    r"^(?:que\s+opinas|que\s+crees|que\s+te\s+parece|como\s+estas|"
    r"como\s+te\s+va|que\s+haces|que\s+tal|quien\s+eres|que\s+eres|"
    r"como\s+te\s+llamas|"
    r"what\s+do\s+you\s+think|how\s+do\s+you\s+feel|"
    r"how\s+are\s+you|what\s+are\s+you(?:\s+doing)?|who\s+are\s+you|"
    r"what\s+is\s+your\s+name)\b",
    re.IGNORECASE,
)
_LOCAL_QUESTION = re.compile(
    r"\b(?:mis?\s+(?:tareas?|calendario|agenda|correos?|archivos?|"
    r"notas?|recordatorios?|alarmas?|configuracion|contrasenas?)|"
    r"my\s+(?:tasks?|calendar|schedule|emails?|files?|notes?|"
    r"reminders?|alarms?)|"
    r"que\s+recuerdas|que\s+hice|que\s+(?:tengo|tenemos)\s+(?:hoy|manana)|"
    r"que\s+(?:tareas?|eventos?|recordatorios?)\s+(?:tengo|tenemos|hay)|"
    r"que\s+tengo\s+que\s+hacer|"
    r"que\s+hay\s+en\s+mi)\b",
    re.IGNORECASE,
)
_EXPLICIT_RESEARCH_ACTION = re.compile(
    r"^(?:(?:me\s+gustaria\s+que|quiero\s+que|me\s+puedes|"
    r"me\s+podrias|puedes|podrias)\s+)?"
    r"(?:investig\w*|busc\w*|resum\w*|analiz\w*|encuentr\w*|lee)\b",
    re.IGNORECASE,
)
_ONLINE_RESEARCH_REQUEST = re.compile(
    r"^(?:(?:por\s+favor|porfa|can\s+you|could\s+you)\s+)?"
    r"(?:(?:me\s+gustaria\s+que|quiero\s+que|me\s+puedes|"
    r"me\s+podrias|puedes|podrias)\s+)?"
    r"(?:investig\w*|busc\w*|consult\w*|averigu\w*|"
    r"research|search|look\s+up)\b"
    r".{0,80}\b(?:internet|web|google|online|en\s+linea)\b",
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


_SMALLTALK_CORE = re.compile(
    r"^(?:hola+|holi|buenos\s+d[ií]as|buen\s+d[ií]as|"
    r"buenas\s+(?:tardes|noches)|buenas?|hey|hello|hi|que\s+tal|"
    r"como\s+(?:estas?|andas?|va|vamos)|muchas\s+gracias|mil\s+gracias|"
    r"gracias(?:\s+totales)?|adios|chao|hasta\s+(?:luego|mañana|manana)|"
    r"nos\s+vemos|listo|okey?|vale|perfecto|genial|buenisimo|de\s+nada|"
    r"aura|bro|amigo|man|(?:ja)+|(?:je)+|xd|pues|ya)\b",
    re.IGNORECASE,
)
_SMALLTALK_SEP = " !¡?¿.,;:-_…\n\r\t"
MAX_SMALLTALK_CHARS = 60


def is_smalltalk(text: str) -> bool:
    """True si el mensaje es puro saludo/agradecimiento/cierre.

    Gate para la memoria inyectada: un "hola" no debe arrastrar tareas
    guardadas ni acciones previas al prompt. Un saludo seguido de una
    petición ("hola, agrega leche") NO es smalltalk: tiene verbo de acción
    y pasa por el camino normal.
    """
    value = _plain((text or "").strip())
    value = _WAKE_PREFIX.sub("", value, count=1).lstrip()
    if not value:
        return True
    if len(value) > MAX_SMALLTALK_CHARS or _ACTION_PREFIX.match(value):
        return False
    remaining = value
    for _ in range(6):
        remaining = remaining.lstrip(_SMALLTALK_SEP)
        if not remaining:
            return True
        match = _SMALLTALK_CORE.match(remaining)
        if not match:
            return False
        remaining = remaining[match.end():]
    return False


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


def should_auto_research(text: str) -> bool:
    """Conservatively identify factual lookups before the normal chat LLM."""
    value = _plain((text or "").strip())
    value = _WAKE_PREFIX.sub("", value, count=1).lstrip()
    value = value.lstrip("¿¡ \t\"'“([{")
    if not value or len(value) < 7:
        return False
    if _NON_FACTUAL_QUESTION.match(value) or _LOCAL_QUESTION.search(value):
        return False
    if _ONLINE_RESEARCH_REQUEST.match(value):
        return True
    if _YOUTUBE_RESEARCH_REQUEST.search(value):
        return bool(
            _FACTUAL_QUESTION.match(value)
            or _EXPLICIT_RESEARCH_ACTION.match(value)
            or "?" in value)
    return bool(_FACTUAL_QUESTION.match(value))
