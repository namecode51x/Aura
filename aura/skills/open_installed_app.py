"""Fuzzy launch-by-name using the local Windows application catalog."""

from __future__ import annotations

from aura.app_catalog import _AMBIGUITY_MARGIN
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    app = context.data.get("app")
    if app is None:
        return SkillResult(False, [], "El catálogo de aplicaciones no está disponible.",
                           "app_unavailable")
    known = app.apps.resolve(arguments["name"])
    if known is not None:
        try:
            app.apps.launch(arguments["name"])
        except Exception as exc:
            return SkillResult(False, [], f"No pude abrir {known.name}: {exc}",
                               "launch_failed")
        return SkillResult(True, [f"app={known.name}"],
                           f"Abriendo {known.name}.", verified=True)

    matches = app._installed_apps().match(arguments["name"])
    if not matches:
        return SkillResult(False, [],
                           f"No encontré una aplicación instalada llamada «{arguments['name']}».",
                           "app_not_found")
    best, score = matches[0]
    alternatives = [(item, rank) for item, rank in matches[1:]
                    if score - rank <= _AMBIGUITY_MARGIN]
    if score < 0.58 or alternatives:
        names = [best.name, *(item.name for item, _ in alternatives)]
        return SkillResult(
            False, names,
            "Encontré varias opciones o no tengo suficiente certeza: "
            + ", ".join(f"«{name}»" for name in names)
            + ". Dime cuál quieres abrir.",
            "ambiguous_app")
    try:
        app._launch_installed_app(best)
    except (OSError, ValueError) as exc:
        return SkillResult(False, [], f"No pude abrir {best.name}: {exc}",
                           "launch_failed")
    return SkillResult(True, [f"app={best.name}", f"kind={best.kind}"],
                       f"Abriendo {best.name}.", verified=True)
