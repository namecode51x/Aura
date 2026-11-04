"""Editable pronunciation dictionary for Aura's voice (SQLite-backed).

What it does:
    - Maps written terms to the way Aura should SAY them, as a Spanish
      approximation the TTS engines (espeak/misaki phonemizers) can handle.
      Example: "JSON" -> "yason", "GitHub" -> "guithub".
    - The user teaches it by voice: "Aura, di esto así: JSON como yason"
      (parsed by parse_pronunciation_command), or edits entries in Settings.
    - Seeds: a SMALL set of safe approximations shipped with the app; they are
      docker data, editable/overridable by the user row (users win). Nothing
      is inferred automatically: an entry only exists because it was seeded or
      because the user asked for it.

Honesty:
    - These are approximations, one voice at a time (no per-word language
      switching is possible with the current engines: edge-tts picks ONE
      voice per request and Piper/Kokoro are single models), so mixed
      Spanish/English words are spoken with their closest Spanish mapping.

Input side (ASR fixes):
    - correct_asr() runs the SAME dictionary in reverse on voice input: a
      mis-transcription such as "rrobloks" becomes "Roblox" before the text
      reaches the command router. Fuzzy matching is token-level with a
      conservative threshold; typed input is never touched.
"""

from __future__ import annotations

import difflib
import logging
import re
import time
import unicodedata
from typing import Callable, Optional

log = logging.getLogger("aura.pronunciation")

MAX_TERM_CHARS = 48
MAX_SPOKEN_CHARS = 96

# Seeds: ONLY approximations where the Spanish phonemizer provably needs help
# or produces obvious noise. Everything else the user can add. source='seed'.
DEFAULT_PRONUNCIATIONS: dict[str, str] = {
    "json": "yason",
    "groq": "groc",
    "github": "guithub",
    "python": "páiton",
    "vscode": "be es code",
    "vs code": "be es code",
    "luau": "luaú",
    "cajón": "cahón",
}

# Guard against the fuzzy fixer rewriting ordinary words: tokens named like
# these are NEVER a candidate replacement target even if they look similar to
# a dictionary term (Spanish is dense; better a mis-pronunciation than a
# rewritten sentence).
_COMMON_WORDS = frozenset({
    "para", "por", "pero", "como", "cuando", "todo", "todos", "una", "unos",
    "unos", "esta", "este", "esto", "nidia", "nada", "ellos", "elave",
    "ella", "ellos", "abre", "aquivo", "aqui", "alli", "alli", "donde",
})

_TOKEN_SPLIT = re.compile(r"(\w+)")
_WORD = re.compile(r"\w+", re.UNICODE)


def normalize_term(term: str) -> str:
    """Lowercase + accent-strip + collapse spaces (the lookup key)."""
    text = unicodedata.normalize("NFKD", (term or "").strip().lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.split())


class PronunciationStore:
    """User dictionary in the SQLite `pronunciations` table.

    The map is merged as: defaults + seeds in the DB + user rows; user rows
    win. `refresh` discards the cache (call after a Settings edit).
    """

    def __init__(self, db) -> None:
        self.db = db
        self._cache: dict[str, str] | None = None

    # -- reading ---------------------------------------------------------------
    def map(self) -> dict[str, str]:
        if self._cache is None:
            merged = dict(DEFAULT_PRONUNCIATIONS)
            try:
                for row in self.db.query(
                        "SELECT term, spoken, source FROM pronunciations "
                        "ORDER BY id"):
                    key = normalize_term(row["term"])
                    if not key:
                        continue
                    merged[key] = (row["spoken"] or "").strip()
            except Exception:            # pronunciations never break speech
                log.warning("pronunciations read failed", exc_info=True)
                self._cache = dict(DEFAULT_PRONUNCIATIONS)
                return dict(self._cache)
            self._cache = merged
        return dict(self._cache)

    def entries(self) -> list[dict]:
        rows = self.map().items()
        return [{"term": term, "spoken": spoken} for term, spoken in rows]

    # -- writing -----------------------------------------------------------------
    def set_term(self, term: str, spoken: str) -> int:
        """Add or replace a user pronunciation; returns the row id."""
        clean_term, clean_spoken = _validate(term, spoken)
        now = time.time()
        row = self.db.query_one(
            "SELECT id FROM pronunciations WHERE term=?",
            (normalize_term(clean_term),))
        if row is None:
            row_id = self.db.execute(
                "INSERT INTO pronunciations (term, spoken, source, "
                "updated_at) VALUES (?, ?, 'user', ?)",
                (normalize_term(clean_term), clean_spoken, now))
        else:
            row_id = int(row["id"])
            self.db.execute(
                "UPDATE pronunciations SET spoken=?, source='user', "
                "updated_at=? WHERE id=?",
                (clean_spoken, now, row_id))
        self._cache = None
        return row_id

    def delete_term(self, term: str) -> bool:
        """Remove the USER row; seeds stay (the default is the base truth)."""
        row = self.db.query_one(
            "SELECT id FROM pronunciations WHERE term=? AND source='user'",
            (normalize_term(term),))
        if row is None:
            return False
        self.db.execute("DELETE FROM pronunciations WHERE id=?",
                        (int(row["id"]),))
        self._cache = None
        return True


def _validate(term: str, spoken: str) -> tuple[str, str]:
    term = (term or "").strip()[:MAX_TERM_CHARS].strip()
    spoken = " ".join((spoken or "").split())[:MAX_SPOKEN_CHARS].strip()
    if not term or not spoken:
        raise ValueError("Falta el término o cómo se dice.")
    if not _WORD.search(term) or not _WORD.search(spoken):
        raise ValueError("El término y la pronunciación deben tener texto.")
    return term, spoken


# -- spoken-text pass -----------------------------------------------------------
def apply_to_text(text: str, mapping: dict[str, str]) -> str:
    """Replace dictionary keys inside `text` with their spoken form.

    Word-boundary aware, longest keys first. The taught value is spoken
    verbatim (the user chose how it should SOUND). When `mapping` is empty
    the text is untouched (the cheap/common path: zero extra work).
    """
    if not text or not mapping:
        return text
    result = text
    for key in sorted(mapping, key=len, reverse=True):
        spoken = (mapping.get(key) or "").strip()
        if not key or not spoken:
            continue
        result = re.sub(r"\b" + re.escape(key) + r"\b", spoken,
                        result, flags=re.IGNORECASE)
    return result


# -- input side (ASR) -------------------------------------------------------------
def correct_asr(text: str, mapping: dict[str, str]) -> str:
    """Fix likely mis-transcriptions of dictionary terms in SPOKEN input.

    "abre rrobloks" -> "abre Robloks" -> "abre Roblox"? No: only terms in the
    dictionary are correctable, and only when one candidate scores clearly
    above every other one. Conservative thresholds; never rewrites words the
    user typed (this runs only on the voice path).
    """
    if not text or not mapping:
        return text
    out: list[str] = []
    for piece in _TOKEN_SPLIT.split(text):
        candidate = _match_token(piece, mapping)
        if candidate:
            out.append(candidate)
        else:
            out.append(piece)
    return "".join(out)


def _match_token(token: str, mapping: dict[str, str]) -> Optional[str]:
    if not token or not token.strip() or not _WORD.fullmatch(token):
        return None
    if token[:1].isdigit():
        return None
    lower = normalize_term(token)
    if lower in _COMMON_WORDS or len(lower) < 4:
        return None
    scored = [
        (difflib.SequenceMatcher(None, lower, key).ratio(), key)
        for key in mapping
    ]
    scored = [item for item in scored if item[0] >= (0.72 if len(lower) >= 7
                                                     else 0.78)]
    if not scored:
        return None
    scored.sort(reverse=True)
    best_ratio, best_key = scored[0]
    if len(scored) > 1 and best_ratio - scored[1][0] < 0.05:
        return None                    # ambiguity: better leave it alone
    return mapping[best_key] if best_ratio >= 0.72 else best_key


# -- voice command: "Aura, di esto así: X como Y" ---------------------------------
# Two forms: with the explicit intro ("di esto así: JSON como yason") and
# without ("di Luau como luaú"). The intro is REQUIRED in the first pattern
# so "esto así:" never leaks into the parsed term.
_PRONOUNCE_INTRO_RE = re.compile(
    r"^\s*di\s+(?:esto\s+as[ií]:|as[ií]:)\s*"
    r"[\"«“]?([\w\-.+# /]+?)[\"»”]?\s+como\s+"
    r"[\"«“]?([^\"]+?)[\"»”]?\s*[.!?]*\s*$",
    re.IGNORECASE)
_PRONOUNCE_PLAIN_RE = re.compile(
    r"^\s*di\s+[\"«“]?([\w\-.+# /]+?)[\"»”]?\s+como\s+"
    r"[\"«“]?([^\"]+?)[\"»”]?\s*[.!?]*\s*$",
    re.IGNORECASE)


def parse_pronunciation_command(text: str) -> Optional[tuple[str, str]]:
    """'di esto así: defenses como donce' -> ('defenses', 'donce') or None.

    Spanish, light on the regex: terms keep letters, digits and common code
    marks (., #, -). The reply is confirmed by voice so the user hears the new
    pronunciation immediately.
    """
    raw = (text or "").strip()
    if not raw:
        return None
    match = _PRONOUNCE_INTRO_RE.match(raw)
    if match is None:
        match = _PRONOUNCE_PLAIN_RE.match(raw)
    if match is None:
        return None
    term = match.group(1).strip()
    spoken = match.group(2).strip()
    if not term or not spoken:
        return None
    return term, spoken
