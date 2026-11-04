"""Auto-discovery of common app paths for the launcher allowlist.

Discovery is sane guessing: only well-known fixed paths of widely installed
apps. The resulting allowlist lives in settings.json where the user can edit
it. Nothing here executes anything; it only checks existence.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Dict, List


def _env(name: str) -> str:
    return os.environ.get(name, "")


def _candidate(local: str, program_files: str = "") -> str | None:
    if local and Path(local).exists():
        return local
    if program_files and Path(program_files).exists():
        return program_files
    return None


def discover() -> List[Dict[str, Any]]:
    apps: List[Dict[str, Any]] = []

    la = _env("LOCALAPPDATA")
    pf = _env("ProgramFiles") or r"C:\Program Files"
    pf86 = _env("ProgramFiles(x86)") or r"C:\Program Files (x86)"
    windir = _env("SystemRoot") or r"C:\Windows"

    def add(app_id: str, name: str, aliases: List[str], found: str | None,
            app_type: str = "exe", extra_args: List[str] | None = None) -> None:
        entry: Dict[str, Any] = {
            "id": app_id,
            "name": name,
            "aliases": aliases,
            "type": app_type,          # exe -> Popen / open -> os.startfile
            "target": found or "",
            "args": extra_args or [],
            "available": bool(found),
        }
        apps.append(entry)

    # --- always-present Windows tools ---------------------------------------
    notepad = str(Path(windir) / "System32" / "notepad.exe")
    add("notepad", "Bloc de notas",
        ["notepad", "bloc de notas", "nota"], notepad if Path(notepad).exists() else None)

    add("explorer", "Explorador de archivos",
        ["explorer", "explorador", "archivos", "carpetas"],
        str(Path(windir) / "explorer.exe"))

    # --- browsers ------------------------------------------------------------
    edge = _candidate(
        local="",
        program_files=str(Path(pf86) / "Microsoft" / "Edge" / "Application" / "msedge.exe"),
    )
    add("edge", "Microsoft Edge", ["edge", "microsoft edge"], edge)

    chrome = _candidate(
        local="",
        program_files=str(Path(pf) / "Google" / "Chrome" / "Application" / "chrome.exe"),
    )
    add("chrome", "Google Chrome", ["chrome", "google chrome"], chrome)

    brave_candidates = (
        (str(Path(la) / "BraveSoftware" / "Brave-Browser" /
             "Application" / "brave.exe"), ""),
        (str(Path(la) / "Programs" / "BraveSoftware" / "Brave-Browser" /
             "Application" / "brave.exe"), ""),
        ("", str(Path(pf) / "BraveSoftware" / "Brave-Browser" /
                  "Application" / "brave.exe")),
        ("", str(Path(pf86) / "BraveSoftware" / "Brave-Browser" /
                  "Application" / "brave.exe")),
    )
    brave = next((found for local_path, program_path in brave_candidates
                  if (found := _candidate(local_path, program_path))), None)
    add("brave", "Brave", ["brave", "brave browser", "navegador brave"],
        brave)

    # --- common dev / comms apps --------------------------------------------
    vscode = _candidate(
        local=str(Path(la) / "Programs" / "Microsoft VS Code" / "Code.exe"),
        program_files=str(Path(pf) / "Microsoft VS Code" / "Code.exe"),
    )
    add("vscode", "Visual Studio Code",
        ["vscode", "vs code", "visual studio code", "code", "codigo"], vscode)

    discord_update = str(Path(la) / "Discord" / "Update.exe")
    add("discord", "Discord",
        ["discord"],
        discord_update if Path(discord_update).exists() else None,
        extra_args=["--processStart", "Discord.exe"])

    spotify = str(Path(la) / "Spotify" / "Spotify.exe")
    add("spotify", "Spotify", ["spotify"], spotify if Path(spotify).exists() else None)

    return apps


def migrate_brave_allowlist(entries: List[Dict[str, Any]],
                            migration_done: bool
                            ) -> tuple[List[Dict[str, Any]], bool]:
    """Add Brave once for existing installs without replacing user entries."""
    updated = list(entries or [])
    if migration_done:
        return updated, True

    brave = next((entry for entry in discover()
                  if entry["id"] == "brave" and entry["available"]), None)
    if brave is None:
        return updated, False

    existing = next((entry for entry in updated
                     if entry.get("id") == "brave"), None)
    if existing is not None:
        if not existing.get("target"):
            aliases = existing.get("aliases") or []
            existing.update(brave)
            existing["aliases"] = list(dict.fromkeys(
                [*brave["aliases"], *aliases]))
        return updated, True

    brave_aliases = {alias.casefold() for alias in brave["aliases"]}
    used_aliases = {
        str(alias).casefold()
        for entry in updated
        for alias in [entry.get("id", ""), entry.get("name", ""),
                      *(entry.get("aliases") or [])]
    }
    if not brave_aliases.intersection(used_aliases):
        updated.append(brave)
    return updated, True
