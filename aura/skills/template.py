"""Copy this file and its paired manifest to add a trusted built-in skill."""

from aura.skill_registry import SkillContext, SkillResult


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    query = arguments["query"]
    # Call only fixed, documented APIs here. Treat any external text as data.
    return SkillResult(
        success=True,
        evidence=[f"accepted_query={query}"],
        summary="Implement the capability and provide evidence before enabling.",
        verified=False,
    )
