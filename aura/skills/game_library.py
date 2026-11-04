"""Local inventory of installed Steam and Epic games.

The skill never calls remote APIs. It reads local manifests and registry keys on
Windows only, which is safe and compatible with the Aura architecture.
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path

from aura.skill_registry import SkillContext, SkillResult


def _as_path(value: str | os.PathLike[str] | None) -> Path | None:
    if value is None:
        return None
    candidate = Path(str(value))
    return candidate if candidate.exists() else None


def _steam_registry_paths() -> list[Path]:
    roots: set[Path] = set()
    try:
        import winreg

        for hive, subkey in (
            (winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam"),
            (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Valve\Steam"),
        ):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    value, _ = winreg.QueryValueEx(key, "SteamPath")
                path = Path(value)
                if path.exists():
                    roots.add(path)
            except OSError:
                continue
    except ImportError:
        pass
    env_path = os.environ.get("ProgramFiles(x86)")
    if env_path:
        steam = Path(env_path) / "Steam"
        if steam.exists():
            roots.add(steam)
    default_steam = Path(r"C:\Program Files (x86)\Steam")
    if default_steam.exists():
        roots.add(default_steam)
    return sorted(roots)


def _steam_library_roots() -> list[Path]:
    roots: set[Path] = set()
    for steam in _steam_registry_paths():
        roots.add(steam)
        libraryfile = steam / "steamapps" / "libraryfolders.vdf"
        if not libraryfile.exists():
            continue
        try:
            text = libraryfile.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for match in re.finditer(r'"path"\s+"([^"]+)"', text):
            path = Path(match.group(1).replace('\\\\', '\\'))
            if path.exists():
                roots.add(path)
    unique = [root for root in sorted(roots, key=lambda p: str(p).lower()) if root.exists()]
    return unique


def _parse_steam_game_manifest(path: Path) -> dict | None:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None
    app_id = re.search(r'"appid"\s+"(\d+)"', text)
    name = re.search(r'"name"\s+"([^"]+)"', text)
    hours = re.search(r'"playtime_forever"\s+"(\d+)"', text)
    if app_id is None or name is None:
        return None
    minutes = int(hours.group(1)) if hours else 0
    return {
        "platform": "steam",
        "id": app_id.group(1),
        "name": name.group(1),
        "playtime_minutes": minutes,
        "playtime_hours": round(minutes / 60.0, 2),
        "launch": f"steam://rungameid/{app_id.group(1)}",
    }


def _steam_games() -> list[dict]:
    games: list[dict] = []
    seen: set[str] = set()
    for library in _steam_library_roots():
        steamapps = library / "steamapps"
        if not steamapps.exists():
            continue
        for manifest in steamapps.glob("appmanifest_*.acf"):
            game = _parse_steam_game_manifest(manifest)
            if game is None:
                continue
            key = (game["platform"], game["id"])
            if key in seen:
                continue
            seen.add(key)
            games.append(game)
    return sorted(games, key=lambda item: item["name"].lower())


def _epic_manifest_dir() -> Path | None:
    programdata = os.environ.get("PROGRAMDATA") or r"C:\ProgramData"
    candidate = Path(programdata) / "Epic" / "EpicGamesLauncher" / "Data" / "Manifests"
    return candidate if candidate.exists() else None


def _epic_games() -> list[dict]:
    base = _epic_manifest_dir()
    if base is None:
        return []
    games: list[dict] = []
    seen: set[str] = set()
    for manifest in sorted(base.glob("*.item")):
        try:
            raw = manifest.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            data = {}
        app_name = (
            data.get("AppName")
            or data.get("DisplayName")
            or re.search(r'"AppName"\s*:\s*"([^"]+)"', raw)
        )
        app_id = (
            data.get("AppId")
            or data.get("AppID")
            or re.search(r'"AppID"\s*:\s*"([^"]+)"', raw)
        )
        if not app_name or not app_id:
            continue
        if isinstance(app_name, re.Match):
            app_name = app_name.group(1)
        if isinstance(app_id, re.Match):
            app_id = app_id.group(1)
        key = (str(app_id), str(app_name))
        if key in seen:
            continue
        seen.add(key)
        launch = f"com.epicgames.launcher://apps/{app_id}"
        games.append({
            "platform": "epic",
            "id": str(app_id),
            "name": str(app_name),
            "playtime_minutes": None,
            "playtime_hours": None,
            "launch": launch,
        })
    return sorted(games, key=lambda item: item["name"].lower())


def _games_for(platform: str | None = None) -> list[dict]:
    games: list[dict] = []
    if platform in (None, "steam", "all"):
        games.extend(_steam_games())
    if platform in (None, "epic", "all"):
        games.extend(_epic_games())
    return sorted(games, key=lambda item: item["name"].lower())


def _find_game(games: list[dict], query: str) -> dict | None:
    needle = (query or "").strip().lower()
    if not needle:
        return None
    matches = [game for game in games if needle in game["name"].lower()]
    if matches:
        return matches[0]
    return None


def _human_playtime(value: float | None) -> str:
    if value is None:
        return "sin dato local"
    return f"{value:.2f} horas"


def execute(arguments: dict, context: SkillContext) -> SkillResult:
    if context.cancel_event.is_set():
        return SkillResult(False, [], "Acción cancelada.", "cancelled")
    action = str(arguments.get("action") or "list").strip().lower()
    platform = str(arguments.get("platform") or "all").strip().lower()
    query = str(arguments.get("query") or "").strip()
    if action == "list":
        games = _games_for(platform if platform in {"steam", "epic", "all"} else "all")
        if not games:
            return SkillResult(False, [], "No encontré juegos instalados de Steam ni Epic en esta máquina.", "no_games_found")
        lines = [f"{game['name']} [{game['platform']}] — {_human_playtime(game['playtime_hours'])}" for game in games[:20]]
        return SkillResult(True, [f"count={len(games)}"], "Juegos instalados:\n" + "\n".join(lines), verified=True)

    if action == "search":
        games = _games_for(platform if platform in {"steam", "epic", "all"} else "all")
        if not query:
            return SkillResult(False, [], "Falta el nombre del juego para buscar en la biblioteca.", "missing_query")
        found = _find_game(games, query)
        if found is None:
            return SkillResult(False, [], f"No encontré «{query}» entre los juegos instalados.", "game_not_found")
        return SkillResult(True, [json.dumps(found, ensure_ascii=False)], f"Encontré: {found['name']} ({found['platform']}) — {_human_playtime(found['playtime_hours'])} — {found['launch']}", verified=True)

    if action == "playtime":
        games = _games_for(platform if platform in {"steam", "epic", "all"} else "all")
        if not query:
            return SkillResult(False, [], "Falta el nombre del juego para consultar sus horas jugadas.", "missing_query")
        found = _find_game(games, query)
        if found is None:
            return SkillResult(False, [], f"No encontré «{query}» en la biblioteca local.", "game_not_found")
        if found["playtime_hours"] is None:
            return SkillResult(False, [], f"No tengo horas locales registradas para {found['name']}.", "no_playtime_record")
        return SkillResult(True, [json.dumps(found, ensure_ascii=False)], f"{found['name']} lleva {_human_playtime(found['playtime_hours'])} jugadas en esta máquina.", verified=True)

    if action == "open":
        games = _games_for(platform if platform in {"steam", "epic", "all"} else "all")
        if not query:
            return SkillResult(False, [], "Falta el nombre del juego para abrirlo.", "missing_query")
        found = _find_game(games, query)
        if found is None:
            return SkillResult(False, [], f"No encontré «{query}» para abrirlo.", "game_not_found")
        try:
            os.startfile(found["launch"])
        except OSError as exc:
            return SkillResult(False, [], f"No pude abrir {found['name']}: {exc}", "open_failed")
        return SkillResult(True, [found["launch"]], f"Abriendo {found['name']} ({found['platform']}) con el lanzador local.", verified=True)

    return SkillResult(False, [], "Acción no soportada: usa list, search, open o playtime.", "unsupported_action")
