"""Windows sign-in startup registration for AURA Desktop."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
VALUE_NAME = "AURA Desktop"


def startup_command() -> str:
    """Build a quoted, hidden launch command for this source or frozen app."""
    if getattr(sys, "frozen", False):
        executable = Path(sys.executable)
        arguments = [str(executable), "--windows-sign-in"]
    else:
        interpreter = Path(sys.executable)
        windowed_interpreter = interpreter.with_name("pythonw.exe")
        if windowed_interpreter.is_file():
            interpreter = windowed_interpreter
        entrypoint = Path(__file__).resolve().parents[1] / "run_aura.py"
        arguments = [str(interpreter), str(entrypoint), "--windows-sign-in"]
    return subprocess.list2cmdline(arguments)


def set_windows_startup(enabled: bool) -> None:
    """Create or remove the current user's Windows Run entry."""
    if os.name != "nt":
        raise RuntimeError("El inicio con Windows solo está disponible en Windows.")
    import winreg

    if enabled:
        with winreg.CreateKeyEx(
                winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(
                key, VALUE_NAME, 0, winreg.REG_SZ, startup_command())
        return

    try:
        with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, RUN_KEY, 0,
                winreg.KEY_SET_VALUE) as key:
            try:
                winreg.DeleteValue(key, VALUE_NAME)
            except FileNotFoundError:
                pass
    except FileNotFoundError:
        pass
