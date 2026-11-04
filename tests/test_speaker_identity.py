import math
import random

import pytest

from aura.speaker_identity import (
    ENROLLMENT_SAMPLES,
    MIN_SPEAKER_FRAMES,
    VECTOR_SIZE,
    create_voice_profile,
    matches_voice_profile,
    normalize_embedding,
)


def _unit_vector(seed: int, noise: float = 0.0) -> list[float]:
    randomizer = random.Random(seed)
    vector = [1.0 if index == 0 else 0.0 for index in range(VECTOR_SIZE)]
    vector = [component + randomizer.uniform(-noise, noise) for component in vector]
    magnitude = math.sqrt(sum(component * component for component in vector))
    return [component / magnitude for component in vector]


def test_normalizes_only_valid_long_speaker_embeddings():
    vector = [2.0] + [0.0] * (VECTOR_SIZE - 1)

    assert normalize_embedding(vector, MIN_SPEAKER_FRAMES) == [1.0] + [0.0] * (VECTOR_SIZE - 1)
    assert normalize_embedding(vector, MIN_SPEAKER_FRAMES - 1) is None
    assert normalize_embedding(vector[:-1], MIN_SPEAKER_FRAMES) is None
    assert normalize_embedding([float("nan")] + vector[1:], MIN_SPEAKER_FRAMES) is None


def test_builds_and_matches_a_profile_from_consistent_samples():
    samples = [_unit_vector(seed, noise=0.01) for seed in range(ENROLLMENT_SAMPLES)]
    profile = create_voice_profile(samples)

    assert profile["sampleCount"] == ENROLLMENT_SAMPLES
    assert matches_voice_profile(profile, _unit_vector(99, noise=0.015), MIN_SPEAKER_FRAMES)
    assert not matches_voice_profile(profile, [0.0, 1.0] + [0.0] * (VECTOR_SIZE - 2), MIN_SPEAKER_FRAMES)
    assert not matches_voice_profile(profile, samples[0], MIN_SPEAKER_FRAMES - 1)


def test_profile_creation_rejects_inconsistent_samples():
    samples = [_unit_vector(seed) for seed in range(ENROLLMENT_SAMPLES - 1)]
    samples.append([0.0, 1.0] + [0.0] * (VECTOR_SIZE - 2))

    with pytest.raises(ValueError, match="demasiado diferentes"):
        create_voice_profile(samples)


def test_profile_creation_requires_exact_sample_count():
    with pytest.raises(ValueError, match="Se necesitan 5"):
        create_voice_profile([_unit_vector(seed) for seed in range(4)])
