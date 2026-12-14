"""Local SQLite task store for the fast-path task intents (phase 2).

Honesty rules baked in here (spec §7, §8, §16):
    - Mutations return the resulting row so the app can verify before
      claiming success.
    - Ambiguous matches return the candidate list instead of guessing.
    - Similar-title checks guard against silent duplicates when creating.
Sync to TickTick/Notion arrives in later phases on top of this store.
"""

from __future__ import annotations

import difflib
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timezone as dt_timezone
from typing import Optional


@dataclass
class Task:
    id: int
    title: str
    description: str
    project: str
    due_utc: Optional[str]
    has_time: bool
    due_display: Optional[str]
    status: str
    created_at: float
    updated_at: float
    completed_at: Optional[float]
    priority: int = 0

    @classmethod
    def from_row(cls, row) -> "Task":
        return cls(
            id=row["id"], title=row["title"], description=row["description"],
            project=row["project"], due_utc=row["due_utc"],
            has_time=bool(row["has_time"]),
            due_display=row["due_display"] or None,
            status=row["status"], created_at=row["created_at"],
            updated_at=row["updated_at"],
            completed_at=row["completed_at"] or None,
            priority=int(row["priority"] or 0),
        )


class AmbiguousMatch(Exception):
    """Multiple pending tasks matched."""

    def __init__(self, tasks: list[Task]) -> None:
        super().__init__("ambiguous")
        self.tasks = list(tasks)


def norm(text: str) -> str:
    """Lowercase + accent-free + single spaced compacting (match-only)."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.lower().split())


class TaskStore:
    def __init__(self, db) -> None:
        self.db = db

    # -- read -----------------------------------------------------------------
    def list_pending(self) -> list[Task]:
        rows = self.db.query(
            "SELECT * FROM tasks WHERE status='pending' "
            "ORDER BY (due_utc IS NULL), due_utc, created_at")
        return [Task.from_row(r) for r in rows]

    def _candidates(self, query_norm: str,
                    pending: list["Task"] | None = None) -> list["Task"]:
        """Substring first, then difflib similarity; used for ambiguity."""
        pend = self.list_pending() if pending is None else list(pending)
        found: dict[int, Task] = {}
        for task in pend:
            title_norm = norm(task.title)
            if query_norm and (query_norm in title_norm
                               or title_norm in query_norm):
                found[task.id] = task
        if not query_norm:
            return list(found.values())
        for task in pend:
            if task.id in found:
                continue
            ratio = difflib.SequenceMatcher(None, query_norm,
                                            norm(task.title)).ratio()
            if ratio >= 0.72:
                found[task.id] = task
        return list(found.values())

    # -- write ----------------------------------------------------------------
    def similar(self, title_norm: str) -> Optional[Task]:
        """Near-duplicate guard: really similar pending task already exists."""
        best, best_ratio = None, 0.0
        for task in self.list_pending():
            ratio = difflib.SequenceMatcher(None, title_norm, norm(task.title)).ratio()
            if ratio > best_ratio:
                best, best_ratio = task, ratio
        if best and best_ratio >= 0.72:
            return best
        for task in self.list_pending():
            if title_norm and norm(task.title) == title_norm:
                return task
        return None

    def unique_match(self, query: str,
                     candidates: list["Task"] | None = None) -> Task:
        """Exactly one pending task must match, else None/AmbiguousMatch."""
        subs = self._candidates(norm(query), candidates)
        if not subs:
            return None
        if len(subs) == 1 or len({t.id for t in subs}) == 1:
            return subs[0]
        raise AmbiguousMatch(subs[:4])

    def create_raw(self, title: str, description: str = "",
                   project: str = "", due_utc: Optional[str] = None,
                   has_time: bool = False, due_display: str = "",
                   priority: int = 0) -> Task:
        now = time.time()
        task_id = self.db.execute(
            "INSERT INTO tasks (title, description, project, due_utc, has_time, "
            "priority, status, created_at, updated_at, completed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, NULL)",
            (title, description, project, due_utc, int(has_time),
             priority, now, now))
        row = self.db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        return Task.from_row(row)

    def complete(self, task_id: int) -> Task:
        self.db.execute(
            "UPDATE tasks SET status='completed', completed_at=?, updated_at=? "
            "WHERE id=?", (time.time(), time.time(), task_id))
        row = self.db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        task = Task.from_row(row)
        assert task.status == "completed"      # verify-then-report
        return task

    def delete(self, task_id: int) -> bool:
        self.db.execute("DELETE FROM reminders WHERE task_id=?", (task_id,))
        self.db.execute("DELETE FROM tasks WHERE id=?", (task_id,))
        self.db.execute(
            "DELETE FROM task_mapping WHERE local_task_id=?", (task_id,))
        return self.db.query_one(
            "SELECT id FROM tasks WHERE id=?", (task_id,)) is None

    def reschedule(self, task_id: int, due_utc: Optional[str],
                   has_time: bool, due_display: str) -> Task:
        self.db.execute(
            "UPDATE tasks SET due_utc=?, has_time=?, due_display=?, updated_at=? "
            "WHERE id=? AND status='pending'",
            (due_utc, int(has_time), due_display, time.time(), task_id))
        row = self.db.query_one("SELECT * FROM tasks WHERE id=?", (task_id,))
        task = Task.from_row(row)
        assert task.due_utc == due_utc           # verify-then-report
        return task

    def clean_display(self) -> None:
        self.db.execute("DELETE FROM tasks WHERE status='completed'")
