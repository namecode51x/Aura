"""Normalization for SPOKEN text only (the chat keeps the original wording).

Order of passes for `spoken_text`:
    1. clean_for_speech (existing): markdown, links, emojis, symbols the
       phonemizers would pronounce as noise.
    2. technical forms: file extensions, versions ("v4.1" -> "versión cuatro
       punto uno"), currency ("€" -> euros), size units (MB/GB/KB in words).
    3. pronunciation dictionary pass (optional; keys the user taught Aura).
    4. numbers, clocks and dates in natural Spanish (persona helpers).

Costs: pure string work, microseconds per phrase; no network, no LLM. It runs
on the SAME worker beats the TTS queue already uses, so it cannot freeze the
UI (SpeechWorker threads its own queue).
"""

from __future__ import annotations

import re

from aura import pronunciation as pronunciation_mod
from aura.tts_provider import clean_for_speech


# -- technical forms ---------------------------------------------------------------
_VERSION = re.compile(
    r"\b(?:versión|versiones|versión es|version|v)\.?\s*([0-9]+)\.([0-9]+)\b",
    re.IGNORECASE)
_VERSION_SAYS = re.compile(
    r"\bversi[óo]n\s*([0-9]+)\.([0-9]+)\b", re.IGNORECASE)
_EXT = re.compile(
    r"\b[\w\-]+\.(py|md|json|lua|ts|js|html|css|toml|docx|xlsx|pdf|exe|txt)\b",
    re.IGNORECASE)
_EURO = re.compile(r"€\s*([0-9]+(?:[.,][0-9]+)?)\b")
_USD = re.compile(r"(?:US\$|USD|\$)\s*([0-9]+(?:[.,][0-9]+)?)\b", re.IGNORECASE)
_PERCENT = re.compile(r"([0-9]+(?:[.,][0-9]+)?)\s*%")
_SIZE_UNITS = re.compile(
    r"\b([0-9]+(?:[.,][0-9]+)?)\s?(MB|GB|KB)\b", re.IGNORECASE)
_UNIT_NAMES = {"mb": "megabytes", "gb": "gigabytes", "kb": "kilobytes"}
_ORDERED_ITEM = re.compile(r"^[ \t]*(\d{1,2})[.)]\s+(.+?)\s*$")
_BULLET_ITEM = re.compile(r"^[ \t]*[-*•]\s+(.+?)\s*$")
_ORDINALS = {
    1: "Primero", 2: "Segundo", 3: "Tercero", 4: "Cuarto",
    5: "Quinto", 6: "Sexto", 7: "Séptimo", 8: "Octavo",
    9: "Noveno", 10: "Décimo",
}

# _SMALL_WORDS kept inside persona's number words; not needed here.


def _number_words(value: int) -> str:
    from aura.persona import _number_words as words

    return words(value)


def technical_forms(text: str) -> str:
    """File extensions, versions, currency symbols and size units -> words."""
    t = text or ""

    def ext(match: re.Match) -> str:
        token = match.group()
        ext_part = match.group(1)
        name = token[:-len("." + ext_part)]
        if not name:                       # ".py" sin nombre: queda igual
            return token
        return f"punto {ext_part.lower()}"

    t = _EXT.sub(ext, t)

    def version(match: re.Match) -> str:
        major = (match.group(1) or "")
        minor = (match.group(2) or "")
        if not major.isdigit() or not minor.isdigit():
            return match.group()
        return f"versión {_number_words(int(major))} punto " \
               f"{_number_words(int(minor))}"

    t = _VERSION.sub(version, t)
    t = _VERSION_SAYS.sub(version, t)

    def euro(match: re.Match) -> str:
        value = (match.group(1) or "").replace(",", ".")
        return f"{value} euros"

    t = _EURO.sub(euro, t)
    t = _USD.sub(lambda match: f"{(match.group(1) or '')} dolares", t)
    t = _PERCENT.sub(lambda match: f"{(match.group(1) or '')} por ciento", t)

    def sizes(match: re.Match) -> str:
        digits = (match.group(1) or "").replace(",", ".")
        unit = (match.group(2) or "").lower()
        if unit not in _UNIT_NAMES or float(digits) < 0:
            return match.group()
        if float(digits) < 10:
            return f"{_number_words(int(float(digits)))} {_UNIT_NAMES[unit]}"
        return f"{digits} {_UNIT_NAMES[unit]}"

    t = _SIZE_UNITS.sub(sizes, t)
    return t


def _naturalize_list_text(text: str) -> str:
    """Make list boundaries and ordered steps natural when spoken."""
    lines = []
    for line in (text or "").splitlines():
        ordered = _ORDERED_ITEM.match(line)
        bullet = _BULLET_ITEM.match(line)
        if ordered:
            number = int(ordered.group(1))
            label = _ORDINALS.get(number, f"Punto {number}")
            line = f"{label}, {ordered.group(2)}"
        elif bullet:
            line = bullet.group(1)
        else:
            lines.append(line)
            continue
        if not re.search(r"[.!?…][\"»”’)\]]*\s*$", line):
            line += "."
        lines.append(line)
    return "\n".join(lines)


# -- entry point ---------------------------------------------------------------
def spoken_text(text: str, max_sentences: int | None = None,
                terms: dict[str, str] | None = None) -> str:
    """Full pipeline for anything Aura is about to SAY.

    `terms` binds the pronunciation dictionary; None means no dictionary pass
    (awkward for tests and commands, cheap everywhere).
    """
    raw = _naturalize_list_text(text or "")
    if not raw.strip():
        return ""
    # First technical pass BEFORE cleaning: clean_for_speech strips bare
    # symbols such as €, $ and %, and by then the unit context is gone.
    plain = technical_forms(raw)
    plain = clean_for_speech(plain)
    # Second pass on cleaned text: extensions/versions on the readable form.
    plain = technical_forms(plain)
    if terms:
        plain = pronunciation_mod.apply_to_text(plain, terms)
    plain = plain.strip()
    if not plain:
        return ""
    from aura.persona import _spoken_numbers

    plain = _spoken_numbers(plain)
    parts = [part.strip() for part
             in re.split(r"(?<=[.!?])\s+", plain) if part.strip()]
    if max_sentences is not None:
        parts = parts[:max(1, max_sentences)]
    return " ".join(parts)
