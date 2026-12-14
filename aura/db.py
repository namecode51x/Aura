"""SQLite storage: schema for all phases, light helpers for the current ones.

Database file: %LOCALAPPDATA%\\AURA Desktop\\aura.db
No secrets are ever written to this database (spec §3).
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL NOT NULL,
    role     TEXT NOT NULL,          -- user | aura | system
    text     TEXT NOT NULL,
    channel  TEXT NOT NULL DEFAULT 'text',
    session_id TEXT NOT NULL DEFAULT '',
    scope    TEXT NOT NULL DEFAULT 'conversation',
    source_ref TEXT NOT NULL DEFAULT '',
    expires_at REAL
);

CREATE TABLE IF NOT EXISTS conversation_summaries (
    session_id TEXT NOT NULL,
    local_date TEXT NOT NULL,
    summary    TEXT NOT NULL,
    message_count INTEGER NOT NULL DEFAULT 0,
    updated_at REAL NOT NULL,
    PRIMARY KEY (session_id, local_date)
);

CREATE TABLE IF NOT EXISTS message_embeddings (
    message_id INTEGER PRIMARY KEY,
    vector     TEXT NOT NULL,
    version    INTEGER NOT NULL DEFAULT 1,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS session_memory (
    session_id      TEXT PRIMARY KEY,
    active_topic    TEXT NOT NULL DEFAULT '',
    rolling_summary TEXT NOT NULL DEFAULT '',
    last_message_id INTEGER NOT NULL DEFAULT 0,
    updated_at      REAL NOT NULL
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
    updated_at REAL NOT NULL,
    scope      TEXT NOT NULL DEFAULT 'profile',
    source_ref TEXT NOT NULL DEFAULT '',
    confidence REAL NOT NULL DEFAULT 1.0,
    sensitivity TEXT NOT NULL DEFAULT 'private',
    expires_at REAL,
    version    INTEGER NOT NULL DEFAULT 1
);

CREATE TABLE IF NOT EXISTS user_profile (
    key        TEXT PRIMARY KEY,
    value      TEXT NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS presence_state (
    singleton        INTEGER PRIMARY KEY CHECK (singleton = 1),
    state            TEXT NOT NULL,
    reason           TEXT NOT NULL,
    changed_at       REAL NOT NULL,
    last_activity_at REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS presence_transitions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    from_state TEXT NOT NULL,
    to_state   TEXT NOT NULL,
    reason     TEXT NOT NULL,
    ts         REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_presence_transitions_ts
    ON presence_transitions(ts DESC);

CREATE TABLE IF NOT EXISTS user_aliases (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    alias_key  TEXT NOT NULL,
    alias      TEXT NOT NULL,
    target     TEXT NOT NULL,
    service    TEXT NOT NULL DEFAULT 'any',
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL,
    UNIQUE(service, alias_key)
);

CREATE TABLE IF NOT EXISTS memory_actions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         REAL NOT NULL,
    action     TEXT NOT NULL,
    subject    TEXT NOT NULL,
    summary    TEXT NOT NULL,
    scope      TEXT NOT NULL DEFAULT 'profile',
    source_ref TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS memory_history (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id       INTEGER NOT NULL,
    previous_content TEXT NOT NULL,
    replaced_by     INTEGER,
    source          TEXT NOT NULL DEFAULT '',
    changed_at      REAL NOT NULL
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

CREATE TABLE IF NOT EXISTS reminders (
    id           TEXT PRIMARY KEY,
    task_id      INTEGER UNIQUE,
    kind         TEXT NOT NULL CHECK (kind IN ('task', 'timer')),
    title        TEXT NOT NULL,
    due_utc      TEXT NOT NULL,
    due_display  TEXT NOT NULL DEFAULT '',
    state        TEXT NOT NULL DEFAULT 'pending'
                 CHECK (state IN ('pending', 'done', 'cancelled')),
    notified_at  REAL,
    retry_after  REAL,
    retry_count  INTEGER NOT NULL DEFAULT 0,
    last_error   TEXT,
    created_at   REAL NOT NULL,
    updated_at   REAL NOT NULL,
    FOREIGN KEY(task_id) REFERENCES tasks(id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS idx_reminders_due
    ON reminders(state, notified_at, due_utc);

CREATE TABLE IF NOT EXISTS alarms (
    id              TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    next_fire_utc   TEXT NOT NULL,
    local_time      TEXT NOT NULL,
    days_json       TEXT NOT NULL DEFAULT '[]',
    enabled         INTEGER NOT NULL DEFAULT 1 CHECK (enabled IN (0, 1)),
    tone            TEXT NOT NULL DEFAULT 'local',
    snooze_minutes  INTEGER NOT NULL DEFAULT 5 CHECK (snooze_minutes IN (5, 10, 15)),
    ringing         INTEGER NOT NULL DEFAULT 0 CHECK (ringing IN (0, 1)),
    ring_started_at REAL,
    ring_until      REAL,
    last_state      TEXT NOT NULL DEFAULT 'scheduled',
    last_fired_at   REAL,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_alarms_next
    ON alarms(enabled, ringing, next_fire_utc, ring_until);

CREATE TABLE IF NOT EXISTS hydration_events (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    event_type      TEXT NOT NULL CHECK (
        event_type IN ('intake', 'prompted', 'skipped_recent', 'skipped_idle',
                       'skipped_stale', 'delivery_failed')),
    occurred_at     REAL NOT NULL,
    local_date      TEXT NOT NULL,
    checkpoint      INTEGER,
    UNIQUE(local_date, checkpoint)
);
CREATE INDEX IF NOT EXISTS idx_hydration_events_intake
    ON hydration_events(event_type, local_date, occurred_at);

CREATE TABLE IF NOT EXISTS autonomous_jobs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_id        TEXT NOT NULL,
    routine_name    TEXT NOT NULL DEFAULT '',
    arguments_json  TEXT NOT NULL,
    action_summary  TEXT NOT NULL,
    risk_level      INTEGER NOT NULL,
    priority        INTEGER NOT NULL DEFAULT 0,
    status          TEXT NOT NULL,
    budget_json     TEXT NOT NULL,
    repeat_seconds  INTEGER,
    next_run_at     REAL NOT NULL,
    attempts        INTEGER NOT NULL DEFAULT 0,
    run_count       INTEGER NOT NULL DEFAULT 0,
    created_at      REAL NOT NULL,
    updated_at      REAL NOT NULL,
    started_at      REAL,
    completed_at    REAL,
    last_error      TEXT NOT NULL DEFAULT '',
    result_summary  TEXT NOT NULL DEFAULT ''
);

CREATE INDEX IF NOT EXISTS idx_autonomous_jobs_ready
    ON autonomous_jobs(status, next_run_at, priority DESC, created_at);

CREATE TABLE IF NOT EXISTS autonomous_job_runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id      INTEGER NOT NULL,
    started_at  REAL NOT NULL,
    completed_at REAL,
    status      TEXT NOT NULL,
    error_code  TEXT NOT NULL DEFAULT '',
    FOREIGN KEY(job_id) REFERENCES autonomous_jobs(id)
);

CREATE INDEX IF NOT EXISTS idx_autonomous_job_runs_started
    ON autonomous_job_runs(started_at DESC);

CREATE TABLE IF NOT EXISTS autonomous_work_control (
    singleton   INTEGER PRIMARY KEY CHECK (singleton = 1),
    paused      INTEGER NOT NULL DEFAULT 0,
    changed_at  REAL NOT NULL
);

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
    scope       TEXT NOT NULL DEFAULT 'project',
    source_ref  TEXT NOT NULL DEFAULT '',
    sensitivity TEXT NOT NULL DEFAULT 'private',
    expires_at  REAL,
    version     INTEGER NOT NULL DEFAULT 1,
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
# Tope de texto plano por pagina/tarea en el indice de contenido. Una nota
# de 8000 caracteres cubre paginas reales de sobra y pone techo a la DB.
CONTENT_INDEX_MAX_CHARS = 8000
log = logging.getLogger("aura.db")


class Database:
    def __init__(self, path: Path):
        self._lock = threading.RLock()
        self.session_id = uuid.uuid4().hex
        path.parent.mkdir(parents=True, exist_ok=True)
        self._backup_before_reminder_migration(path)
        self._backup_before_alarm_migration(path)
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

    @staticmethod
    def _backup_before_reminder_migration(path: Path) -> None:
        """Create a consistent sidecar backup before the additive schema change."""
        if not path.is_file():
            return
        source = sqlite3.connect(path)
        target = None
        try:
            exists = source.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='reminders'").fetchone()
            if exists:
                return
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = path.with_name(path.name + f".pre-phase1-{stamp}.bak")
            suffix = 1
            while backup.exists():
                backup = path.with_name(
                    path.name + f".pre-phase1-{stamp}-{suffix}.bak")
                suffix += 1
            target = sqlite3.connect(backup)
            source.backup(target)
            target.commit()
            check = target.execute("PRAGMA quick_check").fetchone()
            if not check or check[0] != "ok":
                backup.unlink(missing_ok=True)
                raise sqlite3.DatabaseError(
                    "No se pudo verificar la copia previa a la migración.")
        finally:
            source.close()
            if target is not None:
                target.close()

    @staticmethod
    def _backup_before_alarm_migration(path: Path) -> None:
        """Keep a verified, consistent copy before adding the alarms table."""
        if not path.is_file():
            return
        source = sqlite3.connect(path)
        target = None
        try:
            exists = source.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='alarms'").fetchone()
            if exists:
                return
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
            backup = path.with_name(path.name + f".pre-phase1b-{stamp}.bak")
            suffix = 1
            while backup.exists():
                backup = path.with_name(
                    path.name + f".pre-phase1b-{stamp}-{suffix}.bak")
                suffix += 1
            target = sqlite3.connect(backup)
            source.backup(target)
            target.commit()
            check = target.execute("PRAGMA quick_check").fetchone()
            if not check or check[0] != "ok":
                backup.unlink(missing_ok=True)
                raise sqlite3.DatabaseError(
                    "No se pudo verificar la copia previa a la migración de alarmas.")
        finally:
            source.close()
            if target is not None:
                target.close()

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
        message_columns = {row[1] for row in self._conn.execute(
            "PRAGMA table_info(messages)")}
        if "session_id" not in message_columns:
            self._conn.execute(
                "ALTER TABLE messages ADD COLUMN session_id TEXT NOT NULL "
                "DEFAULT ''")
        for name, definition in (
                ("scope", "TEXT NOT NULL DEFAULT 'conversation'"),
                ("source_ref", "TEXT NOT NULL DEFAULT ''"),
                ("expires_at", "REAL")):
            if name not in message_columns:
                self._conn.execute(
                    f"ALTER TABLE messages ADD COLUMN {name} {definition}")
        columns = {row[1] for row in self._conn.execute(
            "PRAGMA table_info(preferences)")}
        if "source" not in columns:
            self._conn.execute(
                "ALTER TABLE preferences ADD COLUMN source TEXT NOT NULL "
                "DEFAULT ''")
        for name, definition in (
                ("scope", "TEXT NOT NULL DEFAULT 'profile'"),
                ("source_ref", "TEXT NOT NULL DEFAULT ''"),
                ("confidence", "REAL NOT NULL DEFAULT 1.0"),
                ("sensitivity", "TEXT NOT NULL DEFAULT 'private'"),
                ("expires_at", "REAL"),
                ("version", "INTEGER NOT NULL DEFAULT 1")):
            if name not in columns:
                self._conn.execute(
                    f"ALTER TABLE preferences ADD COLUMN {name} {definition}")
        content_columns = {row[1] for row in self._conn.execute(
            "PRAGMA table_info(content_index)")}
        for name, definition in (
                ("scope", "TEXT NOT NULL DEFAULT 'project'"),
                ("source_ref", "TEXT NOT NULL DEFAULT ''"),
                ("sensitivity", "TEXT NOT NULL DEFAULT 'private'"),
                ("expires_at", "REAL"),
                ("version", "INTEGER NOT NULL DEFAULT 1")):
            if name not in content_columns:
                self._conn.execute(
                    f"ALTER TABLE content_index ADD COLUMN {name} {definition}")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_preferences_scope_expiry "
            "ON preferences(scope, expires_at, active)")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_messages_source "
            "ON messages(source_ref, scope)")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_content_source "
            "ON content_index(source_ref, scope)")
        embedding_columns = {row[1] for row in self._conn.execute(
            "PRAGMA table_info(message_embeddings)")}
        if "version" not in embedding_columns:
            self._conn.execute(
                "ALTER TABLE message_embeddings ADD COLUMN version INTEGER "
                "NOT NULL DEFAULT 1")
        autonomous_columns = {row[1] for row in self._conn.execute(
            "PRAGMA table_info(autonomous_jobs)")}
        if "routine_name" not in autonomous_columns:
            self._conn.execute(
                "ALTER TABLE autonomous_jobs ADD COLUMN routine_name TEXT "
                "NOT NULL DEFAULT ''")
        self._conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_autonomous_jobs_routine "
            "ON autonomous_jobs(routine_name, status, created_at DESC)")
        action_columns = {row[1] for row in self._conn.execute(
            "PRAGMA table_info(memory_actions)")}
        for name, definition in (
                ("scope", "TEXT NOT NULL DEFAULT 'profile'"),
                ("source_ref", "TEXT NOT NULL DEFAULT ''")):
            if name not in action_columns:
                self._conn.execute(
                    f"ALTER TABLE memory_actions ADD COLUMN {name} {definition}")

    # -- chat history --------------------------------------------------------
    def add_message(self, role: str, text: str, channel: str = "text", *,
                    scope: str = "conversation", source_ref: str = "",
                    expires_at: float | None = None) -> None:
        from aura.memory import redact_sensitive_content

        text, redacted = redact_sensitive_content(text)
        if redacted:
            log.warning("credential-like chat content redacted before SQLite")
        ts = time.time()
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO messages "
                "(ts, role, text, channel, session_id, scope, source_ref, "
                "expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (ts, role, text, channel, self.session_id, scope, source_ref,
                 expires_at),
            )
            if self._fts_enabled:
                self._conn.execute(
                    "INSERT INTO messages_fts (rowid, text, role) "
                    "VALUES (?, ?, ?)", (cur.lastrowid, text, role))
            self._append_conversation_summary(ts, role, text)
            self._conn.commit()

    def _append_conversation_summary(self, ts: float, role: str,
                                     text: str) -> None:
        if role not in ("user", "aura"):
            return
        local_date = datetime.fromtimestamp(ts).astimezone().date().isoformat()
        safe_text = re.sub(
            r"(?i)\b(?:tvly-[A-Za-z0-9_-]*|gsk_[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{8,}|"
            r"gh[pousr]_[A-Za-z0-9_]{8,}|Bearer\s+\S+)\b", "***", text or "")
        clean = " ".join(safe_text.split())
        if not clean:
            return
        clip = clean[:240].rstrip()
        if len(clean) > len(clip):
            clip += "…"
        label = "Tú" if role == "user" else "Aura"
        row = self._conn.execute(
            "SELECT summary, message_count FROM conversation_summaries "
            "WHERE session_id=? AND local_date=?",
            (self.session_id, local_date)).fetchone()
        lines = (row["summary"].splitlines() if row else [])
        lines.append(f"- {label}: {clip}")
        # Conserva las primeras 4 líneas de la sesión como ancla temática y
        # recorta del medio cuando crece demasiado, sin olvidar cómo empezó.
        anchor_keep = 4
        while len(lines) > anchor_keep + 1 and len("\n".join(lines)) > 2400:
            lines.pop(anchor_keep)
        while lines and len("\n".join(lines)) > 2400:
            lines.pop(0)
        self._conn.execute(
            "INSERT INTO conversation_summaries "
            "(session_id, local_date, summary, message_count, updated_at) "
            "VALUES (?, ?, ?, ?, ?) ON CONFLICT(session_id, local_date) "
            "DO UPDATE SET summary=excluded.summary, "
            "message_count=excluded.message_count, updated_at=excluded.updated_at",
            (self.session_id, local_date, "\n".join(lines),
             (row["message_count"] if row else 0) + 1, ts))

    def recent_conversation_summaries(self, limit: int = 3) -> list[sqlite3.Row]:
        limit = max(0, min(int(limit), 10))
        if not limit:
            return []
        with self._lock:
            return list(self._conn.execute(
                "SELECT session_id, local_date, summary, message_count, "
                "updated_at FROM conversation_summaries "
                "ORDER BY updated_at DESC LIMIT ?", (limit,)))

    def get_session_memory(self, session_id: str | None = None) -> dict | None:
        """Devuelve la memoria rodante de la sesión pedida o la más reciente."""
        with self._lock:
            if session_id:
                row = self._conn.execute(
                    "SELECT session_id, active_topic, rolling_summary, "
                    "last_message_id, updated_at FROM session_memory "
                    "WHERE session_id=?", (session_id,)).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT session_id, active_topic, rolling_summary, "
                    "last_message_id, updated_at FROM session_memory "
                    "WHERE rolling_summary != '' OR active_topic != '' "
                    "ORDER BY updated_at DESC LIMIT 1").fetchone()
        return dict(row) if row else None

    def upsert_session_memory(self, active_topic: str, rolling_summary: str,
                              last_message_id: int,
                              session_id: str | None = None) -> None:
        sid = session_id or self.session_id
        with self._lock:
            self._conn.execute(
                "INSERT INTO session_memory "
                "(session_id, active_topic, rolling_summary, last_message_id, "
                "updated_at) VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(session_id) DO UPDATE SET "
                "active_topic=excluded.active_topic, "
                "rolling_summary=excluded.rolling_summary, "
                "last_message_id=MAX(session_memory.last_message_id, "
                "excluded.last_message_id), "
                "updated_at=excluded.updated_at",
                (sid, (active_topic or "")[:240],
                 (rolling_summary or "")[:3000], int(last_message_id or 0),
                 time.time()))
            self._conn.commit()

    def messages_since(self, last_id: int, limit: int = 40) -> list[sqlite3.Row]:
        bounded = max(1, min(int(limit), 200))
        with self._lock:
            return list(self._conn.execute(
                "SELECT id, ts, role, text, channel FROM messages "
                "WHERE id > ? AND role IN ('user', 'aura') "
                "ORDER BY id ASC LIMIT ?", (int(last_id), bounded)))

    def latest_message_id(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()
        return int(row[0] if row else 0)

    def recent_messages_for_embedding(self, limit: int = 3000,
                                      exclude_recent: int = 0) \
            -> list[sqlite3.Row]:
        limit = max(0, min(int(limit), 5000))
        if not limit:
            return []
        with self._lock:
            newest = self._conn.execute(
                "SELECT COALESCE(MAX(id), 0) FROM messages").fetchone()[0]
            cutoff = max(0, int(newest) - max(0, int(exclude_recent)))
            rows = self._conn.execute(
                "SELECT id, ts, role, text FROM messages "
                "WHERE role IN ('user', 'aura') AND id <= ? "
                "ORDER BY id DESC LIMIT ?", (cutoff, limit)).fetchall()
        return list(reversed(rows))

    def message_embedding(self, message_id: int,
                          expected_version: int | None = None) -> str | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT vector, version FROM message_embeddings "
                "WHERE message_id=?", (message_id,)).fetchone()
        if row is None:
            return None
        if expected_version is not None and int(row["version"] or 1) != expected_version:
            return None
        return row["vector"]

    def save_message_embedding(self, message_id: int, vector: str,
                               version: int = 1) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO message_embeddings "
                "(message_id, vector, version, updated_at) "
                "VALUES (?, ?, ?, ?) ON CONFLICT(message_id) DO UPDATE SET "
                "vector=excluded.vector, version=excluded.version, "
                "updated_at=excluded.updated_at",
                (message_id, vector, int(version), time.time()))
            self._conn.commit()

    def recent_messages(self, limit: int = 30) -> list[sqlite3.Row]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, role, text, channel FROM messages "
                "ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return list(reversed(rows))

    def message_context(self, message_id: int, before: int = 1,
                        after: int = 1, start_ts: float | None = None,
                        end_ts: float | None = None) -> list[sqlite3.Row]:
        """Adjacent user/Aura turns for one recalled message."""
        before = max(0, min(int(before), 3))
        after = max(0, min(int(after), 3))
        time_filter = ""
        time_params: tuple[float, ...] = ()
        if start_ts is not None:
            time_filter += " AND ts >= ?"
            time_params += (start_ts,)
        if end_ts is not None:
            time_filter += " AND ts < ?"
            time_params += (end_ts,)
        with self._lock:
            previous = self._conn.execute(
                "SELECT id, ts, role, text FROM messages "
                "WHERE id < ? AND role IN ('user', 'aura') "
                + time_filter + " ORDER BY id DESC LIMIT ?",
                (message_id,) + time_params + (before,)
            ).fetchall()
            current = self._conn.execute(
                "SELECT id, ts, role, text FROM messages WHERE id = ? "
                "AND role IN ('user', 'aura')" + time_filter,
                (message_id,) + time_params
            ).fetchall()
            following = self._conn.execute(
                "SELECT id, ts, role, text FROM messages "
                "WHERE id > ? AND role IN ('user', 'aura') "
                + time_filter + " ORDER BY id LIMIT ?",
                (message_id,) + time_params + (after,)
            ).fetchall()
        previous = list(reversed(previous))
        if not current:
            return []
        if current[0]["role"] == "user":
            previous = []
            following = (following[:1] if following
                         and following[0]["role"] == "aura" else [])
        else:
            previous = (previous[-1:] if previous
                        and previous[-1]["role"] == "user" else [])
            following = []
        return previous + list(current) + following

    def messages_in_range(self, start_ts: float, end_ts: float,
                          tokens: list[str] | None = None,
                          limit: int = 30) -> list[sqlite3.Row]:
        """Search local conversation turns within a user's local date range."""
        safe = [token for token in (tokens or [])
                if token.isalnum()][:12]
        limit = max(0, min(int(limit), 200))
        if limit == 0:
            return []
        with self._lock:
            if safe and self._fts_enabled:
                match = " OR ".join(f'"{token}"' for token in safe)
                return list(self._conn.execute(
                    "SELECT m.id, m.ts, m.role, m.text, "
                    "bm25(messages_fts) AS score FROM messages_fts "
                    "JOIN messages m ON m.id = messages_fts.rowid "
                    "WHERE messages_fts MATCH ? "
                    "AND m.role IN ('user', 'aura') "
                    "AND m.ts >= ? AND m.ts < ? "
                    "ORDER BY score, m.id LIMIT ?",
                    (match, start_ts, end_ts, limit)))
            if safe:
                clauses = " OR ".join(
                    "LOWER(text) LIKE ?" for _ in safe)
                return list(self._conn.execute(
                    "SELECT id, ts, role, text, 0.0 AS score FROM messages "
                    "WHERE (" + clauses + ") "
                    "AND role IN ('user', 'aura') "
                    "AND ts >= ? AND ts < ? ORDER BY id DESC LIMIT ?",
                    tuple("%" + token + "%" for token in safe)
                    + (start_ts, end_ts, limit)))
            return list(self._conn.execute(
                "SELECT id, ts, role, text, 0.0 AS score FROM messages "
                "WHERE role IN ('user', 'aura') AND ts >= ? AND ts < ? "
                "ORDER BY id DESC LIMIT ?",
                (start_ts, end_ts, limit)))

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
            self._conn.execute("DELETE FROM conversation_summaries")
            self._conn.execute("DELETE FROM message_embeddings")
            self._conn.execute("DELETE FROM session_memory")
            if self._fts_enabled:
                self._conn.execute("DELETE FROM messages_fts")
            self._conn.commit()
            return total

    def erase_source(self, source_ref: str) -> dict[str, int]:
        """Atomically erase a source and all local derived indexes/caches."""
        source_ref = (source_ref or "").strip()
        if not source_ref:
            raise ValueError("source_ref es obligatorio para borrar una fuente")
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                message_rows = self._conn.execute(
                    "SELECT id FROM messages WHERE source_ref=?", (source_ref,)
                ).fetchall()
                message_ids = [int(row[0]) for row in message_rows]
                for message_id in message_ids:
                    self._conn.execute(
                        "DELETE FROM message_embeddings WHERE message_id=?",
                        (message_id,))
                    if self._fts_enabled:
                        self._conn.execute(
                            "DELETE FROM messages_fts WHERE rowid=?", (message_id,))
                messages = self._conn.execute(
                    "DELETE FROM messages WHERE source_ref=?", (source_ref,)
                ).rowcount
                preferences = self._conn.execute(
                    "DELETE FROM preferences WHERE source_ref=?", (source_ref,)
                ).rowcount
                content = self._conn.execute(
                    "SELECT id FROM content_index WHERE source_ref=?", (source_ref,)
                ).fetchall()
                for row in content:
                    if self._fts_enabled:
                        self._conn.execute(
                            "DELETE FROM content_index_fts WHERE rowid=?", (row[0],))
                content_count = self._conn.execute(
                    "DELETE FROM content_index WHERE source_ref=?", (source_ref,)
                ).rowcount
                self._conn.execute(
                    "DELETE FROM memory_history WHERE source=?", (source_ref,))
                self._conn.commit()
            except sqlite3.Error:
                self._conn.rollback()
                raise
        return {"messages": messages, "preferences": preferences,
                "content_index": content_count}

    # -- indice de contenido de integraciones (notion/ticktick) ---------------
    def content_index_upsert(self, service: str, remote_id: str,
                             title: str = "", url: str = "",
                             content: str = "",
                             last_edited: str = "", *,
                             scope: str = "project", source_ref: str = "",
                             sensitivity: str = "private",
                             expires_at: float | None = None) -> bool:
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
                    "url, content, last_edited, synced_at, scope, source_ref, "
                    "sensitivity, expires_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (service, remote_id, title, url, content, last_edited,
                     now, scope, source_ref[:160], sensitivity, expires_at))
                rowid = cur.lastrowid
            else:
                rowid = self._conn.execute(
                    "SELECT id FROM content_index WHERE service=? AND "
                    "remote_id=?", (service, remote_id)).fetchone()[0]
                self._conn.execute(
                    "UPDATE content_index SET title=?, url=?, content=?, "
                    "last_edited=?, synced_at=?, scope=?, source_ref=?, "
                    "sensitivity=?, expires_at=? WHERE id=?",
                    (title, url, content, last_edited, now, scope,
                     source_ref[:160], sensitivity, expires_at, rowid))
            if self._fts_enabled:
                self._conn.execute(
                    "DELETE FROM content_index_fts WHERE rowid=?", (rowid,))
                self._conn.execute(
                    "INSERT INTO content_index_fts (rowid, title, content) "
                    "VALUES (?, ?, ?)", (rowid, title, content))
            self._conn.commit()
            return True

    def content_index_match(self, service: str, tokens: list[str],
                            limit: int = 8, *, scope: str = "project") -> list[sqlite3.Row]:
        """Paginas/tareas con mas BM25 para los tokens, o [] si FTS5 no existe."""
        safe = [t for t in (tokens or []) if t.isalnum()][:12]
        if not safe or limit <= 0:
            return []
        where = "AND i.service=? AND i.scope=?"
        if self._fts_enabled:
            match = " OR ".join(f'"{t}"' for t in safe)
            sql = ("SELECT i.id, i.service, i.remote_id, i.title, i.url, "
                   "i.content, i.last_edited, i.synced_at, "
                   "bm25(content_index_fts) AS score "
                   "FROM content_index_fts f JOIN content_index i "
                   "ON i.id = f.rowid WHERE content_index_fts MATCH ? "
                   + where + " ORDER BY score LIMIT ?")
            with self._lock:
                return list(self._conn.execute(sql, (match, service, scope, limit)))
        # Sin FTS5: LIKE honesto en el texto plano.
        likes = ["%" + t.lower() + "%" for t in safe]
        clauses = " OR ".join("(LOWER(i.title) LIKE ? OR LOWER(i.content) "
                              "LIKE ?)" for _ in safe)
        sql = ("SELECT i.*, 0.0 AS score FROM content_index i WHERE "
               "(" + clauses + ") AND i.service=? AND i.scope=? "
               "ORDER BY i.title LIMIT ?")
        params: list = []
        for like in likes:
            params.extend([like, like])
        params.append(service)
        params.append(scope)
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

    # -- structured user profile -------------------------------------------
    def profile_values(self) -> dict:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value FROM user_profile").fetchall()
        return {str(row["key"]): json.loads(row["value"])
                for row in rows}

    def profile_update(self, values: dict) -> None:
        now = time.time()
        with self._lock:
            try:
                self._conn.executemany(
                    "INSERT INTO user_profile (key, value, updated_at) "
                    "VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                    "value=excluded.value, updated_at=excluded.updated_at",
                    [(key, json.dumps(value, ensure_ascii=False), now)
                     for key, value in values.items()])
                self._conn.commit()
            except sqlite3.Error:
                self._conn.rollback()
                raise

    def profile_replace(self, values: dict) -> None:
        now = time.time()
        with self._lock:
            try:
                self._conn.execute("DELETE FROM user_profile")
                self._conn.executemany(
                    "INSERT INTO user_profile (key, value, updated_at) "
                    "VALUES (?, ?, ?)",
                    [(key, json.dumps(value, ensure_ascii=False), now)
                     for key, value in values.items()])
                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

    # -- persistent presence state -------------------------------------------
    def presence_state(self, *, now: float | None = None) -> dict:
        timestamp = time.time() if now is None else float(now)
        with self._lock:
            row = self._conn.execute(
                "SELECT state, reason, changed_at, last_activity_at "
                "FROM presence_state WHERE singleton = 1").fetchone()
            if row is None:
                try:
                    self._conn.execute(
                        "INSERT INTO presence_state "
                        "(singleton, state, reason, changed_at, "
                        "last_activity_at) VALUES (1, ?, ?, ?, ?)",
                        ("ATENTA", "startup", timestamp, timestamp))
                    self._conn.commit()
                except sqlite3.Error:
                    self._conn.rollback()
                    raise
                return {
                    "state": "ATENTA", "reason": "startup",
                    "changed_at": timestamp,
                    "last_activity_at": timestamp,
                }
            return dict(row)

    def presence_transition(self, state: str, reason: str, now: float,
                            *, activity: bool = False) -> dict:
        allowed_states = {
            "ACTIVA", "ATENTA", "DESCANSO", "AUSENTE-TRABAJANDO",
        }
        allowed_reasons = {
            "startup", "chat_input", "hotkey", "wake_word", "tray",
            "inactivity_attentive", "inactivity_rest", "command_rest",
            "command_shush", "command_away", "command_return",
            "declined_offer",
        }
        if state not in allowed_states or reason not in allowed_reasons:
            raise ValueError("Estado o razón de presencia no reconocidos.")
        timestamp = float(now)
        with self._lock:
            try:
                self._conn.execute("BEGIN IMMEDIATE")
                row = self._conn.execute(
                    "SELECT state, reason, changed_at, last_activity_at "
                    "FROM presence_state WHERE singleton = 1").fetchone()
                if row is None:
                    previous = "ATENTA"
                    changed_at = timestamp
                    last_activity_at = timestamp
                    old_reason = "startup"
                    self._conn.execute(
                        "INSERT INTO presence_state "
                        "(singleton, state, reason, changed_at, "
                        "last_activity_at) VALUES (1, ?, ?, ?, ?)",
                        (previous, old_reason, timestamp, timestamp))
                else:
                    previous = str(row["state"])
                    changed_at = float(row["changed_at"])
                    last_activity_at = float(row["last_activity_at"])
                    old_reason = str(row["reason"])
                changed = previous != state
                if changed:
                    changed_at = timestamp
                    old_reason = reason
                    self._conn.execute(
                        "INSERT INTO presence_transitions "
                        "(from_state, to_state, reason, ts) "
                        "VALUES (?, ?, ?, ?)",
                        (previous, state, reason, timestamp))
                    self._conn.execute(
                        "INSERT INTO audit_log (ts, event, detail) "
                        "VALUES (?, ?, ?)",
                        (timestamp, "presence_transition", json.dumps({
                            "from": previous, "to": state,
                            "reason": reason,
                        }, ensure_ascii=False, sort_keys=True)))
                if activity:
                    last_activity_at = timestamp
                self._conn.execute(
                    "UPDATE presence_state SET state = ?, reason = ?, "
                    "changed_at = ?, last_activity_at = ? "
                    "WHERE singleton = 1",
                    (state, old_reason, changed_at, last_activity_at))
                self._conn.commit()
            except sqlite3.Error:
                self._conn.rollback()
                raise
        return {
            "state": state, "reason": old_reason,
            "changed_at": changed_at,
            "last_activity_at": last_activity_at,
        }

    def presence_history(self, limit: int = 100) -> list[dict]:
        bounded = max(1, min(1000, int(limit)))
        with self._lock:
            rows = self._conn.execute(
                "SELECT from_state, to_state, reason, ts "
                "FROM presence_transitions ORDER BY id DESC LIMIT ?",
                (bounded,)).fetchall()
        return [dict(row) for row in rows]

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

    def execute_count(self, sql: str, params: tuple = ()) -> int:
        """Run a statement and return its affected-row count."""
        with self._lock:
            cur = self._conn.execute(sql, params)
            self._conn.commit()
            return cur.rowcount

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
