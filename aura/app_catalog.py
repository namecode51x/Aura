"""Local Windows app discovery for safe launch-by-name requests."""

from __future__ import annotations

import difflib
import logging
import os
import re
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from aura.launcher import normalize

_START_APPS_SCRIPT = (
    "$ErrorActionPreference='Stop'; "
    "Get-StartApps | Select-Object Name,AppID | ConvertTo-Json -Compress"
)
_STEAM_APP = re.compile(r'"appid"\s+"(?P<id>\d+)"')
_STEAM_NAME = re.compile(r'"name"\s+"(?P<name>[^"]+)"')
_REFRESH_SECONDS = 900
_AMBIGUITY_MARGIN = 0.15
_LOG = logging.getLogger("aura.app_catalog")


@dataclass(frozen=True)
class InstalledApp:
    name: str
    target: str
    kind: str


class InstalledAppCatalog:
    """Cached Start Menu, packaged-app and Steam index."""

    def __init__(self, *, runner: Callable = subprocess.run,
                 startfile: Callable[[str], None] | None = None,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._runner = runner
        self._startfile = startfile or os.startfile
        self._clock = clock
        self._lock = threading.Lock()
        self._apps: list[InstalledApp] = []
        self._refreshed_at = 0.0

    def discover(self, *, force: bool = False) -> list[InstalledApp]:
        with self._lock:
            if (not force and self._apps
                    and self._clock() - self._refreshed_at < _REFRESH_SECONDS):
                return list(self._apps)
            apps: dict[str, InstalledApp] = {}
            for path in self._start_menu_links():
                app = InstalledApp(path.stem, str(path), "shortcut")
                apps.setdefault(normalize(app.name), app)
            for app in self._store_apps():
                apps.setdefault(normalize(app.name), app)
            for app in self._steam_games():
                apps.setdefault(normalize(app.name), app)
            self._apps = sorted(apps.values(), key=lambda item: normalize(item.name))
            self._refreshed_at = self._clock()
            return list(self._apps)

    def match(self, query: str, *, limit: int = 5) -> list[tuple[InstalledApp, float]]:
        key = normalize(query)
        key = re.sub(r"^(?:el|la|los|las|mi|mis)\s+", "", key)
        if not key:
            return []
        scored: list[tuple[InstalledApp, float]] = []
        for app in self.discover():
            name = normalize(app.name)
            score = max(
                difflib.SequenceMatcher(None, key, name).ratio(),
                1.0 if key == name else 0.0,
                0.88 if key in name else 0.0,
            )
            if score >= 0.48:
                scored.append((app, score))
        scored.sort(key=lambda item: (-item[1], normalize(item[0].name)))
        return scored[:max(1, min(int(limit), 10))]

    def launch(self, app: InstalledApp) -> None:
        if app.kind in {"shortcut", "steam"}:
            self._startfile(app.target)
            return
        if app.kind == "store":
            completed = self._runner(
                ["explorer.exe", "shell:AppsFolder\\" + app.target],
                capture_output=True, text=True, timeout=15, shell=False)
            if getattr(completed, "returncode", 1) != 0:
                raise OSError("Windows no pudo abrir la aplicación de la Tienda.")
            return
        raise ValueError("Tipo de aplicación desconocido.")

    @staticmethod
    def _start_menu_links() -> list[Path]:
        roots = []
        appdata = os.environ.get("APPDATA")
        programdata = os.environ.get("PROGRAMDATA")
        if appdata:
            roots.append(Path(appdata) / "Microsoft" / "Windows" /
                         "Start Menu" / "Programs")
        if programdata:
            roots.append(Path(programdata) / "Microsoft" / "Windows" /
                         "Start Menu" / "Programs")
        found: list[Path] = []
        for root in roots:
            try:
                found.extend(path for path in root.rglob("*.lnk")
                             if path.is_file())
            except OSError:
                _LOG.warning("could not enumerate Start Menu shortcuts",
                             exc_info=True)
                continue
        return found

    def _store_apps(self) -> list[InstalledApp]:
        try:
            proc = self._runner(
                ["powershell.exe", "-NoProfile", "-NonInteractive",
                 "-Command", _START_APPS_SCRIPT],
                capture_output=True, text=True, timeout=15, shell=False)
            if getattr(proc, "returncode", 1) != 0:
                _LOG.warning("Get-StartApps returned code %s",
                             getattr(proc, "returncode", "unknown"))
                return []
            raw = (getattr(proc, "stdout", "") or "").strip()
            if not raw:
                return []
            import json

            decoded = json.loads(raw)
            rows = decoded if isinstance(decoded, list) else [decoded]
            return [
                InstalledApp(row["Name"], row["AppID"], "store")
                for row in rows
                if isinstance(row, dict)
                and isinstance(row.get("Name"), str) and row["Name"].strip()
                and isinstance(row.get("AppID"), str) and row["AppID"].strip()
            ]
        except (OSError, subprocess.SubprocessError, ValueError, TypeError):
            _LOG.warning("Get-StartApps index unavailable", exc_info=True)
            return []

    def _steam_games(self) -> list[InstalledApp]:
        roots: set[Path] = set()
        pf86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
        default = pf86 / "Steam"
        try:
            import winreg

            for hive, subkey in (
                    (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
                    (winreg.HKEY_LOCAL_MACHINE,
                     r"SOFTWARE\WOW6432Node\Valve\Steam")):
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        install = Path(winreg.QueryValueEx(
                            key, "SteamPath")[0])
                    if install.is_dir():
                        roots.add(install)
                except OSError:
                    continue
        except ImportError:
            pass
        if default.is_dir():
            roots.add(default)
        for install in tuple(roots):
            libraries = install / "steamapps" / "libraryfolders.vdf"
            try:
                content = libraries.read_text(encoding="utf-8", errors="replace")
            except OSError:
                content = ""
            for match in re.finditer(r'"path"\s+"([^"]+)"', content):
                candidate = Path(match.group(1).replace("\\\\", "\\"))
                if candidate.is_dir():
                    roots.add(candidate)
        apps: list[InstalledApp] = []
        for root in roots:
            for manifest in (root / "steamapps").glob("appmanifest_*.acf"):
                try:
                    content = manifest.read_text(encoding="utf-8",
                                                errors="replace")
                except OSError:
                    continue
                app_id, name = _STEAM_APP.search(content), _STEAM_NAME.search(content)
                if app_id and name:
                    apps.append(InstalledApp(
                        name.group("name"),
                        "steam://rungameid/" + app_id.group("id"),
                        "steam",
                    ))
        return apps
