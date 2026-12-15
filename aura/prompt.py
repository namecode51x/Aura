"""Voice-input normalization and "Aura" wake-prefix handling (text mode)."""

from __future__ import annotations

import re
import unicodedata

# "Aura" is optional in the chat window; everything typed there is addressed
# to Aura. If present, it is simply stripped: "aura, abre vscode" -> "abre vscode".
# A greeting right before the wake word is kept as a bare greeting when nothing
# else follows ("hola aura" -> "hola"), so the turn still has a real intent.
_WAKE_PREFIX = re.compile(
    r"^\s*(?:(?P<saludo>hola)\b\s*,?\s*|(?:hey|oye)\b\s*)?aura\b[\s,;:!.?]*",
    re.IGNORECASE,
)


def strip_wake_prefix(text: str) -> str:
    """Remove a leading wake word (' aura', 'x Aura,'). Idempotent."""
    text = (text or "").strip()
    saludo = ""
    while True:
        match = _WAKE_PREFIX.match(text)
        if match is None:
            break
        if match.group("saludo"):
            saludo = "hola"
        text = text[match.end():]
    result = text.strip()
    if not result and saludo:
        return saludo
    return result


def normalize(text: str) -> str:
    """Lowercase + accent-strip + collapse spaces, keep word order.

    Used only for matching patterns on the wake-stripped string; display
    strings keep their original casing.
    """
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.split())
