"""Compact dependency-free local vectors for hybrid memory retrieval."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata

DIMENSIONS = 256
EMBEDDING_VERSION = 2
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_STOP_WORDS = frozenset({
    "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del",
    "al", "en", "con", "por", "para", "que", "como", "pero", "si", "no",
    "es", "son", "fue", "era", "se", "su", "sus", "mi", "mis", "tu", "tus",
    "me", "te", "le", "lo", "nos", "ya", "muy", "mas", "este", "esta",
    "esto", "ese", "esa", "eso", "the", "and", "for", "with", "that", "this",
    "is", "are", "was", "were", "to", "of", "in", "on", "it",
})
_SYNONYM_GROUPS = (
    ("comprar", "compro", "compras", "compra", "adquirir", "adquiero",
     "adquieres", "adquiere", "gastar", "precio", "cuesta", "costo", "vale"),
    ("tienda", "almacen", "lugar", "sitio", "donde", "pagina", "web"),
    ("habitual", "normalmente", "suelo", "suele", "siempre", "frecuente"),
    ("periferico", "perifericos", "accesorio", "accesorios", "hardware"),
    ("interruptor", "switch", "switches", "teclado", "teclados"),
    ("preferir", "prefiero", "gustar", "gusta", "gustan", "favorito",
     "favorita", "encanta"),
    ("proyecto", "trabajo", "iniciativa", "sistema", "app", "aplicacion"),
    ("marca", "fabricante", "brand", "modelo"),
    ("error", "fallo", "bug", "problema", "excepcion", "crash", "roto"),
    ("arreglar", "corregir", "solucionar", "reparar", "fix", "resolver"),
    ("codigo", "programa", "script", "funcion", "modulo", "archivo"),
    ("base", "datos", "database", "sql", "sqlite", "postgres", "tabla"),
    ("memoria", "recuerdo", "recordar", "acordar", "historial", "contexto"),
    ("reunion", "junta", "llamada", "meeting", "cita", "entrevista"),
    ("tarea", "pendiente", "hacer", "recordatorio", "todo", "lista"),
    ("nota", "apunte", "documento", "notion", "cuaderno", "resumen"),
    ("musica", "cancion", "playlist", "album", "artista", "spotify"),
    ("decidir", "decidimos", "acordar", "acordamos", "elegir", "elegimos",
     "decision", "plan", "estrategia"),
    ("dinero", "presupuesto", "pago", "tarjeta", "banco", "sueldo"),
)
_SYNONYMS = {
    word: group for group in _SYNONYM_GROUPS for word in group
}
_SUFFIXES = (
    "aciones", "amientos", "imiento", "amiento", "acion", "ucion",
    "ando", "iendo", "mente", "idades", "idad", "istas", "ista",
    "ados", "adas", "idos", "idas", "aron", "ieron", "aban", "amos",
    "emos", "imos", "ing", "tion", "ment", "ness", "able", "es", "s",
)


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", (text or "").casefold())
    return "".join(char for char in decomposed
                   if not unicodedata.combining(char))


def _stem(token: str) -> str:
    if len(token) <= 4:
        return token
    for suffix in _SUFFIXES:
        if token.endswith(suffix) and len(token) - len(suffix) >= 4:
            return token[:-len(suffix)]
    return token


def embed_text(text: str) -> tuple[float, ...]:
    """Map text to a compact, deterministic vector without loading a model."""
    vector = [0.0] * DIMENSIONS

    def add(feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "little")
        vector[value % DIMENSIONS] += weight if value & 1 else -weight

    content_tokens: list[str] = []
    for token in _TOKEN_RE.findall(_normalize(text)):
        add("w:" + token, 1.0)
        stem = _stem(token)
        if stem != token:
            add("r:" + stem, 0.75)
        group = _SYNONYMS.get(token) or _SYNONYMS.get(stem)
        if group:
            for synonym in group:
                add("s:" + synonym, 0.55)
        padded = f"^{token}$"
        for size in (3, 4):
            for start in range(max(0, len(padded) - size + 1)):
                add(f"c{size}:" + padded[start:start + size], 0.12)
        if token not in _STOP_WORDS:
            content_tokens.append(stem)

    for left, right in zip(content_tokens, content_tokens[1:]):
        add(f"b:{left}_{right}", 0.7)

    norm = math.sqrt(sum(value * value for value in vector))
    if norm:
        vector = [value / norm for value in vector]
    return tuple(vector)


def cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    if len(left) != DIMENSIONS or len(right) != DIMENSIONS:
        return 0.0
    return sum(a * b for a, b in zip(left, right))
