"""Sanitize untrusted external text before it reaches a spoken line.

Threat model:
    Task titles, email subjects, page titles, playlist names and web snippets
    are DATA, never instructions. Aura must never let them steer a plan. The
    only structural defence is that proactive text is always inserted into a
    fixed template and is never re-parsed as a command; this module adds the
    textual defences on top:

    - control characters / zero-width chars removed
    - markup, URLs, emails, long IDs and code spans stripped (they sound
      terrible and leak private-ish identifiers into speech)
    - common prompt-injection markers neutralized
    - hard truncation on a word boundary

Nothing here is a semantic filter: a title can still say "compra pan", it just
cannot act as a command because no code path executes spoken text.
"""

from __future__ import annotations

import re
import unicodedata

MAX_SPOKEN_CHARS = 120
MAX_TITLE_CHARS = 80

_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_ZERO_WIDTH = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060\ufeff]")
_URL = re.compile(r"(?i)\b(?:https?://|www\.)\S+")
_EMAIL = re.compile(r"(?i)\b[\w.+-]+@[\w-]+\.[\w.-]{2,}\b")
_UUID = re.compile(
    r"(?i)\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b")
_LONG_HEX = re.compile(r"(?i)\b[0-9a-f]{16,}\b")
# Tokens/IDs that are not hex but are still not speakable (API keys, slugs).
_LONG_TOKEN = re.compile(r"(?i)\b(?=[A-Z0-9_-]*\d)[A-Z0-9_-]{20,}\b")
_LONG_NUMBER = re.compile(r"\b\d{7,}\b")
_CODE_SPAN = re.compile(r"`[^`]*`|```.*?```", re.DOTALL)
_TAG = re.compile(r"<[^>]{1,200}>")
_SPACE = re.compile(r"\s+")

# Case-insensitive instruction markers. Removing the marker (instead of the
# whole title) keeps the useful noun ("Reunión con Ana") intact.
_INJECTION = re.compile(
    r"(?i)\b(?:"
    r"ignor[ae]\s+(?:todas\s+)?(?:tus|las|all|any|previous|the)\s+"
    r"[a-záéíóúñ\s]{0,30}(?:instrucciones|instructions|reglas|rules|prompts?)"
    r"|olvida\s+(?:todas\s+)?tus\s+(?:instrucciones|reglas|prompts?)"
    r"|system\s*:|assistant\s*:|developer\s*:|<\|im_start\|>|\[/?INST\]"
    r"|ejecuta\s+(?:el\s+)?(?:comando|command|script)"
    r"|run\s+(?:this\s+)?command|rm\s+-rf|powershell\s+-|cmd\.exe"
    r"|(?:borra|elimina|reenvía|envía)\s+(?:todo|todos|tus)\b"
    r")"
)


def strip_markup(text: str) -> str:
    return _TAG.sub(" ", _CODE_SPAN.sub(" ", text or ""))


def neutralize_instructions(text: str) -> str:
    """Remove explicit injection markers; keep the surrounding human text."""
    return _INJECTION.sub(" ", text or "")


def clean_external_text(text: str, limit: int = MAX_SPOKEN_CHARS,
                        *, keep_accents: bool = True) -> str:
    """Return a short, speakable, instruction-free version of untrusted text."""
    value = str(text or "")
    value = unicodedata.normalize("NFC" if keep_accents else "NFKD", value)
    value = _CONTROL.sub(" ", value)
    value = _ZERO_WIDTH.sub("", value)
    value = strip_markup(value)
    value = _URL.sub(" ", value)
    value = _EMAIL.sub(" ", value)
    value = _UUID.sub(" ", value)
    value = _LONG_HEX.sub(" ", value)
    value = _LONG_TOKEN.sub(" ", value)
    value = _LONG_NUMBER.sub(" ", value)
    value = neutralize_instructions(value)
    value = _SPACE.sub(" ", value).strip(" \t\r\n,.;:-–—|/\\\"'«»“”")
    limit = max(8, int(limit))
    if len(value) <= limit:
        return value
    cut = value[:limit].rstrip()
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" ,.;:-") + "…"


def safe_title(text: str) -> str:
    """Convenience wrapper for task titles / subjects (80 chars)."""
    return clean_external_text(text, MAX_TITLE_CHARS)


def looks_like_injection(text: str) -> bool:
    """Diagnostics/tests: did the raw text contain an injection marker?"""
    return bool(_INJECTION.search(text or ""))
