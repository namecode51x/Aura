"""Archivos y carpetas de TU PC, controlados POR VOZ (aura/files.py).

Reglas de diseño (honestas y locales):
- SOLO carpetas conocidas del usuario: escritorio, documentos, descargas,
  imágenes, música y videos. JAMÁS system32, raíz de unidad, archivos de
  otros perfiles ni rutas absolutas que no pasen por ahí.
- Los nombres llegan de transcripciones y del LLM: se limpian con
  `clean_name` (sin comillas, sin prohibidos de Windows, sin ruta). Un
  nombre peligroso ("con", "aux", un punto suelto) devuelve "" y la app
  pide el nombre de nuevo: nunca se adivina.
- Borrar es la ÚNICA operación destructiva: SIEMPRE necesita el permiso
  `files_full` + frase de confirmación ESCRITA (nunca por voz) y va a la
  Papelera de Reciclaje (nada de borrado permanente desde AURA).
- Toda operación devuelve `(ok, detalle)` para que la app la audite y la
  converse sin adornar. La app maneja permisos; aquí solo rutas y disco.
"""

from __future__ import annotations

import ctypes
import unicodedata
from pathlib import Path

# Raíces permitidas (alias en español -> carpeta real del perfil).
ROOTS = {
    "escritorio": "Desktop",
    "desktop": "Desktop",
    "documentos": "Documents",
    "documento": "Documents",
    "mis documentos": "Documents",
    "documents": "Documents",
    "descargas": "Downloads",
    "descarga": "Downloads",
    "downloads": "Downloads",
    "imagenes": "Pictures",
    "imagen": "Pictures",
    "fotos": "Pictures",
    "pictures": "Pictures",
    "musica": "Music",
    "videos": "Videos",
    "video": "Videos",
}

# Raíz por defecto: el escritorio (es lo que se ve al crear algo de voz).
DEFAULT_ROOT = "Desktop"

TXT_EXTS = (".txt", ".md")
MAX_NAME_LEN = 80
INVALID_CHARS = '<>:"/\\|?*'


def root_dir(root: str | None) -> Path:
    """Carpeta real de una raíz permitida ('escritorio' -> ~/Desktop).

    Desconocida o vacía = DEFAULT_ROOT. Si Windows mueve esa carpeta
    (OneDrive, perfiles raros) y no existe, se cae a Documents honesto
    (y así lo dice el mensaje de la app).
    """
    alias = (root or "").strip().lower()
    return _profile_dir(ROOTS.get(alias, DEFAULT_ROOT))


def _profile_dir(profile: str) -> Path:
    """Carpeta del PERFIL ('Desktop', 'Documents'...) con caída honesta."""
    p = Path.home() / profile
    if p.is_dir() or (Path.home() / "Documents").exists():
        return p
    return Path.home() / "Documents"


def folder_hint(text: str) -> str | None:
    """Raíz que la frase menciona («en el escritorio», «en descargas»).

    El alias exacto por palabra busca; alias de dos palabras («mis
    documentos») por subcadena. None si la frase no nombra una raíz.
    """
    view = (text or "").lower().strip()
    if not view:
        return None
    words = set(view.split())
    for alias in ROOTS:
        if " " in alias:
            if alias in view:
                return alias
        elif alias in words:
            return alias
    return None


def clean_name(raw: str) -> str:
    """Nombre seguro de archivo/carpeta desde texto hablado o LLM.

    Quita comillas y puntuación final, sustituye prohibidos de Windows
    por espacios y colapsa blancos; límite MAX_NAME_LEN. Devuelve ""
    cuando no sobra nada usable o queda un nombre reservado de Windows
    (con/aux/prn/nul, "y ya" sobrante, etc.): la app vuelve a preguntar.
    """

    name = (raw or "").strip()
    for ch in ('"', "'", "\u00ab", "\u00bb", "\u201c", "\u201d",
               "\u2018", "\u2019"):
        name = name.replace(ch, " ")
    name = name.strip()
    # quita puntuación de frase *final* (transcripción: «lista del mercado.»)
    name = name.strip(" .,;:!?")
    # colas de dictado que no son nombre: "y ya", "y listo", "psss"
    for tail in (" y ya", " y listo", " por favor", " ahi"):
        if name.lower().endswith(tail):
            name = name[: -len(tail)]
    name = " ".join(name.split())
    if not name:
        return ""
    name = name.strip(" .")            # Windows/mRPC rechaza el punto final
    if len(name) > MAX_NAME_LEN:
        name = name[:MAX_NAME_LEN].strip(" .")
    # prohibidos de Windows -> espacio (no mutilar: "mi:lista" -> "mi lista")
    name = " ".join("".join(
        " " if ch in INVALID_CHARS else ch for ch in name).split())
    low = unicodedata.normalize("NFKD", name).encode(
        "ascii", "ignore").decode().lower().strip()
    reserved = {"con", "aux", "prn", "nul"}
    if not low or low in reserved or low.strip(".") in reserved:
        return ""
    return name


def with_default_ext(name: str) -> str:
    """Nombre + extensión de texto si no trae una conocida (.txt)."""
    low = (name or "").lower()
    if any(low.endswith(ext) for ext in TXT_EXTS):
        return name
    return (name or "") + ".txt"


def resolve_existing_file(name: str, root_hint: str | None) -> Path | None:
    """El archivo tal como existe YA en tus carpetas, o None.

    Raíz de la pista (root_hint) primero; luego escritorio, documentos y
    descargas. Match con/sin extensión y case-insensitive. Nunca toca
    raíces fuera de ROOTS.
    """
    base = clean_name(name)
    if not base:
        return None
    seen: set[str] = set()
    order = [root_hint, None, "escritorio", "documentos", "descargas"]
    for hint in order:
        root_name = ROOTS.get((hint or "").strip().lower(), DEFAULT_ROOT)
        if root_name in seen:
            continue
        seen.add(root_name)
        folder = _profile_dir(root_name)
        for cand in (base, base + ".txt", base + ".md"):
            p = folder / cand
            try:
                if p.is_file():
                    return p
            except OSError:
                continue
    return None


def unique_path(folder: Path, base: str) -> Path:
    """Ruta Libre para crear: <base>.txt; si existe, «<base> (2).txt»…

    Crear JAMÁS pisa un archivo existente de sorpresa: va a la copia (2).
    """
    p = folder / with_default_ext(base)
    if not p.exists():
        return p
    for i in range(2, 100):
        cand = folder / f"{base} ({i}).txt"
        if not cand.exists():
            return cand
    return p                    # 99 copias después: problema real, honesto


def create_folder(folder: Path) -> tuple[bool, str]:
    """Crea una carpeta (y las intermedias) → (ok, detalle)."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
    except Exception as exc:                 # pragma: no cover - disco
        return False, f"No pude crear la carpeta: {exc}"
    if folder.is_dir():
        return True, "hecho"
    return False, "Creé la carpeta pero Windows no la ve; algo raro del disco."


class _ShFileOpStructW(ctypes.Structure):
    _fields_ = [
        ("hwnd", ctypes.c_void_p),
        ("wFunc", ctypes.c_uint),
        ("pFrom", ctypes.c_wchar_p),
        ("pTo", ctypes.c_wchar_p),
        ("fFlags", ctypes.c_short),
        ("fAnyOperationsAborted", ctypes.c_int),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", ctypes.c_wchar_p),
    ]


# FO_DELETE + FOF_ALLOWUNDO (Papelera), FOF_NOCONFIRMATION y FOF_SILENT:
# borrar SIEMPRE va a la papelera y SIN diálogos del sistema (la única
# confirmación real fue la frase escrita en el chat).
FO_DELETE = 3
_FOF_ALLOWUNDO = 0x40
_FOF_NOCONFIRMATION = 0x10
_FOF_SILENT = 0x4


def recycle(path: Path) -> tuple[bool, str]:
    """Mueve un archivo o carpeta a la PAPELERA (nunca borrado permanente).

    Devuelve (True, "papelera") si Windows lo movió de verdad; (False,
    motivo) honesto si algo falló — sin fingir éxito.
    """
    try:
        gone = not (path.exists() or path.is_dir())
    except OSError:
        gone = True
    if gone:
        return False, "Ya no existe."
    op = _ShFileOpStructW()
    op.hwnd = None
    op.wFunc = FO_DELETE
    # pFrom necesita doble nulo final (contrato de SHFileOperationW):
    # el "\0" embebido + el terminador de ctypes lo forman.
    op.pFrom = str(path) + "\0"
    op.pTo = None
    op.fFlags = _FOF_ALLOWUNDO | _FOF_NOCONFIRMATION | _FOF_SILENT
    try:
        res = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(op))
    except Exception as exc:
        return False, f"Windows rechazó el borrado: {exc}"
    if res != 0 or op.fAnyOperationsAborted:
        return False, ("Windows no movió nada a la papelera — "
                       "no se borró nada, tranquilo.")
    try:
        if path.exists() or path.is_dir():
            return False, "Sigue ahí; Windows no lo movió a la papelera."
    except OSError:
        pass
    return True, "papelera"


def peek_text(path: Path, limit: int = 4000) -> tuple[bool, str]:
    """Primer trozo de texto del archivo; (False, motivo) si falla."""
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read(limit)
    except Exception as exc:
        return False, f"No pude leerlo: {exc}"
    if not content.strip():
        return True, "(vacío)"
    return True, content
