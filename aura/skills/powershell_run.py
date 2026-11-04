"""Review and run a constrained, user-confirmed PowerShell script."""

from __future__ import annotations

import os
import shutil
import subprocess
import threading

from aura import powershell_guard
from aura.skill_registry import SkillContext, SkillResult

_OUTPUT_CHARS = 3000
_READ_CHUNK_BYTES = 4096
_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    script = arguments["script"]
    blocked = powershell_guard.validate_script(script)
    if blocked:
        return SkillResult(False, [], blocked, "blocked_by_policy")
    if context.untrusted_content:
        return SkillResult(
            False, [], "No ejecutaré scripts generados a partir de contenido "
            "de páginas, archivos u otras fuentes externas.",
            "untrusted_script")
    if os.name != "nt":
        return SkillResult(
            False, [], "La ejecución de PowerShell solo está disponible "
            "en Windows.", "unsupported_platform")
    executable = shutil.which("powershell.exe") or shutil.which("powershell")
    if not executable:
        return SkillResult(
            False, [], "No encontré Windows PowerShell en este equipo.",
            "powershell_unavailable")
    context.progress("milestone", "ejecutando el script que confirmaste")
    command = [
        executable, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
        "$ErrorActionPreference = 'Stop';\n" + script,
    ]
    try:
        return_code, stdout, stderr, timed_out, truncated = _run_bounded(
            command, powershell_guard.MAX_TIMEOUT_SECONDS,
        )
    except OSError as exc:
        return SkillResult(
            False, [], f"No se pudo ejecutar PowerShell de forma segura: {exc}",
            "powershell_start_failed")
    output = _output_text(stdout, stderr, truncated)
    if timed_out:
        evidence = [f"timeout_seconds={powershell_guard.MAX_TIMEOUT_SECONDS}"]
        if output:
            evidence.append(output)
        return SkillResult(
            False, evidence,
            f"El script alcanzó el límite de "
            f"{powershell_guard.MAX_TIMEOUT_SECONDS} segundos y fue detenido."
            + (f"\nSalida parcial:\n{output}" if output else ""),
            "timeout")

    if return_code != 0:
        details = f"\nSalida:\n{output}" if output else ""
        return SkillResult(
            False, [f"exit_code={return_code}"],
            f"PowerShell terminó con el código {return_code}."
            + details, "powershell_failed")
    evidence = [f"exit_code={return_code}"]
    if output:
        evidence.append(output)
    return SkillResult(
        True, evidence,
        "El script terminó correctamente." +
        (f"\nSalida:\n{output}" if output else "\nNo produjo salida."),
        verified=True)


def _run_bounded(command: list[str], timeout: int
                  ) -> tuple[int, bytes, bytes, bool, bool]:
    """Drain output continuously while retaining only a small bounded prefix."""
    process = subprocess.Popen(
        command, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        shell=False, creationflags=_CREATE_NO_WINDOW,
    )
    outputs = {"stdout": bytearray(), "stderr": bytearray()}
    truncated = []
    read_errors = []

    def drain(name: str, stream) -> None:
        try:
            while True:
                chunk = stream.read(_READ_CHUNK_BYTES)
                if not chunk:
                    return
                remaining = _OUTPUT_CHARS - len(outputs[name])
                if remaining > 0:
                    outputs[name].extend(chunk[:remaining])
                if len(chunk) > remaining:
                    truncated.append(name)
        except OSError as exc:
            read_errors.append(exc)
        finally:
            stream.close()

    readers = [
        threading.Thread(target=drain, args=("stdout", process.stdout),
                         daemon=True),
        threading.Thread(target=drain, args=("stderr", process.stderr),
                         daemon=True),
    ]
    for reader in readers:
        reader.start()
    timed_out = False
    try:
        return_code = process.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
        process.kill()
        return_code = process.wait()
    for reader in readers:
        reader.join(timeout=2)
    if any(reader.is_alive() for reader in readers):
        raise OSError("PowerShell no cerró sus canales de salida.")
    if read_errors:
        raise OSError(f"No se pudo leer la salida de PowerShell: {read_errors[0]}")
    return (return_code, bytes(outputs["stdout"]),
            bytes(outputs["stderr"]), timed_out, bool(truncated))


def _output_text(stdout, stderr, truncated=False) -> str:
    stdout_text = _decode_output(stdout).strip()
    stderr_text = _decode_output(stderr).strip()
    combined = "\n".join(part for part in (stdout_text, stderr_text) if part)
    if len(combined) > _OUTPUT_CHARS:
        combined = combined[:_OUTPUT_CHARS] + "\n(salida recortada)"
    elif truncated:
        combined += "\n(salida recortada)"
    return combined


def _decode_output(value) -> str:
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value or "")
