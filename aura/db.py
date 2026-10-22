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

CREATE INDEX IF NOT EXISTS idx_messages_ts ON messages(ts);
CREATE INDEX IF NOT EXISTS idx_preferences_kind ON preferences(kind);
"""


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
            self._conn.commit()

    # -- chat history --------------------------------------------------------
    def add_message(self, role: str, text: str, channel: str = "text") -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO messages (ts, role, text, channel) VALUES (?, ?, ?, ?)",
                (time.time(), role, text, channel),
            )
            self._conn.commit()

    def recent_messages(self, limit: int = 30) -> list[sqlite3.Row]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT ts, role, text, channel FROM messages "
                "ORDER BY id DESC LIMIT ?", (limit,)
            ).fetchall()
        return list(reversed(rows))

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
