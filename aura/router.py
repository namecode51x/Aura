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
from typing import Optional

from aura import prompt as prompt_mod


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

_SYNCH = re.compile(r"^(?:sincroniz(?:a|ame|ar)(?:\s+ahora)?|sync(?:\s+now)?)$")

_MUTE = re.compile(
    r"^(?:silenciate|silencial[oa]|silenciar|mutea?te?|mute\b|unmute|"
    r"desmuteate?|hablame)$")
_STOP = re.compile(r"^(?:detente|para\s+de\s+hablar|stop\s+talking)$")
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
_SCREEN_STOP = re.compile(
    r"^(?:deja\s+de\s+(?:mira[r]|ver|espiar|vigilar)(?:\s+(?:mi\s+|la\s+)?pantalla)?"
    r"|deten\s+el\s+modo\s+vigia|para\s+el\s+modo\s+vigia)$")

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
    r"^(?:busc(?:a|ame)\b|googlea(?:me)?\b)\s+"
    r"(?P<q>.+?)\s*(?:en\s+(?:google|la\s+web|internet(?:\s+en\s+linea)?))?"
    r"\s*\??$")

# frases que NO son busqueda web aunque empiecen con "busca"
_LOCAL_SEARCH = re.compile(
    r"en\s+(?:mis\s+|tu\s+|tus\s+)?(?:tareas|pendientes|lista|agenda|"
    r"memoria)\b")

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

# -- energia del PC (acciones fijas de Windows, jamas shell arbitraria) ------
# El apagado/reinicio pide confirmacion y tiene una cuenta regresiva fija:
# 'cancela el apagado' lo aborta (shutdown /a). audit quedan en el log.
_POWER_OFF = re.compile(
    r"^(?:apag(?:a|ue|ar|ame)\s+(?:mi\s+|el\s+|la\s+)?|shut\s?down\s+(?:my\s+|the\s+)?"
    r"|turn\s+off\s+(?:my\s+|the\s+)?)"
    r"(?:pc|computador[ao]?|equipo|ordenador|computer)"
    r"(?:\s+(?:ya|ahora|ahorita|al\s+tiro))?\s*\??$")
_POWER_RESTART = re.compile(
    r"^(?:reinicia(?:r|me)?|restart)\s+(?:mi\s+|el\s+|la\s+)?"
    r"(?:pc|computador[ao]?|equipo|ordenador|computer)\s*\??$")
_POWER_SLEEP = re.compile(
    r"^(?:suspende(?:r|me)?\s+(?:(?:mi|la)\s+)?"
    r"(?:pc|computador[ao]?|equipo|ordenador|computer)"
    r"|pon(?:me)?\s+(?:mi\s+)?(?:pc|equipo)\s+en\s+suspension"
    r"|sleep\s+(?:my\s+|the\s+)?(?:pc|computer))\s*\??$")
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

# -- investigar (cerebro con busqueda web si el modelo la trae) ---------------
_RESEARCH = re.compile(
    r"^(?:investig(?:a|ame|ueme|ar|ue)|google(?:a|ame|ar)"
    r"|busc(?:a|ame)\s+en\s+internet"
    r"|search\s+(?:the\s+)?(?:web|internet)|inform(?:a|ame)\s+(?:en\s+internet\s+)?)"
    r"\s+(?:en\s+(?:internet|la\s+web)\s+)?(?:sobre\s+|acerca\s+de\s+|de\s+)?"
    r"(?P<topic>.+?)\s*\??$")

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


def _clean_app_target(text: str) -> str:
    return _OPEN_CONTEXT.sub("", _clean_target(text), count=1).strip()


def _is_list_intent(view: str) -> bool:
    head, _, rest = view.partition(" ")
    if head in _LIST_STARTS:
        rest = _LIST_ARTICLE.sub("", rest)
        return any(keyword in rest for keyword in _LIST_KEYWORDS)
    return view in _LIST_SOLO


def route(text: str) -> Optional[Command]:
    """Return a Command for obvious patterns, else None (=> LLM path)."""
    raw = prompt_mod.strip_wake_prefix(text).strip()
    raw = raw.lstrip("¡¿").strip()          # «¿como estas?» tambien es chat
    view = ascii_light(raw)
    if not view:
        return None

    if _HELP.match(view):
        return Command("help")
    if _SYNCH.match(view):
        return Command("sync_now")
    if _MUTE.match(view):
        mode = "off" if view.startswith(("un", "des", "habla")) else "on"
        return Command("mute", arg=mode)
    if _STOP.match(view):
        return Command("stop_speech")
    if _GREET.match(view):
        return Command("greet")

    # -- chat rapido: identica a hola, responde siempre aunque no haya clave --
    if _HOW_ARE_YOU.match(view):
        return Command("how_are_you")
    if _WHO_ARE_YOU.match(view):
        return Command("who_are_you")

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
    off_m = _POWER_OFF.match(view)
    if off_m:
        return Command("power_off")

    # -- multimedia y volumen: teclas del sistema, si permiso extra ---------
    for media_action, pattern in _MEDIA_PATTERNS:
        if pattern.match(view):
            return Command("media", arg=media_action)

    # -- que estoy escuchando (sesion multimedia, sin LLM) ------------------
    if _NOW_PLAYING.match(view):
        return Command("now_playing")

    # -- musica CONCRETA: 'pon blinding lights', 'ponme la playlist x' -----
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

    # -- investigacion --------------------------------------------------------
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

    # -- permisos y pantalla: decisiones tuyas, frases explicitas ------------
    if _GRANT_STATUS.match(view):
        return Command("grants_status")
    if _GRANT_ALL.match(view):
        return Command("grant", arg="open_apps_full")
    if _GRANT_WATCH.match(view):
        return Command("grant", arg="screen_watch")   # incluye ver a peticion
    if _GRANT_SCREEN.match(view):
        return Command("grant", arg="screen_vision")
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
    if _is_list_intent(view):
        return Command("list_tasks")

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

    open_m = _OPEN.match(view)
    if open_m:
        alias = _clean_app_target(_extract(open_m, raw, view, "alias"))
        if alias and not _is_composite_open(alias):
            return Command("open_app", arg=alias)
        # alias compuesto: SIGUE al cerebro (launch_app/open_url), suelta
        # aqui y los regex de abajo tampoco amarran una frase como esa.

    resched_m = _RESCHED.match(view)
    if resched_m:
        target = _clean_target(_extract(resched_m, raw, view, "target"))
        rawdue = _extract(resched_m, raw, view, "rawdue").strip()
        if target and rawdue:
            return Command("reschedule_task", arg=target,
                           slots={"due_raw": rawdue})

    complete_m = _COMPLETE.match(view)
    if complete_m:
        group = next(g for g in complete_m.groupdict()
                     if g.startswith("c") and complete_m.group(g))
        title = _clean_target(_extract(complete_m, raw, view, group))
        if title:
            return Command("complete_task", arg=title)

    create_m = _CREATE.match(view)
    if create_m:
        body = _extract(create_m, raw, view, "body").strip(" ?!,.")
        body = _CREATE_SUFFIX.sub("", body).strip(" ?!,.")
        if body:
            return Command("create_task", arg=body)

    return None
