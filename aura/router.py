"""Deterministic fast-path command router (Spanish/English).

Phase 2 scope: obvious patterns with high confidence -> direct local action
(local tasks included: create/complete/list/reschedule). Anything ambiguous
or natural-conversation-shaped falls to `needs_llm`, answered honestly until
the brain-connect phase.

Matching runs on an ASCII view (static 1:1 accent map, lowercase, collapsed
spaces) so patterns stay plain ASCII and are immune to encoding quirks.
Extracted titles/aliases come from the raw text whenever its length still
maps 1:1, preserving case and accents («Vyncs», «Wisp», «practica»->raw).
Task-store comparisons strip accents internally.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

from aura import prompt as prompt_mod
from aura import files


@dataclass
class Command:
    intent: str
    arg: str = ""                       # app alias / task query / title body
    confidence: float = 0.95
    slots: dict = field(default_factory=dict)


_ACCENT_MAP = str.maketrans({
    "á": "a", "é": "e", "í": "i", "ó": "o", "ú": "u", "ü": "u", "ñ": "n",
    "Á": "a", "É": "e", "Í": "i", "Ó": "o", "Ú": "u", "Ü": "u", "Ñ": "n",
})


def ascii_light(text: str) -> str:
    """Lowercase, accent-map 1:1, collapse whitespace (matching view)."""
    text = (text or "").lower().translate(_ACCENT_MAP)
    return " ".join(text.split())


# -- open app -----------------------------------------------------------------------
_OPEN = re.compile(
    r"^(?:abrem(?:e)?\b|abri?rme?\b|abre\b"
    r"|ejecut(?:a|ame)\b|arranc(?:a|ame)\b|corre(?:me)?\b"
    r"|open\b|run\b|launch\b|start\b)\s+(?P<alias>.+)$")

# MOSTRAR A AURA: "quiero verte", "la quiero ver", "muéstrate", "aparece".
# Se resuelve en el fast path para que la orden siempre muestre su panel sin
# depender del cerebro. No debe tragarse "quiero ver el mapa" ni tareas.
_SHOW_AURA = re.compile(
    r"^(?:(?:por\s+favor|porfa|oye|mira|a\s+ver)\s+)*"
    r"(?:"
    r"(?:yo\s+)?quiero\s+(?:verte|verla|ver\s+a\s+aura|"
    r"ver\s+tu\s+(?:holograma|avatar|figura|forma|aspecto))"
    r"|(?:te|la)\s+quiero\s+ver"
    r"|me\s+gustaria\s+(?:verte|verla|ver\s+a\s+aura|"
    r"ver\s+tu\s+(?:holograma|avatar|figura|forma|aspecto))"
    r"|(?:puedo|podria)\s+(?:verte|verla|ver\s+a\s+aura)"
    r"|(?:dejame|permiteme)\s+(?:verte|verla|ver\s+a\s+aura)"
    r"|muestrate(?:\s+(?:a\s+ti|aqui|en\s+pantalla))?"
    r"|muestrame\s+(?:a\s+aura|a\s+ti|"
    r"tu\s+(?:holograma|avatar|figura|forma|aspecto))"
    r"|ensename\s+(?:a\s+aura|"
    r"tu\s+(?:holograma|avatar|figura|forma|aspecto))"
    r"|presentate(?:\s+(?:aqui|ante\s+mi))?"
    r"|aparece(?:te)?(?:\s+(?:aqui|ante\s+mi|en\s+pantalla|en\s+el\s+panel))?"
    r"|quiero\s+que\s+aparezcas"
    r"|(?:puedes|podrias)\s+aparecer"
    r"|ven\s+(?:aqui|aca)"
    r"|(?:i\s+)?(?:want|wanna)\s+to\s+see\s+(?:you|aura)"
    r"|let\s+me\s+see\s+(?:you|aura)"
    r"|can\s+i\s+see\s+(?:you|aura)"
    r"|show\s+(?:me\s+)?(?:yourself|aura|your\s+(?:hologram|avatar))"
    r")"
    r"(?:\s+(?:aqui|a\s+ti|en\s+pantalla|en\s+el\s+escritorio|"
    r"en\s+el\s+panel))?"
    r"(?:\s*,?\s*(?:por\s+favor|porfa))?[?.!]*$")

# MAPA INTERNO: "abre el mapa", "muéstrame el mapa", "abre google maps".
# Se resuelve antes de _OPEN para que el mapa de Aura no se confunda con una
# app instalada llamada "mapa" ni con "google maps" como app externa.
_OPEN_MAP = re.compile(
    r"^(?:"
    r"(?:(?:me\s+)?(?:puedes|podrias)\s+|por\s+favor\s+)?"
    r"(?:abre(?:me)?|abrime|abrir(?:me)?|mostra(?:me)?|muestra(?:me)?|"
    r"mostrar(?:me)?|ensena(?:me)?|ve(?:r)?|open|show)\s+"
    r"(?:(?:el|la|mi|the)\s+)?"
    r"|(?:el|la)\s+"
    r")?"
    r"(?:map(?:a)?(?:\s+de\s+google(?:\s+maps?)?)?|google\s+maps?)"
    r"(?:\s+en\s+(?:ventana|pantalla))?"
    r"(?:\s*,?\s*por\s+favor)?[?.!]*$")

# WEB POR NOMBRE: "abre la pagina de X" / "entra al sitio web de X".
# La web NO es una app de la allowlist: cae en open_site (LLM nombra el
# dominio y la app lo confirma vivo; sin cerebro, busqueda de Google).
_OPEN_SITE_PHRASE = re.compile(
    r"^(?:abre(?:me)?|abrime|abri(?:me)?|open|entra(?:\s+a)?)\s+(?:me\s+)?"
    r"(?:la\s+|el\s+|mi\s+|al\s+|una\s+)?"
    r"(?:pagina|paginas|web|sitio|portal)"
    r"(?:\s+web)?(?:\s+oficial)?\s+"
    r"(?:(?:de\s+(?:la|los|las)|del|de)\s+)?(?P<name>.+)$")
_OPEN_SITE_SUFFIX = re.compile(
    r"^(?:abre(?:me)?|abrime|abri(?:me)?|open)\s+(?:me\s+)?"
    r"(?P<name>.+?)\s+(?:la\s+)?(?:pagina|paginas|web|sitio|portal)"
    r"(?:\s+web)?(?:\s+oficial)?[?.!]*$")

# Un token con PUNTO y TLD ("youtube.com") es un sitio, nunca un alias de app.
_DOMAIN_HINT_RE = re.compile(
    r"^[a-z0-9][a-z0-9._-]*\.[a-z]{2,}$", re.IGNORECASE)

_OPEN_BROWSER_SITE = re.compile(
    r"^(?:(?:quiero\s+que|puedes|podrias|me\s+gustaria\s+que)\s+)?"
    r"(?:abre|abres|abras|abrir|abreme|abrime|open)\s+"
    r"(?P<name>.+?)\s+en\s+(?:el\s+)?(?:navegador|browser)[?.!]*$")
_CANCEL_ONLY = re.compile(
    r"^(?:no(?:[,.]?\s+no)?|nono|nope|no[,.]?\s+gracias|"
    r"mejor\s+no)\s*[?.!]*$")

_LIST_STARTS = ("muestra", "muestrame", "ensename", "dime",
                "ver", "lista", "listame")
_LIST_KEYWORDS = ("tarea", "pendiente", "task", "todo")
_LIST_SOLO = {
    "tareas", "mis tareas", "pendientes", "mis tareas pendientes",
    "tareas pendientes", "mis pendientes", "tareas de hoy", "todo pendiente",
    "to do", "my tasks", "todo list", "que tengo pendiente",
    "que tengo por hacer", "que hay pendiente", "show my tasks",
    "show pending tasks", "ver pendientes",
}
_LIST_ARTICLE = re.compile(r"^(?:las?|los|el|mis|mi)\s+")
_TASK_LIST_DAY = re.compile(
    r"^(?:que\s+)?"
    r"(?:(?:me\s+)?toca|tenemos|tengo(?:\s+que\s+hacer)?|hay|debo\s+hacer)"
    r"(?:\s+(?:en\s+(?:mi\s+)?ticktick|por\s+hacer|para\s+hacer|tareas?|pendientes?))*"
    r"\s+(?:(?:para|de)\s+)?(?P<day>hoy|manana|pasado\s+manana)"
    r"(?:\s+(?:o|y)\s+manana)?"
    r"(?:\s+(?:en|de)\s+(?:mi\s+)?ticktick)?[?.!]*$")
_TASKS_DAY = re.compile(
    r"^(?:"
    r"(?:que\s+)?(?:tareas?|pendientes?)\s+(?:tenemos|tengo|hay|tocan)\s+"
    r"(?:para\s+|de\s+)?"
    r"|(?:(?:mis?|las)\s+)?(?:tareas?|pendientes?)"
    r"(?:\s+(?:de|para))?\s+"
    r")(?P<day>hoy|manana|pasado\s+manana)"
    r"(?:\s+(?:o|y)\s+manana)?"
    r"(?:\s+(?:en|de)\s+(?:mi\s+)?ticktick)?[?.!]*$")
_TASK_QUERY_PREFIX = re.compile(
    r"^(?:(?:oye|mira|a\s+ver|aver|por\s+favor|porfa|"
    r"dime|revisa(?:me)?|(?:le\s+)?pregunto|"
    r"(?:le\s+)?pregunta(?:me)?|"
    r"muestra(?:me)?|ensena(?:me)?|abre(?:me)?|lee(?:me)?|"
    r"quiero\s+ver|dejame\s+ver|necesito\s+ver)\s+)+")

# VOZ al pedir las tareas de un dia ("mira que tenemos hoy en ticktick ..."):
#   - "no las leas", "sin leerlas", "solo muestramelas", "en silencio"
#     -> solo la ventana, Aura no habla ("silent").
#   - "leemelas", "y leelas", "en voz alta" -> ventana + lectura ("read").
# Sin modificador Aura abre la ventana y las lee (el comportamiento de
# siempre ya hablaba la lista). El texto sin el modificador solo se usa para
# reconocer la consulta; el original sigue su camino si no era de tareas.
_TASK_JOINER = r"(?:(?:,|\.|;|\by\b|\bpero\b|\btambien\b|\bademas\b)\s*)*"
_TASK_SILENT = re.compile(
    _TASK_JOINER +
    r"\b(?:"
    r"no\s+(?:me\s+)?(?:las|los|lo)\s+(?:leas|digas|dictes)"
    r"|que\s+no\s+(?:me\s+)?(?:las|los|lo)\s+(?:leas|digas|dictes)"
    r"|no\s+(?:me\s+)?(?:hables|leas|digas)"
    r"|sin\s+(?:leer(?:me)?(?:las|los|lo)?|decir(?:me)?(?:las|los|lo)?"
    r"|hablar|voz|sonido)"
    r"|(?:solo|solamente|unicamente|nada\s+mas)\s+(?:quiero\s+|necesito\s+)?"
    r"(?:muestra(?:me)?(?:las|los|lo)?|mostrar(?:me)?(?:las|los|lo)?"
    r"|ver(?:las|los|lo)?|la\s+ventana)"
    r"|en\s+silencio"
    r")\b(?:\s+en\s+voz\s+alta)?"
    r"(?:\s*(?:por\s+favor|porfa|gracias))?")
_TASK_READ = re.compile(
    _TASK_JOINER +
    r"\b(?:"
    r"(?:quiero\s+que\s+)?(?:me\s+)?(?:las|los|lo)\s+(?:leas|digas|dictes)"
    r"|lee(?:me)?(?:las|los|lo)"
    r"|dime(?:las|los|lo)|di(?:las|los|lo)"
    r"|en\s+voz\s+alta"
    r")\b(?:\s*(?:por\s+favor|porfa|gracias))?")
_TASK_TRAILING_POLITE = re.compile(
    r"\s+(?:por\s+favor|porfa|gracias)(?=[?.!]*$)")
_TASK_DANGLING_CONJ_END = re.compile(r"\s+(?:y|e|pero)(?=[?.!]*$)")
_TASK_DANGLING_CONJ_START = re.compile(r"^(?:y|e|pero)\s+")
_HYDRATION_ENABLE = re.compile(
    r"^(?:activa(?:r)?|enciende|inicia)\s+(?:los\s+)?"
    r"(?:recordatorios?\s+(?:de\s+)?(?:agua|hidratacion)|hidratacion)"
    r"(?:\s+(?:por\s+favor|para\s+mi))?[?.!]*$")
_HYDRATION_DISABLE = re.compile(
    r"^(?:desactiva(?:r)?|apaga|pausa|deten)\s+(?:los\s+)?"
    r"(?:recordatorios?\s+(?:de\s+)?(?:agua|hidratacion)|hidratacion)"
    r"(?:\s+(?:por\s+favor|por\s+hoy))?[?.!]*$")
_HYDRATION_INTAKE = re.compile(
    r"^(?:(?:acabo\s+de\s+(?:tomar|beber))|"
    r"(?:(?:ya\s+)?(?:tome|bebi|he\s+tomado|he\s+bebido))|"
    r"registra\s+que\s+(?:tome|bebi))\s+"
    r"(?:(?:un\s+)?vaso\s+de\s+)?agua[?.!]*$")
_HYDRATION_STATUS = re.compile(
    r"^(?:estado\s+de\s+(?:mi\s+)?hidratacion|"
    r"como\s+va\s+mi\s+hidratacion|"
    r"cuanta\s+agua\s+(?:he\s+)?(?:tomado|bebido)\s+hoy|"
    r"mis\s+recordatorios\s+de\s+agua)[?.!]*$")
_HYDRATION_SCHEDULE = re.compile(
    r"^(?:ajusta|configura|cambia)\s+(?:mi\s+)?"
    r"(?:horario\s+de\s+hidratacion|horario\s+de\s+agua)\s+"
    r"(?:de\s+)?(?P<wake>(?:[01]\d|2[0-3]):[0-5]\d)\s+"
    r"(?:a|hasta)\s+(?P<sleep>(?:[01]\d|2[0-3]):[0-5]\d)[?.!]*$")
_HYDRATION_INTERVAL = re.compile(
    r"^(?:configura|cambia|pon|ajusta)?\s*(?:mis?\s+)?"
    r"(?:avisos?\s+de\s+)?(?:agua|hidratacion)\s+"
    r"(?:cada\s+)?(?P<amount>\d{1,3})\s*"
    r"(?P<unit>minutos?|mins?|horas?|hrs?)[?.!]*$")
_HYDRATION_PAUSE = re.compile(
    r"^(?:pausa|pospon(?:me)?)\s+(?:los\s+)?(?:avisos?\s+de\s+)?"
    r"(?:agua|hidratacion)(?:\s+(?:por\s+)?dos\s+horas?)?[?.!]*$")
_SYNCH = re.compile(r"^(?:sincroniz(?:a|ame|ar)(?:\s+ahora)?|sync(?:\s+now)?)$")

_MUTE = re.compile(
    r"^(?:silenciate|silencial[oa]|silenciar|mutea?te?|mute\b|unmute|"
    r"desmuteate?|hablame)$")
_STOP = re.compile(r"^(?:detente|para\s+de\s+hablar|stop\s+talking)$")
# "para" sola: freno de emergencia de narracion + voz proactiva + cola.
_STOP_ALL = re.compile(
    r"^(?:para|para\s+ya|para\s+todo|detente|cancela\s+todo|"
    r"silencio\s+total|emergency\s+stop|stop)\s*[.?!]*\s*$")
# Como va el trabajo en curso (respuesta hablada, sin LLM).
_HOW_GOING = re.compile(
    r"^(?:como\s+vas(?:\s+con\s+eso)?|como\s+va(?:\s+eso)?|"
    r"en\s+que\s+vas|que\s+tal\s+va(?:\s+eso)?|como\s+va\s+la\s+tarea|"
    r"que\s+estas\s+haciendo|en\s+que\s+andas|status)\s*[.?!]*\s*$")
_SYSTEM_DIAGNOSTICS = re.compile(
    r"^(?:(?:revisa(?:r)?|checa(?:r)?|comprueba|verifica)\s+"
    r"(?:el\s+estado\s+de\s+)?aura|"
    r"(?:haz|realiza)\s+(?:un\s+)?diagnostico\s+(?:de\s+)?aura|"
    r"diagnostico\s+(?:de\s+)?aura|"
    r"(?:revisa|comprueba)\s+si\s+aura\s+funciona)\s*[.?!]*$")
_DAY_PLAN = re.compile(
    r"^(?:planifica(?:r)?|organiza(?:r)?|arma(?:r)?)\s+"
    r"(?:(?:mi|el)\s+)?(?:dia|jornada)(?:\s+de\s+hoy)?[?.!]*$")
# No molestar: "no me molestes (por una hora / hoy)".
_DND = re.compile(
    r"^(?:no\s+me\s+molestes|modo\s+no\s+molestar|no\s+molestar)"
    r"(?P<tail>\s+.*)?$")
# Mover la animacion de audio ("coloca tu voz a la izquierda"): verbo +
# palabra de la animacion (o pronombre pegado: "colocala abajo"); el lado
# lo clasifica overlay_position_from().
_OVERLAY_MOVE_KW = re.compile(
    r"^(?:pon(?:me|le)?|colocate?|coloca(?:me|le)?|cambiate?|"
    r"cambia(?:me|le)?|pasate?|pasa(?:me|le)?|muevete?|mueve(?:me|le)?|"
    r"llevate?|lleva(?:me|le)?|meteme)\b"
    r"(?:\s+(?:tu|tus|la|el|lo|los|las|mi|me|te))?\s+"
    r"(?:voz|animacion|visual|onda|orbe|halo)\b(?P<tail>[\s\S]*)$")
_OVERLAY_MOVE_CLITIC = re.compile(
    r"^(?:colocal[aeo]|ponl[aeo]|pasal[aeo]|muevel[aeo]|lleva?l[aeo]|"
    r"cambial[aeo]|metem[aeo])\b(?P<tail>[\s\S]*)$")
_DND_OFF = re.compile(
    r"^(?:(?:desactiva|quita|apaga|termina|cancela|sal\s+de)\s+"
    r"(?:el\s+|del\s+)?(?:modo\s+)?(?:no\s+molestar|no\s+molestes)"
    r"|vuelve\s+a\s+avisarme|ya\s+(?:puedes|puede)\s+avisarme)$")
# Hablar menos / mas (narracion + frecuencia proactiva, un paso).
_TALK_LESS = re.compile(
    r"^(?:habla(?:me)?\s+menos|habla\s+mas\s+bajo|menos\s+charla|"
    r"baja(?:le)?\s+(?:la\s+)?(?:charla|voz)|se\s+mas\s+callad[ao]|"
    r"no\s+hables\s+tanto)$")
_TALK_MORE = re.compile(
    r"^(?:habla(?:me)?\s+mas|mas\s+charla|sube(?:le)?\s+(?:la\s+)?(?:charla|voz)|"
    r"sigue\s+hablando|comenta(?:me)?\s+mas)$")
_PRESENCE_REST = re.compile(
    r"^(?:descansa|ve\s+a\s+descansar|vete\s+a\s+descansar|"
    r"a\s+descansar)\s*[.?!]*$")
_PRESENCE_SHUSH = re.compile(r"^(?:calla|callate)\s*[.?!]*$")
_PRESENCE_AWAY = re.compile(
    r"^(?:ya\s+vuelvo\s*,?\s*trabaja)\s*[.?!]*$")
_PRESENCE_RETURN = re.compile(
    r"^(?:estoy\s+de\s+vuelta|ya\s+volvi|volvi)\s*[.?!]*$")
_ROUTINE_SPEC = re.compile(
    r"^(?P<action>crea|crear|previsualiza|simula)\s+(?:la\s+)?rutina\s+"
    r"\"(?P<name>[^\"\r\n]{1,60})\"\s+cada\s+(?P<repeat>\d{1,5})\s*"
    r"(?P<unit>horas?|hs?|d[ií]as?|d)\s+(?:usa|usando)\s+skill\s+"
    r"(?P<skill>[a-z][a-z0-9_]{1,63})\s+(?:con\s+)?(?P<arguments>\{.*\})$",
    re.IGNORECASE)
_ROUTINE_LIST = re.compile(
    r"^(?:mis\s+)?rutinas\s*[.?!]*$", re.IGNORECASE)
_ROUTINE_PAUSE = re.compile(
    r"^(?:pausa|pausar)\s+(?:la\s+)?rutina\s+#?(?P<id>\d+)[.?!]*$",
    re.IGNORECASE)
_ROUTINE_RESUME = re.compile(
    r"^(?:reanuda|reanudar)\s+(?:la\s+)?rutina\s+#?(?P<id>\d+)[.?!]*$",
    re.IGNORECASE)
_ROUTINE_DELETE = re.compile(
    r"^(?:elimina|eliminar|borra|borrar|cancela|cancelar)\s+"
    r"(?:la\s+)?rutina\s+#?(?P<id>\d+)[.?!]*$", re.IGNORECASE)
_QUEUE_SKILL = re.compile(
    r"^(?:(?:cada|repite\s+cada)\s+(?P<repeat>\d{1,5})\s*"
    r"(?P<unit>minutos?|mins?|horas?|hs?|dias?|d)\s+)?"
    r"(?:encola|pon\s+en\s+cola|agrega\s+a\s+la\s+cola)\s+"
    r"(?:la\s+)?skill\s+(?P<skill>[a-z][a-z0-9_]{1,63})"
    r"(?:\s+prioridad\s+(?P<priority>[0-3]))?"
    r"\s+(?:con\s+)?(?P<arguments>\{.*\})$", re.IGNORECASE)
_APPROVAL_INBOX = re.compile(
    r"^(?:bandeja\s+de\s+aprobacion|aprobaciones\s+pendientes|"
    r"trabajos\s+por\s+aprobar)\s*[.?!]*$", re.IGNORECASE)
_APPROVE_JOB = re.compile(
    r"^(?:aprueba|aprobar|autoriza)\s+(?:el\s+)?trabajo\s+#?(?P<id>\d+)"
    r"\s*[.?!]*$", re.IGNORECASE)
_CANCEL_JOB = re.compile(
    r"^(?:cancela|deten)\s+(?:el\s+)?trabajo\s+#?(?P<id>\d+)"
    r"\s*[.?!]*$", re.IGNORECASE)
_RESUME_QUEUE = re.compile(
    r"^(?:reanuda|reanudar)\s+(?:la\s+)?cola\s*[.?!]*$", re.IGNORECASE)
_NEVER_THIS = re.compile(
    r"^(?:ya\s+no\s+me\s+avises(?:\s+mas)?(?:\s+de\s+esto)?|"
    r"no\s+me\s+avises(?:\s+mas)?(?:\s+de\s+esto)?|"
    r"deja\s+de\s+avisarme(?:\s+de\s+esto)?|"
    r"no\s+quiero\s+(?:mas\s+)?avisos\s+de\s+esto)\s*[.?!]*\s*$")
_WATCH_WHEN = re.compile(
    r"^(?:avisame|me\s+avisas|aviseme|notificame)\s+cuando\s+"
    r"(?P<what>.+?)(?:\s+(?:termine|acabe|finalice|este\s+listo))?\s*[.!?]*$")
_PROACTIVE_TEST = re.compile(
    r"^(?:prueba|testea|test)\s+(?:el\s+|un\s+)?(?:aviso|mensaje)\s+"
    r"proactivo\s*[.?!]*\s*$")
_PROACTIVE_STATUS = re.compile(
    r"^(?:estado|como\s+esta(?:n)?)\s+(?:de\s+)?(?:los\s+)?"
    r"(?:avisos|voz\s+proactiva)(?:\s+proactivos?)?\s*[.?!]*\s*$")
_HELP = re.compile(
    r"^(?:ayuda(?:me)?\b|help\b|\?"
    r"|que\s+puedes\s+hacer\?*$|que\s+sabes\s+hacer\?*$"
    r"|que\s+tienes\b|como\s+te\s+uso\?*)$")
_GREET = re.compile(
    r"^(?:hola\b|buenos\s+dias\b|buen\s+dias\b|buenas\s+noches\b|"
    r"buenas\s+tardes\b|buen[aos]\b|buenas\b|hey\b|hello\b|hi\b)$")
_KOKORO_VOICE = re.compile(
    r"^(?:usa|activa|pon(?:me)?|cambiale?)\s+(?:la\s+)?"
    r"(?:voz\s+(?:de\s+)?)?kokoro$")
_SAPI_VOICE = re.compile(
    r"^(?:usa|activa|pon(?:me)?|vuelve)\s+(?:la\s+)?"
    r"voz\s+(?:de\s+)?(?:windows|sistema|sapi|normal)$")
_EDGE_VOICE = re.compile(
    r"^(?:usa|activa|pon(?:me)?|cambiale?)\s+(?:la\s+)?"
    r"(?:voz\s+(?:de\s+)?)?edge$")

# -- permisos (acceso amplio, pantalla, vigia) ---------------------------------------
# Todo se da con 'permite ...' y se quita con 'revoca ...' (aura/access.py):
# nada de acceso amplio sin frase explicita del usuario.
_GOOD_PERMIT_VERB = r"(?:permite|permiteme|da(?:me)?\s+(?:el\s+)?permiso(?:\s+(?:de|para))?|activa)"
_GRANT_ALL = re.compile(
    rf"^{_GOOD_PERMIT_VERB}\s+(?:abrir|abra|abre)\s+"
    r"(?:todo|tudo|cualquier\s+(?:cosa|app|programa)|"
    r"lo\s+que\s+(?:sea|quier[ao]))$")
_GRANT_SCREEN = re.compile(
    rf"^{_GOOD_PERMIT_VERB}\s+(?:que\s+)?(?:ver|mir(?:a|e|ar|arte|ame))\s+"
    r"(?:mi\s+|la\s+)?pantalla(?!\s+en\s+(?:vivo|tiempo))$")
_GRANT_WATCH = re.compile(
    rf"^{_GOOD_PERMIT_VERB}\s+(?:que\s+)?(?:ver|mir(?:a|e|ar|arte|ame))\s+"
    r"(?:mi\s+|la\s+)?pantalla\s+en\s+(?:vivo|tiempo\s+real)$")
_GRANT_APP = re.compile(
    rf"^{_GOOD_PERMIT_VERB}\s+(?:abrir|abre)\s+(?P<target>.+)$")
_REVOKE = re.compile(
    r"^(?:revoca(?:r)?|quita(?:me)?\s+(?:el\s+)?permiso\s+(?:de|para)?|"
    r"desactiva)\s+(?P<what>.+)$")
_GRANT_STATUS = re.compile(
    r"^(?:estado|lista|muestrame|dime|ver)\s+(?:de\s+)?"
    r"(?:los\s+)?permisos?$")
_SCREEN_LOOK = re.compile(
    r"^(?:mir(?:a|ame|ate)\s+(?:mi\s+|la\s+)?pantalla"
    r"|mirame\s+esto|que\s+ves(?:\s+ahora?|\s+ahorita)?"
    r"|que\s+hay\s+en\s+(?:mi\s+)?pantalla|"
    r"ve\s+(?:mi\s+)?pantalla)$")
_SCREEN_STOP = re.compile(
    r"^(?:deja\s+de\s+(?:mira[r]|ver|espiar|vigilar)(?:\s+(?:mi\s+|la\s+)?pantalla)?"
    r"|deten\s+el\s+modo\s+vigia|para\s+el\s+modo\s+vigia)$")

# pregunta CON la pantalla como contexto (juego, codigo, error...)
# "mira mi pantalla y dime por donde camino", "mira la pantalla y como
# arreglo este error". El "y" + resto es la pregunta del usuario.
_SCREEN_ASK = re.compile(
    r"^mira(?:me|ste)?\s+(?:mi\s+|la\s+|el\s+)?pantalla\s*(?:,|\s+y\s+|\s+"
    r"e\s+)+(?:\s*(?:dime|diceme|explicame|ayudame|ensename)\s*)?"
    r"(?P<q>.+)$")
_SCREEN_WATCH = re.compile(
    r"^(?:mir(?:a|ame|ate)\s+(?:mi\s+|la\s+)?pantalla\s+"
    r"en\s+(?:vivo|tiempo\s+real)"
    r"|vigil(?:a|ame)\s+(?:mi\s+)?pantalla"
    r"|quedate\s+mirando\s+(?:mi\s+)?pantalla)$")

# -- ARCHIVOS Y CARPETAS de TU PC (aura/files.py) -----------------------------
# Solo raices conocidas (escritorio, documentos, descargas, imagenes,
# musica, videos); nombres limpios por aura.files.clean_name en la app;
# borrar SIEMPRE pide frase escrita (la app lo coordina).
_FILE_FOLDER_NOUN = r"(?:carpetas?|folders?|directorios?)"
_FILE_NOUN = (r"(?:bloc(?:k)?\s+de\s+notas|archivo[s]?|documento[s]?|"
              r"documento\s+de\s+texto|texto[s]?|ficher[oos]?)")
_FILES_ROOTS = (r"(?:escritorio|desktop|mis\s+documentos|documentos?"
                r"|descargas?|downloads?|imagenes?|fotos|musica|videos?)")
_FILES_NAME_PREFIX = (r"(?:llamad[oa]s?\s+|con\s+(?:el\s+)?nombre"
                      r"(?:\s+(?:de|para))?(?:\s+de\s+)?|de\s+)?")
_FILES_ROOT_TAIL = (r"(?:\s+(?:en|dentro\s+de)\s+(?:el\s+|la\s+|mi\s+)?"
                    rf"(?P<root>{_FILES_ROOTS}))?")
# Permisos de los ARCHIVOS: misma familia que "permite abrir todo", pero
# para el permiso files_full (aura/access.py GRANT_FILES).
_GRANT_FILES = re.compile(
    rf"^{_GOOD_PERMIT_VERB}\s+(?:a\s+aura\s+(?:pueda\s+|que\s+)?)?"
    r"(?:pueda\s+|usar\s+(?:la\s+)?|obtener\s+)?"
    r"(?:la\s+|el\s+|los\s+|las\s+)?"
    r"(?:escritura\s+de\s+|edicion\s+de\s+)?"
    r"(?:crear|escribir|editar|modificar|leer|abrir|borrar|eliminar)?\s*"
    r"(?:los\s+|las\s+|el\s+|la\s+)?"
    r"(?:archivos?(?:\s+y\s+carpetas)?|carpetas(?:\s+y\s+archivos)?|"
    r"documentos?|textos?)$")
_FILES_FOLDER = re.compile(
    rf"^(?:crea(?:me)?|haz(?:me)?|hace(?:me)?|monta(?:me)?|nueva)\s+"
    r"(?:un[as]?\s+|el\s+|la\s+|los\s+|las\s+|mis\s+)?"
    rf"(?P<kind>{_FILE_FOLDER_NOUN})\s+"
    rf"{_FILES_NAME_PREFIX}"
    r"(?P<name>.+?)"
    rf"{_FILES_ROOT_TAIL}\s*$")
_FILES_FILE = re.compile(
    rf"^(?:crea(?:me)?|haz(?:me)?|hace(?:me)?|escribe(?:me)?)\s+"
    r"(?:un[as]?\s+|el\s+|la\s+|unos\s+|los\s+|las\s+|mis\s+)?"
    rf"(?P<kind>{_FILE_NOUN})\s+"
    rf"{_FILES_NAME_PREFIX}"
    r"(?P<rest>[\s\S]+)$")
_FILES_FOLDER_FILE_CHAIN = re.compile(
    r"^(?:crea(?:me)?|haz(?:me)?|hace(?:me)?)\s+"
    r"(?:un[ao]?\s+)?(?:carpeta|folder|directorio)\s+"
    r"(?:(?:llamalo|llamala|llamado|llamada|"
    r"con\s+(?:el\s+)?nombre(?:\s+de)?)\s+)?"
    r"(?P<folder>.+?)\s+y\s+"
    r"(?:crea(?:me)?|haz(?:me)?|hace(?:me)?|escribe(?:me)?)\s+"
    r"(?:un[oa]?\s+)?(?:bloc(?:k)?\s+de\s+notas|archivo|documento)\s*"
    r"(?:(?:llamado|llamada|llamalo|llamala)\s+)?"
    r"(?P<file>.*?)\s+dentro\s+de\s+"
    r"(?:(?:el|ella|la|esa|este|esta|dicha)\s*)?"
    r"(?:folder|carpeta)?\s*[.!?]*$")
_FILES_APPEND = re.compile(
    rf"^(?:agreg(?:a|ame|ale|adle)|anhadel[ae]|anhade|escribel[ae]|"
    r"metel[ae]|echale|sumale)\s+(?P<text>.+?)\s+"
    r"(?:en\s+(?:el\s+|la\s+|mi\s+)?|dentro\s+de\s+(?:el\s+|la\s+|mi\s+)?|"
    r"al\s+|a\s+la\s+|a\s+el\s+|a\s+mi\s+)"
    rf"(?P<kind>{_FILE_NOUN}|{_FILE_FOLDER_NOUN})\s+"
    r"(?:llamad[oa]s?\s+)?"
    r"(?P<name>.+?)"
    rf"(?:\s+(?:en|dentro\s+de)\s+(?:el\s+|la\s+|mi\s+)?(?P<root>{_FILES_ROOTS}))?"
    r"\s*$")
_FILES_READ = re.compile(
    rf"^(?:lee(?:me)?|leemelo|mostrame|ensename)\s+(?:el\s+|la\s+|mi\s+)?"
    rf"(?:bloc\s+de\s+notas|archivo|documento|texto|fichero)\s+"
    rf"{_FILES_NAME_PREFIX}"
    r"(?P<name>.+?)"
    rf"(?:\s+(?:en|de|dentro\s+de)\s+(?:el\s+|la\s+|mi\s+)?(?P<root>{_FILES_ROOTS}))?"
    r"\s*$")
_FILES_READ_ALT = re.compile(
    rf"^que\s+dice\s+(?:el\s+|la\s+|mi\s+)?(?:bloc\s+de\s+notas|archivo|"
    rf"documento|texto|fichero)\s+{_FILES_NAME_PREFIX}"
    r"(?P<name>.+?)"
    rf"(?:\s+(?:en|de|dentro\s+de)\s+(?:el\s+|la\s+|mi\s+)?(?P<root>{_FILES_ROOTS}))?"
    r"\s*$")
_FILES_DELETE = re.compile(
    r"^(?:borr[ae]|borrame|borrar|elimin[ae]|eliminame|eliminar|remueve|"
    r"remueveme|sacame|desaparece(?:me)?)\s+"
    r"(?:el\s+|la\s+|los\s+|las\s+|mis\s+)?"
    rf"(?P<kind>(?:bloc\s+de\s+notas|archivo[s]?|documento[s]?|texto[s]?"
    rf"|ficher[oos]?|{_FILE_FOLDER_NOUN}))\b\s*"
    r"(?:llamad[oa]s?\s+|de\s+|el\s+)?"
    r"(?P<name>.+?)"
    rf"(?:\s+(?:en|de|dentro\s+de)\s+(?:el\s+|la\s+|mi\s+)?(?P<root>{_FILES_ROOTS}))?"
    r"\s*$")

# Orden compuesta dentro de un "abre ...": el fast path SOLO abre apps
# sueltas. Si el usuario encadena ("abre spotify y pon la playlist x",
# "abre brave y muestra el clima", "abre X y luego Z"), hay que dejar que
# el cerebro la reescriba con launch_app/open_url; antes el fast path se
# tragaba la frase entera como alias, no resolvía la app y la respuesta
# (error solo visual) se perdia si la ventana de chat no estaba abierta.
_CHAIN_CONNECTOR = re.compile(r"\b(?:luego|despues(?:\s+de\s+eso)?|traes)\b")
_CHAIN_AND = re.compile(
    r"\by\s+(?:pon(?:me|le)?|pone|reproduc(?:e|e|cir|ece)|muestr(?:a|ame)|"
    r"dame|manda|pide|busca|dime|abre|abrime|corre|ejecuta|arranca|"
    r"play|mira|ve|ensena|cambia|haz)\b")


def _is_composite_open(alias: str) -> bool:
    """El alias de un 'abre ...' arrastra otra orden detras?"""
    a = (alias or "").lower()
    if _CHAIN_CONNECTOR.search(a) or _CHAIN_AND.search(a):
        return True
    # "abre spotify y mi playlist de programacion": 'y' + cosa que no es
    # app conocida NO se resuelve aqui — lo decide el cerebro.
    return " y " in a


# multimedia / volumen --------------------------------------------------------
# Teclas virtuales del sistema (aura.media). No pisan nada del router:
# todas van ancladas ^...$ y los comandos hablados son frases completas.
_MEDIA_PATTERNS = (
    ("play", re.compile(
        r"^(?:dale\s+(?:play|a\s+la\s+musica)"
        r"|play(?:\s+(?:la\s+musica))?"
        r"|reanud(?:a|me)?(?:\s+la\s+musica)?"
        r"|continua\s+(?:la\s+musica|el\s+tema|el\s+video))$")),
    ("pause", re.compile(
        r"^(?:paus(?:a|ame|ar)\s*(?:\s+(?:la\s+musica))?"
        r"|suspende\s+(?:la\s+musica|el\s+video))$")),
    ("stop", re.compile(
        r"^(?:deten(?:er)?\s+la\s+musica|stop\s+(?:the\s+)?music)$")),
    ("next", re.compile(
        r"^(?:siguiente(?:\s+(?:cancion|tema|video|pista))?"
        r"|pasa(?:me)?\s+(?:la\s+)?(?:siguiente\s+)?"
        r"(?:cancion|tema|video|pista)"
        r"|salta(?:me)?\s+(?:la\s+)?(?:cancion|tema|video|pista)?"
        r"|next(?:\s+(?:song|track))?)$")),
    ("prev", re.compile(
        r"^(?:anterior(?:\s+(?:cancion|tema|video|pista))?"
        r"|a\s+la\s+anterior"
        r"|retrocede(?:\s+(?:la\s+cancion|el\s+tema))?"
        r"|previous(?:\s+(?:song|track))?)$")),
    ("volume_up", re.compile(
        r"^(?:sube|aumenta|dame\s+mas)(?:\s+(?:el\s+)?volumen)?$")),
    ("volume_down", re.compile(
        r"^(?:baja|reduce|dame\s+(?:menos|menos\s+volumen))"
        r"(?:\s+(?:el\s+)?volumen)?$")),
    ("mute", re.compile(
        r"^(?:silencia(?:r|me)?\s+(?:el\s+)?(?:volumen|pc|equipo)"
        r"|mutea?\s+(?:el\s+)?volumen|mute)$")),
)

# 'que estoy escuchando' -> estado de la sesion multimedia (sin IA).
_NOW_PLAYING = re.compile(
    r"^(?:que\s+(?:estoy\s+)?(?:escuchando|sonando|suena|cancion\s+es)|"
    r"cual\s+(?:es\s+la\s+)?(?:cancion|tema)|que\s+cancion\s+(?:suena|es)|"
    r"what\s+am\s+i\s+listening\s+to)\s*[.?]?\s*$")

# cierra apps / sesion ---------------------------------------------------------
_CLOSE_APP = re.compile(
    r"^(?:cierr(?:a|ame|ate)\b|quit(?:a|ame)\b|mata(?:me)?\b|killea(?:me)?\b"
    r"|kill\b|close\b)\s+(?P<target>.+)$")
_SESION_TARGET = re.compile(r"^(?:la\s+|el\s+|mi\s+|tu\s+)?sesion\b")

# carpetas conocidas (por nombre corto, sin permiso: son TUYAS) ----------------
_FOLDER_NAMES = {
    "descargas": "Downloads",
    "descarga": "Downloads",
    "escritorio": "Desktop",
    "documentos": "Documents",
    "mis documentos": "Documents",
    "imagenes": "Pictures",
    "mis imagenes": "Pictures",
    "musica": "Music",
    "mi musica": "Music",
    "videos": "Videos",
    "mis videos": "Videos",
}
_FOLDER_RE = re.compile(
    r"^(?:abre(?:me)?\b|abri\b|ensename\b|muestr(?:a|ame)\b|ponme\b)"
    r"\s+(?:(?:la|el|mis|mi)\s+)?(?:carpetas?\s*(?:de\s+)?)?"
    r"(?P<folder>descargas?|escritorio|documentos|mis documentos|"
    r"ima?genes|mis imagenes|musica|mi musica|videos|mis videos)"
    r"(?:\s+(?:de\s+)?(?:aura|la\s+pc|el\s+pc))?\??$")

# busqueda web directa -> abre el navegador con la busqueda --------------------
_WEBSEARCH = re.compile(
    r"^(?:busc(?:a|ame)\s+(?:en\s+(?:google|internet|la\s+web)\s+)?"
    r"|googlea(?:me)?\s+|search\s+(?:the\s+)?(?:web|internet)\s+)"
    r"(?:sobre\s+|acerca\s+de\s+)?(?P<q>.+?)"
    r"\s*(?:en\s+(?:google|la\s+web|internet(?:\s+en\s+linea)?))?"
    r"\s*\??$")

# frases que NO son busqueda web aunque empiecen con "busca"
_LOCAL_SEARCH = re.compile(
    r"en\s+(?:mis\s+|tu\s+|tus\s+)?(?:tareas|pendientes|lista|agenda|"
    r"memoria|notion|ticktick)\b|\bnotion\b.*(?:en|de)\s+(?:mi|el|tu)\s+"
    r"notion")

# 'busca la playlist X', 'busca X en spotify' -> buscar en Spotify, no en
# el navegador.
_SPOTIFY_SEARCH = re.compile(
    r"^busca(?:me)?\s+(?P<q>.+?)\s*(?:en\s+spotify)?\s*\??$")
_SPOTIFY_ITEM_RE = re.compile(
    r"\b(?:playlist|lista|sesion|sesión|cancion|canción|canciones|tema|"
    r"temas|podcast|podcasts|album|álbum|disco)\b")

# musica concreta: el usuario quiere SONAR algo especifico en Spotify
# (no un toggle: eso es media). 'pon blinding lights', 'ponme la playlist
# de coding session', 'reproduce bad bunny'.
_PLAY_MUSIC_KW = re.compile(
    r"^(?:pon(?:me)?|reproduce(?:me)?|escucha(?:me)?|dale\s+play(?:\s+a|\s+al)?)"
    r"\s+(?:(?:la|el|mi|una|un)\s+)?"
    r"(?P<kind>cancion|tema|playlist|lista|album|musica)(?:\s+de\s+|:)?"
    r"(?P<q>.+)$")
_PLAY_MUSIC_ANY = re.compile(
    r"^(?:pon(?:me)?|reproduce(?:me)?|escucha(?:me)?)\s+(?P<q>.+)$")

# guardar / quitar en MIS favoritos de Spotify:
# 'agrega la playlist cumbia a mis favoritos', 'agrega X a mi me gusta'
_FAV_TARGET = (r"(?:mis\s+favoritos|mi\s+favoritos|me\s+gusta|"
               r"mi\s+biblioteca|la\s+biblioteca|los\s+favoritos|"
               r"mis\s+guardadas|mis\s+canciones\s+guardadas)")
_FAV_SEP = r"(?:(?:en\s+)?mi\s+|a\s+|en\s+|de\s+)?"
_FAVORITES_ADD = re.compile(
    r"^(?:agrega|agregar|agregame|añade|anade|añademe|guarda|guardame|"
    r"salva|salvame|pon)\s+(?P<q>.+?)\s+" + _FAV_SEP + _FAV_TARGET + r"\s*$")
_FAVORITES_REMOVE = re.compile(
    r"^(?:quita|quitar|quítame|elimina|eliminar|saca|sacar|borra|"
    r"borrar)\s+(?P<q>.+?)\s+" + _FAV_SEP + _FAV_TARGET + r"\s*$")

# cosas que empezan con 'pon' PERO no son musica
_PLAY_MUSIC_NOISE = re.compile(
    r"\b(?:voz|volumen|tareas?\b|pendientes|modo|suspension|apagad[oa]|"
    r"temas?\s+(?:claro|oscuro)|recordatorio|recordame)\b")


def _play_music_probe(view: str) -> tuple[str, str] | None:
    """(busqueda, tipo) del pedido de musica, o None si no lo es.

    'tipo' es 'playlist' cuando el usuario nombro una lista (playlist,
    lista, sesion, album) y 'song' en el resto: AURA tiene que saberlo
    para no buscar una CANCION cuando lo que quiere es su playlist.
    """
    for pattern, kind in ((_PLAY_MUSIC_KW, None), (_PLAY_MUSIC_ANY, "song")):
        m = pattern.match(view)
        if m:
            q = (m.group("q") or "").strip(" ?!.,")
            if q and not _PLAY_MUSIC_NOISE.search(q) \
                    and not _LOCAL_SEARCH.search(q):
                if kind is None:
                    keyword = (m.group("kind") or "").lower()
                    kind = "playlist" if keyword in (
                        "playlist", "lista", "album") else "song"
                return q, kind
            break              # 'pon la voz kokoro': no reintenta el ANY
    return None

# -- chat rapido sin cerebro (respuestas locales, habladas siempre) ----------
_HOW_ARE_YOU = re.compile(
    r"^(?:como\s+(?:estas|andas|te\s+v[ae]?|te\s+va|va[s]?\s+todo)\??"
    r"|que\s+tal\??|how\s+are\s+you\??)$")
_WHO_ARE_YOU = re.compile(
    r"^(?:quien(?:es)?\s+eres\??|que\s+eres\??|eres\s+(?:una?\s+)?(?:ia|ai)\??"
    r"|what\s+are\s+you\??|who\s+are\s+you\??)$")
_JARVIS_QUESTION = re.compile(
    r"^(?:"
    r"(?:quien(?:\s+es)?|que\s+es|que\s+opinas\s+de|que\s+piensas\s+de|"
    r"hablame\s+de|dime\s+(?:quien\s+es|algo\s+sobre)|conoces\s+a)\s+jarvis"
    r"|jarvis\s+(?:es|seria|sera)\s+(?:mejor|superior|mas\s+inteligente)"
    r"(?:\s+(?:que|a)\s+(?:tu|ti|usted))?"
    r"|(?:eres|soy)\s+(?:mejor|superior)\s+(?:que|a)\s+jarvis"
    r"|(?:who\s+is|what\s+is|what\s+do\s+you\s+think\s+(?:of|about)|"
    r"tell\s+me\s+about)\s+jarvis"
    r"|are\s+you\s+(?:better|smarter|superior)\s+than\s+jarvis"
    r"|is\s+jarvis\s+(?:better|smarter|superior)\s+than\s+you"
    r"|jarvis\s+is\s+(?:better|smarter|superior)\s+than\s+you"
    r")\??$")

# -- sesion de trabajo / cierre de jornada ----------------------------------
# Frases COMPLETAS, en minusculas y sin acentos (vista). Van antes de
# close_app y de complete_task a proposito: "cierra todo" no es una app
# llamada "todo" y "finalizar tarea" no completa una pendiente.
_WORK_START = re.compile(
    r"^(?:ya\s+)?(?:es\s+hora\s+de|hora\s+de|vamos\s+a|vamonos\s+a|a)\s+"
    r"(?:trabajar|chambear|darle|producir|ponerse\s+a\s+trabajar)"
    r"(?:\s+(?:ya|bro|duro|ahora|compadre))?$"
    r"|^(?:manos\s+a\s+la\s+obra|al\s+trabajo)$"
    r"|^(?:(?:entra|entrar|ponme|ponerme|activa|activar|arranca|arrancar|"
    r"empieza|empezar)\s+(?:en\s+)?)?(?:el\s+)?modo(?:\s+de)?\s+"
    r"(?:trabajo|oficina|enfoque|concentracion|focus|deep\s+work|"
    r"productividad)$"
    r"|^(?:work|focus|deep\s+work)\s+mode$"
    r"|^(?:it'?s\s+)?time\s+to\s+work$"
)
_WRAP_UP = re.compile(
    r"^(?:finaliz(?:a|ar|amos|emos)|termin(?:a|ar|amos|emos)|"
    r"cerr(?:a|ar|amos|emos)|acab(?:a|ar|amos|emos))\s+"
    r"(?:la\s+|el\s+|mi\s+|esta\s+)?"
    r"(?:tarea|jornada|dia|sesion(?:\s+de\s+trabajo)?|turno|labores)"
    r"(?:\s+(?:de\s+hoy|por\s+hoy|ya|bro))?$"
    r"|^(?:ya\s+)?(?:termine|acabe|cerre)\s+por\s+hoy$"
    r"|^(?:terminar|terminamos|finalizar|finalicemos)\s+por\s+hoy$"
    r"|^(?:cerrar|cerremos|cierra|cierrame|finalizar|finalicemos|terminar)\s+"
    r"(?:todo|todo\s+lo\s+(?:que\s+)?(?:tengo|tenga|tienes)\s+abierto|"
    r"todas\s+las\s+apps|todo\s+abierto)$"
    r"|^modo\s+(?:descanso|cierre)$"
)

# -- energia del PC (acciones fijas de Windows, jamas shell arbitraria) ------
# El apagado/reinicio pide confirmacion y tiene una cuenta regresiva fija:
# 'cancela el apagado' lo aborta (shutdown /a). audit quedan en el log.
_POWER_OFF = re.compile(
    r"^(?:(?:apag(?:a|ue|ar|ame)\s+(?:(?:mi|el|la)\s+)?"
    r"(?:pc|computador[ao]?|equipo|ordenador|computer))|"
    r"apag[aá]la|(?:shut\s?down|turn\s+off)\s+"
    r"(?:(?:my|the)\s+)?(?:pc|computer))"
    r"(?:\s+(?P<when>en\s+\d+\s+(?:segundos?|minutos?|horas?)|"
    r"a\s+las?\s+\d{1,2}(?::\d{2})?\s*(?:am|pm)?))?"
    r"(?:\s+(?:ya|ahora|ahorita|al\s+tiro))?\s*\??$")
_POWER_RESTART = re.compile(
    r"^(?:reinicia(?:r|me)?|restart)\s+(?:mi\s+|el\s+|la\s+)?"
    r"(?:pc|computador[ao]?|equipo|ordenador|computer)\s*\??$")
_POWER_SLEEP = re.compile(
    r"^(?:suspende(?:r|me)?\s+(?:(?:mi|la)\s+)?"
    r"(?:pc|computador[ao]?|equipo|ordenador|computer)"
    r"|pon(?:me)?\s+(?:mi\s+)?(?:pc|equipo)\s+en\s+suspension"
    r"|sleep\s+(?:my\s+|the\s+)?(?:pc|computer))\s*\??$")
_POWER_HIBERNATE = re.compile(
    r"^(?:hiberna(?:r|me)?\s+(?:(?:mi|la)\s+)?"
    r"(?:pc|computador[ao]?|equipo|ordenador)|"
    r"pon(?:me)?\s+(?:mi\s+)?(?:pc|equipo)\s+en\s+hibernacion)\s*\??$")
_POWER_LOGOFF = re.compile(
    r"^(?:cierra(?:r)?\s+(?:la\s+)?sesion|"
    r"cierra(?:r)?\s+sesion\s+de\s+windows|log\s?off)\s*\??$")
_POWER_CONFIRM = re.compile(
    r"^(?:confirmo(?:\s+el)?\s+apagado|confir(?:ma|me)\s+(?:el\s+)?apagado"
    r"|apagado\s+confirmado)$")
_POWER_CANCEL = re.compile(
    r"^(?:cancela(?:r)?(?:\s+(?:el\s+)?apagado)?|aborta(?:r)?\s+(?:el\s+)?apagado"
    r"|cancel\s+(?:the\s+)?shutdown)$")
_POWER_LOCK = re.compile(
    r"^(?:bloque(?:a|ame|ar|ue)\s+(?:mi\s+|el\s+|la\s+)?"
    r"(?:pc|pantalla|equipo|computador[ao]?|ordenador|windows|computer)"
    r"|lock\s+(?:my\s+|the\s+)?(?:pc|screen|computer|workstation))\s*\??$")
_BRIGHTNESS = re.compile(
    r"^(?P<verb>pon|ajusta|cambia|sube|baja)\s+(?:el\s+)?brillo"
    r"(?:\s+(?:a|al)\s+(?P<percent>\d{1,3})\s*%?)?\s*\??$")
_VOLUME_SET = re.compile(
    r"^(?:pon|ajusta|sube|baja)\s+(?:el\s+)?volumen"
    r"\s+(?:a|al)\s+(?P<percent>\d{1,3})\s*%?\s*\??$")
_SCREENSHOT = re.compile(
    r"^(?:toma(?:me)?\s+)?(?:una\s+)?(?:captura|screenshot)"
    r"(?:\s+de\s+(?:la\s+)?pantalla)?\s*\??$")
_FOCUS_APP = re.compile(
    r"^(?:cambia(?:r)?\s+a|ve\s+a|trae\s+(?:al\s+frente\s+)?|"
    r"bring\s+up\s+|switch\s+to\s+)(?:la\s+ventana\s+de\s+)?"
    r"(?P<name>.+?)\s*\??$")
_TIMER = re.compile(
    r"^(?:(?:pon(?:me)?\s+)?(?:un\s+)?temporizador|"
    r"recu[eé]rdame|av[ií]same)"
    r"\s+(?:de\s+|en\s+)?(?P<amount>\d{1,5})\s*"
    r"(?P<unit>segundos?|mins?|minutos?|hrs?|horas?)"
    r"(?:\s+(?:(?:para|que)\s+)?(?P<title>.+))?\s*\??$")
_TIMER_CANCEL = re.compile(
    r"^(?:cancela(?:r)?\s+(?:el\s+)?(?:temporizador|timer)|"
    r"cancela(?:r)?\s+(?:mi\s+)?temporizador)\s*\??$")
_REMINDER_LIST = re.compile(
    r"^(?:mis\s+recordatorios|lista(?:me)?\s+(?:mis\s+)?recordatorios)\s*[?.!]*$")
_REMINDER_DONE = re.compile(r"^hecho(?:\s+(\d+))?\s*[?.!]*$")
_REMINDER_SNOOZE = re.compile(
    r"^pospon(?:me)?\s+(?P<amount>\d{1,4})\s*"
    r"(?P<unit>minutos?|mins?|horas?|hrs?)\s*[?.!]*$")
_REMINDER_CANCEL = re.compile(
    r"^cancela(?:r)?\s+(?:el\s+)?recordatorio\s+#?(?P<number>\d+)\s*[?.!]*$")
_TIMEZONE_STATUS = re.compile(
    r"^(?:zona\s+horaria|zona\s+horaria\s+de\s+windows|"
    r"zona\s+horaria\s+actual)\s*[?.!]*$")
_TIMEZONE_SET = re.compile(
    r"^cambia(?:r)?\s+(?:la\s+)?zona(?:\s+horaria)?\s+"
    r"(?:de\s+aura\s+)?a\s+(?P<zone>[a-z0-9_./+-]+)\s*[?.!]*$")
_TIMEZONE_CONFIRM = re.compile(
    r"^confirmo\s+cambiar\s+la\s+zona\s+horaria\s+a\s+"
    r"(?P<zone>[a-z0-9_./+-]+)\s*[?.!]*$")
_ALARM = re.compile(
    r"^(?:(?:pon(?:me)?|crea|programa)\s+)?(?:una\s+)?alarma\s+"
    r"(?:(?P<repeat_before>diaria|todos\s+los\s+d[ií]as|cada\s+"
    r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)"
    r"(?:\s+y\s+(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo))*)\s+)?"
    r"(?:a\s+las?\s+)?(?P<time>\d{1,2}(?::\d{2})?\s*(?:am|pm)?)"
    r"(?:\s+(?P<repeat_after>diaria|todos\s+los\s+d[ií]as|cada\s+"
    r"(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo)"
    r"(?:\s+y\s+(?:lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo))*))?"
    r"(?:\s+(?:para|que\s+diga)\s+(?P<title>.+))?\s*\??$")
_ALARM_LIST = re.compile(
    r"^(?:mis\s+alarmas|lista(?:me)?\s+(?:mis\s+)?alarmas)\s*[?.!]*$")
_ALARM_ACTION = re.compile(
    r"^(?P<verb>apaga|deten|pospon|borra|elimina|cancela|activa|desactiva)\s+"
    r"(?:la\s+)?alarma(?:\s+#?(?P<number>\d+))?\s*[?.!]*$")


def _duration_seconds(amount: str, unit: str) -> int:
    value = int(amount)
    if unit.startswith(("seg", "sec")):
        return value
    if unit.startswith(("hora", "hr")):
        return value * 3600
    return value * 60


def _clock_delay(text: str) -> int:
    match = re.search(
        r"a\s+las?\s+(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text)
    if not match:
        return 30
    hour, minute = int(match.group(1)), int(match.group(2) or 0)
    suffix = match.group(3)
    if suffix:
        hour = hour % 12 + (12 if suffix == "pm" else 0)
    if hour > 23 or minute > 59:
        return 30
    now = datetime.now().astimezone()
    target = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return max(30, int((target - now).total_seconds()))

# -- investigar (cerebro con busqueda web si el modelo la trae) ---------------
_RESEARCH = re.compile(
    r"^(?:investig(?:a|ame|ueme|ar|ue)|averigu(?:a|ame|ar)"
    r"|inform(?:a|ame)\s+(?:en\s+internet\s+)?)"
    r"\s+(?:en\s+(?:internet|la\s+web)\s+)?(?:sobre\s+|acerca\s+de\s+|de\s+)?"
    r"(?P<topic>.+?)\s*\??$")

_CLIMATE = re.compile(
    r"^(?:que\s+)?(?:clima|tiempo)(?:\s+(?:hace|de|para))?\s+"
    r"(?:(?P<day>hoy|manana)\s+)?(?:en\s+)?(?P<place>.+?)\s*[?.!]*$")
_ORGANIZE = re.compile(
    r"^ordena(?:r)?\s+(?:mis\s+)?descargas"
    r"(?P<date>\s+por\s+fecha)?\s*[?.!]*$")
_UNDO_ORGANIZE = re.compile(r"^(?:deshaz|deshacer)\s+(?:el\s+)?orden\s*[?.!]*$")

# -- captura rapida en Notion -------------------------------------------------------
# "apunta en notion: idea" / "anota esto en mi notion" / "guarda en Notion que...".
# Va ANTES de _CREATE: sin esto, 'apunta en notion: X' se volvia una tarea
# local llamada 'en notion: X' y la nota nunca llegaba.
_NOTE_NOTION = re.compile(
    r"^(?:me\s+gustaria\s+que\s+|quiero\s+que\s+|puedes\s+|podrias\s+)?"
    r"(?:apunta(?:me|s)?|apuntes|anota(?:me|s)?|anotes|"
    r"guarda(?:me|s)?|guardes|agrega(?:me|s)?|agregues|agreges|"
    r"nota(?:me|s)?)"
    r"(?:\s+(?:esto|una\s+nota|esa\s+idea|lo\s+siguiente))?"
    r"\s+(?:en|a|para)\s+(?:mi\s+|el\s+|la\s+)?notion\s*[:=,]?\s*"
    r"(?P<body>.*)$")
# Una nota puede ir a una página de Notion llamada por el usuario, sin que
# conozca el nombre del servicio: "agrega una nueva nota en mi libro universal".
_NOTE_TO_PAGE = re.compile(
    r"^(?:(?:quiero|necesito)(?:\s+que)?\s+|"
    r"me\s+gustaria(?:\s+que)?\s+|quisiera(?:\s+que)?\s+|"
    r"puedes\s+|podrias\s+|por\s+favor\s+)?"
    r"(?:agreg\w*|cre\w*|anad\w*|escrib\w*|apunt\w*|anot\w*|"
    r"guard\w*)\s+(?:me\s+)?(?:(?:una|la|mi|esa|esta)\s+)?(?:nueva\s+)?"
    r"(?:nota|apunte|anotacion|entrada)\s+"
    r"(?:en|a|para)\s+(?:mi\s+|el\s+|la\s+)?"
    r"(?P<target>notion|libro\s+universal|libro|"
    r"cuaderno\s+de\s+notas|cuaderno)"
    r"(?:\s*(?:[:=,]\s*|\s+)"
    r"(?:que\s+(?:diga|incluya|ponga)\s+|"
    r"con(?:\s+el\s+(?:contenido|texto))?\s*[:=,]?\s+)?(?P<body>.+))?$")
_NOTE_TO_PAGE_URL = re.compile(
    r"^(?:(?:quiero|necesito)(?:\s+que)?\s+|"
    r"me\s+gustaria(?:\s+que)?\s+|quisiera(?:\s+que)?\s+|"
    r"puedes\s+|podrias\s+|por\s+favor\s+)?"
    r"(?:cre\w*|agreg\w*|anad\w*|escrib\w*|apunt\w*|anot\w*|guard\w*)"
    r"\s+(?:me\s+)?(?:(?:una|la|mi|esa|esta)\s+)?(?:nueva\s+)?"
    r"(?:nota|apunte|anotacion|entrada)\s+(?:en|a|para)\s+"
    r"(?:la\s+)?(?:pagina|page)\s+"
    r"(?:(?:[\w-]+(?:\s+[\w-]+){0,2})\s+)?"
    r"(?P<target>https?://(?:(?:www|app)\.)?notion\.(?:so|com)/\S+)"
    r"(?:\s*(?:[:=,]\s*|\s+)"
    r"(?:(?:que\s+(?:diga|incluya|ponga)|"
    r"con(?:\s+el\s+(?:contenido|texto))?|sobre)\s*[:=,]?\s+)?(?P<body>.+))?$")
# atajo corto: "nota: X" / "notame: X" / "nota = X". EXIGE dos puntos (o un
# igual) para no comerse frases ajenas como "nota 3" o "la nota es 90",
# que se quedan como tareas en el camino de siempre.
_NOTE_SHORTHAND = re.compile(r"^nota(?:me|s)?\s*[:=]\s*(?P<body>.+)$")
_NOTION_PAGE = re.compile(
    r"^(?:notion\s+(?:pagina|destino|sitio)|usa\s+(?:la\s+)?pagina\s+"
    r"(?:de\s+)?notion)\s*(?:de\s+notas\s*)?[:=,]?\s*(?P<target>.+)$")

# -- leer (no escribir) lo que hay en el Notion/TickTick del usuario -----------
# "busca en mi notion recetas", "que dice mi notion de vyncs",
# "investiga mi notion", "recetas en mi notion", "busca en mi ticktick gym".
# Va ANTES de _RESEARCH / _WEBSEARCH / _SPOTIFY_SEARCH: 'investiga mi
# notion recetas' NO es web y 'busca X en mi notion' no abre el navegador.
_LOOKUP_VERBS = (
    r"^(?:busc(?:a|ame)\b|investig(?:a|ame|ar)\b|explor(?:a|ame|ar)\b|"
    r"revis(?:a|ame|ar)\b|leeme\b|dime\b|listame\b|muestrame\b|ensename\b|"
    r"encuentra(?:me)?\b|search\b"
    r"|que\s+(?:dice|dices|hay|tengo|encuentr[oa])\b)")
_LOOKUP_PRE_T = (
    _LOOKUP_VERBS
    + r"\s*(?:en\s+|de\s+)?(?:mi\s+|el\s+|tu\s+|todo\s+(?:mi\s+|el\s+)?|"
    r"mi\s+todo\s+|(?:mi\s+|el\s+)\s*)?"
    r"{svc}\b"
    r"\s*[:.,!?]?\s*(?:(?:sobre|acerca\s+de|de|por)\s+|si\s+|que\s+)?"
    r"(?P<q>.*)$")
_LOOKUP_SUF_T = (
    r"^(?P<q>.+?)\s+(?:en|de|que\s+esta\s+en|dentro\s+de)\s+"
    r"(?:mi\s+|el\s+|la\s+|tu\s+)?{svc}\b\s*[?.!,:]*$")
_NOTION_LOOKUP_PRE = re.compile(_LOOKUP_PRE_T.format(svc="notion"))
_NOTION_LOOKUP_SUF = re.compile(_LOOKUP_SUF_T.format(svc="notion"))
_TICKTICK_LOOKUP_PRE = re.compile(_LOOKUP_PRE_T.format(svc="ticktick"))
_TICKTICK_LOOKUP_SUF = re.compile(_LOOKUP_SUF_T.format(svc="ticktick"))
_WRITE_HEAD = re.compile(
    r"^(?:apunta|apuntame|anota|anotame|nota|notame|guarda|guardame|escribe|"
    r"crea|agrega|agregame|acuerdame|recuerdame|recordame)\b")
_LOOKUP_HEAD_STRIP = re.compile(
    r"^(?:busc(?:a|ame)\b|encuentra(?:me)?\b|revis(?:a|ame)\b|"
    r"investig(?:a|ame)\b|dime\b|ensename\b|muestrame\b)\s+")


def _content_lookup_probe(view: str) -> tuple[str, str] | None:
    """(servicio, consulta) de BUSQUEDA/lectura de su Notion o TickTick.

    Consulta vacia = 'ensename lo que hay'. Las frases de ESCRITURA
    ('apunta en notion: X') no se tocan aca: el fast path de notas las
    agarra despues. Notion se evalua primero (el indice de tareas del
    TickTick tambien usa su camino de crear tareas).
    """
    for keyword, service in (("notion", "notion"), ("ticktick", "ticktick")):
        if keyword not in view:
            continue
        pre = (_NOTION_LOOKUP_PRE if service == "notion"
               else _TICKTICK_LOOKUP_PRE).match(view)
        if pre:
            q = " ".join((pre.group("q") or "").split())
            return service, q.strip(" ?!,.:")
        suf = (_NOTION_LOOKUP_SUF if service == "notion"
               else _TICKTICK_LOOKUP_SUF).match(view)
        if suf:
            q = " ".join((suf.group("q") or "").split())
            q = _LOOKUP_HEAD_STRIP.sub("", q).strip(" ?!,.:")
            if q and not _WRITE_HEAD.match(q):
                return service, q
    return None


# releer TODO un servicio a la memoria local / estado de esa memoria
_REINDEX = re.compile(
    r"^(?:actualiz(?:a|ame|ar)|reindexa(?:me)?|refresca(?:me)?"
    r"|aprende(?:me)?)(?:\s+(?:todo|completo|entero))*\s+"
    r"(?:(?:el|la|los|las|mi|mis|tu|tus)\s+)*"
    r"(?:(?:indice|inventario|memoria)\b(?:\s+de\s+|\s+del\s+)?\s*)?"
    r"(?:(?:el|la|mi|tu)\s+)?"
    r"(?P<svc>notion|ticktick|todo)\b"
    r"(?:\s+completo|\s+enterora?|\s+otra\s+vez)?\s*[?.!]*$")
_INDEX_STATUS = re.compile(
    r"^(?:estado\s+(?:de|del)?\s*(?:el|la|al|tu)?\s*"
    r"(?:indice|memoria)(?:\s+(?:de|del)\s+(?:notion|ticktick))?\s*"
    r"|cuant(a|o)s?\s+paginas?\s+memorizad(a|o)s?\s+tienes?\s*"
    r"|que\s+memori(a|as)\s+de\s+(?:notion|ticktick)\s+tienes?\s*)"
    r"[?.!]*$")


# -- create task ----------------------------------------------------------------------
_CREATE = re.compile(
    r"^(?:agrega(?:me)?\b|agregar\b|anade(?:me)?\b|anadir\b"
    r"|anotame?\b|apunta(?:me)?\b|recuerdame\b|recordame\b|acuerdame\b"
    r"|crea(?:me)?\s+(?:una\s+)?tarea\b"
    r"|add(?:\s+(?:a\s+)?task)?\b)\s*"
    r"(?:\s*(?:que\s+|de\s+))?(?P<body>.+)$")
_CREATE_SUFFIX = re.compile(
    r"\s+(?:a|en)\s+(?:(?:mis?|la|los|el)\s+)?"
    r"(?:lista\s+de\s+)?tareas?\s*$")
_CREATE_TICKTICK_PREFIX = re.compile(
    r"^(?:(?:en|a)\s+(?:mi\s+)?ticktick\s*[:,]?\s*|"
    r"(?:una?\s+)?tarea\s+(?:para\s+)?)", re.IGNORECASE)
_CREATE_TICKTICK_DESTINATION = re.compile(
    r"\s+(?:a|en)\s+(?:mi\s+)?ticktick\s*$", re.IGNORECASE)
_TICKTICK_SUFFIX = re.compile(
    r"\s+(?:de|en)\s+(?:mi\s+)?ticktick\s*$", re.IGNORECASE)

# -- complete task ----------------------------------------------------------------------
_COMPLETE = re.compile(
    r"^(?:(?:completa(?:me)?\b|completar\b|complete\b)"
    r"\s+(?P<c1>.+)$"
    r"|ya\s+he\s+terminado\s+(?:de\s+)?(?P<c2>.+)$"
    r"|ya\s+termine\s+(?:de\s+)?(?P<c3>.+)$"
    r"|he\s+terminado\s+(?:de\s+)?(?P<c4>.+)$"
    r"|termine\s+(?:de\s+)?(?P<c5>.+)$"
    r"|termino\s+(?P<c6>.+)$"
    r"|done\s+with\s+(?P<c7>.+)$"
    r"|marca\s+(?P<c8>.+?)\s+como\s+(?:completad[oa]s?|hecha|lista|"
    r"terminad[oa])$)")
_DELETE_TICKTICK = re.compile(
    r"^(?:borra(?:me)?|elimina(?:me)?|quita|delete|remove)\s+"
    r"(?:(?:la|una)\s+)?(?:tarea(?:\s+de)?\s+)?"
    r"(?P<target>.+?)\s+(?:de|en)\s+(?:mi\s+)?ticktick[?.!]*$")

# -- reschedule ----------------------------------------------------------------------------
_RESCHED = re.compile(
    r"^(?:pasa(?:me)?\b|mueve(?:me)?\b|pospone\b|posterga(?:me)?\b"
    r"|reagenda\b|cambia\b|move\b|reschedule\b)\s+"
    r"(?:la\s+)?(?:tarea\s+(?:de\s+)?)?(?P<target>.+?)\s+"
    r"(?:para\s+|al\s+|hasta\s+)(?P<rawdue>.+)$")

_TARGET_ARTICLE = re.compile(
    r"^(?:el|la|los|las|mi)\s+(?:tarea\s+(?:de\s+)?|actividad\s+)?(.+)$")


# -- helpers -------------------------------------------------------------------------------
def _extract(match: re.Match, raw: str, view: str, group: str) -> str:
    """Group text from the raw string when 1:1 length holds."""
    span = match.span(group)
    if not span or span[0] == span[1]:
        return ""
    source = raw if len(raw) == len(view) else view
    return source[span[0]:span[1]]


def _clean_target(text: str) -> str:
    text = _TARGET_ARTICLE.sub(r"\1", text.strip(" ?!.,;:"))
    return text.strip(" ?!.,;:")


_OPEN_CONTEXT = re.compile(
    r"^(?:(?:una?|el|la|mi)\s+)?(?:ventana|navegador|browser|app|"
    r"aplicaci[oó]n)\s+(?:(?:de|del)\s+)?",
    re.IGNORECASE)
_NO_LOOK_APP = re.compile(
    r"^no\s+mires\s+(?P<app>.+?)\s*[.!?]*$", re.IGNORECASE)
_ALLOW_LOOK_APP = re.compile(
    r"^(?:quita|elimina)\s+(?P<app>.+?)\s+de\s+mi\s+lista\s+privada"
    r"\s*[.!?]*$", re.IGNORECASE)


def _clean_app_target(text: str) -> str:
    return _OPEN_CONTEXT.sub("", _clean_target(text), count=1).strip()


def overlay_position_from_text(tail: str) -> str | None:
    """Lado/esquina que pide la frase («a la izquierda», «en una esquina»).

    Devuelve una clave de `overlay_visualizer.POSITIONS` o None si no hay
    un lado claro (la frase entonces sigue al cerebro, no se adivina).
    «una esquina» sin lado claro = abajo a la derecha (la mas discreta si
    la barra de tareas ya vive abajo... se respecta via availableGeometry).
    """
    view = " ".join(ascii_light(tail).split())
    if not view:
        return None
    view = re.sub(r"[¡!¿?,;:.]+", " ", view)
    if re.search(r"\b(?:barra|taskbar)\b", view):
        return "taskbar"
    if re.search(r"\b(?:centro|center|medio|media)\b", view):
        return "center"
    left = bool(re.search(r"\bi[sz]q(?:uierda)?\b|\bleft\b", view))
    right = bool(re.search(r"\bderecha\b|\bright\b|\bder\b(?![a-z])", view))
    top = bool(re.search(r"\barriba\b|\btop\b|\balto\b|\bsuperior\b", view))
    bottom = bool(re.search(r"\babajo\b|\bbottom\b|\bpi[e]s\b|\binferior\b",
                            view))
    if left and top:
        return "top-left"
    if left and bottom:
        return "bottom-left"
    if right and top:
        return "top-right"
    if right and bottom:
        return "bottom-right"
    if left:
        return "left"
    if right:
        return "right"
    if re.search(r"\besquina[s]?\b", view):
        return "bottom-right"
    return None


def parse_dnd_tail(tail: str) -> tuple[int, bool]:
    """Parse 'por una hora' / 'hoy' / '30 minutos'; default 60 minutes."""
    text = ascii_light(tail or "")
    if "hasta manana" in text or text.strip() == "hoy":
        return 0, True
    import re as _re

    minutes = _re.search(r"(\d{1,4})\s*(min|minuto|minutos|m)\b", text)
    hours = _re.search(r"(\d{1,2}|una?)\s*(h|hora|horas)\b", text)
    if minutes:
        return max(1, min(24 * 60, int(minutes.group(1)))), False
    if hours:
        raw = hours.group(1)
        value = 1 if raw in ("un", "una", "1") else int(raw)
        return max(1, min(24, value)) * 60, False
    if "media hora" in text:
        return 30, False
    return 60, False


def _is_list_intent(view: str) -> bool:
    head, _, rest = view.partition(" ")
    if head in _LIST_STARTS:
        rest = _LIST_ARTICLE.sub("", rest)
        if any(keyword in rest for keyword in _LIST_KEYWORDS):
            return True
    list_view = re.sub(
        r"\s+(?:de|en)\s+(?:mi\s+)?ticktick[?.!]*$", "", view).strip()
    head, _, rest = list_view.partition(" ")
    if head in _LIST_STARTS:
        rest = _LIST_ARTICLE.sub("", rest)
        return any(keyword in rest for keyword in _LIST_KEYWORDS)
    return list_view in _LIST_SOLO


def _task_voice_mode(view: str, keep_leading_conj: bool = False
                     ) -> tuple[str, str]:
    """(consulta sin modificadores de voz, "silent" | "read" | "").

    "silent" gana sobre "read": «no las leas» contiene «las leas».
    `keep_leading_conj` conserva la «y» inicial (seguimientos: «y mañana»).
    """
    cleaned = view
    mode = ""
    if _TASK_SILENT.search(cleaned):
        cleaned = _TASK_SILENT.sub(" ", cleaned)
        mode = "silent"
    if _TASK_READ.search(cleaned):
        cleaned = _TASK_READ.sub(" ", cleaned)
        mode = mode or "read"
    cleaned = re.sub(r"\s+", " ", cleaned)
    cleaned = re.sub(r"\s+([,.;?!])", r"\1", cleaned)
    cleaned = _TASK_TRAILING_POLITE.sub("", cleaned)
    cleaned = cleaned.strip(" ,;")
    cleaned = _TASK_DANGLING_CONJ_END.sub("", cleaned)
    if not keep_leading_conj:
        cleaned = _TASK_DANGLING_CONJ_START.sub("", cleaned)
    return cleaned.strip(" ,;"), mode


# SEGUIMIENTO de una consulta de tareas ya hecha: «y mañana?», «y para
# mañana», «y qué hay pasado mañana». Exige la «y» inicial: «mañana» a secas
# puede ser la respuesta a cualquier otra pregunta.
_TASK_FOLLOWUP = re.compile(
    r"^y\s+(?:(?:que\s+)?(?:hay|tengo|tenemos|toca|me\s+toca)\s+)?"
    r"(?:(?:para|de|el)\s+)?(?P<day>hoy|manana|pasado\s+manana)"
    r"(?:\s+(?:que\s+)?(?:hay|tengo|tenemos|toca|me\s+toca))?"
    r"(?:\s+(?:tambien|igual))?"
    r"(?:\s+(?:en|de)\s+(?:mi\s+)?ticktick)?[?.!]*$")
_TASK_FOLLOWUP_DAYS = {
    "hoy": "today", "manana": "tomorrow", "pasado manana": "day_after_tomorrow",
}


def route_task_followup(text: str, recent_day: str = "",
                        recent_read: str = "") -> Optional[Command]:
    """«¿y mañana?» justo después de listar las tareas de otro día.

    Solo actúa si el controlador dice que hubo una consulta de día reciente
    (`recent_day`); hereda el modo de voz de esa consulta si el usuario no
    pide otro.
    """
    if not recent_day:
        return None
    raw = prompt_mod.strip_wake_prefix(text or "").strip()
    raw = raw.lstrip("¡¿").strip()
    view, voice = _task_voice_mode(ascii_light(raw), keep_leading_conj=True)
    match = _TASK_FOLLOWUP.match(view)
    if match is None:
        return None
    day = _TASK_FOLLOWUP_DAYS[re.sub(r"\s+", " ", match.group("day"))]
    slots = {"day": day, "service": "ticktick"}
    mode = voice or (recent_read if recent_read in ("read", "silent") else "")
    if mode:
        slots["read"] = mode
    return Command("list_tasks", slots=slots)


def _task_list_day(view: str) -> str | None:
    """Fecha solicitada al listar tareas, o None si no es una consulta de día."""
    query = _TASK_QUERY_PREFIX.sub("", view).strip()
    match = _TASK_LIST_DAY.match(query) or _TASKS_DAY.match(query)
    if not match:
        return None
    day = match.group("day")
    if day == "hoy" and re.search(r"\b(?:o|y)\s+manana\b", query):
        return "today_tomorrow"
    return {
        "hoy": "today",
        "manana": "tomorrow",
        "pasado manana": "day_after_tomorrow",
    }[day]


def _files_extract(match: re.Match, raw: str, view: str) -> dict:
    """Campos de nombre/contenido/raiz de un match de ARCHIVOS (raw)."""
    out: dict = {}
    for key in ("kind", "name", "content", "content2", "text"):
        if key in match.groupdict():
            out[key] = _extract(match, raw, view, key)
    out["root"] = next(
        (match.group(g) or "" for g in match.groupdict()
         if g.startswith("root") and match.group(g)), "")
    out["raw"] = match.group("name") if "name" in match.groupdict() else ""
    return out


_FILES_CONTENT_MARKER = re.compile(
    r"(?:^|\s)(?:y\s+)?"
    r"(?:que\s+(?:diga|ponga|arma|dice|tenga)|contenga)\s+(.+)$")
_FILES_CONTENT_MARKER2 = re.compile(
    r"(?:^|\s)con\s+(?:el\s+)?(?:texto|contenido|mensaje)\s+(.+)$")
_FILES_AUTO_NAME_MARKER = re.compile(
    r"\s+(?:(?:y\s+)?(?:ll[aá]malo|n[oó]mbralo|ponle)\s+)?"
    r"(?:como\s+quieras|el\s+nombre\s+que\s+quieras|"
    r"cualquier\s+nombre)\s*$",
    re.IGNORECASE)
_FILES_ROOT_MARKER = re.compile(
    r"(?:^|\s)(?:en|dentro\s+de)\s+(?:el\s+|la\s+|mi\s+)?"
    rf"({_FILES_ROOTS})\s*$")
_FILES_APPEND_RECENT = re.compile(
    r"^(?:ahora\s+)?(?:agrega(?:me|le)?|a[nñ]ade(?:me|le)?|"
    r"escribe(?:me|le)?|pon(?:me|le)?|mete(?:me|le)?)\s+"
    r"(?:un\s+)?(?:texto|mensaje|contenido)\s+"
    r"(?:que\s+(?:diga|ponga|tenga)|con\s+(?:el\s+)?texto)\s+"
    r"(?P<text>.+?)"
    r"(?:\s+(?:al|en\s+el|a\s+el)\s+"
    r"(?:archivo|bloc(?:k)?\s+de\s+notas|documento|nota))?\s*$",
    re.IGNORECASE)
_FILES_UNRESOLVED_FOLDER_REFERENCE = re.compile(
    r"^dentro\s+de\s+(?:el|ella|la|esa|este|esta|dicha)"
    r"(?:\s+(?:carpeta|folder))?[.!?]*$")


def _files_rest_parse(rest: str) -> dict:
    """Cola de 'crea un bloc de notas <rest>' -> name/content/root.

    El nombre absorbía «que diga...» en el regex: ahora la cola se parte
    en tres pasos deterministas (contenido -> raiz -> nombre).
    """
    rest = (rest or "").strip(" ?!,.")
    content = ""
    root = ""
    rm = _FILES_ROOT_MARKER.search(rest)
    if rm:
        root = (rm.group(1) or "").strip()
        rest = rest[:rm.start()].strip()
    auto_name = _FILES_AUTO_NAME_MARKER.search(rest)
    if auto_name:
        rest = rest[:auto_name.start()].strip()
    rm = _FILES_ROOT_MARKER.search(rest)
    if rm:
        root = (rm.group(1) or "").strip()
        rest = rest[:rm.start()].strip()

    m = _FILES_CONTENT_MARKER.search(rest)
    if m:
        content = (m.group(1) or "").strip()
    else:
        m2 = _FILES_CONTENT_MARKER2.search(rest)
        if m2:
            content = (m2.group(1) or "").strip()
    front = rest[:m.start()].strip() if m else rest[:m2.start()].strip() \
        if m2 else rest
    rm = _FILES_ROOT_MARKER.search(front)
    if rm:
        root = (rm.group(1) or "").strip()
        front = front[:rm.start()].strip()
    if not front and auto_name:
        front = "Notas"
    return {"name": front, "content": content, "root": root}


_FILES_CREATE_IN_RECENT_FOLDER = re.compile(
    r"^(?:ahora\s+)?(?:crea(?:me)?|haz(?:me)?|hace(?:me)?|"
    r"escribe(?:me)?)\s+(?:un[oa]?\s+)?"
    r"(?:bloc(?:k)?\s+de\s+notas|archivo|documento|fichero)"
    r"(?:\s+(?:(?:llamado|llamada|llamalo|llamala)\s+)?"
    r"(?P<name>.+?))?\s+dentro\s+de\s+"
    r"(?:(?:el|ella|la|esa|este|esta|dicha)\s*)?"
    r"(?:folder|carpeta)?\s*[.!?]*$",
    re.IGNORECASE)


def route_file_followup(text: str, recent_file_name: str = "",
                        recent_folder_name: str = "") \
        -> Optional[Command]:
    """Route clear file follow-ups to the recent, specific target."""
    raw = prompt_mod.strip_wake_prefix(text or "").strip()
    raw = raw.lstrip("¡¿").strip()
    if recent_folder_name:
        match = _FILES_CREATE_IN_RECENT_FOLDER.match(ascii_light(raw))
        if match is not None:
            name = _extract(match, raw, ascii_light(raw), "name").strip()
            return Command(
                "create_file", arg=name or "Notas",
                slots={"root": "", "content": "", "recent_folder": True})
    if not recent_file_name:
        return None
    match = _FILES_APPEND_RECENT.match(raw)
    if match is None:
        return None
    content = (match.group("text") or "").strip()
    if not content:
        return None
    return Command(
        "append_file", arg=recent_file_name,
        slots={"text": content, "root": "", "recent_file": True})


def route(text: str) -> Optional[Command]:
    """Return a Command for obvious patterns, else None (=> LLM path)."""
    raw = prompt_mod.strip_wake_prefix(text).strip()
    raw = raw.lstrip("¡¿").strip()          # «¿como estas?» tambien es chat
    view = ascii_light(raw)
    if not view:
        return None
    if _CANCEL_ONLY.match(view):
        return Command("cancel_action")

    if _HYDRATION_ENABLE.match(view):
        return Command("hydration_enable")
    if _HYDRATION_DISABLE.match(view):
        return Command("hydration_disable")
    if _HYDRATION_INTAKE.match(view):
        return Command("hydration_intake")
    if _HYDRATION_STATUS.match(view):
        return Command("hydration_status")
    if (hydration_schedule := _HYDRATION_SCHEDULE.match(view)):
        return Command("hydration_schedule", slots={
            "wake_time": hydration_schedule.group("wake"),
            "sleep_time": hydration_schedule.group("sleep"),
        })
    if _HYDRATION_PAUSE.match(view):
        return Command("hydration_pause")
    if (hydration_interval := _HYDRATION_INTERVAL.match(view)):
        amount = int(hydration_interval.group("amount"))
        interval = amount * (60 if hydration_interval.group("unit").startswith(("hora", "hr")) else 1)
        return Command("hydration_interval", slots={"interval_minutes": interval})

    if _HELP.match(view):
        return Command("help")
    if _REMINDER_LIST.match(view):
        return Command("reminder_list")
    if (reminder_done := _REMINDER_DONE.match(view)):
        return Command("reminder_done", arg=reminder_done.group(1) or "")
    if (reminder_snooze := _REMINDER_SNOOZE.match(view)):
        amount = int(reminder_snooze.group("amount"))
        multiplier = 60 if reminder_snooze.group("unit").startswith(("min", "mins")) else 3600
        return Command("reminder_snooze", slots={
            "minutes": max(1, min(1_440, amount * multiplier // 60))})
    if (reminder_cancel := _REMINDER_CANCEL.match(view)):
        return Command("reminder_cancel", arg=reminder_cancel.group("number"))
    if (timezone_confirm := _TIMEZONE_CONFIRM.match(view)):
        return Command("timezone_confirm", arg=_extract(
            timezone_confirm, raw, view, "zone"))
    if _TIMEZONE_STATUS.match(view):
        return Command("timezone_status")
    if (timezone_set := _TIMEZONE_SET.match(view)):
        return Command("timezone_set", arg=_extract(
            timezone_set, raw, view, "zone"))
    if _SYNCH.match(view):
        return Command("sync_now")
    if _MUTE.match(view):
        mode = "off" if view.startswith(("un", "des", "habla")) else "on"
        return Command("mute", arg=mode)
    if _STOP_ALL.match(view):
        return Command("stop_all")
    if _STOP.match(view):
        return Command("stop_speech")
    if _GREET.match(view):
        return Command("greet")

    # -- narracion + voz proactiva (comandos explicitos) --------------------
    if _DAY_PLAN.match(view) or re.match(r"^plan\s+my\s+day[?.!]*$", view):
        return Command("day_plan")
    if _SYSTEM_DIAGNOSTICS.match(view):
        return Command("system_diagnostics")
    if _HOW_GOING.match(view):
        return Command("work_status")
    if _PROACTIVE_TEST.match(view):
        return Command("proactive_test")
    if _PROACTIVE_STATUS.match(view):
        return Command("proactive_status")
    if _DND_OFF.match(view):
        return Command("dnd", arg="off")
    dnd_m = _DND.match(view)
    if dnd_m:
        minutes, until_midnight = parse_dnd_tail(
            _extract(dnd_m, raw, view, "tail"))
        return Command("dnd", arg=("until_midnight" if until_midnight
                                   else str(minutes)),
                       slots={"minutes": minutes,
                              "until_midnight": until_midnight})
    if _PRESENCE_SHUSH.match(view):
        return Command("presence_rest", arg="shush")
    if _PRESENCE_REST.match(view):
        return Command("presence_rest")
    if _PRESENCE_AWAY.match(view):
        return Command("presence_away")
    if _PRESENCE_RETURN.match(view):
        return Command("presence_return")
    if _SHOW_AURA.match(view):
        return Command("show_aura")
    routine_spec = _ROUTINE_SPEC.match(raw)
    if routine_spec:
        repeat = int(routine_spec.group("repeat"))
        unit = ascii_light(routine_spec.group("unit"))
        multiplier = (86400 if unit in ("dia", "dias", "d") else 3600)
        action = routine_spec.group("action").casefold()
        return Command(
            "routine_preview" if action in ("previsualiza", "simula")
            else "routine_create",
            arg=routine_spec.group("skill"),
            slots={
                "name": routine_spec.group("name").strip(),
                "arguments_json": routine_spec.group("arguments"),
                "repeat_seconds": repeat * multiplier,
            })
    if _ROUTINE_LIST.match(view):
        return Command("routine_list")
    if (routine_pause := _ROUTINE_PAUSE.match(view)):
        return Command("routine_pause", arg=routine_pause.group("id"))
    if (routine_resume := _ROUTINE_RESUME.match(view)):
        return Command("routine_resume", arg=routine_resume.group("id"))
    if (routine_delete := _ROUTINE_DELETE.match(view)):
        return Command("routine_delete", arg=routine_delete.group("id"))
    queue_match = _QUEUE_SKILL.match(raw)
    if queue_match:
        repeat = queue_match.group("repeat")
        unit = (queue_match.group("unit") or "").casefold()
        multipliers = {
            "minuto": 60, "minutos": 60, "min": 60, "mins": 60,
            "hora": 3600, "horas": 3600, "h": 3600, "hs": 3600,
            "dia": 86400, "dias": 86400, "d": 86400,
        }
        return Command(
            "queue_skill", arg=queue_match.group("skill"),
            slots={
                "arguments_json": queue_match.group("arguments"),
                "priority": int(queue_match.group("priority") or 0),
                "repeat_seconds": (int(repeat) * multipliers[unit]
                                   if repeat else None),
            })
    if _APPROVAL_INBOX.match(view):
        return Command("approval_inbox")
    approve_match = _APPROVE_JOB.match(raw)
    if approve_match:
        return Command("approve_job", arg=approve_match.group("id"))
    cancel_match = _CANCEL_JOB.match(raw)
    if cancel_match:
        return Command("cancel_job", arg=cancel_match.group("id"))
    if _RESUME_QUEUE.match(view):
        return Command("resume_queue")
    if _TALK_LESS.match(view):
        return Command("talk_less")
    if _TALK_MORE.match(view):
        return Command("talk_more")
    overlay_view = None
    overlay_m = _OVERLAY_MOVE_KW.match(view)
    if overlay_m:
        overlay_view = _extract(overlay_m, raw, view, "tail")
    else:
        clitic_m = _OVERLAY_MOVE_CLITIC.match(view)
        if clitic_m:
            # "colocala estaba abajo": el objeto ya viene en el verbo
            overlay_view = view
    if overlay_view is not None:
        pos = overlay_position_from_text(overlay_view)
        if pos is not None:
            # "pon tu voz a la izquierda": la animacion cambia de sitio
            return Command("overlay_position", arg=pos)
    if _NEVER_THIS.match(view):
        return Command("never_notify_this")
    watch_m = _WATCH_WHEN.match(view)
    if watch_m:
        what = _extract(watch_m, raw, view, "what").strip(" ?!.,")
        # "avísame cuando termine X" y "avísame cuando X termine": el verbo
        # puede ir delante o detrás; el trabajo es lo que queda.
        what = re.sub(r"^(?:termine|acabe|finalice|este\s+listo)\s+", "",
                      what, flags=re.IGNORECASE)
        what = re.sub(r"\s+(?:termine|acabe|finalice|este\s+listo)$", "",
                      what, flags=re.IGNORECASE)
        what = what.strip(" ?!.,")
        if what:
            return Command("watch_when", arg=what)

    # -- chat rapido: identica a hola, responde siempre aunque no haya clave --
    if _HOW_ARE_YOU.match(view):
        return Command("how_are_you")
    if _JARVIS_QUESTION.match(view):
        language = "en" if re.search(
            r"\b(?:who|what|tell|are|better|smarter|than)\b", view) else "es"
        return Command("jarvis_opinion", arg=language)
    if _WHO_ARE_YOU.match(view):
        return Command("who_are_you")

    # -- sesion de trabajo: empezar o cerrar la jornada ---------------------
    # "Modo Trabajo, ya" / "es hora de trabajar bro": la coletilla no cambia
    # la intencion.
    work_view = re.sub(r",?\s+(?:ya|bro|compadre|duro|ahora)$", "",
                       view.rstrip(" ?!.,"))
    if _WORK_START.match(work_view):
        return Command("work_mode")
    if _WRAP_UP.match(work_view):
        return Command("wrap_up")

    # -- energia del PC: acciones fijas, nunca shell arbitraria --------------
    if _POWER_CANCEL.match(view):
        return Command("power_cancel")
    if _POWER_CONFIRM.match(view):
        return Command("power_confirm")
    if _POWER_LOCK.match(view):
        return Command("power_lock")
    if _POWER_RESTART.match(view):
        return Command("power_restart")
    if _POWER_SLEEP.match(view):
        return Command("power_sleep")
    if _POWER_HIBERNATE.match(view):
        return Command("power_hibernate")
    if _POWER_LOGOFF.match(view):
        return Command("power_logoff")
    off_m = _POWER_OFF.match(view)
    if off_m:
        when = off_m.group("when") or ""
        if when.startswith("en "):
            duration = re.search(
                r"en\s+(\d+)\s+(segundos?|minutos?|horas?)", when)
            delay = (_duration_seconds(duration.group(1), duration.group(2))
                     if duration else 30)
        else:
            delay = _clock_delay(when)
        return Command("power_off", slots={"delay_seconds":
                                           max(30, min(delay, 2_592_000))})

    if _ALARM_LIST.match(view):
        return Command("alarm_list")
    alarm_action = _ALARM_ACTION.match(view)
    if alarm_action:
        verb = alarm_action.group("verb")
        intent = ("alarm_snooze" if verb == "pospon" else
                  "alarm_delete" if verb in {"borra", "elimina", "cancela"} else
                  "alarm_enable" if verb == "activa" else
                  "alarm_disable" if verb == "desactiva" else "alarm_stop")
        return Command(intent, slots={"number": int(alarm_action.group("number"))
                                      if alarm_action.group("number") else None})
    timer_cancel = _TIMER_CANCEL.match(view)
    if timer_cancel:
        return Command("timer_cancel")
    alarm_match = _ALARM.match(view)
    if alarm_match:
        when = "a las " + alarm_match.group("time")
        title = _extract(alarm_match, raw, view, "title").strip(" ?.,!")
        repeat = (alarm_match.group("repeat_before") or
                  alarm_match.group("repeat_after") or "")
        day_names = re.findall(
            r"lunes|martes|miercoles|jueves|viernes|sabado|domingo",
            ascii_light(repeat))
        day_map = {"lunes": 0, "martes": 1, "miercoles": 2,
                   "jueves": 3, "viernes": 4, "sabado": 5, "domingo": 6}
        days = list(range(7)) if "diaria" in repeat or "todos" in repeat else sorted(
            {day_map[name] for name in day_names})
        return Command("alarm_create", arg=title or "Alarma",
                       slots={"delay_seconds": _clock_delay(when),
                              "title": title, "days": days})
    timer_match = _TIMER.match(view)
    if timer_match:
        delay = _duration_seconds(timer_match.group("amount"),
                                  timer_match.group("unit"))
        title = _extract(timer_match, raw, view, "title").strip(" ?.!,")
        return Command(
            "timer_set", arg=title,
            slots={"delay_seconds": max(1, min(delay, 2_592_000)),
                   "title": title})
    brightness_match = _BRIGHTNESS.match(view)
    if brightness_match:
        percent = brightness_match.group("percent")
        if percent and int(percent) <= 100:
            return Command("brightness_set", arg=percent)
        if brightness_match.group("verb") in {"sube", "baja"}:
            return Command("brightness_adjust",
                           arg="10" if brightness_match.group("verb") == "sube"
                           else "-10")
    volume_match = _VOLUME_SET.match(view)
    if volume_match:
        percent = int(volume_match.group("percent"))
        if percent <= 100:
            return Command("volume_set", arg=str(percent))
    if _SCREENSHOT.match(view):
        return Command("screenshot")
    focus_match = _FOCUS_APP.match(view)
    if focus_match:
        name = _extract(focus_match, raw, view, "name").strip(" ?.!,")
        if name:
            return Command("focus_window", arg=name)

    # -- multimedia y volumen: teclas del sistema, si permiso extra ---------
    for media_action, pattern in _MEDIA_PATTERNS:
        if pattern.match(view):
            return Command("media", arg=media_action)

    # -- que estoy escuchando (sesion multimedia, sin LLM) ------------------
    if _NOW_PLAYING.match(view):
        return Command("now_playing")

    # -- musica CONCRETA: 'pon blinding lights', 'ponme la playlist x' -----
    if (re.search(r"\b(?:abre|abrir|abreme|abrime|inicia|iniciar|"
                  r"reproduce|reproducir|pon|ponme|escucha|escuchar)\b", view)
            and re.search(r"\b(?:me\s+gusta|liked(?:\s+songs?)?|"
                          r"mis?\s+favorit\w*|guardad\w*)\b", view)
            and not _FAVORITES_ADD.match(view)
            and not _FAVORITES_REMOVE.match(view)):
        return Command("play_music", arg="me gusta",
                       slots={"kind": "liked_songs"})
    music_probe = _play_music_probe(view)
    if music_probe:
        music_q, music_kind = music_probe
        return Command("play_music", arg=music_q,
                       slots={"kind": music_kind})

    # -- guardar/quitar en MIS favoritos (Spotify) -------------------------
    fav_m = _FAVORITES_ADD.match(view)
    if fav_m:
        return Command("spotify_favorite", arg=fav_m.group("q"),
                       slots={"action": "add"})
    fav_rm = _FAVORITES_REMOVE.match(view)
    if fav_rm:
        return Command("spotify_favorite", arg=fav_rm.group("q"),
                       slots={"action": "remove"})

    # releer TODO un servicio a la memoria local / ver cuanta memoria hay
    # (antes del probe: sin esto 'reindexa tu memoria de notion' lo cogia
    # la busqueda de contenido)
    reindex_m = _REINDEX.match(view)
    if reindex_m:
        svc = (reindex_m.group("svc") or "").strip()
        return Command("notion_reindex", arg=svc)
    if _INDEX_STATUS.match(view):
        return Command("index_status")

    task_view, task_voice = _task_voice_mode(view)
    task_day = _task_list_day(task_view)
    if task_day:
        task_slots = {"day": task_day, "service": "ticktick"}
        if task_voice:
            task_slots["read"] = task_voice
        return Command("list_tasks", slots=task_slots)

    # busca X en (mi) notion/ticktick / que dice mi notion de X: primero
    # que las demas busquedas, y solo si no es orden de ESCRITURA.
    is_ticktick_task_command = bool(
        _is_list_intent(view) or _CREATE.match(view) or _COMPLETE.match(view)
        or _DELETE_TICKTICK.match(view) or _RESCHED.match(view))
    if ("notion" in view or "ticktick" in view) \
            and not is_ticktick_task_command:
        lookup = _content_lookup_probe(view)
        if lookup is not None and _NOTE_NOTION.match(view) is None \
                and _NOTION_PAGE.match(view) is None:
            service, lookup_q = lookup
            intent = "notion_lookup" if service == "notion" \
                else "content_lookup"
            return Command(intent, arg=lookup_q,
                           slots={"service": service})

    # -- investigacion --------------------------------------------------------
    climate = _CLIMATE.match(view)
    if climate:
        place = _extract(climate, raw, view, "place").strip(" ?!.,")
        if place:
            return Command("clima_hoy", arg=place, slots={
                "dia": "mañana" if climate.group("day") == "manana" else "hoy"})
    if _UNDO_ORGANIZE.match(view):
        return Command("organize_undo")
    organize = _ORGANIZE.match(view)
    if organize:
        return Command("organize_preview", slots={
            "por_fecha": bool(organize.group("date"))})

    research_m = _RESEARCH.match(view)
    if research_m:
        topic = _extract(research_m, raw, view, "topic").strip(" ?!,.")
        if topic:
            return Command("research", arg=topic)

    # -- buscar en SPOTIFY (playlists/canciones/podcasts) --------------------
    spot_m = _SPOTIFY_SEARCH.match(view)
    if spot_m and ("spotify" in view
                   or _SPOTIFY_ITEM_RE.search(view)):
        return Command("spotify_search", arg=spot_m.group("q"))

    # -- busqueda web directa: abre el navegador con tu busqueda -------------
    search_m = _WEBSEARCH.match(view)
    if search_m:
        query = _clean_target(_extract(search_m, raw, view, "q"))
        if query and not _LOCAL_SEARCH.search(query):
            # "busca X en internet/todo web" que pidiera el cerebro lo
            # captura antes (RESEARCH); aqui cae la busqueda pagina web.
            return Command("web_search", arg=query)

    if _KOKORO_VOICE.match(view):
        return Command("set_voice_engine", arg="kokoro")
    if _SAPI_VOICE.match(view):
        return Command("set_voice_engine", arg="sapi")
    if _EDGE_VOICE.match(view):
        return Command("set_voice_engine", arg="edge")

    # -- privacidad de contexto y pantalla: instrucciones explícitas ---------
    private_app = _NO_LOOK_APP.match(view)
    if private_app:
        app_name = _extract(private_app, raw, view, "app").strip(" ?.!,")
        if app_name:
            return Command("private_app_add", arg=app_name)
    public_app = _ALLOW_LOOK_APP.match(view)
    if public_app:
        app_name = _extract(public_app, raw, view, "app").strip(" ?.!,")
        if app_name:
            return Command("private_app_remove", arg=app_name)

    # -- permisos y pantalla: decisiones tuyas, frases explicitas ------------
    if _GRANT_STATUS.match(view):
        return Command("grants_status")
    if _GRANT_ALL.match(view):
        return Command("grant", arg="open_apps_full")
    if _GRANT_WATCH.match(view):
        return Command("grant", arg="screen_watch")   # incluye ver a peticion
    if _GRANT_SCREEN.match(view):
        return Command("grant", arg="screen_vision")
    if _GRANT_FILES.match(view):
        # "permiteme escribir archivos": permiso files_full (aura/access.py)
        return Command("grant", arg="files_full")
    permit_app = _GRANT_APP.match(view)
    if permit_app:
        target = _clean_target(_extract(permit_app, raw, view, "target"))
        if target:
            return Command("grant_app", arg=target)
    revoke_m = _REVOKE.match(view)
    if revoke_m:
        what = _clean_target(_extract(revoke_m, raw, view, "what"))
        if what:
            return Command("revoke", arg=what)
    # pantalla: PREGUNTA con contexto antes del look simple (el look deja
    # pasar solo frases exactas; el ask arrastra la pregunta del usuario)
    ask_m = _SCREEN_ASK.match(view)
    if ask_m:
        q = _extract(ask_m, raw, view, "q").strip(" ,y")
        if q:
            return Command("screen_ask", arg=q)
    if _SCREEN_WATCH.match(view):
        return Command("screen_watch")
    if _SCREEN_LOOK.match(view):
        return Command("screen_look")
    if _SCREEN_STOP.match(view):
        return Command("screen_stop")

    # -- archivos y carpetas de TU PC (aura/files.py): la app limpia el
    # nombre, checa el permiso files_full y, para borrar, pide la frase
    # ESCRITA. "abre descargas" y las carpetas conocidas siguen arriba.
    folder_file_chain = _FILES_FOLDER_FILE_CHAIN.match(view)
    if folder_file_chain:
        folder_name = _extract(
            folder_file_chain, raw, view, "folder").strip(" ?!.,;:")
        folder_view = folder_file_chain.group("folder").strip()
        root_match = _FILES_ROOT_MARKER.search(folder_view)
        root = ""
        if root_match:
            folder_name = folder_name[:root_match.start()].strip(" ?!.,;:")
            root = root_match.group(1)
        file_name = _extract(
            folder_file_chain, raw, view, "file").strip(" ?!.,;:")
        if ascii_light(file_name).strip() in (
                "", "como quieras", "el nombre que quieras",
                "cualquier nombre"):
            file_name = "Notas"
        if files.clean_name(folder_name) and files.clean_name(file_name):
            return Command("create_folder_file", arg=file_name, slots={
                "folder_name": folder_name, "root": root})
    if _FILES_CREATE_IN_RECENT_FOLDER.match(view):
        return Command("clarify_file_destination")
    files_folder = _FILES_FOLDER.match(view)
    if files_folder:
        parts = _files_extract(files_folder, raw, view)
        if files.clean_name(parts.get("name", "")):
            return Command("create_folder", arg=parts["raw"] or "",
                           slots={"root": parts.get("root", "")})
    files_file = _FILES_FILE.match(view)
    if files_file:
        rest = _extract(files_file, raw, view, "rest")
        if _FILES_UNRESOLVED_FOLDER_REFERENCE.match(ascii_light(rest)):
            return Command("clarify_file_destination")
        parts = _files_rest_parse(rest)
        if files.clean_name(parts.get("name", "")):
            return Command("create_file", arg=parts["name"], slots={
                "root": parts.get("root", ""),
                "content": parts.get("content", "")})
    files_read_m = _FILES_READ.match(view) or _FILES_READ_ALT.match(view)
    if files_read_m:
        parts = _files_extract(files_read_m, raw, view)
        if files.clean_name(parts.get("name", "")):
            return Command("read_file", arg=parts["raw"] or "",
                           slots={"root": parts.get("root", "")})
    files_append = _FILES_APPEND.match(view)
    if files_append:
        parts = _files_extract(files_append, raw, view)
        if files.clean_name(parts.get("name", "")) and \
                (parts.get("text") or "").strip():
            return Command("append_file", arg=parts["raw"] or "",
                           slots={"text": parts.get("text") or "",
                                  "root": parts.get("root", "")})
    files_delete = _FILES_DELETE.match(view)
    if files_delete:
        parts = _files_extract(files_delete, raw, view)
        if files.clean_name(parts.get("name", "")):
            kind = "folder" if re.search(r"carpeta|folder|directorios?",
                                         parts.get("kind", "")) else "file"
            return Command("delete_file", arg=parts["raw"] or "",
                           slots={"kind": kind,
                                  "root": parts.get("root", "")})

    if _is_list_intent(view):
        return Command("list_tasks", slots={
            "service": "ticktick" if "ticktick" in view else "",
        })

    # -- carpetas conocidas: 'abre descargas' antes que tratarlas como app --
    folder_m = _FOLDER_RE.match(view)
    if folder_m:
        name = ascii_light(
            _clean_target(_extract(folder_m, raw, view, "folder"))).lower()
        known = _FOLDER_NAMES.get(name.strip())
        if known:
            return Command("open_folder", arg=known)

    close_m = _CLOSE_APP.match(view)
    if close_m:
        target = _clean_app_target(_extract(close_m, raw, view, "target"))
        if target:
            # "cierra sesion" NO es cerrar una app: bloquea el PC
            if _SESION_TARGET.match(target):
                return Command("power_lock")
            return Command("close_app", arg=target)

    browser_site_m = _OPEN_BROWSER_SITE.match(view)
    if browser_site_m:
        name = _extract(browser_site_m, raw, view, "name").strip(" ?!,." )
        if name:
            return Command("open_site", arg=name)

    site_suffix_m = _OPEN_SITE_SUFFIX.match(view)
    if site_suffix_m:
        name = _extract(site_suffix_m, raw, view, "name").strip(" ?!,." )
        if name:
            return Command("open_site", arg=name)

    site_phrase_m = _OPEN_SITE_PHRASE.match(view)
    if site_phrase_m:
        name = _extract(site_phrase_m, raw, view, "name").strip(" ?!,.")
        if name:
            # "abre la pagina de X" / "entra al sitio web de X": WEB por
            # NOMBRE, nunca una app de la allowlist
            return Command("open_site", arg=name)

    if _OPEN_MAP.match(view):
        return Command("open_map")

    open_m = _OPEN.match(view)
    if open_m:
        alias = _clean_app_target(_extract(open_m, raw, view, "alias"))
        if alias:
            # Un DOMINIO tal cual ("abre youtube.com") es la web, no app
            if _DOMAIN_HINT_RE.match(alias):
                return Command("open_site", arg=alias)
            if not _is_composite_open(alias):
                return Command("open_app", arg=alias)
        # sin alias / compuesto: SIGUE al cerebro (launch_app, open_url,
        # open_site); los regex de abajo tampoco amarran una frase asi.

    # -- captura rapida: notas en Notion y destino de esas notas ------------
    page_note_url_m = _NOTE_TO_PAGE_URL.match(view)
    if page_note_url_m:
        target = _extract(page_note_url_m, raw, view, "target").strip(" ?!,.")
        body = _extract(page_note_url_m, raw, view, "body").strip(" ?!,.")
        return Command("notion_note", arg=body, slots={"target": target})
    notion_page_m = _NOTION_PAGE.match(view)
    if notion_page_m:
        target = _extract(notion_page_m, raw, view, "target").strip(" ?!,.")
        if target:
            return Command("notion_page", arg=target)
    page_note_m = _NOTE_TO_PAGE.match(view)
    if page_note_m:
        target = _extract(page_note_m, raw, view, "target").strip(" ?!,.")
        body = _extract(page_note_m, raw, view, "body").strip(" ?!,.")
        return Command("notion_note", arg=body,
                       slots={"target": target})
    note_m = _NOTE_NOTION.match(view)
    if note_m:
        body = _extract(note_m, raw, view, "body").strip(" ?!,.")
        return Command("notion_note", arg=body)
    # atajo corto "nota: X" / "nota = X" (misma pagina de notas de siempre)
    short_m = _NOTE_SHORTHAND.match(view)
    if short_m:
        body = _extract(short_m, raw, view, "body").strip(" ?!,.")
        if body:
            return Command("notion_note", arg=body)

    resched_m = _RESCHED.match(view)
    if resched_m:
        target = _clean_target(_extract(resched_m, raw, view, "target"))
        service = "ticktick" if "ticktick" in view else ""
        if service:
            target = _TICKTICK_SUFFIX.sub("", target)
        rawdue = _extract(resched_m, raw, view, "rawdue").strip()
        if target and rawdue:
            return Command("reschedule_task", arg=target,
                           slots={"due_raw": rawdue, "service": service})

    delete_m = _DELETE_TICKTICK.match(view)
    if delete_m:
        target = _clean_target(_extract(delete_m, raw, view, "target"))
        if target:
            return Command("delete_task", arg=target,
                           slots={"service": "ticktick"})

    complete_m = _COMPLETE.match(view)
    if complete_m:
        group = next(g for g in complete_m.groupdict()
                     if g.startswith("c") and complete_m.group(g))
        title = _clean_target(_extract(complete_m, raw, view, group))
        service = "ticktick" if "ticktick" in view else ""
        if service:
            title = _TICKTICK_SUFFIX.sub("", title)
        if title:
            return Command("complete_task", arg=title,
                           slots={"service": service})

    create_m = _CREATE.match(view)
    if create_m:
        body = _extract(create_m, raw, view, "body").strip(" ?!,.")
        body = _CREATE_SUFFIX.sub("", body).strip(" ?!,.")
        service = "ticktick" if "ticktick" in view else ""
        if service:
            body = _CREATE_TICKTICK_PREFIX.sub("", body).strip(" ?!,:.")
            body = _CREATE_TICKTICK_DESTINATION.sub("", body).strip(
                " ?!,:.")
        if body:
            return Command("create_task", arg=body,
                           slots={"service": service})

    return None
