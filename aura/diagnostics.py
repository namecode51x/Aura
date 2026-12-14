"""Formatting for local Aura health checks."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Sequence


class CheckState(str, Enum):
    OK = "OK"
    REVIEW = "REVISAR"
    INFO = "INFO"


@dataclass(frozen=True)
class DiagnosticCheck:
    name: str
    state: CheckState
    detail: str


def format_report(checks: Sequence[DiagnosticCheck]) -> tuple[str, str]:
    if not checks:
        raise ValueError("El diagnóstico necesita al menos una comprobación.")

    issues = sum(check.state is CheckState.REVIEW for check in checks)
    if issues:
        summary = f"Detecté {issues} punto(s) para revisar; te dejé el detalle escrito."
        headline = f"Detecté {issues} punto(s) que conviene revisar."
    else:
        summary = (
            "Las comprobaciones locales no detectaron problemas. "
            "No probé micrófono ni conexión externa."
        )
        headline = "Las comprobaciones locales no detectaron problemas."

    lines = [
        "Revisión local de Aura",
        headline,
        "",
    ]
    lines.extend(
        f"{check.state.value} · {check.name}: {check.detail}"
        for check in checks
    )
    lines.extend((
        "",
        "No capturé audio ni hice llamadas externas.",
    ))
    return "\n".join(lines), summary
