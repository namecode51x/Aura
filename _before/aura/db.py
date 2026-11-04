"""SQLite storage: schema for all phases, light helpers for the current ones.

Database file: %LOCALAPPDATA%\\AURA Desktop\\aura.db
No secrets are ever written to this database (spec §3).
"""

from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL NOT NULL,
    role     TEXT NOT NULL,          -- user | aura | system
    text     TEXT NOT NULL,
    channel  TEXT NOT NULL DEFAULT 'text'
);

CREATE TABLE IF NOT EXISTS audit_log (
    id     INTEGER PRIMARY KEY AUTOINCREMENT,
    ts     REAL NOT NULL,
    event  TEXT NOT NULL,           -- app_launch | intent_decision | ...
    detail TEXT
);

CREATE TABLE IF NOT EXISTS preferences (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    kind       TEXT NOT NULL,        -- preference | task_rule | project | summary | decision
    content    TEXT NOT NULL,
    status     TEXT NOT NULL DEFAULT 'approved',   -- approved | inferred
    active     INTEGER NOT NULL DEFAULT 1,
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_actions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL NOT NULL,
    action     TEXT NOT NULL,
    subject    TEXT NOT NULL,
    summary    TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_memory_actions_ts
    ON memory_actions(ts DESC);

-- TickTick <-> Notion mapping (phase 9)
CREATE TABLE IF NOT EXISTS task_mapping (
    id                 INTEGER PRIMARY KEY AUTOINCREMENT,
    local_task_id      INTEGER,
    ticktick_task_id   TEXT,
    ticktick_list_id   TEXT,
    notion_page_id     TEXT,
    notion_url         TEXT,
    title_norm         TEXT,
    last_state         TEXT,
    last_synced        REAL,
    needs_retry        INTEGER NOT NULL DEFAULT 0,
    last_error         TEXT
);

CREATE TABLE IF NOT EXISTS sync_state (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    key          TEXT UNIQUE NOT NULL,
    last_success REAL,
    last_error   TEXT
);

-- Pronunciacion editable de la voz: como Aura DICE los terminos tecnicos
-- (fase voz natural). El usuario los define; NADA se infiere por su cuenta.
CREATE TABLE IF NOT EXISTS pronunciations (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    term       TEXT NOT NULL UNIQUE,          -- escrito (canonico)
    spoken     TEXT NOT NULL,                 -- aproximacion que se pronuncia
    source     TEXT NOT NULL DEFAULT 'user',  -- seed | user
    updated_at REAL NOT NULL
);

-- structured task-intent decisions & mutation audit (spec §7, §15)
CREATE TABLE IF NOT EXISTS intent_log (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    user_text TEXT,
    intent    TEXT,
    decision  TEXT,               -- fast_path | llm | rejected | confirmed
    outcome   TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    title         TEXT NOT NULL,
    description   TEXT NOT NULL DEFAULT '',
    project       TEXT NOT NULL DEFAULT '',
    due_utc       TEXT,             -- ISO-8601 UTC, NULL when no date
    has_time      INTEGER NOT NULL DEFAULT 0,
    due_display   TEXT NOT NULL DEFAULT '',     -- es display ready for chat
    priority      INTEGER NOT NULL DEFAULT 0,   -- 0 none .. 3 high (phase: LLM)
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending | completed
    created_at    REAL NOT NULL,
    updated_at    REAL NOT NULL,
    completed_at  REAL
);

CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status, updated_at);

-- Memoria de contenido compartido (fase "indice local de integraciones"):
-- NOTION completo (paginas leidas con su texto plano) y TICKTICK (tareas de
-- TODAS las listas). Con esto Aura responde lo que dice tu workspace SIN
-- golpear la API en cada pregunta y SIN mandarle todo al LLM (tokens).
CREATE TABLE IF NOT EXISTS content_index (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    service     TEXT NOT NULL,              -- notion | ticktick
    remote_id   TEXT NOT NULL,              -- uuid de pagina / id de tarea
    title       TEXT NOT NULL DEFAULT '',
    url         TEXT NOT NULL DEFAULT '',
    content     TEXT NOT NULL DEFAULT '',   -- texto plano, truncado
    last_edited TEXT NOT NULL DEFAULT '',   -- ISO del servicio, si existe
    synced_at   REAL NOT NULL DEFAULT 0,
    UNIQUE(service, remote_id)
);

CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts);
CREATE INDEX IF NOT EXISTS idx_preferences_kind ON preferences(kind);
"""

# Indice de texto completo de las conversaciones (memoria episodica).
# Va aparte del SCHEMA porque FTS5 puede no estar compilado en algunos
# SQLite: la app debe arrancar igual, solo sin busqueda rápida.
# unicode61 + remove_diacritics: "reunion" encuentra "reunión".
FTS_SCHEMA = """
CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5(
    text,
    role UNINDEXED,
    tokenize='unicode61 remove_diacritics 2'
);
CREATE VIRTUAL TABLE IF NOT EXISTS content_index_fts USING fts5(
    title,
    content,
    tokenize='unicode61 remove_diacritics 2'
);
"""
# Tope de recuerdos inferidos que se conservan (los mas viejos se borran).
MAX_INFERRED_ITEMS = 300

# Tope de texto plano por pagina/tarea en el indice de contenido. Una nota
# de 8000 caracteres cubre paginas reales de sobra y pone techo a la DB.
CONTENT_INDEX_MAX_CHARS = 8000


class Database:
    def __init__(self, path: Path):
        self._lock = threading.RLock()
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            # WAL keeps reads cheap while sync workers write in later phases.
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._fts_enabled = self._setup_fts()
            self._migrate_columns()
            self._conn.commit()

    # -- esquema incremental --------------------------------------------------
    def _setup_fts(self) -> bool:
        """Crea los indices FTS5 y rellena lo que falte. False si no hay FTS5."""
        try:
            # execute() solo acepta UNA sentencia: el script va por partes
            # porque si algo falla aqui, la app arranca igual (sin busqueda
            # rapida) pero los tests de memoria deben seguir pasando.
            self._conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS messages_fts USING fts5("
                "    text,\n"
                "    role UNINDEXED,\n"
                "    tokenize='unicode61 remove_diacritics 2'\n);")
            self._conn.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS content_index_fts "
                "USING fts5(\n"
                "    title,\n"
                "    content,\n"
                "    tokenize='unicode61 remove_diacritics 2'\n);")
        except sqlite3.Error:
            return False
        # Backfill de mensajes anteriores a esta version (idempotente).
        self._conn.execute(
            "INSERT INTO messages_fts (rowid, text, role) "
            "SELECT id, text, role FROM messages "
            "WHERE id NOT IN (SELECT rowid FROM messages_fts)")
        return True

    def _migrate_columns(self) -> None:
        """Columnas nuevas en bases ya existentes (SQLite no las trae solas)."""
        columns = {row[1] for row in self._conn.execute(
            "PRAGMA table_info(preferences)")}
        if "source" not in columns:
            self._conn.execute(
                "ALTER TABLE preferences ADD COLUMN source TEXT NOT NULL "
                "DEFAULT ''")

    # -- chat history --------------------------------------------------------
    def add_message(self, role: str, text: str, channel: str = "text") -> None:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages (ts, role, text, channel) VALUES (?, ?, ?, ?)",
                (time.time(), role, text, channel),
            )
            if self._fts_enabled:
                self._conn.execute(
                    "INSERT INTO messages_fts (rowid, text, role) "
                    "VALUES (?, ?, ?)", (cur.lastrowid, text, role))
            self._conn.commit()

    def recent_messages(self, limit: int = 30) -> list[sqlite3.Row]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, role, text, channel FROM messages "
                "ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return list(reversed(rows))

    # -- memoria episodica (busqueda en conversaciones) ----------------------
    def search_messages(self, tokens: list[str], limit: int = 6,
                        exclude_recent: int = 0) -> list[sqlite3.Row]:
        """Turnos pasados que casan con los tokens (BM25), sin los mas nuevos.

        `exclude_recent` deja fuera los ultimos N mensajes: esos ya viajan en
        la memoria corta, repetirlos solo gasta contexto.
        """
        safe = [token for token in (tokens or []) if token.isalnum()][:12]
        if not safe or limit <= 0:
            return []
        cutoff = None
        if exclude_recent > 0:
            with self._lock:
                row = self._conn.execute(
                    "SELECT MAX(id) FROM messages").fetchone()
            newest = row[0] if row and row[0] is not None else 0
            cutoff = newest - exclude_recent
        if self._fts_enabled:
            match = " OR ".join(f'"{token}"' for token in safe)
            sql = ("SELECT m.id, m.ts, m.role, m.text, "
                   "bm25(messages_fts) AS score FROM messages_fts "
                   "JOIN messages m ON m.id = messages_fts.rowid "
                   "WHERE messages_fts MATCH ? "
                   "AND m.role IN ('user', 'aura')")
            params: list = [match]
            if cutoff is not None:
                sql += " AND m.id <= ?"
                params.append(cutoff)
            sql += " ORDER BY score LIMIT ?"
            params.append(limit)
            with self._lock:
                return list(self._conn.execute(sql, tuple(params)))
        # Sin FTS5: LIKE honesto y mas lento (solo por token literal).
        clauses = " OR ".join("LOWER(m.text) LIKE ?" for _ in safe)
        sql = ("SELECT m.id, m.ts, m.role, m.text, 0.0 AS score "
               "FROM messages m WHERE (" + clauses + ") "
               "AND m.role IN ('user', 'aura')")
        params = ["%" + token + "%" for token in safe]
        if cutoff is not None:
            sql += " AND m.id <= ?"
            params.append(cutoff)
        sql += " ORDER BY m.id DESC LIMIT ?"
        params.append(limit)
        with self._lock:
            return list(self._conn.execute(sql, tuple(params)))

    def message_stats(self) -> dict:
        """Cuantos mensajes hay y desde cuando (para resumenes honestos)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS total, MIN(ts) AS first_ts, "
                "MAX(ts) AS last_ts FROM messages").fetchone()
        return {"total": row["total"] or 0,
                "first_ts": row["first_ts"],
                "last_ts": row["last_ts"]}

    def wipe_messages(self) -> int:
        """Borra TODA la conversacion (mensajes + indice). Devuelve cuantos."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM messages").fetchone()
            total = row[0] if row else 0
            self._conn.execute("DELETE FROM messages")
            if self._fts_enabled:
                self._conn.execute("DELETE FROM messages_fts")
            self._conn.commit()
            return total

    # -- indice de contenido de integraciones (notion/ticktick) ---------------
    def content_index_upsert(self, service: str, remote_id: str,
                             title: str = "", url: str = "",
                             content: str = "",
                             last_edited: str = "") -> bool:
        """Inserta o actualiza un item del indice. True si CAMBIO algo.

        Guardar una pagina que sigue igual no invalida nada: se reciben
        muchas (el crawler completo repite paginas) y solo las que cambiaron
        hay que re-embeber... bueno, re-indexar en FTS.
        """
        content = (content or "")[:CONTENT_INDEX_MAX_CHARS]
        title = (title or "").strip()
        url = (url or "").strip()
        last_edited = (last_edited or "").strip()
        with self._lock:
            row = self._conn.execute(
                "SELECT title, url, content, last_edited FROM content_index "
                "WHERE service=? AND remote_id=?",
                (service, remote_id)).fetchone()
            if row is not None and (
                    row["title"] == title and row["url"] == url
                    and row["content"] == content
                    and row["last_edited"] == last_edited):
                return False
            now = time.time()
            if row is None:
                cur = self._conn.execute(
                    "INSERT INTO content_index (service, remote_id, title, "
                    "url, content, last_edited, synced_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (service, remote_id, title, url, content, last_edited,
                     now))
                rowid = cur.lastrowid
            else:
                rowid = self._conn.execute(
                    "SELECT id FROM content_index WHERE service=? AND "
                    "remote_id=?", (service, remote_id)).fetchone()[0]
                self._conn.execute(
                    "UPDATE content_index SET title=?, url=?, content=?, "
                    "last_edited=?, synced_at=? WHERE id=?",
                    (title, url, content, last_edited, now, rowid))
            if self._fts_enabled:
                self._conn.execute(
                    "DELETE FROM content_index_fts WHERE rowid=?", (rowid,))
                self._conn.execute(
                    "INSERT INTO content_index_fts (rowid, title, content) "
                    "VALUES (?, ?, ?)", (rowid, title, content))
            self._conn.commit()
            return True

    def content_index_match(self, service: str, tokens: list[str],
                            limit: int = 8) -> list[sqlite3.Row]:
        """Paginas/tareas con mas BM25 para los tokens, o [] si FTS5 no existe."""
        safe = [t for t in (tokens or []) if t.isalnum()][:12]
        if not safe or limit <= 0:
            return []
        where = "AND i.service=?"
        if self._fts_enabled:
            match = " OR ".join(f'"{t}"' for t in safe)
            sql = ("SELECT i.id, i.service, i.remote_id, i.title, i.url, "
                   "i.content, i.last_edited, i.synced_at, "
                   "bm25(content_index_fts) AS score "
                   "FROM content_index_fts f JOIN content_index i "
                   "ON i.id = f.rowid WHERE content_index_fts MATCH ? "
                   + where + " ORDER BY score LIMIT ?")
            with self._lock:
                return list(self._conn.execute(sql, (match, service, limit)))
        # Sin FTS5: LIKE honesto en el texto plano.
        likes = ["%" + t.lower() + "%" for t in safe]
        clauses = " OR ".join("(LOWER(i.title) LIKE ? OR LOWER(i.content) "
                              "LIKE ?)" for _ in safe)
        sql = ("SELECT i.*, 0.0 AS score FROM content_index i WHERE "
               "(" + clauses + ") AND i.service=? ORDER BY i.title LIMIT ?")
        params: list = []
        for like in likes:
            params.extend([like, like])
        params.append(service)
        params.append(limit)
        with self._lock:
            return list(self._conn.execute(sql, tuple(params)))

    def content_index_snapshot(self, service: str) -> dict[str, str]:
        """{remote_id: last_edited} para refresh incremental del crawler."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT remote_id, last_edited FROM content_index "
                "WHERE service=?", (service,)).fetchall()
        return {str(r["remote_id"]): str(r["last_edited"] or "")
                for r in rows}

    def content_index_prune(self, service: str,
                            keep_ids: list[str]) -> int:
        """Borra filas del servicio cuyos ids ya NO existen remoto.

        El crawler de TickTick enumera TODAS las listas: la tarea que
        borraste en el servicio no puede quedarse como recuerdo. Notion
        NO se poda (el crawl puede venir capado a 100 paginas).
        Devuelve cuantas murieron.
        """
        keep = {str(r) for r in keep_ids if r}
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, remote_id FROM content_index WHERE service=?",
                (service,)).fetchall()
            dead = [r["id"] for r in rows
                    if str(r["remote_id"]) not in keep]
            if not dead:
                return 0
            marks = ",".join("?" for _ in dead)
            self._conn.execute(
                "DELETE FROM content_index WHERE id IN (" + marks + ")",
                tuple(dead))
            if self._fts_enabled:
                self._conn.execute(
                    "DELETE FROM content_index_fts WHERE rowid IN ("
                    + marks + ")", tuple(dead))
            self._conn.commit()
            return len(dead)

    def content_index_stats(self) -> dict:
        """{items: alto total, notion: n, ticktick: n, last_sync: ts}."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT service, COUNT(*) AS n FROM content_index "
                "GROUP BY service").fetchall()
            last = self._conn.execute(
                "SELECT MAX(synced_at) AS last FROM content_index"
            ).fetchone()
        counts = {str(r["service"]): int(r["n"]) for r in rows}
        return {"items": sum(counts.values()),
                "services": counts,
                "last_sync": last["last"] if last else None}

    # -- generic helpers (used by tasks / memory stores) ----------------------
    def query(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        with self._lock:
            return list(self._conn.execute(sql, params))

    def query_one(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        rows = self.query(sql, params)
        return rows[0] if rows else None

    def execute(self, sql: str, params: tuple = ()) -> int:
        """Run a single statement; returns lastrowid. Commits immediately."""
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.lastrowid

    # -- audit ---------------------------------------------------------------
    def audit(self, event: str, detail: str = "") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log (ts, event, detail) VALUES (?, ?, ?)",
                (time.time(), event, detail),
            )
            self._conn.commit()

    # -- lifecycle -----------------------------------------------------------
    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
            except sqlite3.Error:
                pass
            self._conn.close()
