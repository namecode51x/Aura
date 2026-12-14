"""Investigar a fondo usando el bucle de agente de Aura (skills registradas).

No crea un registro paralelo: pide al ``SkillRegistry`` de Aura las skills
``web_search`` y ``web_fetch`` y deja que ``aura.agent.AgentLoop`` las use con
sus topes. Las citas se verifican contra las páginas realmente leídas.
"""

from __future__ import annotations

import re

from aura.research import DeepResearcher, ResearchCaps, RESEARCH_SKILLS
from aura.skill_registry import (
    SkillContext,
    SkillExecutor,
    SkillRegistry,
    SkillResult,
)


_YOUTUBE_CONTENT = re.compile(
    r"(?:https?://(?:www\.)?(?:youtube\.com|youtu\.be)/|"
    r"\btranscripci[oó]n\b|\bsubt[ií]tulos\b|"
    r"\b(?:investig\w*|busc\w*|consult\w*|resum\w*|analiz\w*|"
    r"research|search|summariz\w*|analyz\w*)\b.{0,40}\byoutube\b|"
    r"\byoutube\b.{0,30}\b(?:video|vídeo|videos|vídeos)\b|"
    r"\b(?:video|vídeo)\b.{0,35}\b(?:dice|habla|explica|comenta|"
    r"afirma|contenido|resumen|resume|resumir|says|talks|explains|"
    r"claims|summary|summarize)\b|"
    r"\b(?:dice|habla|explica|comenta|afirma|contenido|resumen|"
    r"resume|resumir|says|talks|explains|claims|summary|summarize)\b"
    r".{0,35}\b(?:video|vídeo)\b|"
    r"\b(?:este|ese|el|ultimo|último|this|that|the|latest)\s+"
    r"(?:video|vídeo)\b)",
    re.IGNORECASE,
)


def _requires_youtube(question: str) -> bool:
    return bool(_YOUTUBE_CONTENT.search(question or ""))


def _client(context: SkillContext):
    injected = context.data.get("llm_client")
    if injected is not None:
        return injected
    from aura import config, llm, secrets
    return llm.LLMClient(secrets.SecretStore(), config.Settings())


def _registry(context: SkillContext) -> SkillRegistry:
    injected = context.data.get("skill_registry")
    if isinstance(injected, SkillRegistry):
        return injected
    return SkillRegistry()


def _executor(context: SkillContext, registry: SkillRegistry) -> SkillExecutor:
    injected = context.data.get("skill_executor")
    if isinstance(injected, SkillExecutor):
        return injected
    return SkillExecutor(registry)


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")

    question = str(arguments["question"]).strip()
    max_sources = int(arguments.get("max_sources", 4))
    caps = ResearchCaps(max_fetches=max(1, min(5, max_sources)))
    budget = context.data.get("autonomous_budget")
    if isinstance(budget, dict):
        def bounded_int(name: str, ceiling: int, default: int) -> int:
            value = budget.get(name, default)
            if type(value) is not int:
                return default
            return max(1, min(ceiling, value))

        max_seconds = budget.get("max_seconds", 70.0)
        if (isinstance(max_seconds, (int, float))
                and not isinstance(max_seconds, bool)):
            seconds = max(1.0, min(70.0, float(max_seconds)))
        else:
            seconds = 70.0
        caps = ResearchCaps(
            max_steps=6,
            max_llm_calls=bounded_int("max_llm_calls", 8, 8),
            max_seconds=seconds,
            max_tokens=bounded_int("max_tokens", 14000, 14000),
            per_call_tokens=bounded_int("per_call_tokens", 700, 700),
            max_searches=3,
            max_fetches=max(1, min(5, max_sources)),
        )

    client = _client(context)
    try:
        has_brain = bool(client.has_brain())
    except Exception:
        has_brain = False
    if not has_brain:
        return SkillResult(
            False, [],
            "No hay cerebro configurado: falta la clave de Groq u OpenRouter.",
            "sin_cerebro")

    registry = _registry(context)
    missing = [skill for skill in RESEARCH_SKILLS if skill not in registry.manifests]
    if missing:
        return SkillResult(
            False, [], "Faltan habilidades para investigar: "
            + ", ".join(missing) + ".", "sin_skills")

    context.progress("milestone", "investigando con fuentes")
    researcher = DeepResearcher(registry, _executor(context, registry), client,
                                caps=caps)
    run = researcher.run(question, cancel_event=context.cancel_event,
                         context_data=context.data,
                         require_youtube=_requires_youtube(question))

    if run.status == "cancelled":
        return SkillResult(False, [], "Investigación cancelada.", "cancelled")

    evidence = [source.line() for source in run.sources]
    if not evidence:
        return SkillResult(False, [], run.error or
                           "No pude leer ninguna fuente.", "sin_fuentes")

    if run.status == "partial":
        summary = (run.error + "\n\n" if run.error else "") + run.answer
        return SkillResult(True, evidence, summary, verified=False)

    summary = run.answer
    if run.unverified_citations:
        summary += ("\n\n(Quité enlaces que no leí en esta tarea: "
                    + ", ".join(run.unverified_citations[:5]) + ")")
    context.progress("milestone", "investigación terminada", verified=run.verified,
                     facts={"fuentes": len(evidence)})
    return SkillResult(True, evidence, summary, verified=run.verified)
