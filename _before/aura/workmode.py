"""Sesión de trabajo y cierre de jornada ("es hora de trabajar" / "finalizar tarea").

Dos acciones que el usuario pide hablando:
    - work_mode : abre su entorno de trabajo (VS Code por defecto) y cierra
      lo que distrae (navegadores, Discord, Spotify...).
    - wrap_up   : además cierra el entorno de trabajo, para dejar el PC
      limpio y no quedarse "a media máquina".

Reglas de seguridad (esto cierra programas DE VERDAD, sin vuelta atrás):
    - Cierre SUAVE: `taskkill /IM <exe>` SIN /F manda WM_CLOSE; una app con
      cambios sin guardar puede preguntar antes de cerrar. Nunca /F.
    - Nunca se tocan procesos del sistema ni Aura misma (python.exe de este
      proceso, explorer.exe/shell de Windows, svchost...).
    - Las listas viven en settings['work_session']; nada escondido. Un alias
      que no exista en la máquina se reporta como "no estaba abierta", no
      como éxito falso.
    - Todo intento queda auditado por quien llama (app.py).
"""

from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, Sequence

MODES = ("work", "wrap_up")

DEFAULT_WORK_SESSION = {
    "enabled": True,
    # Alias de la allowlist de apps (aura.launcher) que se abren al empezar.
    "open_apps": ["vscode"],
    # Procesos de ocio que se cierran al empezar a trabajar.
    "close_on_work": [
        "Discord.exe", "Spotify.exe", "Steam.exe", "EpicGamesLauncher.exe",
        "Telegram.exe", "WhatsApp.exe", "Battle.net.exe",
    ],
    # Los navegadores distraen igual: se controlan aparte para poder apagar
    # solo esto sin tocar el resto de la lista.
    "close_browsers_on_work": True,
    "browsers": [
        "chrome.exe", "brave.exe", "msedge.exe", "firefox.exe",
        "opera.exe", "vivaldi.exe",
    ],
    # Se cierra ADEMÁS al finalizar la jornada (el entorno de trabajo).
    "close_on_wrap_up": ["Code.exe"],
    # Durante el trabajo NUNCA se cierran: son parte del escritorio.
    "keep_open": [
        "explorer.exe", "WindowsTerminal.exe", "wt.exe", "cmd.exe",
        "powershell.exe", "pwsh.exe",
    ],
}

# Procesos que jamás se cierran, pase lo que pase en settings.
HARD_PROTECTED = frozenset({
    "explorer.exe", "svchost.exe", "csrss.exe", "winlogon.exe", "dwm.exe",
    "services.exe", "lsass.exe", "wininit.exe", "smss.exe", "taskhostw.exe",
    "system", "system idle process", "registry", "memory compression",
})


@dataclass
class WorkPlan:
    mode: str
    open_apps: list[str] = field(default_factory=list)
    close: list[str] = field(default_factory=list)


@dataclass
class CloseReport:
    closed: list[str] = field(default_factory=list)
    not_running: list[str] = field(default_factory=list)
    protected: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)


def normalize_exe(name: str) -> str:
    """Nombre de proceso comparable: minúsculas, con .exe, sin rutas."""
    clean = (name or "").strip().strip('"').strip()
    if not clean:
        return ""
    clean = Path(clean).name.lower()
    if not clean.endswith(".exe") and "." not in clean:
        clean += ".exe"
    return clean


def self_process_names() -> set[str]:
    """Nombres con los que corre Aura MISMA: jamás se cierran."""
    names = {"aura.exe"}
    try:
        names.add(Path(sys.executable).name.lower())
    except Exception:                       # pragma: no cover - defensivo
        pass
    try:
        names.add(Path(sys.argv[0] or "").name.lower())
    except Exception:                       # pragma: no cover - defensivo
        pass
    return {name for name in names if name}


def protected_names(*extra: Iterable[str]) -> set[str]:
    names = set(HARD_PROTECTED) | self_process_names()
    for group in extra:
        for item in group or ():
            normalized = normalize_exe(item)
            if normalized:
                names.add(normalized)
    return names


def _unique(items: Iterable[str]) -> list[str]:
    seen: set[str] = set()
    result: list[str] = []
    for item in items:
        normalized = normalize_exe(item)
        if normalized and normalized not in seen:
            seen.add(normalized)
            result.append(normalized)
    return result


def build_plan(raw: dict | None, mode: str) -> WorkPlan | None:
    """Plan de la sesión desde settings['work_session'] (None = apagado)."""
    if mode not in MODES:
        raise ValueError(f"modo desconocido: {mode}")
    config = dict(DEFAULT_WORK_SESSION)
    for key, value in (raw or {}).items():
        config[key] = value
    if not config.get("enabled", True):
        return None

    desired: list[str] = list(config.get("close_on_work") or [])
    if config.get("close_browsers_on_work", True):
        desired.extend(config.get("browsers") or [])
    explicit_wrap: set[str] = {
        normalize_exe(item) for item in config.get("close_on_wrap_up") or []
        if normalize_exe(item)
    }
    if mode == "wrap_up":
        desired.extend(config.get("close_on_wrap_up") or [])

    hard = protected_names()          # sistema + Aura misma: intocables
    keep = {normalize_exe(item) for item in config.get("keep_open") or []}
    keep.discard("")
    close: list[str] = []
    for name in _unique(desired):
        if name in hard:
            continue
        # Al empezar se respeta keep_open; al cerrar la jornada solo protege
        # lo que no esté pedido EXPLÍCITAMENTE en close_on_wrap_up.
        if name in keep and (mode == "work" or name not in explicit_wrap):
            continue
        close.append(name)

    open_apps = []
    if mode == "work":
        open_apps = [str(item).strip()
                     for item in config.get("open_apps") or []
                     if str(item).strip()]
    return WorkPlan(mode=mode, open_apps=open_apps, close=close)


def parse_tasklist(csv_text: str) -> set[str]:
    """Primera columna de `tasklist /FO CSV /NH` (nombres de imagen)."""
    names: set[str] = set()
    for line in (csv_text or "").splitlines():
        line = line.strip()
        if not line.startswith('"'):
            continue
        first = line.split('","', 1)[0].strip('"').strip()
        if first:
            names.add(first.lower())
    return names


def running_processes(runner: Callable[..., object] | None = None) -> set[str] | None:
    """Nombres de procesos vivos, o None si Windows no los pudo listar."""
    run = runner or subprocess.run
    try:
        proc = run(["tasklist", "/FO", "CSV", "/NH"],
                   capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return None
    if getattr(proc, "returncode", 1) != 0:
        return None
    return parse_tasklist(getattr(proc, "stdout", "") or "")


def close_processes(names: Sequence[str], *,
                    runner: Callable[..., object] | None = None,
                    protected: Iterable[str] | None = None,
                    running: set[str] | None = None) -> CloseReport:
    """Cierra cada proceso con WM_CLOSE (sin /F). Nunca lanza."""
    run = runner or subprocess.run
    guard = {normalize_exe(item) for item in
             (protected if protected is not None else protected_names())}
    report = CloseReport()
    for name in _unique(names):
        if name in guard:
            report.protected.append(name)
            continue
        if running is not None and name not in running:
            report.not_running.append(name)
            continue
        try:
            proc = run(["taskkill", "/IM", name],
                       capture_output=True, text=True, timeout=15)
        except (OSError, subprocess.SubprocessError):
            report.failed.append(name)
            continue
        code = getattr(proc, "returncode", 1)
        if code == 0:
            report.closed.append(name)
        elif code == 128:          # taskkill: el proceso no existe
            report.not_running.append(name)
        else:
            report.failed.append(name)
    return report
