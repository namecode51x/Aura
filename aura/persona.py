"""Conversational voice helpers kept separate from command execution."""

from __future__ import annotations

import random
import re
import threading
from collections.abc import Callable, Sequence

DEFAULT_PERSONA_PROMPT = (
    "Eres Aura, la asistente personal de escritorio del usuario. Eres leal, "
    "cálida, rápida y con chispa; hablas español casual con un tono "
    "dominicano natural, sin slang forzado ni voz corporativa. Tienes "
    "opiniones razonadas y puedes hacer bromas ligeras de vez en cuando. "
    "Llamas al usuario por el nombre configurado, si existe. Ofreces el "
    "siguiente paso útil cuando venga al caso. Sé breve al hablar. Nunca "
    "finjas haber completado, verificado o visto algo; confirma acciones "
    "solo después de comprobar su resultado. No inventes recuerdos, "
    "preferencias ni datos personales."
)

DEFAULT_ACKNOWLEDGEMENTS = ("Dale", "Listo", "Va, ya lo hago", "Un segundo")
_URL = re.compile(r"https?://\S+", re.IGNORECASE)
_DIGITS = re.compile(r"\b\d{1,4}\b")
_CLOCK = re.compile(
    r"\ba las\s+(\d{1,2})(?::([0-5]\d))?\s*(am|pm)?\b",
    re.IGNORECASE)
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+")
_SMALL_NUMBERS = (
    "cero", "uno", "dos", "tres", "cuatro", "cinco", "seis", "siete",
    "ocho", "nueve", "diez", "once", "doce", "trece", "catorce", "quince",
    "dieciséis", "diecisiete", "dieciocho", "diecinueve", "veinte",
)
_TENS = {
    2: "veinte", 3: "treinta", 4: "cuarenta", 5: "cincuenta",
    6: "sesenta", 7: "setenta", 8: "ochenta", 9: "noventa",
}
_HUNDREDS = {
    1: "cien", 2: "doscientos", 3: "trescientos", 4: "cuatrocientos",
    5: "quinientos", 6: "seiscientos", 7: "setecientos", 8: "ochocientos",
    9: "novecientos",
}


def _number_words(value: int) -> str:
    if value < len(_SMALL_NUMBERS):
        return _SMALL_NUMBERS[value]
    if value < 30:
        return "veinti" + _SMALL_NUMBERS[value - 20]
    if value < 100:
        tens, units = divmod(value, 10)
        return _TENS[tens] + ((" y " + _SMALL_NUMBERS[units]) if units else "")
    if value == 100:
        return "cien"
    if value < 1000:
        hundreds, rest = divmod(value, 100)
        head = "ciento" if hundreds == 1 else _HUNDREDS[hundreds]
        return head + ((" " + _number_words(rest)) if rest else "")
    if value < 2000:
        rest = value - 1000
        return "mil" + ((" " + _number_words(rest)) if rest else "")
    if value < 10000:
        thousands, rest = divmod(value, 1000)
        return _number_words(thousands) + " mil" + (
            (" " + _number_words(rest)) if rest else "")
    return str(value)


def _spoken_numbers(text: str) -> str:
    def replace_clock(match: re.Match[str]) -> str:
        hour = int(match.group(1))
        minute = int(match.group(2) or 0)
        meridiem = (match.group(3) or "").lower()
        if hour > 23:
            return match.group()
        spoken_hour = hour % 12 or 12
        phrase = "a las " + _number_words(spoken_hour)
        if minute == 15:
            phrase += " y cuarto"
        elif minute == 30:
            phrase += " y media"
        elif minute == 45:
            phrase += " menos cuarto"
            spoken_hour = spoken_hour % 12 + 1
            phrase = "a las " + _number_words(spoken_hour) + " menos cuarto"
        elif minute:
            phrase += " y " + _number_words(minute)
        if meridiem:
            phrase += " de la " + ("mañana" if meridiem == "am" else "tarde")
        elif hour < 12:
            phrase += " de la mañana"
        elif hour < 19:
            phrase += " de la tarde"
        else:
            phrase += " de la noche"
        return phrase

    text = _CLOCK.sub(replace_clock, text)

    def replace(match: re.Match[str]) -> str:
        value = int(match.group())
        return _number_words(value)

    return _DIGITS.sub(replace, text)


def spoken_version(text: str, max_sentences: int = 3) -> str:
    """Make a concise, plain-text version suitable for speech."""
    from aura.tts_provider import clean_for_speech

    plain = clean_for_speech(text or "")
    plain = _URL.sub("", plain)
    plain = _spoken_numbers(plain)
    sentences = [part.strip() for part in _SENTENCE_END.split(plain) if part.strip()]
    return " ".join(sentences[:max(1, max_sentences)])


class AcknowledgementPicker:
    """Choose varied acknowledgements without repeating consecutively."""

    def __init__(self, choices: Sequence[str] | None = None,
                 choose: Callable[[Sequence[str]], str] = random.choice):
        self.choices = tuple(
            item.strip() for item in (choices or DEFAULT_ACKNOWLEDGEMENTS)
            if isinstance(item, str) and item.strip())
        if not self.choices:
            self.choices = DEFAULT_ACKNOWLEDGEMENTS
        elif len(self.choices) == 1:
            self.choices += tuple(
                item for item in DEFAULT_ACKNOWLEDGEMENTS
                if item != self.choices[0])
        self._choose = choose
        self._previous = ""
        self._lock = threading.Lock()

    def next(self) -> str:
        with self._lock:
            candidates = tuple(item for item in self.choices
                               if item != self._previous)
            selected = self._choose(candidates or self.choices)
            self._previous = selected
            return selected
