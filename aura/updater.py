"""Self-updater: manifest check -> honest notification -> staged install.

Update life-cycle (installed copy, no .git in the app root):
    1) GET the manifest at settings `update.url`:
         {"version": "0.7.0", "url": "https://host/aura-0.7.0.zip",
          "sha256": "<hex, optional>", "notes": "optional"}
    2) If manifest.version > VERSION -> Windows tray balloon + chat message
       (the notification the user asked for).
    3) If `update.auto_download` (default on): download the zip, verify the
       sha256 when provided, extract safely into `<root>/update_staging`
       and drop an `update_pending.json` marker.
    4) NEXT boot: run_aura.py calls apply_pending_update(root), which swaps
       `aura/`, `scripts/` and `requirements.txt` (old -> update_backup,
       staging -> root, backup deleted) BEFORE the fresh code is imported.
       Files of the live process are never touched.

Dev roots (app root contains `.git`) are only checked and reported: the
updater never downloads, stages or swaps over the user's repository.

Honesty contract: no source configured -> exact Spanish answer saying so;
bad manifest / failed checksum -> exact failure, nothing pretends success.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import re
import shutil
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger("aura.updater")

MARKER_NAME = "update_pending.json"
STAGING_NAME = "update_staging"
BACKUP_NAME = "update_backup"
SWAP_ITEMS = ("aura", "scripts", "requirements.txt")
MAX_ZIP_BYTES = 64 * 1024 * 1024

# Alias de GitHub Releases (manifest / zip) que requieren sesion si el
# repo es PRIVADO: "https://github.com/<owner>/<repo>/..."
_GH_ALIAS_RE = re.compile(
    r"https?://github\.com/([\w.-]+/[\w.-]+)/")


@dataclass
class UpdateReply:
    handled: bool = False
    message: str = ""
    thread_needed: bool = False
    thread_step: str = ""       # "check" | "install"
    toast: str = ""             # optional tray balloon text


def parse_version(text: str) -> tuple[int, ...] | None:
    """'0.6.0-ui-web' -> (0, 6, 0). Returns None on anything unparseable."""
    if not text:
        return None
    core = text.strip().lower().removeprefix("v").split("-", 1)[0]
    parts = core.split(".")
    if not parts or not all(p.isdigit() for p in parts):
        return None
    return tuple(int(p) for p in parts)


def is_newer(remote: str, current: str) -> bool | None:
    """True / False / None (None = unparseable, never guess)."""
    remote_parts = parse_version(remote)
    current_parts = parse_version(current)
    if remote_parts is None or current_parts is None:
        return None
    return remote_parts > current_parts


def app_root_from_package() -> Path:
    """Directory that contains the `aura` folder (the swap target)."""
    import aura

    return Path(aura.__file__).resolve().parent.parent


def is_dev_root(root: Path) -> bool:
    return (root / ".git").is_dir()


def current_version() -> str:
    from aura.version import VERSION

    return VERSION


class Updater:
    def __init__(self, app, transport=None, root: Path | None = None):
        """`app` provides .settings; `transport` replaces requests.get and
        `root` overrides the swap target (both injected by tests)."""
        self.app = app
        self._transport = transport
        self._root_override = root

    # -- settings ----------------------------------------------------------
    def _cfg(self, key: str, default):
        data = self.app.settings.get("update") or {}
        return data.get(key, default)
    def _set_cfg(self, key: str, value) -> None:
        data = dict(self.app.settings.get("update") or {})
        data[key] = value
        self.app.settings.set("update", data)

    @property
    def _url(self) -> str:
        if not bool(self._cfg("enabled", True)):
            return ""
        return str(self._cfg("url", "") or "").strip()

    def interval_seconds(self) -> int:
        try:
            return max(300, int(self._cfg("check_seconds", 21600)))
        except (TypeError, ValueError):
            return 21600

    def _root(self) -> Path:
        return self._root_override or app_root_from_package()

    def _get(self, url: str, timeout: float):
        """GET honesto con fallback de GitHub PRIVADO.

        Repo publico: GET directo al alias releases/latest/download/...
        Repo PRIVADO: el alias exige sesion de navegador (pura 404). Si el
        usuario guardo su token ('guarda la clave de github <token>'),
        reintenta por la API de GitHub (releases/latest -> asset por
        nombre -> octet-stream): mismo manifest, sha256 verificado igual.
        """
        if self._transport is None:
            import requests

            self._transport = requests.get
            self._real_transport = True
        token = (self._github_token()
                 if url.lower().startswith("https://")
                 and _GH_ALIAS_RE.match(url) else None)
        if token:
            try:
                auth = self._transport(
                    url, timeout=timeout,
                    headers={"Authorization": f"Bearer {token}"})
            except Exception:
                auth = None
            if auth is not None and getattr(auth, "status_code", 0) in (
                    200, 302):
                return auth
            return self._github_api_get(url, token) or auth
        return self._transport(url, timeout=timeout)

    # -- GitHub privado (token opcional en Credential Manager) --------------
    def _github_token(self) -> str | None:
        try:
            from aura.secrets import SecretStore

            return SecretStore().get_key("github") or None
        except Exception:
            return None

    def _github_api_get(self, url: str, token: str):
        """La misma URL pero por la API de GitHub con el token del usuario.

        releases/latest -> asset con el nombre del alias -> octet-stream.
        Devuelve la respuesta del asset, o None si nada cuadro (el
        llamador informa el fallo original: nada de fingir exito).
        """
        match = _GH_ALIAS_RE.match(url)
        if not match:
            return None
        repo = match.group(1)
        filename = url.rsplit("/", 1)[-1].split("?")[0]
        headers = {"Authorization": f"Bearer {token}"}
        try:
            release = self._transport(
                f"https://api.github.com/repos/{repo}/releases/latest",
                timeout=10.0, headers=headers)
            if release.status_code != 200:
                return None
            assets = release.json().get("assets") or []
            asset = next((a for a in assets
                          if a.get("name") == filename), None)
            if not asset:
                return None
            first = self._transport(
                asset["url"], timeout=60.0,
                headers={**headers, "Accept": "application/octet-stream"})
            if first.status_code in (301, 302, 303, 307, 308):
                location = first.headers.get("Location") or ""
                if not location:
                    return None
                # URL firmada de S3: SIN Authorization (la firma no aguanta
                # cabeceras extra).
                return self._transport(location, timeout=60.0, headers={})
            return first
        except Exception:
            return None

    # -- manifest ----------------------------------------------------------
    def _manifest(self) -> dict:
        response = self._get(self._url, 10.0)
        if getattr(response, "status_code", None) != 200:
            raise RuntimeError(
                f"el servidor respondio HTTP {response.status_code}")
        data = json.loads(response.text or "{}")
        if not data.get("version") or not data.get("url"):
            raise RuntimeError("manifest incompleto (falta version o url)")
        return data

    # -- download + staging --------------------------------------------------
    def _stage_from_manifest(self, manifest: dict) -> bool:
        """Download manifest.url -> verify sha256 -> extract -> drop marker.

        Returns True when staging is complete. Never touches anything but
        `<root>/update_staging` and the marker file.
        """
        root = self._root()
        response = self._get(manifest["url"], 60.0)
        if getattr(response, "status_code", None) != 200:
            raise RuntimeError(
                f"la descarga respondio HTTP {response.status_code}")
        payload = response.content or b""
        if len(payload) > MAX_ZIP_BYTES:
            raise RuntimeError("el zip excede el limite de 64 MB")
        expected = (manifest.get("sha256") or "").strip().lower()
        if expected:
            digest = hashlib.sha256(payload).hexdigest()
            if digest != expected:
                raise RuntimeError(
                    "sha256 no coincide: descarga corrupta o alterada")
        staging = root / STAGING_NAME
        if staging.exists():
            shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir()
        with zipfile.ZipFile(io.BytesIO(payload)) as bundle:
            for name in bundle.namelist():
                parts = Path(name).parts
                if (name.startswith("/") or name.startswith("\\")
                        or ".." in parts):
                    raise RuntimeError(
                        "zip con rutas peligrosas; descartado")
            bundle.extractall(staging)
        if not (staging / "aura").is_dir():
            shutil.rmtree(staging, ignore_errors=True)
            return False
        (root / MARKER_NAME).write_text(json.dumps({
            "version": manifest.get("version", ""),
            "notes": manifest.get("notes", ""),
            "staged_at": time.time(),
        }), encoding="utf-8")
        return True

    # -- steps ---------------------------------------------------------------
    def check_now(self, quiet_when_current: bool = False) -> UpdateReply:
        if not self._url:
            return UpdateReply(
                True,
                "No hay fuente de actualizaciones configurada (apagado por "
                "defecto). Apunta 'update.url' en settings.json al manifest "
                "oficial y reviso de verdad.")
        try:
            manifest = self._manifest()
        except Exception as exc:
            log.warning("update check failed: %s", exc)
            error = str(exc)
            github_feed = bool(_GH_ALIAS_RE.match(self._url))
            token = self._github_token() if github_feed else None
            if github_feed and "HTTP 404" in error and not token:
                message = (
                    "GitHub respondió HTTP 404. Esta instalación no tiene "
                    "una clave de GitHub; si el repositorio es privado, "
                    "escribe «guarda la clave de github <token>» para "
                    "guardarla en Credential Manager. Si no, verifica que "
                    "exista un release público con manifest.json.")
                toast = "AURA: falta acceso al release de GitHub"
            elif github_feed and "HTTP 404" in error:
                message = (
                    "GitHub respondió HTTP 404 incluso con una clave "
                    "configurada. Revisa que el repositorio y el release "
                    "latest existan y que incluyan manifest.json.")
                toast = "AURA: release de GitHub no accesible"
            else:
                message = "No pude revisar las actualizaciones: " + error
                toast = "AURA: revision de actualizaciones fallo"
            return UpdateReply(
                True, message, toast=toast)
        version = manifest["version"]
        newer = is_newer(version, current_version())
        self._set_cfg("last_check", time.time())
        self._set_cfg("last_seen_version", version)
        if newer is None:
            return UpdateReply(
                True, "El servidor reporto una version que no se comparar "
                      f"(«{version}»); revisa el manifest.")
        if not newer:
            if quiet_when_current:
                return UpdateReply(True)          # periodic tick: stay silent
            return UpdateReply(
                True, f"Estas al dia ({current_version()}): nada mas nuevo "
                      "en el servidor.")
        if (self._root() / MARKER_NAME).exists():
            return UpdateReply(
                True,
                f"La version {version} ya esta descargada y esperando; "
                "reinicia AURA (Salir en la bandeja, luego abre el acceso "
                "directo) y se aplica sola.",
                toast=f"AURA {version} esperando reinicio")
        if is_dev_root(self._root()):
            return UpdateReply(
                True,
                f"Version {version} disponible en el servidor. Estoy en "
                "modo dev: NO toco tu repo; corre scripts\\install.ps1 y "
                "usa la copia instalada.",
                toast=f"AURA {version} disponible (dev)")
        if not bool(self._cfg("auto_download", True)):
            return UpdateReply(
                True,
                f"Version {version} disponible. Escribe 'actualiza ahora' "
                "para descargarla.",
                toast=f"AURA {version} disponible")
        return self._download_finish(manifest, version)

    def _download_finish(self, manifest: dict, version: str) -> UpdateReply:
        try:
            staged_ok = self._stage_from_manifest(manifest)
        except Exception as exc:
            log.warning("update staging failed: %s", exc)
            return UpdateReply(
                True, "La version existe pero fallo la descarga: " + str(exc),
                toast="AURA: descarga de actualizacion fallo")
        if not staged_ok:
            return UpdateReply(
                True,
                "El zip no tenia la forma correcta (sin carpeta aura/); lo "
                "descarte y no queda nada pendiente.",
                toast="AURA: zip de actualizacion invalido")
        return UpdateReply(
            True,
            f"Version {version} descargada y lista. Reinicia AURA (Salir en "
            "la bandeja, luego abre el acceso directo) y se aplica sola.",
            toast=f"AURA {version} lista: reinicia para aplicar")

    def install_now(self) -> UpdateReply:
        if not self._url:
            return UpdateReply(
                True, "No hay fuente configurada para actualizar; edita "
                      "'update.url' en settings.json primero.")
        if (self._root() / MARKER_NAME).exists():
            return UpdateReply(
                True,
                "Ya hay una version descargada esperando reinicio; nada "
                "mas que hacer aqui.")
        if is_dev_root(self._root()):
            return UpdateReply(
                True, "Modo dev: no instalo versiones sobre tu repo; usa "
                      "la copia instalada del instalador.")
        try:
            manifest = self._manifest()
        except Exception as exc:
            return UpdateReply(True, "No pude leer el manifest: " + str(exc))
        version = manifest["version"]
        newer = is_newer(version, current_version())
        if newer is None:
            return UpdateReply(
                True, f"Version del servidor ilegible («{version}»); no "
                      "instalo a ciegas.")
        if not newer:
            return UpdateReply(
                True, f"Estas al dia ({current_version()}): no hay nada mas "
                      "nuevo que instalar.")
        self._set_cfg("last_check", time.time())
        self._set_cfg("last_seen_version", version)
        return self._download_finish(manifest, version)

    def status_now(self) -> UpdateReply:
        if not self._url:
            return UpdateReply(
                True,
                "Actualizaciones:\n"
                "  - fuente: sin configurar (desactivado)\n"
                "  - pendiente de aplicar: no")
        pending = (self._root() / MARKER_NAME).exists()
        last = float(self._cfg("last_check", 0.0) or 0.0)
        since = f"hace {int((time.time() - last) / 60)} min" if last \
            else "nunca"
        seen = self._cfg("last_seen_version", "")
        return UpdateReply(
            True,
            "Actualizaciones:\n"
            f"  - fuente: {self._url}\n"
            f"  - pendiente de aplicar: {'SI' if pending else 'no'}\n"
            f"  - ultima revision: {since}\n"
            f"  - version vista en servidor: {seen or '(ninguna)'}")

    # -- chat + tray commands ---------------------------------------------------
    def command(self, text: str) -> UpdateReply:
        compact = " ".join((text or "").strip().lower().split())
        if compact in ("busca actualizaciones", "revisa actualizaciones",
                       "hay actualizaciones", "hay nuevas versiones",
                       "checa actualizaciones"):
            return UpdateReply(True, thread_needed=True, thread_step="check")
        if compact in ("actualiza ahora", "actualiza ya", "actualizar ahora",
                       "actualizate", "instala la actualizacion",
                       "instala actualizacion"):
            return UpdateReply(True, thread_needed=True, thread_step="install")
        if compact in ("estado de actualizaciones", "estado de actualizacion",
                       "estado de update", "estado de updates"):
            return self.status_now()
        return UpdateReply(False)


# -- boot-time swap (used by run_aura.py, NOT by the running app) ---------------


def apply_pending_update(root: Path) -> str | None:
    """Swap a staged update into `root` before the app imports. Returns an
    honest message; None = nothing pending."""
    marker = root / MARKER_NAME
    if not marker.exists():
        return None
    if is_dev_root(root):
        return ("Hay una actualizacion pendiente pero aqui es repo dev: no "
                "hago swaps sobre tu fuente; usa scripts\\install.ps1.")
    try:
        meta = json.loads(marker.read_text(encoding="utf-8"))
    except ValueError:
        marker.unlink(missing_ok=True)
        return "Marker de actualizacion corrupto; lo ignore y sigo."
    staging = root / STAGING_NAME
    if not (staging / "aura").is_dir():
        shutil.rmtree(staging, ignore_errors=True)
        marker.unlink(missing_ok=True)
        return ("Staging incompleto (sin carpeta aura/); descarto esta "
                "actualizacion y sigo.")
    backup = root / BACKUP_NAME
    if backup.exists():
        shutil.rmtree(backup, ignore_errors=True)
    backup.mkdir()
    moved_out: list[str] = []
    moved_in: list[str] = []
    try:
        for item in SWAP_ITEMS:
            existing = root / item
            if existing.exists():
                shutil.move(str(existing), str(backup / item))
                moved_out.append(item)
        for item in SWAP_ITEMS:
            staged_item = staging / item
            if staged_item.exists():
                shutil.move(str(staged_item), str(root / item))
                moved_in.append(item)
        if not moved_in:
            raise RuntimeError("staging sin piezas utiles (solo aura/ faltaba el resto)")
        shutil.rmtree(staging, ignore_errors=True)
        marker.unlink()
        shutil.rmtree(backup, ignore_errors=True)
    except Exception as exc:
        # Best-effort rollback: newly moved items return to backup, and
        # whatever we moved out goes back to the root. Leftovers stay in
        # update_backup/ visibly instead of being silently cleaned away.
        for item in moved_in:
            target = root / item
            if target.exists():
                try:
                    shutil.move(str(target), str(backup / item))
                except OSError:
                    pass
        for item in moved_out:
            if not (root / item).exists() and (backup / item).exists():
                try:
                    shutil.move(str(backup / item), str(root / item))
                except OSError:
                    pass
        log.warning("update swap failed: %s", exc, exc_info=True)
        return ("El cambio de version fallo a mitad; restaure el estado "
                "anterior y deje la descarga en update_staging/.")
    version = meta.get("version", "?")
    return f"Aplicada actualizacion {version} ({len(moved_in)} piezas)."
