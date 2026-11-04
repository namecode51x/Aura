"""Tiny dependency-free local vectors for opt-in memory retrieval."""

from __future__ import annotations

import hashlib
import math
import re
import unicodedata

DIMENSIONS = 256
_TOKEN_RE = re.compile(r"[a-z0-9]{2,}")
_SYNONYM_GROUPS = (
    ("comprar", "compro", "compras", "compra", "adquirir", "adquiero",
     "adquieres", "adquiere"),
    ("tienda", "almacen", "lugar", "sitio", "donde"),
    ("habitual", "normalmente", "suelo", "suele"),
    ("periferico", "perifericos", "accesorio", "accesorios"),
    ("interruptor", "switch", "switches"),
    ("preferir", "prefiero", "gustar", "gusta", "gustan"),
    ("proyecto", "trabajo", "iniciativa"),
    ("marca", "fabricante", "brand"),
)
_SYNONYMS = {
    word: group for group in _SYNONYM_GROUPS for word in group
}


def _normalize(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", (text or "").casefold())
    return "".join(char for char in decomposed
                   if not unicodedata.combining(char))


def embed_text(text: str) -> tuple[float, ...]:
    """Map text to a compact, deterministic vector without loading a model."""
    vector = [0.0] * DIMENSIONS

    def add(feature: str, weight: float) -> None:
        digest = hashlib.blake2b(feature.encode("utf-8"), digest_size=8).digest()
        value = int.from_bytes(digest, "little")
        vector[value % DIMENSIONS] += weight if value & 1 else -weight

    for token in _TOKEN_RE.findall(_normalize(text)):
        add("w:" + token, 1.0)
        group = _SYNONYMS.get(token)
        if group:
            for synonym in group:
                add("s:" + synonym, 0.65)
        padded = f"^{token}$"
        for size in (3, 4):
            for start in range(max(0, len(padded) - size + 1)):
                add(f"c{size}:" + padded[start:start + size], 0.15)

    norm = math.sqrt(sum(value * value for value in vector))
    if norm:
        vector = [value / norm for value in vector]
    return tuple(vector)


def cosine(left: tuple[float, ...], right: tuple[float, ...]) -> float:
    if len(left) != DIMENSIONS or len(right) != DIMENSIONS:
        return 0.0
    return sum(a * b for a, b in zip(left, right))
