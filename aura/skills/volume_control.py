"""Set the Windows master output volume to a precise percentage."""

from aura.skill_registry import SkillContext, SkillResult
from aura.windows_audio import set_master_volume


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    percent = arguments["percent"]
    try:
        set_master_volume(percent)
    except (OSError, ValueError) as exc:
        return SkillResult(False, [], f"No pude ajustar el volumen: {exc}",
                           "volume_failed")
    return SkillResult(True, [f"volume_percent={percent}"],
                       f"Volumen ajustado al {percent}%.", verified=True)
