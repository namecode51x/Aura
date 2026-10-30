"""Transparent SQLite-backed memory (spec §6).

Categories: preference, project, task_rule, summary, decision, followup.
Approved facts vs inferred facts are distinguished; items can be edited,
deactivated, and deleted; nothing is stored verbatim for every message
(summaries are added by future LLM phases). Never keys/tokens.
"""

from __future__ import annotations

import time
import re
import unicodedata
from dataclasses import dataclass
from typing import Optional

from aura.db import MAX_INFERRED_ITEMS

BUILTIN_TASK_RULE = (
    "Cuando el usuario pida crear, organizar, programar, actualizar o "
    "completar una tarea, actualizar TickTick y Notion cuando ambas "
    "integraciones esten disponibles, sin esperar a que pida la segunda."
)

KINDS = ("preference", "project", "task_rule", "summary", "decision",
         "followup")
MAX_MEMORY_CHARS = 500
_STOP_WORDS = {
    "a", "al", "algo", "algun", "alguna", "algunos", "algunas", "como",
    "con", "cual", "cuando", "de", "del", "desde", "donde", "el", "ella",
    "en", "entre", "era", "es", "esa", "ese", "eso", "esta", "este", "esto",
    "fue", "ha", "hay", "la", "las", "le", "lo", "los", "mas", "me", "mi",
    "mis", "muy", "no", "o", "para", "pero", "por", "porque", "que", "se",
    "si", "sin", "su", "sus", "te", "tu", "tus", "un", "una", "unas",
    "uno", "unos", "y", "yo", "the", "to", "of", "in", "on", "is", "it",
    "my", "me", "and", "or", "for", "with", "about",
}
_SECRET_VALUE_RE = re.compile(
    r"(?i)\b(?:gsk_[A-Za-z0-9_-]{8,}|sk-[A-Za-z0-9_-]{8,}|"
    r"gh[pousr]_[A-Za-z0-9_]{8,}|Bearer\s+\S+)\b"
)
_SECRET_LABEL_RE = re.compile(
    r"(?i)\b(?:contrase(?:n|ñ)a|password|token|api[\s_-]*key|"
    r"clave\s+de\s+(?:groq|openrouter|openai|elevenlabs)|"
    r"(?:mi\s+)?clave\s+(?:es|:))\b"
)
_SAVE_RE = re.compile(
    r"^\s*(?:guarda(?:me)?|anota(?:me)?|recuerda)\s+"
    r"(?:que\s+)?(?P<content>.+?)\s+en\s+(?:(?:tu|mi)\s+)?memoria"
    r"(?:\s+bro)?\s*[.!?]*\s*$"
)
_COMPOUND_SAVE_RE = re.compile(
    r"^\s*(?P<action>.+?)\s+y\s+"
    r"(?:guarda(?:lo|la|eso)?|anota(?:lo|la|eso)?|recuerda(?:lo|la|eso)?)"
    r"\s+(?:en\s+(?:(?:tu|mi)\s+)?)?memoria(?:\s+bro)?\s*[.!?]*\s*$"
)
_LIST_RE = re.compile(
    r"^\s*(?:que\s+recuerdas(?:\s+de\s+mi)?|que\s+tienes\s+"
    r"(?:en\s+)?(?:tu\s+)?memoria|que\s+hay\s+en\s+(?:tu\s+)?memoria|"
    r"muestrame\s+(?:mi\s+)?memoria|lista\s+(?:mi\s+)?memoria|"
    r"what\s+do\s+you\s+remember(?:\s+about\s+me)?)\s*[.!?]*\s*$"
)
_ACTIVITY_RE = re.compile(
    r"^\s*(?:que\s+hiciste(?:\s+recientemente|\s+hoy)?|"
    r"que\s+cambios\s+hiciste(?:\s+hoy)?|"
    r"que\s+acciones\s+hiciste(?:\s+hoy)?)\s*[.!?]*\s*$"
)
_SEARCH_RE = re.compile(
    r"^\s*(?:que\s+)?(?:recuerdas|tienes\s+guardado)\s+"
    r"(?:de|sobre)\s+(?P<content>.+?)\s*[.!?]*\s*$|"
    r"^\s*(?:que\s+)?hiciste\s+(?:con|sobre)\s+"
    r"(?P<action_query>.+?)\s*[.!?]*\s*$"
)
_FORGET_RE = re.compile(
    r"^\s*(?:olvida|borra|elimina)\s+(?:que\s+)?(?P<content>.+?)\s+"
    r"(?:de|en)\s+(?:(?:tu|mi)\s+)?memoria(?:\s+bro)?\s*[.!?]*\s*$"
)
# Buscar en lo que YA hablamos (memoria episodica, no solo hechos).
_CONVERSATION_SEARCH_RE = re.compile(
    r"^\s*(?:que\s+)?(?:hablamos|hemos\s+hablado)\s+(?:de|sobre)\s+"
    r"(?P<content>.+?)\s*[.!?]*\s*$|"
    r"^\s*(?:te\s+)?(?:acuerdas|recuerdas)\s+(?:cuando\s+)?"
    r"(?:lo\s+que\s+)?(?:hablamos|te\s+(?:dije|comente))\s+(?:de|sobre)\s+"
    r"(?P<asked>.+?)\s*[.!?]*\s*$|"
    r"^\s*busca\s+en\s+(?:nuestras?\s+)?"
    r"(?:conversaciones|chats?|historial)\s+(?:(?:sobre|de)\s+)?"
    r"(?P<in_history>.+?)\s*[.!?]*\s*$"
)
# Borrado de memoria: el historial de charla y la memoria completa se
# separan a proposito (uno es evidencia, el otro son hechos aprendidos).
_WIPE_CHAT_RE = re.compile(
    r"^\s*(?:borra(?:me)?|elimina(?:me)?|limpia(?:me)?)\s+"
    r"(?:el\s+|mi\s+|tus\s+|nuestras\s+|todas\s+(?:nuestras\s+)?)?"
    r"(?:historial(?:\s+de\s+(?:conversaciones|chats?))?|"
    r"conversaciones|chats?)\s*[.!?]*\s*$"
)
_WIPE_ALL_RE = re.compile(
    r"^\s*(?:borra(?:me)?|elimina(?:me)?|olvida(?:te)?)\s+"
    r"(?:toda\s+(?:tu|mi)\s+memoria|todo\s+lo\s+que\s+(?:recuerdas|sabes)"
    r"(?:\s+de\s+mi)?|todo)\s*[.!?]*\s*$"
)
# Ademas de la primera persona (lo que escribe el usuario) se reconocen
# las formas en tercera persona que produce la extraccion automatica
# ("Prefiere...", "Trabaja en...").
_PREFERENCE_RE = re.compile(
    r"\b(?:prefiero|prefiere|me\s+gusta|le\s+gusta|no\s+le\s+gusta|"
    r"odia|evita|no\s+me\s+gusta|llamame|mi\s+nombre\s+es|"
    r"se\s+llama|su\s+nombre\s+es|quiero\s+que\s+me\s+llames)\b"
)
_PROJECT_RE = re.compile(
    r"\b(?:mi\s+proyecto|su\s+proyecto|estoy\s+trabajando\s+en|"
    r"trabaja\s+en|proyecto\s+actual)\b"
)
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")


@dataclass(frozen=True)
class MemoryCommand:
    action: str
    content: str = ""
    remaining_text: str = ""


def _normalized_with_offsets(text: str) -> tuple[str, list[int]]:
    normalized: list[str] = []
    offsets: list[int] = []
    for index, char in enumerate(text):
        for part in unicodedata.normalize("NFKD", char).casefold():
            if not unicodedata.combining(part):
                normalized.append(part)
                offsets.append(index)
    return "".join(normalized), offsets


def _original_capture(text: str, offsets: list[int],
                      start: int, end: int) -> str:
    if start >= end or start >= len(offsets) or end > len(offsets):
        return ""
    return text[offsets[start]:offsets[end - 1] + 1].strip()


def parse_memory_command(text: str) -> MemoryCommand | None:
    """Parse only explicit save/recall/forget requests; no inference or LLM."""
    raw = (text or "").strip()
    if not raw:
        return None
    normalized, offsets = _normalized_with_offsets(raw)

    for pattern, action in ((_SAVE_RE, "save"), (_FORGET_RE, "forget")):
        match = pattern.fullmatch(normalized)
        if match:
            content = _original_capture(
                raw, offsets, *match.span("content")
            )
            return MemoryCommand(action, content)

    match = _COMPOUND_SAVE_RE.fullmatch(normalized)
    if match:
        action_text = _original_capture(raw, offsets, *match.span("action"))
        if action_text:
            return MemoryCommand("save_then_act", action_text, action_text)

    wipe_chat = _WIPE_CHAT_RE.fullmatch(normalized)
    if wipe_chat:
        return MemoryCommand("wipe", "chat")
    if _WIPE_ALL_RE.fullmatch(normalized):
        return MemoryCommand("wipe", "all")

    match = _CONVERSATION_SEARCH_RE.fullmatch(normalized)
    if match:
        group = next((name for name in ("content", "asked", "in_history")
                      if match.group(name) is not None), "")
        query = _original_capture(raw, offsets, *match.span(group))
        if query:
            return MemoryCommand("search_conversations", query)

    if _LIST_RE.fullmatch(normalized):
        return MemoryCommand("list")
    if _ACTIVITY_RE.fullmatch(normalized):
        return MemoryCommand(
            "activity", "today" if re.search(r"\bhoy\b", normalized) else "")
    match = _SEARCH_RE.fullmatch(normalized)
    if match:
        group = "content" if match.group("content") is not None else "action_query"
        query = _original_capture(raw, offsets, *match.span(group))
        if query:
            return MemoryCommand("search", query)
    return None


def is_sensitive_content(content: str) -> bool:
    """Conservatively reject obvious credential values from persistent memory."""
    return bool(_SECRET_VALUE_RE.search(content or "")
                or _SECRET_LABEL_RE.search(content or ""))


def _tokens(text: str) -> set[str]:
    normalized, _ = _normalized_with_offsets(text)
    return {word for word in _TOKEN_RE.findall(normalized)
            if word not in _STOP_WORDS}


def infer_kind(content: str) -> str:
    normalized, _ = _normalized_with_offsets(content)
    if _PREFERENCE_RE.search(normalized):
        return "preference"
    if _PROJECT_RE.search(normalized):
        return "project"
    return "summary"


@dataclass
class MemoryItem:
    id: int
    kind: str
    content: str
    approved: bool
    active: bool
    created_at: float
    updated_at: float
    source: str = ""


@dataclass
class MemoryAction:
    id: int
    ts: float
    action: str
    subject: str
    summary: str


class MemoryStore:
    def __init__(self, db) -> None:
        self.db = db

    # -- builtin seeds ---------------------------------------------------------
    def seed_builtin_rules(self) -> None:
        row = self.db.query_one(
            "SELECT id FROM preferences WHERE kind='task_rule' AND "
            "content=?", (BUILTIN_TASK_RULE,))
        if row is None:
            now = time.time()
            self.db.execute(
                "INSERT INTO preferences (kind, content, status, active, "
                "created_at, updated_at) VALUES ('task_rule', ?, 'approved', "
                "1, ?, ?)", (BUILTIN_TASK_RULE, now, now))

    # -- CRUD ------------------------------------------------------------------
    def add(self, kind: str, content: str, approved: bool = True,
            source: str = "") -> int:
        if kind not in KINDS:
            raise ValueError(f"kind invalido: {kind}")
        content = self._validate_content(content)
        now = time.time()
        return self.db.execute(
            "INSERT INTO preferences (kind, content, status, active, "
            "created_at, updated_at, source) VALUES (?, ?, ?, 1, ?, ?, ?)",
            (kind, content, "approved" if approved else "inferred", now, now,
             (source or "").strip()[:80]))

    # -- memoria semantica automatica ---------------------------------------
    def add_inferred_facts(self, facts: list[str],
                           source: str = "charla") -> int:
        """Guarda hechos aprendidos de la charla, sin duplicar ni crecer sin tope."""
        saved = 0
        existing = [self._normalized_content(item.content)
                    for item in self.items(active_only=True)]
        for fact in facts or []:
            try:
                content = self._validate_content(fact)
            except ValueError:
                continue
            normalized = self._normalized_content(content)
            if any(self._same_fact(normalized, other) for other in existing):
                continue
            self.add(infer_kind(content), content, approved=False,
                     source=source)
            existing.append(normalized)
            saved += 1
        if saved:
            self._trim_inferred()
        return saved

    @staticmethod
    def _same_fact(left: str, right: str) -> bool:
        if not left or not right:
            return False
        if left == right:
            return True

        def tokens(text: str) -> set[str]:
            return {word.strip(".,;:!?¡¿\"'()[]") for word in text.split()
                    if word.strip(".,;:!?¡¿\"'()[]")}

        left_tokens, right_tokens = tokens(left), tokens(right)
        if not left_tokens or not right_tokens:
            return False
        overlap = (len(left_tokens & right_tokens)
                   / len(left_tokens | right_tokens))
        return overlap >= 0.70

    def _trim_inferred(self) -> None:
        rows = self.db.query(
            "SELECT id FROM preferences WHERE status='inferred' "
            "ORDER BY updated_at DESC")
        for row in rows[MAX_INFERRED_ITEMS:]:
            self.db.execute("DELETE FROM preferences WHERE id=?", (row["id"],))

    def wipe(self) -> int:
        """Borra TODO lo aprendido (hechos aprobados e inferidos + acciones)."""
        rows = self.db.query(
            "SELECT COUNT(*) AS n FROM preferences WHERE kind!='task_rule'")
        total = rows[0]["n"] if rows else 0
        self.db.execute("DELETE FROM preferences")
        self.db.execute("DELETE FROM memory_actions")
        self.seed_builtin_rules()
        return total

    def remember(self, content: str) -> tuple[int, bool]:
        """Persist an explicitly approved memory; return (item id, created)."""
        content = self._validate_content(content)
        norm = self._normalized_content(content)
        for item in self.items(active_only=True):
            if self._normalized_content(item.content) == norm:
                return item.id, False
        return self.add(infer_kind(content), content, approved=True), True

    def relevant_items(self, query: str, limit: int = 4,
                       include_inferred: bool = False) -> list[MemoryItem]:
        """Return global preferences plus lexical matches for this request."""
        if limit <= 0:
            return []
        all_approved = [
            item for item in self.items(active_only=True)
            if item.approved or include_inferred
        ]
        global_items = [
            item for item in all_approved
            if item.kind in ("preference", "task_rule")
        ]
        query_tokens = _tokens(query)
        scored: list[tuple[int, float, MemoryItem]] = []
        if query_tokens:
            for item in all_approved:
                if item.kind in ("preference", "task_rule"):
                    continue
                item_tokens = _tokens(item.content)
                overlap = query_tokens & item_tokens
                if overlap:
                    scored.append((len(overlap), len(overlap) / len(query_tokens),
                                   item))
        scored.sort(key=lambda row: (row[0], row[1], row[2].updated_at),
                    reverse=True)

        selected: list[MemoryItem] = []
        seen: set[int] = set()
        for item in global_items:
            if len(selected) >= min(2, limit):
                break
            selected.append(item)
            seen.add(item.id)
        for _count, _ratio, item in scored:
            if len(selected) >= limit:
                break
            if item.id not in seen:
                selected.append(item)
                seen.add(item.id)
        return selected

    def search_items(self, query: str, limit: int = 10) -> list[MemoryItem]:
        """Find only approved saved facts that overlap a direct memory query."""
        query_tokens = _tokens(query)
        if not query_tokens or limit <= 0:
            return []
        matches: list[tuple[int, float, MemoryItem]] = []
        for item in self.items(active_only=True):
            if not item.approved:
                continue
            overlap = query_tokens & _tokens(item.content)
            if overlap:
                matches.append((len(overlap), item.updated_at, item))
        matches.sort(key=lambda item: (item[0], item[1]), reverse=True)
        return [item for _score, _updated_at, item in matches[:limit]]

    def forget_matching(self, query: str) -> int:
        """Delete explicitly requested active memories containing the query."""
        query_tokens = _tokens(query)
        normalized_query = self._normalized_content(query)
        if not normalized_query:
            return 0
        matches = []
        for item in self.items(active_only=True):
            item_normalized = self._normalized_content(item.content)
            if (normalized_query in item_normalized
                    or (query_tokens and query_tokens <= _tokens(item.content))):
                matches.append(item.id)
        for item_id in matches:
            self.delete(item_id)
        action_rows = self.db.query(
            "SELECT id, subject, summary FROM memory_actions"
        )
        action_ids = [
            row["id"] for row in action_rows
            if (normalized_query in self._normalized_content(row["subject"])
                or normalized_query in self._normalized_content(row["summary"])
                or (query_tokens and query_tokens <=
                    _tokens(row["subject"] + " " + row["summary"])))
        ]
        for action_id in action_ids:
            self.db.execute("DELETE FROM memory_actions WHERE id=?", (action_id,))
        return len(matches) + len(action_ids)

    def record_action(self, action: str, subject: str, summary: str, *,
                      verified: bool = False) -> int:
        """Record a verified local change, without retaining chat transcripts."""
        if verified is not True:
            raise ValueError("Solo se pueden registrar cambios verificados.")
        if not re.fullmatch(r"[a-z][a-z0-9_]{1,63}", action or ""):
            raise ValueError("El tipo de acción no es válido.")
        subject = self._validate_content(subject)
        summary = self._validate_content(summary)
        action_id = self.db.execute(
            "INSERT INTO memory_actions (ts, action, subject, summary) "
            "VALUES (?, ?, ?, ?)",
            (time.time(), action, subject, summary),
        )
        self.db.execute(
            "DELETE FROM memory_actions WHERE id IN ("
            "SELECT id FROM memory_actions ORDER BY id DESC "
            "LIMIT -1 OFFSET 1000)"
        )
        return action_id

    def recent_actions(self, limit: int = 20,
                       since: float | None = None) -> list[MemoryAction]:
        limit = max(0, min(int(limit), 100))
        if since is None:
            rows = self.db.query(
                "SELECT id, ts, action, subject, summary FROM memory_actions "
                "ORDER BY id DESC LIMIT ?", (limit,))
        else:
            rows = self.db.query(
                "SELECT id, ts, action, subject, summary FROM memory_actions "
                "WHERE ts >= ? ORDER BY id DESC LIMIT ?", (since, limit))
        return [MemoryAction(
            row["id"], row["ts"], row["action"], row["subject"], row["summary"]
        ) for row in rows]

    def relevant_actions(self, query: str, limit: int = 2) -> list[MemoryAction]:
        """Fetch only verified changes whose subjects overlap the current ask."""
        if limit <= 0:
            return []
        query_tokens = _tokens(query)
        if not query_tokens:
            return []
        rows = self.db.query(
            "SELECT id, ts, action, subject, summary FROM memory_actions "
            "ORDER BY id DESC LIMIT 1000"
        )
        candidates: list[tuple[int, float, MemoryAction]] = []
        for row in rows:
            item = MemoryAction(
                row["id"], row["ts"], row["action"],
                row["subject"], row["summary"]
            )
            overlap = query_tokens & _tokens(item.subject + " " + item.summary)
            if overlap:
                candidates.append((len(overlap), item.ts, item))
        candidates.sort(key=lambda candidate: (
            candidate[0], candidate[1]), reverse=True)
        return [item for _score, _ts, item in candidates[:limit]]

    def items(self, kind: Optional[str] = None,
              active_only: bool = True) -> list[MemoryItem]:
        sql = "SELECT * FROM preferences"
        params: list = []
        clauses = []
        if kind:
            clauses.append("kind=?")
            params.append(kind)
        if active_only:
            clauses.append("active=1")
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY updated_at DESC"
        return [MemoryItem(r["id"], r["kind"], r["content"],
                           r["status"] == "approved", bool(r["active"]),
                           r["created_at"], r["updated_at"],
                           r["source"] if "source" in r.keys() else "")
                for r in self.db.query(sql, tuple(params))]

    @staticmethod
    def _normalized_content(content: str) -> str:
        normalized, _ = _normalized_with_offsets(content)
        return " ".join(normalized.split())

    @staticmethod
    def _validate_content(content: str) -> str:
        if not isinstance(content, str):
            raise ValueError("El recuerdo debe ser texto.")
        content = content.strip()
        if not content:
            raise ValueError("Dime qué quieres que recuerde.")
        if len(content) > MAX_MEMORY_CHARS:
            raise ValueError(
                f"El recuerdo es muy largo; el límite es {MAX_MEMORY_CHARS} caracteres."
            )
        if any(unicodedata.category(char) == "Cc" for char in content):
            raise ValueError("El recuerdo contiene caracteres no permitidos.")
        if is_sensitive_content(content):
            raise ValueError("No guardo contraseñas, claves ni tokens en memoria.")
        return content

    def edit(self, item_id: int, content: str) -> bool:
        cur = self.db.query_one("SELECT id FROM preferences WHERE id=?", (item_id,))
        if cur is None:
            return False
        self.db.execute("UPDATE preferences SET content=?, updated_at=? "
                        "WHERE id=?", (content, time.time(), item_id))
        return True

    def approve(self, item_id: int, approved: bool) -> bool:
        if self.db.query_one("SELECT id FROM preferences WHERE id=?", (item_id,)) is None:
            return False
        self.db.execute("UPDATE preferences SET status=?, updated_at=? "
                        "WHERE id=?",
                        ("approved" if approved else "inferred",
                         time.time(), item_id))
        return True

    def delete(self, item_id: int) -> bool:
        if self.db.query_one("SELECT id FROM preferences WHERE id=?", (item_id,)) is None:
            return False
        self.db.execute("DELETE FROM preferences WHERE id=?", (item_id,))
        return True
