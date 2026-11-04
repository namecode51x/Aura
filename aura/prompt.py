"""Voice-input normalization and "Aura" wake-prefix handling (text mode)."""

from __future__ import annotations

import unicodedata

# "Aura" is optional in the chat window; everything typed there is addressed
# to Aura. If present, it is simply stripped: "aura, abre vscode" -> "abre vscode"
import re

_WAKE_PREFIX = re.compile(
    r"^\s*(?:hey\s*|oye\s*|hola\s*)?aura\b[\s,;:!.?]*",
    re.IGNORECASE,
)


def strip_wake_prefix(text: str) -> str:
    """Remove a leading wake word (' aura', 'x Aura,'). Idempotent."""
    text = (text or "").strip()
    while True:
        stripped = _WAKE_PREFIX.sub("", text)
        if stripped == text:
            return stripped.strip()
        text = stripped


def normalize(text: str) -> str:
    """Lowercase + accent-strip + collapse spaces, keep word order.

    Used only for matching patterns on the wake-stripped string; display
    strings keep their original casing.
    """
    text = unicodedata.normalize("NFKD", (text or "").lower())
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.split())
