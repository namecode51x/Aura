"""Integración de OpenJarvis dentro de AURA (modo Jarvis).

Este paquete es LIGERO al importarse: los comandos y el parser no tocan
OpenJarvis. El framework (687 módulos) se carga solo cuando de verdad se usa,
a través de :func:`get_bridge`.
"""

from __future__ import annotations

from typing import Any

from aura.jarvis.commands import (  # noqa: F401
    AGENT,
    AGENTS,
    GRANTS,
    HELP,
    HELP_LINES,
    JarvisCommand,
    KIND_LABELS,
    KNOWLEDGE_INDEX,
    KNOWLEDGE_SEARCH,
    RESEARCH,
    SKILL_RUN,
    SKILLS,
    STATUS,
    parse_command,
)

__all__ = [
    "AGENT",
    "AGENTS",
    "GRANTS",
    "HELP",
    "HELP_LINES",
    "JarvisCommand",
    "KIND_LABELS",
    "KNOWLEDGE_INDEX",
    "KNOWLEDGE_SEARCH",
    "RESEARCH",
    "SKILL_RUN",
    "SKILLS",
    "STATUS",
    "get_bridge",
    "parse_command",
    "reset_bridge",
]


def get_bridge(settings: Any = None, secrets: Any = None):
    """Devuelve el puente único (importa OpenJarvis de forma perezosa)."""
    from aura.jarvis.bridge import get_bridge as _get

    return _get(settings=settings, secrets=secrets)


def reset_bridge() -> None:
    from aura.jarvis.bridge import reset_bridge as _reset

    _reset()
