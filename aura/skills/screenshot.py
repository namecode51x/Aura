"""Capture a screenshot locally without uploading it."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from aura import screen
from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    try:
        image = screen.capture()
        folder = Path.home() / "Pictures" / "Aura Captures"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / ("Aura-" + datetime.now().strftime("%Y%m%d-%H%M%S")
                         + ".jpg")
        path.write_bytes(image)
    except (OSError, screen.ScreenUnavailable) as exc:
        return SkillResult(False, [], f"No pude guardar la captura: {exc}",
                           "screenshot_failed")
    return SkillResult(True, [str(path)],
                       f"Captura guardada localmente en {path}.",
                       verified=True)
