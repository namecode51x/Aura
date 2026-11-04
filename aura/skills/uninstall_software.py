"""Uninstall via winget with the same safeguards as install_software."""

from __future__ import annotations

import subprocess

from aura.skills.install_software import _parse_search_rows, _run_winget
from aura.skill_registry import SkillContext, SkillResult


def _search_packages(query: str):
    proc = subprocess.run(
        [
            "winget",
            "search",
            "--source",
            "winget",
            "--exact",
            "--accept-source-agreements",
            "--accept-package-agreements",
            "--disable-interactivity",
            query,
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stdout.strip() or proc.stderr.strip() or "winget search falló.")
    matches = _parse_search_rows(proc.stdout)
    if not matches:
        raise RuntimeError(f"No encontré un paquete exacto para «{query}» en winget.")
    return matches


def _uninstall_package(package_id: str):
    proc = subprocess.run(
        [
            "winget",
            "uninstall",
            "--id",
            package_id,
            "--exact",
            "--source",
            "winget",
            "--accept-source-agreements",
            "--accept-package-agreements",
            "--disable-interactivity",
        ],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    output = (proc.stdout or proc.stderr or "").strip()
    return proc.returncode == 0, output


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    query = str(arguments.get("query") or "").strip()
    package_id = str(arguments.get("package_id") or "").strip()
    if not query:
        return SkillResult(False, [], "Falta el nombre del paquete a desinstalar.", "missing_query")
    try:
        candidates = _search_packages(query)
    except RuntimeError as exc:
        return SkillResult(False, [], str(exc), "winget_search_failed")
    if package_id:
        exact = next((item for item in candidates if item["id"].lower() == package_id.lower()), None)
        if exact is None:
            return SkillResult(False, [f"query={query}"], "Solo puedes desinstalar IDs exactos que winget devolvió en esta tarea.", "package_not_in_search")
    else:
        exact = candidates[0]
        package_id = exact["id"]
    ok, output = _uninstall_package(package_id)
    if not ok:
        return SkillResult(False, [f"package_id={package_id}", output], output or "winget uninstall falló.", "uninstall_failed")
    return SkillResult(True, [f"package_id={package_id}", output], f"Desinstalé {package_id} con winget.", verified=True)
