"""Biblioteca de playlists de Spotify del usuario (SQLite).

El usuario guarda sus playlists (publicas o privadas) con un alias corto
("gym", "coding", "lofi") y AURA las pone con ese alias. La tabla guarda
SOLO el id/URI de Spotify (nunca parametros de tracking), el alias, su
version normalizada, el nombre real que muestra Spotify, cuando se creo
y cuando se toco por ultima vez.

Un alias puede tener varios nombres (Drill City -> "drill", "drill city"):
son filas que comparten el mismo spotify_id.
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
import unicodedata

# Un id de Spotify es exactamente 22 caracteres alfanumericos.
_ID_RE = re.compile(r"^[A-Za-z0-9]{22}$")

# Semilla de la biblioteca del usuario. Si una fila con el mismo id ya
# existe, se ACTUALIZA (no se duplica).
SEED = (
    ("Drill City", "4yC29PxYSEWS7LNtJzCLne",
     ("drill", "drill city")),
    ("Coding Sesion", "3XDS60A7USimwc1uRITZ7h",
     ("coding session", "coding", "programar")),
    ("lofi relax", "2NTny8jD3vJcjS7HtYOk9s",
     ("lofi", "lofi relax", "relax")),
)

_SCHEMA = """
CREATE TABLE IF NOT EXISTS spotify_library (
    alias        TEXT PRIMARY KEY,
    alias_norm   TEXT NOT NULL,
    spotify_id   TEXT NOT NULL,
    display_name TEXT NOT NULL DEFAULT '',
    created_at   REAL NOT NULL,
    last_played  REAL
);
CREATE INDEX IF NOT EXISTS idx_spotify_library_norm
    ON spotify_library(alias_norm);
CREATE INDEX IF NOT EXISTS idx_spotify_library_id
    ON spotify_library(spotify_id);
"""

# Palabras que no distinguen: "mi", "la", "playlist", "de"...
_STOPWORDS = {
    "mi", "mis", "la", "el", "las", "los", "un", "una", "playlist",
    "playlists", "lista", "listas", "sesion", "sesiones", "session",
    "sessions", "album", "albumes", "de", "del", "en", "con", "para",
    "por", "y", "que", "spotify", "musica", "cancion", "canciones",
    "tema", "temas", "pon", "ponme", "reproduce", "escucha", "a", "al",
    "tu", "tus", "sonido", "primera", "la", "mejor",
}


def normalize(text: str) -> str:
    """Minusculas, sin acentos, solo letras/numeros y espacios."""
    folded = unicodedata.normalize("NFKD", text or "")
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    folded = folded.lower().replace("ñ", "n")
    return re.sub(r"[^a-z0-9 ]+", " ", folded).strip()


def tokens(text: str) -> list[str]:
    """Palabras utiles (sin ruido) de un texto."""
    return [w for w in normalize(text).split() if w and w not in _STOPWORDS]


def is_valid_id(candidate: str) -> bool:
    """True si el texto es un id de Spotify valido (22 alfanumericos)."""
    return bool(candidate) and bool(_ID_RE.match(candidate))


def parse_spotify_id(text: str) -> str | None:
    """Saca el id de un link open.spotify.com o de un URI spotify:.

    Acepta:
      https://open.spotify.com/playlist/3XDS60A7USimwc1uRITZ7h?si=abc
      https://open.spotify.com/intl-es/playlist/3XDS60A7USimwc1uRITZ7h
      spotify:playlist:3XDS60A7USimwc1uRITZ7h
    Devuelve SOLO el id (nunca los parametros de tracking) o None.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    # URI directo
    m = re.match(r"^spotify:(?:playlist|album|track):([A-Za-z0-9]+)$", raw)
    if m and is_valid_id(m.group(1)):
        return m.group(1)
    # Link web: se corta en '?' para tirar si/pt/trackId y companhia
    link = raw.split("?", 1)[0].split("#", 1)[0].rstrip("/")
    m = re.search(
        r"open\.spotify\.com/(?:intl-[a-z]{2}/)?"
        r"(?:playlist|album|track)/([A-Za-z0-9]+)", link)
    if m and is_valid_id(m.group(1)):
        return m.group(1)
    # Un id pelado, sin mas
    if is_valid_id(raw):
        return raw
    return None


class SpotifyLibrary:
    """CRUD + busqueda difusa de la biblioteca de playlists.

    La conexion SQLite es POR HILO (AURA trabaja en hilos y SQLite
    prohibe compartir un objeto entre hilos).
    """

    def __init__(self, db_path: str | None = None, connection=None):
        self._conn = connection
        self._db_path = db_path
        self._owned = False
        self._local = threading.local()

    # -- conexion ----------------------------------------------------------
    def _connect(self):
        if self._conn is not None:
            return self._conn
        if not self._db_path:
            raise RuntimeError("spotify library sin ruta de base de datos")
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self._db_path, timeout=10.0)
            conn.row_factory = sqlite3.Row
            self._local.conn = conn
        return conn

    def close(self) -> None:
        if self._conn is not None and self._owned:
            self._conn.close()
        self._conn = None
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None

    def _ensure_schema(self) -> None:
        conn = self._connect()
        conn.executescript(_SCHEMA)
        conn.commit()

    # -- escritura ---------------------------------------------------------
    def add(self, alias: str, spotify_id: str, display_name: str = "",
            extra_aliases: tuple[str, ...] = ()) -> list[str]:
        """Guarda la playlist con su alias (y alias extra). Idempotente.

        Devuelve los alias guardados.
        """
        if not is_valid_id(spotify_id):
            raise ValueError("id de Spotify invalido")
        clean_alias = (alias or "").strip()
        if not clean_alias:
            raise ValueError("alias vacio")
        self._ensure_schema()
        conn = self._connect()
        now = time.time()
        names = [clean_alias] + [a for a in extra_aliases if (a or "").strip()]
        saved: list[str] = []
        for name in names:
            name = name.strip()
            if not name:
                continue
            conn.execute(
                "INSERT INTO spotify_library"
                " (alias, alias_norm, spotify_id, display_name, created_at,"
                "  last_played)"
                " VALUES (?,?,?,?,?,NULL)"
                " ON CONFLICT(alias) DO UPDATE SET"
                "  alias_norm=excluded.alias_norm,"
                "  spotify_id=excluded.spotify_id,"
                "  display_name=CASE WHEN excluded.display_name != ''"
                "                   THEN excluded.display_name"
                "                   ELSE spotify_library.display_name END",
                (name, normalize(name), spotify_id, display_name or "", now))
            saved.append(name)
        conn.commit()
        return saved

    def rename(self, old_alias: str, new_alias: str) -> bool:
        """Cambia el alias de una playlist (crea la fila nueva y borra la
        vieja, junto con sus alias extra)."""
        old_alias = (old_alias or "").strip()
        new_alias = (new_alias or "").strip()
        if not old_alias or not new_alias:
            return False
        self._ensure_schema()
        conn = self._connect()
        rows = conn.execute(
            "SELECT * FROM spotify_library WHERE alias_norm = ?",
            (normalize(old_alias),)).fetchall()
        if not rows:
            return False
        spotify_id = rows[0]["spotify_id"]
        display = rows[0]["display_name"]
        created = rows[0]["created_at"]
        conn.execute(
            "INSERT INTO spotify_library"
            " (alias, alias_norm, spotify_id, display_name, created_at,"
            "  last_played) VALUES (?,?,?,?,?,NULL)"
            " ON CONFLICT(alias) DO UPDATE SET"
            "  alias_norm=excluded.alias_norm,"
            "  spotify_id=excluded.spotify_id,"
            "  display_name=excluded.display_name",
            (new_alias, normalize(new_alias), spotify_id, display, created))
        conn.execute("DELETE FROM spotify_library WHERE spotify_id = ?"
                     " AND alias_norm != ?", (spotify_id, normalize(new_alias)))
        conn.commit()
        return True

    def delete(self, alias: str) -> bool:
        """Borra la playlist (TODOS sus alias) de la biblioteca."""
        alias = (alias or "").strip()
        if not alias:
            return False
        self._ensure_schema()
        conn = self._connect()
        rows = conn.execute(
            "SELECT spotify_id FROM spotify_library WHERE alias_norm = ?",
            (normalize(alias),)).fetchall()
        if not rows:
            return False
        conn.execute("DELETE FROM spotify_library WHERE spotify_id = ?",
                     (rows[0]["spotify_id"],))
        conn.commit()
        return True

    def mark_played(self, spotify_id: str) -> None:
        """Anota que la playlist se acaba de poner."""
        self._ensure_schema()
        conn = self._connect()
        conn.execute(
            "UPDATE spotify_library SET last_played = ?"
            " WHERE spotify_id = ?", (time.time(), spotify_id))
        conn.commit()

    # -- lectura -----------------------------------------------------------
    def entries(self) -> list[dict]:
        """Todas las filas de la biblioteca."""
        self._ensure_schema()
        conn = self._connect()
        rows = conn.execute(
            "SELECT alias, alias_norm, spotify_id, display_name, created_at,"
            " last_played FROM spotify_library"
            " ORDER BY created_at, alias").fetchall()
        return [dict(row) for row in rows]

    def playlists(self) -> list[dict]:
        """Playlists unicas (agrupando alias por spotify_id)."""
        grouped: dict[str, dict] = {}
        for row in self.entries():
            key = row["spotify_id"]
            item = grouped.setdefault(key, {
                "spotify_id": key,
                "display_name": row["display_name"],
                "created_at": row["created_at"],
                "last_played": row["last_played"],
                "aliases": [],
            })
            item["aliases"].append(row["alias"])
            if not item["display_name"]:
                item["display_name"] = row["display_name"]
        return list(grouped.values())

    def seed(self, entries=SEED) -> dict:
        """Siembra la biblioteca sin duplicar (actualiza si ya existe)."""
        result = {"added": [], "updated": []}
        for display_name, spotify_id, aliases in entries:
            exists = any(p["spotify_id"] == spotify_id
                         for p in self.playlists())
            self.add(display_name, spotify_id, display_name, aliases)
            result["updated" if exists else "added"].append(display_name)
        return result

    # -- busqueda difusa ---------------------------------------------------
    def match(self, query: str) -> list[dict]:
        """Playlists que encajan con el pedido, mejor primero.

        Cada resultado trae {"spotify_id","display_name","aliases",
        "score","matched_alias"}. 'score' 0..1: >0.8 es match fuerte.
        """
        wanted = tokens(query)
        if not wanted:
            return []
        wanted_norm = " ".join(wanted)
        out: list[dict] = []
        for playlist in self.playlists():
            best = (0.0, "")
            for alias in playlist["aliases"]:
                score = self._score(alias, wanted, wanted_norm)
                if score > best[0]:
                    best = (score, alias)
            display = playlist["display_name"] or ""
            if not best[0] and display:
                score = self._score(display, wanted, wanted_norm)
                if score > best[0]:
                    best = (score, display)
            if best[0] > 0:
                out.append({
                    "spotify_id": playlist["spotify_id"],
                    "display_name": display or best[1],
                    "aliases": playlist["aliases"],
                    "last_played": playlist["last_played"],
                    "score": round(best[0], 3),
                    "matched_alias": best[1],
                })
        out.sort(key=lambda item: item["score"], reverse=True)
        return out

    @staticmethod
    def _score(alias: str, wanted: list[str], wanted_norm: str) -> float:
        """Similitud 0..1 entre un alias y lo pedido."""
        alias_norm = normalize(alias)
        alias_tokens = [w for w in alias_norm.split() if w]
        if not alias_tokens:
            return 0.0
        if alias_norm == wanted_norm:
            return 1.0
        shared = sum(1 for w in wanted if w in alias_tokens)
        if shared == len(wanted):
            return 0.9
        if shared:
            return 0.6 + 0.1 * (shared - 1)
        # tolerancia a una letra de diferencia (typos): es match FUERTE
        # (el usuario claramente quiere esa playlist)
        for word in wanted:
            if any(_close(word, token) for token in alias_tokens):
                return 0.85
        if wanted_norm in alias_norm or alias_norm in wanted_norm:
            return 0.85
        return 0.0


def _close(a: str, b: str) -> bool:
    """True si dos palabras se parecen mucho (1-2 letras de diferencia)."""
    if abs(len(a) - len(b)) > 2:
        return False
    if a == b:
        return True
    shorter, longer = (a, b) if len(a) <= len(b) else (b, a)
    # una edicion (insercion/borrado) o dos sustituciones
    i = j = 0
    edits = 0
    while i < len(shorter) and j < len(longer):
        if shorter[i] == longer[j]:
            i += 1
            j += 1
            continue
        edits += 1
        if edits > 2:
            return False
        j += 1
    return True
