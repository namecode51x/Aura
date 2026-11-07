"""System tray icon and menu (pystray + Pillow).

Runs detached (its own thread). All actions funnel through the app controller;
nothing here talks to integrations directly. El icono es la imagen REAL de la
aplicacion (`assets/logo.ico`, generado desde `logo.png`); si el archivo
falta o se corrompe, cae al glifo dibujado en codigo: la bandeja nunca se
queda sin icono y el aviso queda en el log.
"""

from __future__ import annotations

import logging
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING

log = logging.getLogger("aura.tray")

if TYPE_CHECKING:  # pragma: no cover
    from aura.app import AuraApp


def _logo_candidates() -> list[Path]:
    """Rutas posibles del logo, empaquetado o repo, en orden."""
    candidates: list[Path] = []
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:                       # PyInstaller: assets va en _MEIPASS
        candidates.append(Path(meipass) / "assets" / "logo.ico")
    dev_parent = Path(__file__).resolve().parent.parent
    candidates.append(dev_parent / "assets" / "logo.ico")
    return candidates


def make_icon_image():
    """Icono real de AURA (assets/logo.ico) o glifo dibujado de respaldo."""
    from PIL import Image

    for path in _logo_candidates():
        try:
            if path.is_file():
                img = Image.open(path).convert("RGBA")
                img.load()
                # La bandeja pinta iconos pequenos (~24 px fisicos): dejarle
                # a Windows bajar 256 px sale borroso; 64 px es el termino
                # dulce entre detalle y escala.
                small = img.resize((64, 64), Image.LANCZOS)
                log.info("tray icon: %s", path)
                return small
        except Exception:             # imagen corrupta: siguiente ruta
            log.warning("tray icon no pude abrir %s", path, exc_info=True)
    # Fallback: el glifo original dibujado a mano (navy + arco ambar).
    log.info("tray icon: glifo dibujado (falta assets/logo.ico)")
    from PIL import Image, ImageDraw

    size = 64
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((4, 4, size - 4, size - 4), fill=(12, 17, 23, 255))
    draw.arc((10, 10, size - 10, size - 10), 200, 330,
             fill=(242, 179, 107, 235), width=6)
    draw.arc((16, 16, size - 16, size - 16), 150, 260,
             fill=(217, 140, 63, 160), width=3)
    draw.ellipse((74 // 2 - 3, 74 // 2 - 3, 74 // 2 + 3, 74 // 2 + 3),
                 fill=(242, 179, 107, 255))
    return img


class Tray:
    def __init__(self, app: "AuraApp") -> None:
        self._app = app
        self._icon = None
        self._started = threading.Event()
        self._dnd = False
        self._voice_listening = False

    def start(self) -> None:
        import time as _time

        import pystray

        icon = pystray.Icon(
            "AURA Desktop",
            icon=make_icon_image(),
            title="AURA Desktop",
            menu=self._build_menu(pystray),
        )
        self._icon = icon
        # Windows backend tolerates a secondary thread for run_detached.
        icon.run_detached()
        # short visual-ready poll (early smoke showed a 10 s Event that was
        # never set -> guaranteed 10 s stall on every boot; keep it tiny)
        deadline = _time.time() + 2.0
        while not icon.visible and _time.time() < deadline:
            _time.sleep(0.05)

    def _build_menu(self, pystray):
        app = self._app
        return pystray.Menu(
            pystray.MenuItem("Abrir Aura", lambda *_: app.show_native(),
                             default=True),
            pystray.MenuItem("Historial (navegador)",
                             lambda *_: app.show_chat()),
            pystray.MenuItem("Ayuda rapida", lambda *_: app.show_help()),
            pystray.MenuItem(
                "Ajustes (panel de la barra)",
                lambda *_: app.bar.show_settings_panel()
                if app.bar is not None and app.bar.ready else None,
            ),
            pystray.MenuItem(
                "Buscar actualizaciones",
                lambda *_: app.tray_check_updates(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "Sincronizar ahora",
                lambda *_: app.tray_sync_now(),
                enabled=True,
            ),
            pystray.MenuItem(
                "Pausar sincronizacion",
                lambda *_: app.tray_sync_toggle(),
                enabled=True,
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "No molestar",
                pystray.Menu(
                    pystray.MenuItem(
                        "Por 30 minutos",
                        lambda *_: app.tray_dnd(30)),
                    pystray.MenuItem(
                        "Por 1 hora",
                        lambda *_: app.tray_dnd(60)),
                    pystray.MenuItem(
                        "Por 2 horas",
                        lambda *_: app.tray_dnd(120)),
                    pystray.MenuItem(
                        "Hasta mañana",
                        lambda *_: app.tray_dnd(None, until_midnight=True)),
                    pystray.Menu.SEPARATOR,
                    pystray.MenuItem(
                        "Desactivar",
                        lambda *_: app.tray_dnd(None, clear=True)),
                ),
            ),
            pystray.MenuItem("Salir", lambda *_: app.shutdown_from_tray()),
        )

    def set_dnd_indicator(self, active: bool) -> None:
        """Visible tray state for Do Not Disturb (tooltip + icon title)."""
        self._dnd = bool(active)
        self._update_title()

    def set_voice_listening(self, active: bool) -> None:
        """Show when the local wake-word detector is actively listening."""
        self._voice_listening = bool(active)
        self._update_title()

    def _update_title(self) -> None:
        icon = self._icon
        if icon is None:
            return
        title = "AURA Desktop"
        if self._voice_listening:
            title += " — Escuchando «Aura» (local)"
        if self._dnd:
            title += " — No molestar"
        try:
            icon.title = title
        except Exception:
            log.debug("tray title update failed", exc_info=True)

    def notify(self, text: str) -> bool:
        if self._icon is None:
            return False
        try:
            self._icon.notify(text, "AURA Desktop")
            return True
        except Exception:
            log.warning("tray notification failed", exc_info=True)
            return False

    def stop(self) -> None:
        if self._icon:
            try:
                self._icon.stop()
            except Exception:
                pass
