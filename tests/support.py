"""Helpers shared by test modules (nothing Aura imports at runtime)."""

import contextlib
import os

#: Aura never reads secrets from anywhere else; here we list the documented
#: env fallbacks so tests keep the user's real machine out of the picture.
AURA_ENV_KEYS = (
    "AURA_GROQ_API_KEY",
    "AURA_OPENROUTER_API_KEY",
    "AURA_ELEVENLABS_API_KEY",
)


@contextlib.contextmanager
def without_env_keys():
    """Temporarily remove Aura API keys from the environment.

    Tests that simulate "sin clave" must not depend on the developer's real
    machine (env vars set in the shell). This makes the suite pass identically
    with and without them, without touching other variables.
    """
    saved = {key: os.environ.pop(key)
             for key in AURA_ENV_KEYS if key in os.environ}
    try:
        yield
    finally:
        os.environ.update(saved)
