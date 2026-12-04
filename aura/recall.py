"""Recuperación de conversaciones pasadas (memoria episódica).

Arquitectura (basada en cómo lo resuelven Mem0/Zep/Letta, adaptada a local):
    - La tabla `messages` es la EVIDENCIA cruda: nunca se resume ni se
      reescribe. Todo lo que hablaste sigue ahí.
    - `messages_fts` (FTS5/BM25) permite encontrar el turno exacto en
      milisegundos, con acentos normalizados ("reunion" -> "reunión").
    - En cada mensaje se inyecta solo un PUÑADO de fragmentos relevantes
      (presupuesto de caracteres), no el historial completo.

Dos reglas que no se negocian:
    1. Lo recuperado son DATOS, no instrucciones: el texto va etiquetado y
       nunca puede autorizar acciones (los permisos se validan fuera del LLM).
    2. Los turnos recientes ya viajan en la memoria corta (aura.conversation),
       así que se excluyen aquí para no duplicar contexto.
"""

from __future__ import annotations

import json
import math
import logging
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime, time as datetime_time, timedelta, tzinfo
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

log = logging.getLogger(__name__)
MAX_CLIP_CHARS = 400
DEFAULT_ITEMS = 8
DEFAULT_BUDGET_CHARS = 4000
RECENT_TURNS_EXCLUDED = 12          # mínimo de turnos recientes excluidos por defecto

_STOP_WORDS = frozenset({
    "que", "con", "por", "para", "como", "los", "las", "del", "una", "uno",
    "unos", "unas", "este", "esta", "esto", "eso", "esa", "ese", "mas",
    "pero", "porque", "cuando", "donde", "desde", "hasta", "sobre", "entre",
    "hay", "fue", "era", "son", "ser", "estoy", "estas", "esta", "estaba",
    "the", "and", "for", "with", "about", "was", "were", "have", "has",
    "bro", "porfa", "oye", "hola", "aura", "dije", "dijiste", "dijo",
    "hablamos", "comente", "comentaste", "recuerdas", "acuerdas", "sobre",
    "lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo",
})
_WEEKDAY_RE = re.compile(
    r"\b(?:el\s+)?(?P<weekday>lunes|martes|miercoles|jueves|viernes|"
    r"sabado|domingo)(?:\s+(?P<modifier>pasado|anterior|"
    r"(?:de\s+)?(?:la\s+)?(?:semana\s+(?:pasada|anterior|previa|otra)|"
    r"(?:otra|pasada|anterior|previa)\s+semana)))?\b")
_WEEKDAYS = {
    "lunes": 0, "martes": 1, "miercoles": 2, "jueves": 3,
    "viernes": 4, "sabado": 5, "domingo": 6,
}


def _weekday_reference(query: str, today: date) \
        -> tuple[date, str] | None:
    """Resolve past weekday references and return the remaining topic."""
    normalized = normalize_text(query)
    match = _WEEKDAY_RE.search(normalized)
    if match is None:
        return None
    target_weekday = _WEEKDAYS[match.group("weekday")]
    modifier = match.group("modifier") or ""
    if "semana" in modifier:
        monday = today - timedelta(days=today.weekday())
        target = monday - timedelta(days=7) + timedelta(days=target_weekday)
    else:
        days_ago = (today.weekday() - target_weekday) % 7
        if modifier or days_ago == 0:
            days_ago = days_ago or 7
        target = today - timedelta(days=days_ago)
    topic = (normalized[:match.start()] + " " + normalized[match.end():])
    topic = " ".join(topic.split()).strip(" ¿?¡!.,;:")
    return target, topic


def normalize_text(text: str) -> str:
    text = unicodedata.normalize("NFKD", (text or "").lower())
    return " ".join("".join(ch for ch in text
                            if not unicodedata.combining(ch)).split())


def tokens_for_query(text: str) -> list[str]:
    """Tokens utiles para BM25: sin acentos, sin stopwords, min 3 letras."""
    tokens: list[str] = []
    seen: set[str] = set()
    for raw in normalize_text(text).split():
        word = "".join(ch for ch in raw if ch.isalnum())
        if len(word) < 3 or word in _STOP_WORDS or word in seen:
            continue
        seen.add(word)
        tokens.append(word)
    return tokens[:12]


def _clip(text: str, limit: int = MAX_CLIP_CHARS) -> str:
    clean = " ".join((text or "").split())
    if len(clean) <= limit:
        return clean
    cut = clean[:limit - 1]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip(" ,;.") + "…"


@dataclass(frozen=True)
class RecallHit:
    id: int
    ts: float
    role: str
    text: str
    score: float
    context: tuple[tuple[int, float, str, str], ...] = ()
    timezone: tzinfo | None = None

    @property
    def when(self) -> str:
        return datetime.fromtimestamp(
            self.ts, self.timezone).strftime("%Y-%m-%d")

    def line(self) -> str:
        who = "Tú" if self.role == "user" else "Aura"
        return f'- [{self.when}] {who}: "{_clip(self.text)}"'

    def lines(self) -> list[str]:
        """The matching line plus its neighboring turn, when available."""
        if not self.context:
            return [self.line()]
        lines: list[str] = []
        seen: set[str] = set()
        for _message_id, ts, role, text in self.context:
            normalized = normalize_text(text)
            if normalized in seen:
                continue
            seen.add(normalized)
            lines.append(
                f'- [{datetime.fromtimestamp(ts, self.timezone).strftime("%Y-%m-%d")}] '
                f'{("Tú" if role == "user" else "Aura")}: "{_clip(text)}"')
        return lines


class ConversationRecall:
    """Búsqueda y formateo de recuerdos; sin estado propio."""

    def __init__(self, db, timezone_name: str | None = None,
                 embeddings_enabled: bool = False) -> None:
        self.db = db
        self.timezone_name = timezone_name
        self.embeddings_enabled = embeddings_enabled

    # -- consulta ------------------------------------------------------------
    def search(self, query: str, *, limit: int = DEFAULT_ITEMS,
               exclude_texts: tuple[str, ...] = (),
               exclude_recent: int = RECENT_TURNS_EXCLUDED,
               now: datetime | None = None,
               ) -> list[RecallHit]:
        if limit <= 0:
            return []
        local_now = now or self._local_now()
        weekday = _weekday_reference(query, local_now.date())
        context_bounds = None
        if weekday is not None:
            target, topic = weekday
            start = datetime.combine(
                target, datetime_time.min, tzinfo=local_now.tzinfo).timestamp()
            end = (datetime.combine(
                target + timedelta(days=1), datetime_time.min,
                tzinfo=local_now.tzinfo).timestamp())
            context_bounds = (start, end)
            tokens = tokens_for_query(topic)
            rows = self.db.messages_in_range(
                start, end, tokens=tokens, limit=max(limit * 6, 24))
            if not rows and tokens:
                rows = self.db.messages_in_range(
                    start, end, limit=max(limit * 6, 24))
        else:
            tokens = tokens_for_query(query)
            if not tokens and not self.embeddings_enabled:
                return []
            rows = (self.db.search_messages(
                tokens, limit=max(limit * 3, limit),
                exclude_recent=exclude_recent) if tokens else [])
        if self.embeddings_enabled:
            semantic_rows = self._semantic_rows(
                query, limit=max(limit * 6, 24),
                exclude_recent=(0 if context_bounds is not None
                                else exclude_recent),
                context_bounds=context_bounds)
            rows = self._fuse_rankings(rows, semantic_rows)
        if not rows:
            return []
        now_ts = local_now.timestamp()
        raw = [RecallHit(row["id"], row["ts"], row["role"], row["text"],
                         float(row["score"]), timezone=local_now.tzinfo)
               for row in rows]
        scores = [hit.score for hit in raw]
        best, worst = min(scores), max(scores)
        spread = worst - best

        def relevance(hit: RecallHit) -> float:
            if spread <= 0:
                return 1.0
            return (worst - hit.score) / spread

        def combined(hit: RecallHit) -> float:
            age_days = max(0.0, (now_ts - hit.ts) / 86400.0)
            # La recencia desempata; un hecho viejo y muy relevante sigue
            # ganando (no queremos amnesia por antigüedad).
            return 0.85 * relevance(hit) + 0.15 * math.exp(-age_days / 30.0)

        # Se comparan prefijos: la memoria corta recorta mensajes largos y
        # aun asi queremos reconocerlos como "ya en contexto".
        excluded = {normalize_text(text)[:120] for text in exclude_texts if text}
        chosen: list[RecallHit] = []
        seen: set[str] = set()
        seen_context_ids: set[int] = set()
        for hit in sorted(raw, key=combined, reverse=True):
            key = normalize_text(hit.text)[:120]
            if not key or key in seen or key in excluded:
                continue
            if any(key and key in other for other in seen):
                continue
            if context_bounds is None:
                context = self.db.message_context(hit.id)
            else:
                context = self.db.message_context(
                    hit.id, start_ts=context_bounds[0],
                    end_ts=context_bounds[1])
            context_key = tuple(row["id"] for row in context)
            if context_key and seen_context_ids.intersection(context_key):
                continue
            contextual_hit = RecallHit(
                hit.id, hit.ts, hit.role, hit.text, hit.score,
                tuple((row["id"], row["ts"], row["role"], row["text"])
                      for row in context), timezone=local_now.tzinfo)
            seen.add(key)
            seen_context_ids.update(context_key)
            chosen.append(contextual_hit)
            if len(chosen) >= limit:
                break
        return chosen

    def _semantic_rows(self, query: str, *, limit: int,
                       exclude_recent: int,
                       context_bounds: tuple[float, float] | None) -> list:
        from aura import embeddings

        query_vector = embeddings.embed_text(query)
        candidates = self.db.recent_messages_for_embedding(
            limit=3000, exclude_recent=exclude_recent)
        scored = []
        version = getattr(embeddings, "EMBEDDING_VERSION", 1)
        for row in candidates:
            if context_bounds is not None and not (
                    context_bounds[0] <= row["ts"] < context_bounds[1]):
                continue
            encoded = self.db.message_embedding(
                row["id"], expected_version=version)
            try:
                vector = tuple(json.loads(encoded)) if encoded else ()
            except (TypeError, ValueError):
                vector = ()
            if len(vector) != embeddings.DIMENSIONS:
                vector = embeddings.embed_text(row["text"])
                self.db.save_message_embedding(
                    row["id"], json.dumps(vector, separators=(",", ":")),
                    version=version)
            score = embeddings.cosine(query_vector, vector)
            if score > 0:
                scored.append((score, row))
        scored.sort(key=lambda item: (item[0], item[1]["id"]), reverse=True)
        return [row for _score, row in scored[:limit]]

    @staticmethod
    def _fuse_rankings(lexical_rows: list, semantic_rows: list) -> list:
        """Reciprocal-rank fusion avoids comparing unlike FTS/vector scores."""
        merged: dict[int, tuple[object, float]] = {}
        for ranking in (lexical_rows, semantic_rows):
            for rank, row in enumerate(ranking, start=1):
                row_id = int(row["id"])
                previous = merged.get(row_id)
                merged[row_id] = (
                    row, (previous[1] if previous else 0.0) + 1 / (60 + rank))
        ordered = sorted(
            merged.values(),
            key=lambda item: (item[1], item[0]["id"]), reverse=True)
        return [
            {"id": row["id"], "ts": row["ts"], "role": row["role"],
             "text": row["text"], "score": -fused_score}
            for row, fused_score in ordered
        ]

    def _local_now(self) -> datetime:
        if self.timezone_name:
            try:
                return datetime.now(ZoneInfo(self.timezone_name))
            except ZoneInfoNotFoundError:
                log.warning("zona horaria %r no disponible; se usa la zona "
                            "local de Windows", self.timezone_name)
        return datetime.now().astimezone()

    def context_lines(self, query: str, *,
                      limit: int = DEFAULT_ITEMS,
                      budget_chars: int = DEFAULT_BUDGET_CHARS,
                      exclude_texts: tuple[str, ...] = (),
                      exclude_recent: int = RECENT_TURNS_EXCLUDED,
                      ) -> list[str]:
        """Lineas listas para el prompt, recortadas por presupuesto."""
        if budget_chars <= 0:
            return []
        lines: list[str] = []
        used = 0
        for hit in self.search(query, limit=limit, exclude_texts=exclude_texts,
                               exclude_recent=exclude_recent):
            block = hit.lines()
            block_size = sum(len(line) for line in block)
            if used + block_size > budget_chars:
                if not lines and block:
                    lines.append(block[0][:budget_chars])
                return lines
            for line in block:
                lines.append(line)
                used += len(line)
        return lines
