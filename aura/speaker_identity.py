"""Local speaker-vector validation and conservative profile matching."""

from __future__ import annotations

import math
from collections.abc import Sequence

VECTOR_SIZE = 128
MIN_SPEAKER_FRAMES = 300
ENROLLMENT_SAMPLES = 5
MAX_ENROLLMENT_DISTANCE = 0.42
MATCH_DISTANCE_MARGIN = 0.12
MAX_MATCH_DISTANCE = 0.55


def normalize_embedding(value: object, frames: object) -> list[float] | None:
    if type(frames) is not int or frames < MIN_SPEAKER_FRAMES:
        return None
    if not isinstance(value, list) or len(value) != VECTOR_SIZE:
        return None
    if any(type(component) not in {int, float} or not math.isfinite(component)
           for component in value):
        return None
    magnitude = math.sqrt(sum(float(component) ** 2 for component in value))
    if magnitude <= 1e-8:
        return None
    return [float(component) / magnitude for component in value]


def cosine_distance(left: Sequence[float], right: Sequence[float]) -> float:
    if len(left) != VECTOR_SIZE or len(right) != VECTOR_SIZE:
        raise ValueError("Los vectores de voz deben tener 128 componentes.")
    left_norm = math.sqrt(sum(component * component for component in left))
    right_norm = math.sqrt(sum(component * component for component in right))
    if left_norm <= 1e-8 or right_norm <= 1e-8:
        raise ValueError("No se puede comparar un vector de voz vacío.")
    similarity = sum(a * b for a, b in zip(left, right)) / (left_norm * right_norm)
    return 1.0 - max(-1.0, min(1.0, similarity))


def create_voice_profile(samples: Sequence[Sequence[float]]) -> dict[str, object]:
    if len(samples) != ENROLLMENT_SAMPLES:
        raise ValueError(f"Se necesitan {ENROLLMENT_SAMPLES} muestras de voz.")
    normalized = []
    for sample in samples:
        vector = normalize_embedding(list(sample), MIN_SPEAKER_FRAMES)
        if vector is None:
            raise ValueError("Una muestra de voz está incompleta o no es válida.")
        normalized.append(vector)

    centroid = [
        sum(sample[index] for sample in normalized)
        for index in range(VECTOR_SIZE)
    ]
    magnitude = math.sqrt(sum(component * component for component in centroid))
    if magnitude <= 1e-8:
        raise ValueError("Las muestras de voz no permiten crear un perfil.")
    template = [component / magnitude for component in centroid]
    distances = [cosine_distance(sample, template) for sample in normalized]
    max_distance = max(distances)
    if max_distance > MAX_ENROLLMENT_DISTANCE:
        raise ValueError(
            "Las muestras son demasiado diferentes. Grábalas de nuevo en un lugar silencioso.")

    return {
        "version": 1,
        "template": template,
        "threshold": min(MAX_MATCH_DISTANCE, max_distance + MATCH_DISTANCE_MARGIN),
        "sampleCount": ENROLLMENT_SAMPLES,
    }


def matches_voice_profile(
    profile: object,
    embedding: object,
    frames: object,
) -> bool:
    if not isinstance(profile, dict) or profile.get("version") != 1:
        return False
    template = normalize_embedding(profile.get("template"), MIN_SPEAKER_FRAMES)
    candidate = normalize_embedding(embedding, frames)
    threshold = profile.get("threshold")
    if (template is None or candidate is None
            or type(threshold) not in {int, float}
            or not math.isfinite(threshold)
            or threshold < 0 or threshold > MAX_MATCH_DISTANCE):
        return False
    return cosine_distance(template, candidate) <= threshold
