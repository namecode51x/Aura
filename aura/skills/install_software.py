"""Install or present software via winget in a controlled, audited way.

Security model:
- Only `winget` is used; no direct URL or .exe execution is allowed.
- The user must choose an exact package ID returned by `winget search` in the
  same task.
- Risk is 3 and uses the exact confirmation string template from the manifest.
"""

from __future__ import annotations

import re
import shutil
import subprocess

from aura.skill_registry import SkillContext, SkillResult

_WINGET_ARGS = (
    "--accept-source-agreements",
    "--accept-package-agreements",
    "--disable-interactivity",
)


def _winget_executable() -> str:
    candidate = shutil.which("winget")
    if candidate:
        return candidate
    raise FileNotFoundError("No encontré winget.exe en este equipo.")


def _run_winget(args: list[str]) -> tuple[int, str, str]:
    exe = _winget_executable()
    proc = subprocess.run(
        [exe, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return proc.returncode, proc.stdout.strip(), proc.stderr.strip()


def _parse_search_rows(output: str) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    if not output:
        return rows
    lines = [line.rstrip() for line in output.splitlines()]
    for line in lines:
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.lower().startswith("name") and "id" in stripped.lower():
            continue
        if "No package found" in stripped or "0 matches" in stripped:
            continue
        match = re.match(
            r"^(?P<name>.+?)\s+(?P<id>[A-Za-z0-9][A-Za-z0-9.-]*)\s+"
            r"(?P<version>[^\s]+)\s+(?P<source>[^\s]+)\s*$",
            stripped,
        )
        if match is None:
            continue
        name = match.group("name").strip()
        package_id = match.group("id").strip()
        version = match.group("version").strip()
        source = match.group("source").strip()
        if not package_id or package_id.startswith("--"):
            continue
        rows.append({
            "name": name,
            "id": package_id,
            "version": version,
            "source": source,
        })
    seen: set[str] = set()
    deduped: list[dict[str, str]] = []
    for row in rows:
        key = row["id"].lower()
        if key in seen:
            continue
        seen.add(key)
        deduped.append(row)
    return deduped


def _search_packages(query: str) -> list[dict[str, str]]:
    return_code, stdout, stderr = _run_winget([
        "search",
        "--source",
        "winget",
        "--exact",
        * _WINGET_ARGS,
        query,
    ])
    if return_code != 0:
        detail = stdout or stderr or "winget search falló."
        raise RuntimeError(detail)
    matches = _parse_search_rows(stdout)
    if not matches:
        raise RuntimeError(f"No encontré un paquete exacto para «{query}» en winget.")
    return matches


def _install_package(package_id: str) -> tuple[bool, str, list[str]]:
    command = [
        "install",
        "--id",
        package_id,
        "--exact",
        "--source",
        "winget",
        * _WINGET_ARGS,
    ]
    return_code, stdout, stderr = _run_winget(command)
    output = stdout or stderr or ""
    success = return_code == 0
    evidence = [f"return_code={return_code}"]
    if output:
        evidence.append(output[:4000])
    return success, output, evidence


def _verify_package(package_id: str) -> tuple[bool, str]:
    return_code, stdout, stderr = _run_winget([
        "list",
        "--id",
        package_id,
        "--exact",
        "--source",
        "winget",
    ])
    output = (stdout or stderr or "").strip()
    if return_code != 0:
        return False, output or "winget list no encontró el paquete."
    return "No installed packages found" not in output and package_id.lower() in output.lower(), output


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    query = str(arguments.get("query") or "").strip()
    package_id = str(arguments.get("package_id") or "").strip()
    if not query:
        return SkillResult(False, [], "Falta la búsqueda del programa a instalar.", "missing_query")
    try:
        candidates = _search_packages(query)
    except (FileNotFoundError, RuntimeError) as exc:
        return SkillResult(False, [], str(exc), "winget_search_failed")

    if package_id:
        exact = next((item for item in candidates if item["id"].lower() == package_id.lower()), None)
        if exact is None:
            approved = ", ".join(item["id"] for item in candidates[:5])
            return SkillResult(
                False,
                [f"query={query}", f"candidates={approved}"],
                "Solo puedes instalar IDs exactos que winget devolvió en esta misma tarea.",
                "package_not_in_search",
            )
        selected = exact
    else:
        selected = candidates[0]
        package_id = selected["id"]

    summary = (
        f"winget encontró: {selected['name']} ({selected['id']}), "
        f"versión {selected['version']}, origen {selected['source']}."
    )
    evidence = [
        f"query={query}",
        f"package_id={package_id}",
        f"name={selected['name']}",
        f"version={selected['version']}",
        f"source={selected['source']}",
    ]
    context.progress("milestone", summary)
    ok, output, install_evidence = _install_package(package_id)
    evidence.extend(install_evidence)
    if not ok:
        return SkillResult(False, evidence, output or "winget install terminó con error.", "install_failed")
    verified, verify_text = _verify_package(package_id)
    if not verified:
        return SkillResult(
            False,
            evidence + [f"verification={verify_text or 'sin salida'}"],
            f"La instalación de {package_id} devolvió un resultado ambiguo; no la doy por verificada.",
            "install_not_verified",
        )
    return SkillResult(
        True,
        evidence + [f"verification={verify_text[:2000]}"],
        summary + f" La instalación de {package_id} quedó verificada con winget list.",
        verified=True,
    )
