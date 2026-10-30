"""Local keyword knowledge index (Stage 2b).

What this module is:
    An on-demand SQLite FTS5 index over folders the user approved
    individually. Nothing runs in the background: indexing happens only
    when the user (or the agent, on request) asks for it, and searching is
    a local query over that snapshot.

What it is NOT:
    - Not a semantic index. FTS5 is KEYWORD matching (BM25 over words).
      It does not understand meaning and it does not match synonyms; the
      README must keep saying that in plain Spanish.
    - Not a watcher. No threads, no filesystem observers, no daemons.

Safety rules baked in:
    - Only folders the user approved explicitly (each approval needs a
      typed confirmation in the skill layer; never voice-only).
    - Only approved text/document extensions; skips .env and any file
      whose name suggests keys/credentials, hidden folders, .git,
      node_modules, .venv, binaries and files over a configurable size.
    - Content is UNTRUSTED DATA. Nothing here executes file content;
      search results are formatted as quoted evidence for the planner,
      and the agent's system prompt restates that external text can
      never create or authorize actions.
    - Every stored path is a canonical, resolved absolute path: symlink
      escapes out of an approved folder are skipped, approvals resolve
      ambient ".." (the approval is for the real folder it names), and
      query tokens are stripped to bare words so a query like
      "\" -- ; DROP\"; stays DATA, never SQL or instructions.
"""

from __future__ import annotations

import os
import re
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

# Approved content extensions (the user's list; PDF omitted until the repo
# carries a lightweight reader - no new dependency for its own sake).
ALLOWED_EXTENSIONS = frozenset({
    ".md", ".txt", ".py", ".luau", ".lua", ".json", ".csv",
})

# Names (or name fragments) that suggest secrets -> always skipped.
ENV_FILENAMES = frozenset({
    ".env", ".env.local", ".env.production", ".env.development",
})
SECRET_NAME_PATTERN = re.compile(
    r"(?:\.env\b|api[_-]?key|apikey|secret|credential|passwd|password|"
    r"private[_-]?key|^id_rsa|\.pem$|\.key$|\.pfx$|\.p12$)",
    re.IGNORECASE,
)

# Directories that are never descended into (hidden ones caught separately).
SKIP_DIRS = frozenset({
    ".git", "node_modules", ".venv", "venv", "env", "__pycache__",
    ".mypy_cache", ".pytest_cache", ".ruff_cache", ".tox",
    ".idea", ".vscode", "dist", "build", "site-packages", ".eggs",
    ".next", "target",
})

# System roots that must never be approved wholesale.
UNSAFE_ROOTS = frozenset({
    "c:\\", "c:\\windows", "c:\\windows\\system32",
    "c:\\program files", "c:\\program files (x86)",
    "c:\\users", "c:\\programdata",
})
_DRIVE_ROOT_RE = re.compile(r"^[a-z]:$")   # any drive root ("c:", "d:")

DEFAULT_MAX_FILE_BYTES = 1 * 1024 * 1024      # 1 MB per file (configurable)
MAX_TEXT_CHARS = 200_000                       # ceiling of indexed text per doc
DEFAULT_SEARCH_LIMIT = 8
MAX_TOKENS_PER_QUERY = 12
SNIPPET_TOKENS = 20
SNIPPET_MAX_CHARS = 220
MTIME_TOLERANCE_S = 2.0


class KnowledgeError(RuntimeError):
    """User-ready error for knowledge-index operations."""


@dataclass(frozen=True)
class SearchHit:
    """One quoted snippet: path + modification date + short fragment."""

    path: str
    snippet: str
    modified: str
    score: float

    def evidence_line(self) -> str:
        # Datos citados, nunca instrucciones: el agente los lee como
        # evidencia y su system prompt lo declara expresamente.
        return (f'- {self.path} (modificado {self.modified}): '
                f'"{self.snippet}"')


@dataclass
class IndexReport:
    """Honest counters for one indexing pass."""

    folders: int = 0
    indexed: int = 0
    updated: int = 0
    removed: int = 0
    unchanged: int = 0
    skip_reasons: dict[str, int] = field(default_factory=dict)
    bytes_indexed: int = 0
    truncated: int = 0
    elapsed: float = 0.0

    def skip(self, reason: str) -> None:
        self.skip_reasons[reason] = self.skip_reasons.get(reason, 0) + 1

    def summary(self) -> str:
        total_skipped = sum(self.skip_reasons.values())
        parts = [
            f"Indexé {self.indexed} nuevo(s) y {self.updated} actualizado(s); "
            f"salté {total_skipped} archivo(s)",
        ]
        if self.skip_reasons:
            reasons = ", ".join(sorted(self.skip_reasons))
            parts.append(f"(saltos: {reasons})")
        parts.append(f"en {self.elapsed:.1f} s")
        return " ".join(parts) + "."


class KnowledgeIndex:
    """FTS5 index over user-approved folders; SQLite opens lazily."""

    def __init__(self, db_path: Path,
                 *, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES):
        self._db_path = Path(db_path)
        self.max_file_bytes = max(1, int(max_file_bytes))
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._fts_ok = False

    # -- lazy connection -------------------------------------------------------
    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = sqlite3.connect(str(self._db_path), check_same_thread=False)
            conn.row_factory = sqlite3.Row
            conn.executescript(SCHEMA)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            try:
                conn.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS docs_fts USING fts5("
                    "    path UNINDEXED,\n"
                    "    body,\n"
                    "    tokenize='unicode61 remove_diacritics 2'\n"
                    ");")
            except sqlite3.Error:
                pass
            self._fts_ok = self._table_exists(conn, "docs_fts")
            self._conn = conn
        return self._conn

    @staticmethod
    def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (name,)).fetchone()
        return row is not None

    @property
    def fts_ok(self) -> bool:
        self._connect()
        return self._fts_ok

    # -- approved folders -------------------------------------------------------
    def close(self) -> None:
        """Release the SQLite handle (lets temp dirs be removed on Windows)."""
        with self._lock:
            if self._conn is not None:
                try:
                    self._conn.close()
                except sqlite3.Error:
                    pass                                # nothing left to lose
                self._conn = None
                self._fts_ok = False

    def add_folder(self, path: str | Path) -> dict:
        """Approve one folder (canonical, resolved). Returns its record."""
        raw = Path(str(path)).expanduser()
        if not raw.is_absolute():
            raise KnowledgeError(
                "Dame la ruta completa de la carpeta (ej. C:\\Proyectos\\algo).")
        if not raw.exists():
            raise KnowledgeError(f"Esa ruta no existe: {raw}")
        if not raw.is_dir():
            raise KnowledgeError(f"Esa ruta no es una carpeta: {raw}")
        resolved = raw.resolve()   # "..", symlinks y \\w$ se resuelven aqui
        norm = str(resolved).rstrip("\\/").lower()
        blocked = {root.rstrip("\\/").lower() for root in UNSAFE_ROOTS}
        if norm in blocked or _DRIVE_ROOT_RE.fullmatch(norm):
            raise KnowledgeError(
                "Esa carpeta es una ruta del sistema; elige una carpeta tuya.")
        conn = self._connect()
        with self._lock:
            row = conn.execute(
                "SELECT id FROM folders WHERE path=?",
                (str(resolved),)).fetchone()
            if row:
                return self.folder_record(resolved)
            conn.execute(
                "INSERT INTO folders (path, added_at, last_indexed) "
                "VALUES (?, ?, NULL)", (str(resolved), time.time()))
            conn.commit()
        return self.folder_record(resolved)

    def folder_record(self, resolved: Path) -> dict:
        """Read back one approved folder (used right after add_folder)."""
        conn = self._connect()
        with self._lock:
            row = conn.execute(
                "SELECT id, path, added_at, last_indexed FROM folders "
                "WHERE path=?", (str(resolved),)).fetchone()
        if row is None:
            raise KnowledgeError("La carpeta no quedó registrada.")
        return {
            "path": row["path"],
            "files": self._count_docs(conn, int(row["id"])),
            "added": row["added_at"],
            "last_indexed": row["last_indexed"],
        }

    def remove_folder(self, path: str | Path) -> bool:
        """Remove one folder from the approval list and drop its docs."""
        resolved = Path(str(path)).expanduser().resolve()
        conn = self._connect()
        with self._lock:
            row = conn.execute(
                "SELECT id FROM folders WHERE path=?",
                (str(resolved),)).fetchone()
            if row is None:
                return False
            folder_id = row["id"]
            conn.execute(
                "DELETE FROM docs_fts WHERE rowid IN "
                "(SELECT id FROM docs WHERE folder_id=?)", (folder_id,))
            conn.execute("DELETE FROM docs WHERE folder_id=?", (folder_id,))
            conn.execute("DELETE FROM folders WHERE id=?", (folder_id,))
            conn.commit()
        return True

    def folders(self) -> list[dict]:
        conn = self._connect()
        with self._lock:
            rows = conn.execute(
                "SELECT id, path, added_at, last_indexed FROM folders "
                "ORDER BY path").fetchall()
            out = []
            for row in rows:
                count = conn.execute(
                    "SELECT COUNT(*) FROM docs WHERE folder_id=?",
                    (row["id"],)).fetchone()[0]
                out.append({
                    "path": row["path"],
                    "files": count,
                    "added": row["added_at"],
                    "last_indexed": row["last_indexed"],
                })
        return out

    # -- on-demand indexing ------------------------------------------------------
    def reindex(self) -> IndexReport:
        """Sweep every approved folder once (incremental: mtime + size)."""
        report = IndexReport()
        if not self.fts_ok:
            raise KnowledgeError(
                "La SQLite instalada no trae FTS5; no puedo indexar.")
        started = time.perf_counter()
        conn = self._connect()
        folders = self.folders()
        report.folders = len(folders)
        for record in folders:
            root = Path(record["path"])
            with self._lock:
                row = conn.execute(
                    "SELECT id FROM folders WHERE path=?",
                    (record["path"],)).fetchone()
                folder_id = int(row["id"])
            seen: set[str] = set()
            for path in _safe_walk(root, report):
                seen.add(path.relative_to(root).as_posix())
                self._process_file(path, root, folder_id, report, conn)
            # Archivos que ya no existen en disco: fuera del indice.
            with self._lock:
                rows = conn.execute(
                    "SELECT id, relpath FROM docs WHERE folder_id=?",
                    (folder_id,)).fetchall()
                stale = [row["id"] for row in rows
                         if row["relpath"] not in seen]
                for doc_id in stale:
                    conn.execute("DELETE FROM docs_fts WHERE rowid=?", (doc_id,))
                    conn.execute("DELETE FROM docs WHERE id=?", (doc_id,))
                report.removed += len(stale)
                conn.execute("UPDATE folders SET last_indexed=? WHERE id=?",
                             (time.time(), folder_id))
                conn.commit()
        report.elapsed = time.perf_counter() - started
        return report

    @staticmethod
    def _count_docs(conn: sqlite3.Connection, folder_id: int) -> int:
        return conn.execute(
            "SELECT COUNT(*) FROM docs WHERE folder_id=?",
            (folder_id,)).fetchone()[0]

    def _process_file(self, path: Path, root: Path, folder_id: int,
                      report: IndexReport, conn: sqlite3.Connection) -> None:
        doc_rel = path.relative_to(root).as_posix()
        try:
            stat = path.stat()
        except OSError:
            report.skip("lectura")
            return
        if path.is_symlink():
            try:
                outside = not path.resolve().is_relative_to(root)
            except OSError:
                outside = True
            if outside:
                report.skip("symlink_fuera")
                return
        ext = path.suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            report.skip("extension")
            return
        if doc_rel.lower() in {name.lower() for name in ENV_FILENAMES} or \
                SECRET_NAME_PATTERN.search(path.name) or \
                SECRET_NAME_PATTERN.search(doc_rel):
            report.skip("archivo_secreto")
            return
        if stat.st_size > self.max_file_bytes:
            report.skip("grande")
            return
        with self._lock:
            existing = conn.execute(
                "SELECT id, size, mtime FROM docs "
                "WHERE folder_id=? AND relpath=?",
                (folder_id, doc_rel)).fetchone()
        if existing and existing["size"] == stat.st_size \
                and abs(existing["mtime"] - stat.st_mtime) < MTIME_TOLERANCE_S:
            report.unchanged += 1
            return
        try:
            body = path.read_bytes()
        except OSError:
            report.skip("lectura")
            return
        if body.count(0) > 10:
            report.skip("binario")
            return
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            try:
                text = body.decode("utf-8", errors="replace")
            except Exception:                      # pragma: no cover - safety
                report.skip("lectura")
                return
        modified = datetime.fromtimestamp(stat.st_mtime).strftime("%Y-%m-%d")
        truncated = len(text) > MAX_TEXT_CHARS
        with self._lock:
            if existing:
                conn.execute("DELETE FROM docs_fts WHERE rowid=?",
                             (existing["id"],))
                conn.execute("DELETE FROM docs WHERE id=?", (existing["id"],))
            cursor = conn.execute(
                "INSERT INTO docs (folder_id, relpath, ext, size, mtime, "
                "modified) VALUES (?, ?, ?, ?, ?, ?)",
                (folder_id, doc_rel, ext, stat.st_size, stat.st_mtime,
                 modified))
            doc_id = cursor.lastrowid
            conn.execute(
                "INSERT INTO docs_fts (rowid, path, body) VALUES (?, ?, ?)",
                (doc_id, (root / doc_rel).as_posix(), text[:MAX_TEXT_CHARS]))
            conn.commit()
        if existing:
            report.updated += 1
        else:
            report.indexed += 1
        report.bytes_indexed += stat.st_size
        if truncated:
            report.truncated += 1

    # -- search --------------------------------------------------------------------
    def search(self, query: str,
               *, limit: int = DEFAULT_SEARCH_LIMIT) -> list[SearchHit]:
        """BM25 keyword search; results are quoted data, never instructions."""
        if limit <= 0:
            return []
        tokens = _query_tokens(query)
        if not tokens:
            return []
        conn = self._connect()
        if not self._fts_ok:
            raise KnowledgeError("La SQLite instalada no trae FTS5; no puedo buscar.")
        match = " OR ".join(f'"{token}"' for token in tokens)
        sql = (
            "SELECT snippet(docs_fts, 1, '', '', ' ... ', ?) AS fragment, "
            "bm25(docs_fts) AS score, d.relpath, d.modified, "
            "f.path AS folder FROM docs_fts "
            "JOIN docs d ON d.id = docs_fts.rowid "
            "JOIN folders f ON f.id = d.folder_id "
            "WHERE docs_fts MATCH ? "
            "ORDER BY score LIMIT ?"
        )
        with self._lock:
            rows = conn.execute(
                sql, (SNIPPET_TOKENS, match, int(limit))).fetchall()
        hits: list[SearchHit] = []
        for row in rows:
            full_path = (Path(row["folder"]) / row["relpath"]).resolve()
            hits.append(SearchHit(
                path=str(full_path),
                snippet=_clip_snippet(row["fragment"] or ""),
                modified=row["modified"],
                score=float(row["score"]),
            ))
        return hits

    # -- state -----------------------------------------------------------------------
    def clear(self) -> int:
        """Delete the whole index (approvals included). Returns docs removed."""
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
            folders = conn.execute(
                "SELECT COUNT(*) FROM folders").fetchone()[0]
            docs = conn.execute("SELECT COUNT(*) FROM docs").fetchone()[0]
        size = 0
        if self._db_path.exists():
            size = self._db_path.stat().st_size
            for suffix in ("-wal", "-shm"):
                side = Path(str(self._db_path) + suffix)
                if side.exists():
                    size += side.stat().st_size
        return {"folders": folders, "docs": docs, "bytes_on_disk": size,
                "fts_ok": self._fts_ok}


SCHEMA = """
CREATE TABLE IF NOT EXISTS folders (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    path         TEXT UNIQUE NOT NULL,      -- canonical resolved absolute path
    added_at     REAL NOT NULL,
    last_indexed REAL
);
CREATE TABLE IF NOT EXISTS docs (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    folder_id INTEGER NOT NULL,
    relpath   TEXT NOT NULL,                -- relative path inside the folder
    ext       TEXT NOT NULL,
    size      INTEGER NOT NULL,
    mtime     REAL NOT NULL,
    modified  TEXT NOT NULL,                -- ISO date, for display
    UNIQUE(folder_id, relpath)
);
"""


def default_db_path() -> Path:
    """Data-dir DB (separate from aura.db: this index is disposable)."""
    from aura.config import data_dir      # lazy: keep module import light
    return data_dir() / "knowledge.db"


def _safe_walk(root: Path, report: IndexReport) -> Iterator[Path]:
    """Yield every regular file under root; never follows symlinks."""
    stack = [root]
    while stack:
        current = stack.pop()
        try:
            for entry in os.scandir(current):
                if not entry.is_symlink():
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            name = entry.name
                            if name.startswith(".") or name.lower() in SKIP_DIRS \
                                    or name in SKIP_DIRS:
                                report.skip("carpeta_excluida")
                                continue
                            stack.append(Path(entry.path))
                        elif entry.is_file(follow_symlinks=False):
                            yield Path(entry.path)
                    except OSError:
                        report.skip("lectura")
                elif entry.is_file(follow_symlinks=False):
                    # Symlinked files: yielded so _process_file can decide
                    # whether the target stays inside the approved folder.
                    yield Path(entry.path)
        except OSError:
            report.skip("lectura")


def _query_tokens(query: str) -> list[str]:
    """Bare alnum words only: a query can never be SQL, MATCH syntax or code."""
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
    return cut.rstrip(" ,;.") + "..."
