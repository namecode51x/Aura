"""Allowlist-based app launcher.

Security rules (spec §12):
    - Only entries inside the settings allowlist can be executed.
    - The LLM / chat router can never add, edit, or inject entries; the router
      may only *request* an app alias, which must resolve to an allowlist entry.
    - No shell is involved: "exe" entries run via subprocess.Popen(list),
      "open" entries via os.startfile (reserved for the user's own manual
      entries such as folders or URIs).
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
import time
import unicodedata
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional


class LauncherError(Exception):
    """Raised with a Spanish, user-facing message."""


@dataclass
class AppEntry:
    app_id: str
    name: str
    aliases: List[str]
    type: str            # "exe" | "open"
    target: str
    args: List[str]
    available: bool

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "AppEntry":
        return cls(
            app_id=data.get("id", ""),
            name=data.get("name", data.get("id", "?")),
            aliases=list(data.get("aliases", [])),
            type=data.get("type", "exe"),
            target=data.get("target", ""),
            args=list(data.get("args", [])),
            available=bool(data.get("available", True)) and bool(data.get("target", "")),
        )

    def all_names(self) -> List[str]:
        return [self.app_id, self.name, *self.aliases]


def normalize(text: str) -> str:
    """Lowercase, strip accents, collapse spaces."""
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.lower().split())


class LauncherModule:
    def __init__(self, app_entries: List[Dict[str, Any]],
                 audit: Callable[[str, str], None]) -> None:
        self._audit = audit
        self.reload(app_entries)

    def reload(self, app_entries: List[Dict[str, Any]]) -> None:
        self._entries: List[AppEntry] = [AppEntry.from_dict(e) for e in app_entries or []]
        self._by_alias: Dict[str, AppEntry] = {}
        for entry in self._entries:
            for name in entry.all_names():
                key = normalize(name)
                if key:
                    self._by_alias.setdefault(key, entry)

    def known_names(self) -> List[str]:
        """Pretty names for help / error messages."""
        return [e.name for e in self._entries if e.available]

    def resolve(self, alias: str) -> Optional[AppEntry]:
        return self._by_alias.get(normalize(alias))

    # -- modo completo (con permiso del usuario explicito) --------------------
    def find_installed_app(self, alias: str) -> Optional[str]:
        """Busca un .lnk instalado cuyo nombre case con el alias.

        Revisa los menus de inicio del usuario y del sistema: cubre
        practicamente cualquier app instalada, sin reglas duras y SIN
        shell (os.startfile del .lnk). Cachea el escaneo (caro).
        """
        if not getattr(self, "_lnk_cache", None):
            cache: Dict[str, str] = {}
            dirs = []
            appdata_req = os.environ.get("APPDATA")
            if appdata_req:
                dirs.append(os.path.join(
                    appdata_req, "Microsoft", "Windows",
                    "Start Menu", "Programs"))
            common_req = os.environ.get("PROGRAMDATA")
            if common_req:
                dirs.append(os.path.join(
                    common_req, "Microsoft", "Windows",
                    "Start Menu", "Programs"))
            for base in dirs:
                for path in Path(base).rglob("*.lnk"):
                    try:
                        stem = normalize(path.stem)
                    except Exception:
                        continue
                    if stem and stem not in cache:
                        cache[stem] = str(path)
            self._lnk_cache = cache
            self._lnk_cache_ready = True
        key = normalize(alias)
        if key in self._lnk_cache:
            return self._lnk_cache[key]
        # match por inclusion (aplicaciones con nombre largo tipo
        # "Visual Studio Code" encuentran alias "code")
        for stem, path in self._lnk_cache.items():
            if key and key in stem:
                return path
        return None

    def launch_path(self, target: str, *,
                    startfile: Optional[Callable[[str], None]] = None
                    ) -> Dict[str, Any]:
        """Abre una ruta (.exe/.lnk/documento/carpeta) fuera de la lista.

        SOLO se llama cuando el permiso 'open_apps_full' esta activo: el
        permiso vive en settings (aura/access.py) y cada uso queda
        auditado igual que la lista. Sin shell: os.startfile.
        """
        fn = startfile or os.startfile  # noqa: S606 (permiso explicito)
        try:
            fn(target)
        except FileNotFoundError:
            raise LauncherError(
                f"La ruta no existe: \"{target}\". Revisa el nombre o "
                "abre la carpeta que la contiene.") from None
        except PermissionError:
            raise LauncherError(
                f"Windows pido permisos de administrador para \"{target}\". "
                "No puedo elevar privilegios por ti.") from None
        except OSError as exc:
            raise LauncherError(
                f"Fallo al abrir \"{target}\" "
                f"(codigo {getattr(exc, 'winerror', '?')}).") from exc
        self._audit("app_launch_full", f"target={target}")
        return {"ok": True, "name": Path(target).stem or target,
                "app_id": "path:" + target}

    # -- execution -----------------------------------------------------------
    LAUNCH_URI_SCHEMES = ("http", "https", "spotify")

    def _validate_extra_arg(self, extra: str) -> Optional[str]:
        """Argumento dinamico (LLM) para un launch de la allowlist.

        SOLO acepta una URI de un solo token con esquema permitido (ej:
        playlist de Spotify). Sin switches, sin quotes, sin control chars:
        el LLM nunca podria pedirle algo raro al ejecutable.
        """
        arg = (extra or "").strip()
        if not arg:
            return None
        if len(arg) > 600 or re.search(r'["`\n\r\t\x00-\x1f]', arg):
            raise LauncherError(
                "No puedo pasar ese argumento: contiene caracteres que no "
                "acepto al abrir una app. Dame la URL o el enlace tal cual.")
        m = re.match(r"^([A-Za-z][A-Za-z0-9+.-]*):", arg)
        if not m or m.group(1).lower() not in self.LAUNCH_URI_SCHEMES:
            raise LauncherError(
                "No reconozco ese argumento para abrir la app. Puedo pasar "
                "enlaces http/https o URIs de Spotify (spotify:...).")
        return arg

    def launch(self, alias: str, *,
               extra_arg: Optional[str] = None,
               popen: Optional[Callable[..., Any]] = None,
               startfile: Optional[Callable[[str], None]] = None,
               sleep: Callable[[float], None] = None) -> Dict[str, Any]:
        """Resolve and launch. Returns a verification dict, never lies."""
        _sleep = sleep or time.sleep
        entry = self.resolve(alias)
        if entry is None:
            known = ", ".join(self.known_names()) or "(lista vacia)"
            raise LauncherError(
                f"\"{alias}\" no esta en mi lista de apps. Tengo: {known}. "
                "Para que abra CUALQUIER app de tu PC, escribe "
                "\'permite abrir todo\' (queda en settings.json y en el "
                "log, y puedes revocarlo cuando quieras)."
            )
        if not entry.available or not entry.target:
            raise LauncherError(
                f"{entry.name} esta en la lista pero su ruta no existe "
                f"(\"{entry.target}\"). Revisa settings.json."
            )

        started_ref: Dict[str, Any] = {}
        extra = self._validate_extra_arg(extra_arg) if extra_arg else None

        def _popen(path: str, args: List[str]) -> None:
            fn = popen or subprocess.Popen
            cmd = [path, *args] if args else [path]
            # No shell, no cwd change, fully detached from our console.
            started_ref["proc"] = fn(cmd, shell=False)

        try:
            if entry.type == "open":
                if extra:
                    raise LauncherError(
                        f"{entry.name} se abre como ENLACE (type=open), no "
                        "acepta argumentos. Prueba 'abre <la url>' directo.")
                fn = startfile or os.startfile  # noqa: S606 (user allowlist entry)
                fn(entry.target)
                ok = True
            else:
                _popen(entry.target, [*entry.args, extra] if extra
                       else entry.args)
                _sleep(0.35)
                proc = started_ref.get("proc")
                rc = getattr(proc, "poll", lambda: None)()
                # rc None -> still running; rc == 0 -> launcher stub exited
                # quickly and successfully (e.g. Discord Update.exe). Anything
                # else is an honest failure.
                ok = rc is None or rc == 0
        except PermissionError:
            raise LauncherError(
                f"Windows pido permisos de administrador para abrir {entry.name}. "
                "No puedo elevar privilegios por ti."
            ) from None
        except FileNotFoundError:
            raise LauncherError(
                f"No encontre el ejecutable de {entry.name} "
                f"(\"{entry.target}\"). Actualiza su ruta en settings.json."
            ) from None
        except OSError as exc:
            raise LauncherError(
                f"Fallo al abrir {entry.name} (codigo {getattr(exc, 'winerror', '?')})."
            ) from exc

        self._audit("app_launch",
                    f"app={entry.app_id} ok={ok}"
                    + (f" extra_uri={extra}" if extra else ""))
        return {"ok": ok, "name": entry.name, "app_id": entry.app_id}
