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

import math
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime

MAX_CLIP_CHARS = 240
DEFAULT_ITEMS = 4
DEFAULT_BUDGET_CHARS = 1200
RECENT_TURNS_EXCLUDED = 12          # = 2 * la memoria corta (6 turnos)

_STOP_WORDS = frozenset({
    "que", "con", "por", "para", "como", "los", "las", "del", "una", "uno",
    "unos", "unas", "este", "esta", "esto", "eso", "esa", "ese", "mas",
    "pero", "porque", "cuando", "donde", "desde", "hasta", "sobre", "entre",
    "hay", "fue", "era", "son", "ser", "estoy", "estas", "esta", "estaba",
    "the", "and", "for", "with", "about", "was", "were", "have", "has",
    "bro", "porfa", "oye", "hola", "aura",
})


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

    @property
    def when(self) -> str:
        return datetime.fromtimestamp(self.ts).strftime("%Y-%m-%d")

    def line(self) -> str:
        who = "Tú" if self.role == "user" else "Aura"
        return f'- [{self.when}] {who}: "{_clip(self.text)}"'


class ConversationRecall:
    """Búsqueda y formateo de recuerdos; sin estado propio."""

    def __init__(self, db) -> None:
        self.db = db

    # -- consulta ------------------------------------------------------------
    def search(self, query: str, *, limit: int = DEFAULT_ITEMS,
               exclude_texts: tuple[str, ...] = (),
               exclude_recent: int = RECENT_TURNS_EXCLUDED,
               ) -> list[RecallHit]:
        tokens = tokens_for_query(query)
        if not tokens or limit <= 0:
            return []
        rows = self.db.search_messages(
            tokens, limit=max(limit * 3, limit), exclude_recent=exclude_recent)
        if not rows:
            return []
        now = time.time()
        raw = [RecallHit(row["id"], row["ts"], row["role"], row["text"],
                         float(row["score"])) for row in rows]
        scores = [hit.score for hit in raw]
        best, worst = min(scores), max(scores)
        spread = worst - best

        def relevance(hit: RecallHit) -> float:
            if spread <= 0:
                return 1.0
            return (worst - hit.score) / spread

        def combined(hit: RecallHit) -> float:
            age_days = max(0.0, (now - hit.ts) / 86400.0)
            # La recencia desempata; un hecho viejo y muy relevante sigue
            # ganando (no queremos amnesia por antigüedad).
            return 0.85 * relevance(hit) + 0.15 * math.exp(-age_days / 30.0)

        # Se comparan prefijos: la memoria corta recorta mensajes largos y
        # aun asi queremos reconocerlos como "ya en contexto".
        excluded = {normalize_text(text)[:120] for text in exclude_texts if text}
        chosen: list[RecallHit] = []
        seen: set[str] = set()
        for hit in sorted(raw, key=combined, reverse=True):
            key = normalize_text(hit.text)[:120]
            if not key or key in seen or key in excluded:
                continue
            if any(key and key in other for other in seen):
                continue
            seen.add(key)
            chosen.append(hit)
            if len(chosen) >= limit:
                break
        return chosen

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
            line = hit.line()
            if used + len(line) > budget_chars and lines:
                break
            lines.append(line[:budget_chars])
            used += len(line)
        return lines
