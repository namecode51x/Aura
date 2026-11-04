"""Investigar un tema: envoltorio ligero de deep_research para chat rápido.

No duplica nada: delega en la skill deep_research (mismo bucle del agente,
mismas skill de lectura, mismos topes) con menos páginas cuando piden una
búsqueda rápida. La diferencia está en el nombre de la habilidad que escucha
el usuario, no en otra tubería.
"""

from __future__ import annotations

from aura.skills import deep_research
from aura.skill_registry import SkillContext, SkillResult

#: páginas máximas por nivel de profundidad
_DEPTH_LIMITS = {"rápida": 2, "normal": 4}


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    topic = str(arguments["topic"]).strip()
    depth = str(arguments.get("depth") or "normal").strip().lower()
    if depth not in _DEPTH_LIMITS:
        depth = "normal"
    max_sources = _DEPTH_LIMITS[depth]

    context.progress("milestone",
                     f"investigando «{topic}» (profundidad {depth})")
    base = deep_research.execute(
        {"question": topic, "max_sources": max_sources}, context)

    # La investigación ya devuelve mensajes honestos; solo ajustamos cabecera.
    if base.success and base.verified:
        base.summary = f"Investigación de «{topic}» ({depth}):\n{base.summary}"
    return base
