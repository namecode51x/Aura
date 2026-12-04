"""Skill de clima: consulta Open-Meteo a través del HTTP SSRF seguro de Aura."""

from __future__ import annotations

from aura import clima_core, websearch
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Consulta cancelada.", "cancelled")
    day = arguments.get("dia", "hoy")
    result = clima_core.consultar_clima(
        str(arguments["lugar"]), day,
        get_json=websearch.fetch_json)
    if not result["ok"]:
        return SkillResult(False, [], result["texto"], "weather_unavailable")
    evidence = [result["fuente_url"], result["fecha"], result["texto"]]
    return SkillResult(True, evidence, result["texto"], verified=bool(result["verified"]))
