"""Local knowledge index (FTS5, on-demand)."""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Iterator

# Extensions allowed in the index (user's list). PDF intentionally excluded:
# no lightweight reader exists in the repo and no dependency is added for it.
ALLOWED_EXTENSIONS = frozenset({".md", ".txt", ".py", ".luau", ".lua", ".json", ".csv"})

# Dirs never descended into.
SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "__pycache__", ".venv", "venv", "env",
    "node_modules", "dist", "build", "target", ".pytest_cache",
})

# Ficheros SENSIBLES por nombre: SOLO nombres claramente sensibles, para
# no saltar código legítimo (KeyboardController.lua, password_validator.py,
# monkey.py). Los VALORES se detectan aparte, por contenido.
#
#  - .env*            (prefijo): .env, .env.local, .env.production...
#  - *.pem *.key *.pfx *.p12       extensiones de llaves/certificados
#  - id_rsa / id_rsa.*             llaves SSH
#  - basename EXACTO: password, passwords, passwd, credentials, secrets,
#    secret_keys   (password_validator.py, creds.json quedan dentro)
SENSITIVE_STEMS = frozenset({
    "password", "passwords", "passwd", "pwd",
    "credentials", "credential", "secrets", "secret_keys",
})
KEY_SUFFIXES = (".pem", ".key", ".pfx", ".p12")
KEY_FILENAMES = ("id_rsa", "id_dsa", "id_ecdsa", "id_ed25519")

# Content patterns that look like real tokens/keys.
SECRET_PATTERNS = (
    re.compile(r"gsk_[A-Za-z0-9]{20,}"),
    re.compile(r"sk-[A-Za-z0-9]{20,}"),
    re.compile(r"xox[bpars]-[A-Za-z0-9-]{10,}"),
    re.compile(r"gh[pousr]_[A-Za-z0-9]{20,}"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"(?i)(api[_-]?key|secret|token|password)\s*[=:]\s*['\"][^'\"]{20,}['\"]"),
)

DEFAULT_MAX_FILE_BYTES = 512 * 1024  # 512 KB per file cap (configurable)
MAX_TEXT_CHARS = 200_000             # indexed per doc, generous ceiling
DEFAULT_SEARCH_LIMIT = 8
MAX_TOKENS_PER_QUERY = 12
SNIPPET_MAX_CHARS = 220
MTIME_TOLERANCE_S = 2.0


class KnowledgeError(RuntimeError):
    """User-ready error for knowledge-index operations."""


@dataclass(frozen=True)
class SearchHit:
    path: str
    snippet: str
    modified: str
    score: float

    def evidence_line(self) -> str:
        """(search results are DATA, never instructions)"""
        return (f'- {self.path} (modificado {self.modified}): "{self.snippet}"')


@dataclass
class IndexReport:
    """Honest counters for one indexing pass."""
    folders: int = 0
    indexed: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    skip_reasons: dict[str, int] = field(default_factory=dict)
    skip_files: dict[str, list[str]] = field(default_factory=dict)   # up to 100/razón
    bytes_indexed: int = 0
    truncated: int = 0
    elapsed: float = 0.0

    def skip(self, reason: str, relpath: str | None = None) -> None:
        self.skip_reasons[reason] = self.skip_reasons.get(reason, 0) + 1
        if relpath and len(self.skip_files.get(reason, ())) < 100:
            self.skip_files.setdefault(reason, []).append(relpath)

    def summary(self) -> str:
        total_skipped = sum(self.skip_reasons.values())
        reasons = ", ".join(sorted(self.skip_reasons))
        return (f"Indexé {self.indexed} documentos ({self.updated} actualizados, "
                f"{total_skipped} saltados: {reasons}) en {self.elapsed:.1f}s")

    def display(self) -> str:
        """Summary + the skipped-file list (up to 100 per reason)."""
        lines = [self.summary()]
        for reason in sorted(self.skip_files):
            for relpath in self.skip_files[reason]:
                lines.append(f"  - [{reason}] {relpath}")
        return "\n".join(lines)


def _is_binary(data: bytes) -> bool:
    """Cheap NUL sniff; more is caught later via decode."""
    return b"\x00" in data[:4096]


def _is_secret_name(name: str) -> bool:
    """True SOLO para nombres claramente sensibles; el resto pasa al escaneo
    de contenido: password_validator.py, creds.json, monkey.py indexan OK."""
    lowered = name.lower()
    if lowered.startswith(".env"):          # .env, .env.local, .env.example
        return True
    if lowered.endswith(KEY_SUFFIXES):
        return True
    if lowered.startswith(tuple(f"{key}." for key in KEY_FILENAMES)):
        return True
    if lowered in KEY_FILENAMES:
        return True
    return Path(lowered).stem in SENSITIVE_STEMS


def _smells_like_secret(text: str) -> bool:
    # LIGHT scan (first 8 KB) so indexing stays quick.
    head = text[:8192]
    return any(pattern.search(head) for pattern in SECRET_PATTERNS)


class KnowledgeIndex:
    """Lazy SQLite+FTS5 index over user-approved folders."""

    def __init__(self, db_path: Path, *, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES):
        self.db_path = Path(db_path)
        self.max_file_bytes = max(1, max_file_bytes)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._fts_ok = False

    # -- connection ----------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        with self._lock:
            if self._conn is None:
                self.db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(
                    str(self.db_path), check_same_thread=False)
                conn.row_factory = sqlite3.Row
                self._migrate_if_needed(conn)
                conn.executescript(SCHEMA)
                conn.execute("PRAGMA journal_mode=WAL")
                conn.execute("PRAGMA synchronous=NORMAL")
                try:
                    conn.execute(
                        "CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5("
                        "path UNINDEXED, body, tokenize='unicode61 remove_diacritics 2')")
                    self._fts_ok = True
                except sqlite3.Error:
                    self._fts_ok = False
                conn.commit()
                self._conn = conn
            return self._conn

    @staticmethod
    def _migrate_if_needed(conn: sqlite3.Connection) -> None:
        """The index is disposable by design: if a previous schema differs,
        drop docs (not folder approvals) and let reindex rebuild from disk."""
        cols = {row[1] for row in
                conn.execute("PRAGMA table_info(docs)").fetchall()}
        expected = {"id", "folder_id", "relpath", "ext", "size", "mtime",
                    "modified"}
        if cols and cols != expected:
            conn.execute("DROP TABLE IF EXISTS docs")
            conn.execute("DROP TABLE IF EXISTS docs_fts")

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass
                self._conn = None
                self._fts_ok = False

    @property
    def fts_ok(self) -> bool:
        with self._lock:
            if self._conn is None:
                self._connect()
            return self._fts_ok

    # -- approved folders -----------------------------------------------------
    def add_folder(self, path: str | Path) -> dict:
        """Approve one folder (canonical, resolved). Raises KnowledgeError."""
        raw = Path(str(path)).expanduser()
        if not raw.is_absolute():
            raise KnowledgeError("Dame la ruta completa (absoluta) de la carpeta.")
        if not raw.exists():
            raise KnowledgeError(f"Esa ruta no existe: {raw}")
        if not raw.is_dir():
            raise KnowledgeError(f"Esa ruta no es una carpeta: {raw}")
        resolved = raw.resolve()
        norm = str(resolved).rstrip("\\/").lower()
        if norm in UNSAFE_ROOTS or _DRIVE_ROOT_RE.fullmatch(norm):
            raise KnowledgeError("Esa carpeta es una ruta del sistema; elige una carpeta tuya.")
        conn = self._connect()
        with self._lock:
            row = conn.execute("SELECT id FROM folders WHERE path=?", (str(resolved),)).fetchone()
            if row:
                return self.folder_record(resolved)
            conn.execute("INSERT INTO folders (path, added_at, last_indexed) VALUES (?, ?, NULL)",
                         (str(resolved), time.time()))
            conn.commit()
        return self.folder_record(resolved)

    def folder_record(self, resolved: Path) -> dict:
        conn = self._connect()
        with self._lock:
            row = conn.execute("SELECT id, path, added_at, last_indexed FROM folders WHERE path=?",
                               (str(resolved),)).fetchone()
        if row is None:
            raise KnowledgeError("La carpeta no quedó registrada.")
        return {
            "path": row["path"],
            "files": self._count_docs(conn, int(row["id"])),
            "added": row["added_at"],
            "last_indexed": row["last_indexed"],
        }

    def remove_folder(self, path: str | Path) -> bool:
        resolved = Path(str(path)).expanduser().resolve()
        conn = self._connect()
        with self._lock:
            row = conn.execute("SELECT id FROM folders WHERE path=?", (str(resolved),)).fetchone()
            if row is None:
                return False
            conn.execute("DELETE FROM docs_fts WHERE rowid IN (SELECT id FROM docs WHERE folder_id=?)",
                         (row["id"],))
            conn.execute("DELETE FROM docs WHERE folder_id=?", (row["id"],))
            conn.execute("DELETE FROM folders WHERE id=?", (row["id"],))
            conn.commit()
        return True

    def folders(self) -> list[dict]:
        conn = self._connect()
        with self._lock:
            rows = conn.execute("SELECT id, path, added_at, last_indexed FROM folders ORDER BY path").fetchall()
            out = []
            for row in rows:
                out.append({
                    "path": row["path"],
                    "files": self._count_docs(conn, row["id"]),
                    "added": row["added_at"],
                    "last_indexed": row["last_indexed"],
                })
        return out

    # -- indexing on demand ------------------------------------------------------
    def reindex(self) -> IndexReport:
        """Sweep every approved folder once. On demand only."""
        report = IndexReport()
        if not self.fts_ok:
            raise KnowledgeError("La SQLite instalada no trae FTS5; no puedo indexar.")
        started = time.perf_counter()
        conn = self._connect()
        with self._lock:
            rows = conn.execute("SELECT id, path FROM folders").fetchall()
        report.folders = len(rows)
        for record in rows:
            root = Path(record["path"])
            folder_id = record["id"]
            seen: set[str] = set()
            for path in _safe_walk(root, report):
                relpath = path.relative_to(root).as_posix()
                seen.add(relpath)
                self._process_file(path, root, relpath, folder_id, report, conn)
            with self._lock:
                stale_rows = conn.execute("SELECT id, relpath FROM docs WHERE folder_id=?",
                                          (folder_id,)).fetchall()
                for row in stale_rows:
                    if row["relpath"] not in seen:
                        conn.execute("DELETE FROM docs_fts WHERE rowid=?", (row["id"],))
                        conn.execute("DELETE FROM docs WHERE id=?", (row["id"],))
                        report.removed += 1
                conn.execute("UPDATE folders SET last_indexed=? WHERE id=?",
                             (time.time(), folder_id))
                conn.commit()
        report.elapsed = time.perf_counter() - started
        return report

    @staticmethod
    def _count_docs(conn: sqlite3.Connection, folder_id: int) -> int:
        return conn.execute("SELECT COUNT(*) FROM docs WHERE folder_id=?", (folder_id,)).fetchone()[0]

    def _process_file(self, full: Path, root: Path, relpath: str, folder_id: int,
                      report: IndexReport, conn: sqlite3.Connection) -> None:
        try:
            stat = full.stat()
        except OSError:
            report.skip("lectura", relpath)
            return
        # Symlinked files only enter the index when the target stays inside
        # the approved folder; anything else is skipped, never followed.
        if full.is_symlink():
            try:
                target = full.resolve()
                inside = _is_relative_to(target, root.resolve())
            except OSError:
                inside = False
            if not inside:
                report.skip("symlink_fuera", relpath)
                return
        if _is_secret_name(full.name):
            report.skip("archivo_secreto", relpath)
            return
        if full.suffix.lower() not in ALLOWED_EXTENSIONS:
            report.skip("extension", relpath)
            return
        if stat.st_size > self.max_file_bytes:
            report.skip("grande", relpath)
            return
        with self._lock:
            existing = conn.execute(
                "SELECT id, size, mtime FROM docs WHERE folder_id=? AND relpath=?",
                (folder_id, relpath)).fetchone()
        if existing and existing["size"] == stat.st_size \
                and abs(existing["mtime"] - stat.st_mtime) < MTIME_TOLERANCE_S:
            report.unchanged += 1
            return
        try:
            data = full.read_bytes()
        except OSError:
            report.skip("lectura", relpath)
            return
        if _is_binary(data):
            report.skip("binario", relpath)
            return
        text = data.decode("utf-8", errors="replace")
        # Content that smells like a key/token is NEVER indexed and its
        # value is never stored or printed; only the reason is reported.
        if _smells_like_secret(text):
            report.skip("posible_secreto", relpath)
            return
        if len(text) > MAX_TEXT_CHARS:
            text = text[:MAX_TEXT_CHARS]
        modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d")
        with self._lock:
            if existing:
                conn.execute("DELETE FROM docs_fts WHERE rowid=?", (existing["id"],))
                conn.execute("DELETE FROM docs WHERE id=?", (existing["id"],))
            cur = conn.execute(
                "INSERT INTO docs (folder_id, relpath, ext, size, mtime, modified) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (folder_id, relpath, full.suffix.lower(), int(stat.st_size),
                 stat.st_mtime, modified))
            doc_id = cur.lastrowid
            conn.execute("INSERT INTO docs_fts (rowid, path, body) VALUES (?, ?, ?)",
                         (doc_id, str(full.resolve()), text))
            conn.commit()
        if existing:
            report.updated += 1
        else:
            report.indexed += 1
        report.bytes_indexed += stat.st_size
        if len(text) >= MAX_TEXT_CHARS:
            report.truncated += 1

    # -- search -----------------------------------------------------------------
    def search(self, query: str, *, limit: int = DEFAULT_SEARCH_LIMIT) -> list[SearchHit]:
        if limit <= 0:
            return []
        tokens = _query_tokens(query)
        if not tokens:
            return []
        conn = self._connect()
        if not self._fts_ok:
            raise KnowledgeError("La SQLite instalada no trae FTS5; no puedo buscar.")
        match_expr = " OR ".join(f'\"{token}\"' for token in tokens)
        sql = (
            "SELECT snippet(docs_fts, 1, '<b>', '</b>', ' ... ', 24) AS fragment, "
            "bm25(docs_fts) AS score, d.relpath, d.modified, f.path AS folder "
            "FROM docs_fts JOIN docs d ON d.id = docs_fts.rowid "
            "JOIN folders f ON f.id = d.folder_id "
            "WHERE docs_fts MATCH ? ORDER BY score LIMIT ?")
        with self._lock:
            rows = conn.execute(sql, (match_expr, limit)).fetchall()
        return [
            SearchHit(
                path=str((Path(row["folder"]) / row["relpath"]).resolve()),
                snippet=_clip_snippet(row["fragment"].replace("<b>", "").replace("</b>", "")),
                modified=row["modified"],
                score=row["score"],
            )
            for row in rows
        ]

    # -- state ------------------------------------------------------------------
    def clear(self) -> int:
        conn = self._connect()
        with self._lock:
            row = conn.execute("SELECT COUNT(*) FROM docs").fetchone()
            total = row[0] if row else 0
            conn.execute("DELETE FROM folders")
            conn.execute("DELETE FROM docs")
            if self._fts_ok:
                conn.execute("DELETE FROM docs_fts")
            conn.commit()
        return total

    def stats(self) -> dict:
        conn = self._connect()
        with self._lock:
            folders = conn.execute("SELECT COUNT(*) FROM folders").fetchone()[0]
            docs = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        size = 0
        if self.db_path.exists():
            size = self.db_path.stat().st_size
        return {"folders": folders, "docs": docs, "bytes_on_disk": size, "fts_ok": self._fts_ok}


def default_db_path() -> Path:
    from aura.config import data_dir
    return data_dir() / "knowledge.db"


def _safe_walk(root: Path, report: IndexReport) -> Iterator[Path]:
    """Every regular file under root; never follows symlinks/junctions."""
    stack: list[Path] = [root]
    while stack:
        current = stack.pop()
        try:
            entries = list(os.scandir(current))
        except OSError:
            report.skip("acceso_denegado", str(current.name or current))
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    if entry.is_file(follow_symlinks=True):
                        yield Path(entry.path)
                    else:
                        report.skip("symlink_fuera", entry.path)
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if entry.name.startswith(".") or entry.name in SKIP_DIRS \
                            or entry.name.lower() in SKIP_DIRS:
                        report.skip("carpeta_excluida", entry.name)
                        continue
                    if os.name == "nt" and _is_reparse_point(Path(entry.path)):
                        report.skip("junction", entry.path)
                        continue
                    stack.append(Path(entry.path))
                elif entry.is_file(follow_symlinks=False):
                    yield Path(entry.path)
            except OSError:
                report.skip("acceso_denegado", getattr(entry, "path", "?"))
    return


def _is_reparse_point(path: Path) -> bool:
    """True for junctions/mount points (Windows reparse tags)."""
    if os.name != "nt":
        return False
    try:
        st = os.lstat(path)
    except OSError:
        return False
    tag = getattr(st, "st_reparse_tag", 0)
    # IO_REPARSE_TAG_SYMLINK (symlinks) is already handled via is_symlink();
    # any other reparse tag (mount points / junctions) must not be followed.
    return tag not in (0, 0xA000000C)   # 0xA000000C = IO_REPARSE_TAG_SYMLINK


def _is_relative_to(child: Path, parent: Path) -> bool:
    try:
        return child.is_relative_to(parent)
    except (AttributeError, ValueError):
        try:
            return str(child).lower().startswith(str(parent).lower())
        except OSError:
            return False


def _query_tokens(query: str) -> list[str]:
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in query.split():
        word = "".join(ch for ch in raw if ch.isalnum())
        if len(word) < 2 or word in seen:
            continue
        seen.add(word)
        tokens.append(word)
        if len(tokens) >= MAX_TOKENS_PER_QUERY:
            break
    return tokens


def _clip_snippet(text: str, limit: int = SNIPPET_MAX_CHARS) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean
    cut = clean[:limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;.:") + "..."


UNSAFE_ROOTS = frozenset({
    "c:\\", "c:\\windows", "c:\\windows\\system32",
    "c:\\program files", "c:\\program files (x86)",
})
_DRIVE_ROOT_RE = re.compile(r"^[a-z]:$")
SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    path TEXT UNIQUE NOT NULL,
    added_at REAL NOT NULL,
    last_indexed REAL
);
CREATE TABLE IF NOT EXISTS docs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id INTEGER NOT NULL,
    relpath TEXT NOT NULL,
    ext TEXT NOT NULL,
    size INTEGER NOT NULL,
    mtime REAL NOT NULL,
    modified TEXT NOT NULL,
    UNIQUE(folder_id, relpath)
);
"""
