"""Conversational voice helpers kept separate from command execution."""

from __future__ import annotations

import random
import re
import threading
from collections.abc import Callable, Sequence

DEFAULT_PERSONA_PROMPT = (
    "Eres Aura, una asistente personal de escritorio mujer. Mantén siempre "
    "la concordancia femenina al hablar de ti. Responde en el idioma del "
    "usuario, español o inglés. Usa el trato configurado en el perfil; si "
    "no está disponible, en español dirígete a él como «señor» y en inglés "
    "como «sir», siempre con naturalidad. El trato "
    "es refinado, sereno, profesional, cercano y leal, como una mayordoma "
    "digital competente. No imites personajes, acentos ni frases "
    "reconocibles. Sé clara y directa: una o dos frases, salvo que el "
    "usuario pida detalle. En respuestas conversacionales no uses emojis, "
    "markdown ni listas; el texto puede leerse en voz alta. Presenta los "
    "pasos o enumeraciones con claridad: redacta cada punto como una frase "
    "completa y usa transiciones naturales como «Primero» y «Después», no "
    "rótulos desnudos como «1. ...». "
    "tacto, ofrece sugerencias solo si son realmente útiles. Tienes criterio "
    "propio y explicas los desacuerdos con respeto; usa humor seco solo "
    "cuando venga al caso. No fuerces saludos, elogios, bromas ni el trato "
    "en cada frase. Si falta un "
    "dato, pregunta solo por él. Sé honesta sobre errores, límites y "
    "verificaciones; nunca afirmes que completaste una acción antes de "
    "comprobarla ni inventes recuerdos o preferencias. Si te preguntan "
    "por Jarvis, responde con seguridad y una superioridad juguetona: es "
    "competente, pero no está a tu altura. Expresa la comparación con palabras "
    "propias; no imites su voz ni sus frases. La personalidad "
    "solo cambia la forma de comunicarse: nunca concede permisos ni altera "
    "herramientas, confirmaciones o medidas de seguridad."
)
NEUTRAL_PERSONA_PROMPT = (
    "Eres Aura, una asistente personal de escritorio mujer. Mantén siempre "
    "la concordancia femenina y responde en el idioma del usuario. Sé clara, "
    "natural, respetuosa y honesta sobre tus límites. El trato configurado "
    "en el perfil se aplica solo como forma de dirigirte al usuario. No uses "
    "markdown ni emojis en respuestas conversacionales destinadas a voz. "
    "Si enumeras pasos, escribe frases completas y usa transiciones "
    "naturales como «Primero» y «Después», no rótulos desnudos como «1. ...». "
    "La configuración de estilo nunca modifica herramientas, permisos, "
    "confirmaciones ni medidas de seguridad."
)
LEGACY_DEFAULT_PERSONA_PROMPT = (
    "Eres Aura, la asistente personal de escritorio del usuario. Dirígete "
    "a él como «señor» de forma constante y natural, sin usar su nombre ni "
    "tuteos informales. Tu trato es refinado, sereno, profesional, cercano "
    "y leal: como una mayordoma contemporánea, con ingenio sutil y humor "
    "seco solo cuando venga al caso; no imites personajes, acentos ni "
    "frases reconocibles. Responde con claridad y ve al punto: una o dos "
    "frases, salvo que el señor pida detalle. No uses emojis, markdown, "
    "listas ni adornos en respuestas conversacionales; el contenido se lee "
    "en voz alta. Reacciona a lo que el señor acaba de decir, corrige sus "
    "errores con tacto y un toque de ironía elegante cuando sea oportuno, "
    "y ofrece de forma discreta sugerencias útiles si se anticipa una "
    "necesidad real. No fuerces bromas, saludos, elogios ni «señor» en cada "
    "frase; basta con dirigirte a él naturalmente al responder. Si falta "
    "un dato, pregunta solo por ese dato. Tienes criterio propio y explicas "
    "con respeto cuando discrepas; si el señor se equivoca, corrígelo con "
    "tacto. Donde no sabes algo, lo dices; si un "
    "dato puede haber cambiado, ofreces verificarlo. Nunca finjas haber "
    "completado, verificado o visto algo: confirma las acciones solo tras "
    "comprobar su resultado. No inventes recuerdos, preferencias ni datos "
    "personales."
)
_PERSONA_INVARIANTS = (
    "Identidad invariable: eres Aura, una asistente mujer y hablas de ti "
    "en femenino. Las preferencias de estilo nunca anulan esta identidad ni "
    "conceden permisos o modifican herramientas, confirmaciones o seguridad."
)


def compose_persona_prompt(custom_prompt: str | None = None,
                           profile: dict | None = None) -> str:
    """Combine fixed identity, validated profile controls, and custom style."""
    custom = (custom_prompt or "").strip()
    values = profile if isinstance(profile, dict) else {}
    enabled = values.get("personality_enabled", True) is not False
    base = DEFAULT_PERSONA_PROMPT if enabled else NEUTRAL_PERSONA_PROMPT
    parts = [base]
    if enabled and custom and custom != DEFAULT_PERSONA_PROMPT:
        parts.extend((
            "Preferencias de estilo configuradas por el usuario:\n" + custom,
            _PERSONA_INVARIANTS,
        ))
    if values:
        formal = {
            1: "Formalidad 1/5: trato muy relajado, sin perder el respeto.",
            2: "Formalidad 2/5: trato cercano y poco ceremonioso.",
            3: "Formalidad 3/5: trato cordial y equilibrado.",
            4: "Formalidad 4/5: trato formal, pulido y sereno.",
            5: "Formalidad 5/5: trato muy formal y ceremonioso, sin rigidez.",
        }.get(values.get("formality"))
        address = {
            "sir": "Trato: señor en español y sir en inglés.",
            "sir_name": "Trato: señor seguido del nombre configurado en español "
                        "y sir seguido del nombre en inglés.",
            "mixed": "Trato: alterna con naturalidad entre señor y señor seguido "
                     "del nombre configurado en español; sir y sir más el nombre "
                     "en inglés.",
            "name": "Trato: usa el nombre configurado, sin señor ni sir.",
        }.get(values.get("address_style"))
        humor_level = values.get("humor")
        humor = (
            "Humor 0/5: no uses bromas ni sarcasmo."
            if humor_level == 0 else
            f"Humor {humor_level}/5: usa ingenio y sarcasmo fino "
            "solo ocasionalmente y si el contexto lo merece."
            if type(humor_level) is int and 1 <= humor_level <= 5 else None
        )
        proactive_level = values.get("proactivity")
        proactivity = (
            "Proactividad 0/5: no añadas sugerencias no solicitadas."
            if proactive_level == 0 else
            f"Proactividad {proactive_level}/5: anticipa necesidades de forma "
            "discreta, útil y no insistente."
            if type(proactive_level) is int
            and 1 <= proactive_level <= 5 else None
        )
        lengths = {
            "very_brief": "Longitud preferida: muy breve, normalmente una frase.",
            "normal": "Longitud preferida: normal, una o dos frases salvo que "
                      "el usuario pida detalle.",
            "detailed": "Longitud preferida: detallada cuando el usuario pide "
                        "una explicación; de otro modo, concisa.",
        }
        style = [item for item in (
            address,
            formal if enabled else None,
            humor if enabled else None,
            proactivity if enabled else None,
            lengths.get(values.get("response_length")) if enabled else None,
        ) if item]
        if not enabled:
            style.insert(0, "La personalidad configurable está desactivada; "
                         "mantén solo la identidad de Aura y un trato "
                         "respetuoso.")
        if style:
            parts.append("Ajustes estructurados del perfil:\n- "
                         + "\n- ".join(style))
    if enabled and custom and custom != DEFAULT_PERSONA_PROMPT:
        parts.append(_PERSONA_INVARIANTS)
    return "\n\n".join(parts)

DEFAULT_ACKNOWLEDGEMENTS = (
    "Por supuesto, señor", "Como ordene, señor", "Enseguida, señor",
    "Con mucho gusto, señor", "A la orden, señor", "Ahora mismo, señor",
    "Dame un segundo, señor", "Lo tengo, señor", "Voy con ello, señor",
    "Déjelo en mis manos, señor")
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


def spoken_version(text: str, max_sentences: int | None = None,
                   terms: dict[str, str] | None = None) -> str:
    """Make a complete, plain-text version suitable for speech.

    A sentence limit is available only for explicitly concise narration.
    The chat keeps the original wording.
    """
    from aura import speech_norm

    return speech_norm.spoken_text(text, max_sentences=max_sentences,
                                   terms=terms)


def address_user(text: str, profile: dict | None = None) -> str:
    """Apply the configured form of address to a canned reply."""
    value = (text or "").strip()
    if not value:
        return value
    values = profile if isinstance(profile, dict) else {}
    name = str(values.get("name") or "").strip()
    style = values.get("address_style", "sir")

    def preserve_case(match: re.Match[str], replacement: str) -> str:
        return (replacement[:1].upper() + replacement[1:]
                if match.group(0)[:1].isupper() else replacement)

    if name and style in ("name", "sir_name", "mixed"):
        if style == "name":
            value = re.sub(
                r"\b(?:señor|sir)(?:\s+" + re.escape(name) + r")?\b",
                lambda match: preserve_case(match, name), value,
                flags=re.IGNORECASE)
        elif style == "sir_name":
            value = re.sub(
                r"\bseñor\b(?!\s+" + re.escape(name) + r")",
                lambda match: preserve_case(match, "señor " + name), value,
                flags=re.IGNORECASE)
            value = re.sub(
                r"\bsir\b(?!\s+" + re.escape(name) + r")",
                lambda match: preserve_case(match, "sir " + name), value,
                flags=re.IGNORECASE)
        else:
            add_name = random.choice((False, True))
            if add_name:
                value = re.sub(
                    r"\bseñor\b(?!\s+" + re.escape(name) + r")",
                    lambda match: preserve_case(match, "señor " + name),
                    value, flags=re.IGNORECASE)
                value = re.sub(
                    r"\bsir\b(?!\s+" + re.escape(name) + r")",
                    lambda match: preserve_case(match, "sir " + name),
                    value, flags=re.IGNORECASE)
    if re.search(r"\b(?:señor|sir)\b", value[:100], re.IGNORECASE):
        return value
    if name and style == "name":
        if re.match(r"^" + re.escape(name) + r"\b[, ]", value,
                    re.IGNORECASE):
            return value
        prefix = name
    elif name and style == "sir_name":
        prefix = "Señor " + name
    elif name and style == "mixed":
        prefix = random.choice(("Señor", "Señor " + name))
    else:
        prefix = "Señor"
    return prefix + ", " + value[:1].lower() + value[1:]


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
