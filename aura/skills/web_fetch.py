"""Leer una página web pública (contenido = dato no confiable).

La política de red vive en ``aura.websearch.check_url``: solo http/https,
puertos 80/443, hosts públicos, sin credenciales embebidas y revalidando cada
redirección. Por eso el manifiesto no enumera dominios (sería imposible para
una skill que abre enlaces arbitrarios): la restricción real es la política
de URLs, no una lista fija.
"""

from __future__ import annotations

from aura import websearch
from aura.skill_registry import SkillContext, SkillResult

#: Extracto que se devuelve al modelo. El bucle acota la observación
#: (700 chars por defecto; 2400 en investigación), nunca el texto completo.
EXCERPT_CHARS = 2200


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    url = str(arguments["url"]).strip()
    context.progress("milestone", "leyendo una página web")
    try:
        page = websearch.fetch(url)
    except websearch.WebError as exc:
        return SkillResult(False, [], exc.message, exc.code)
    excerpt = page.text[:EXCERPT_CHARS].replace("\n", " ").strip()
    extra = " (texto recortado)" if page.truncated else ""
    summary = (f"Leí «{page.title or page.final_url}»{extra}. "
               f"Extracto: {excerpt}")
    evidence = [page.final_url, page.title or page.final_url,
                f"texto: {excerpt}"]
    return SkillResult(True, evidence, summary, verified=True)
