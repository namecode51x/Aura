"""Typed, conservative boundary for local Windows control.

The broker accepts already-discovered application targets only. It never
accepts model-generated commands, arbitrary shell strings, or external URLs.
"""

from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Callable


class BrokerError(ValueError):
    """Raised when a Windows control request is outside the broker policy."""


class TargetKind(str, Enum):
    SHORTCUT = "shortcut"
    STORE = "store"
    STEAM = "steam"


@dataclass(frozen=True)
class LaunchTarget:
    name: str
    target: str
    kind: TargetKind | str


_SAFE_NAME = re.compile(r"^[^\x00-\x1f\x7f]{1,200}$")
_STORE_ID = re.compile(r"^[A-Za-z0-9_.-]+![A-Za-z0-9_.-]+$")
_STEAM_URI = re.compile(r"^steam://rungameid/[0-9]+$")


class WindowsControlBroker:
    """Allowlisted adapter for launching discovered local applications."""

    def __init__(self, *, startfile: Callable[[str], None] | None = None,
                 runner: Callable = subprocess.run) -> None:
        self._startfile = startfile or os.startfile
        self._runner = runner

    @staticmethod
    def validate_target(target: LaunchTarget) -> None:
        if not isinstance(target, LaunchTarget):
            raise BrokerError("El objetivo no tiene un contrato tipado.")
        if not isinstance(target.name, str) or not _SAFE_NAME.fullmatch(target.name):
            raise BrokerError("El nombre de la aplicación no es válido.")
        kind = TargetKind(target.kind)
        if not isinstance(target.target, str) or not target.target.strip():
            raise BrokerError("El destino de la aplicación está vacío.")
        if any(ord(char) < 32 for char in target.target):
            raise BrokerError("El destino contiene caracteres de control.")
        if kind is TargetKind.SHORTCUT:
            path = Path(target.target)
            if path.suffix.casefold() != ".lnk":
                raise BrokerError("Solo se permiten accesos directos descubiertos.")
        elif kind is TargetKind.STORE:
            if not _STORE_ID.fullmatch(target.target):
                raise BrokerError("El identificador de la Tienda no es válido.")
        elif kind is TargetKind.STEAM:
            if not _STEAM_URI.fullmatch(target.target):
                raise BrokerError("Solo se permite el URI de Steam descubierto.")

    def launch(self, target: LaunchTarget) -> None:
        self.validate_target(target)
        kind = TargetKind(target.kind)
        if kind in {TargetKind.SHORTCUT, TargetKind.STEAM}:
            self._startfile(target.target)
            return
        completed = self._runner(
            ["explorer.exe", "shell:AppsFolder\\" + target.target],
            capture_output=True, text=True, timeout=15, shell=False)
        if getattr(completed, "returncode", 1) != 0:
            raise OSError("Windows no pudo abrir la aplicación de la Tienda.")
