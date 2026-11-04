"""Forma y vidrio de la ventana de la barra (DWM).

Lo usa la barra NATIVA (aura.qbar): re-aplica la FORMA cada vez que la
barra crece (panel de ajustes) para que las esquinas nunca queden
cuadradas.

La forma es una region redondeada (CreateRoundRectRgn): recorta la ventana
misma — nada puede verse fuera de ella, ni el esmerilado del DWM ni
restos de WebView2. El blur-behind usa la MISMA forma redondeada, asi el
vidrio nunca asoma como un cuadrado.

Todo es best-effort y cosmético: si algo falla la barra queda cuadrada
pero funciona igual. Nada aqui lanza.
"""
from __future__ import annotations

import logging
from typing import Any

log = logging.getLogger("aura.winglass")

_DWMWA_SYSTEMBACKDROP = 38      # material de fondo (Win11 22H2+)
_DWMBT_TRANSIENT_ACRYLIC = 3    # acrylic transitorio (estilo Spotlight)
_DWMWA_CORNER_PREF = 33         # esquinas redondeadas del DWM (Win11)
_DWMWCP_ROUND = 2
_BB_ENABLE = 0x1
_BB_BLURREGION = 0x2
_RADIUS_CSS_PX = 16             # == --glass-r del CSS (referencia visual)


def shape_window(hwnd: int, width: int, height: int,
                 radius: int | None = None, dpi: float = 1.0,
                 user32: Any = None, gdi: Any = None,
                 dwm: Any = None) -> None:
    """Redondea la ventana y esmerila SOLO esa forma (nunca un cuadrado).

    - SetWindowRgn: la ventana misma queda con esquinas redondeadas; lo
      que quede fuera (el fondo cuadrado que se veia) ya no existe.
    - DwmEnableBlurBehindWindow con region redondeada: el vidrio sigue el
      contorno de la tarjeta.
    Se llama en cada redimension (la region es en pixeles fisicos de ese
    instante; una region vieja recortaria el panel crecido).
    """
    if not (hwnd and width and height):
        return
    try:
        import ctypes
        import ctypes.wintypes as wt

        user32 = user32 or ctypes.windll.user32
        gdi = gdi or ctypes.windll.gdi32
        dwm = dwm or ctypes.windll.dwmapi
        radius = int(radius if radius is not None
                     else max(8, round(_RADIUS_CSS_PX * dpi)))
        ellipse = radius * 2

        class DWM_BLURBEHIND(ctypes.Structure):
            _fields_ = [("dwFlags", ctypes.c_ulong),
                        ("fEnable", ctypes.c_int),
                        ("hRgnBlur", wt.HANDLE),
                        ("fTransitionOnMaximized", ctypes.c_int)]

        # region del vidrio: redondeada, no rectangular
        glass_rgn = gdi.CreateRoundRectRgn(
            0, 0, max(2, width + 1), max(2, height + 1), ellipse, ellipse)
        if glass_rgn:
            bb = DWM_BLURBEHIND(_BB_ENABLE | _BB_BLURREGION, True,
                                glass_rgn, False)
            dwm.DwmEnableBlurBehindWindow(hwnd, ctypes.byref(bb))
            # el DWM copia la region del blur: esta copia se puede soltar
            gdi.DeleteObject(glass_rgn)
        # forma de la VENTANA: SetWindowRgn se queda el control del objeto
        form_rgn = gdi.CreateRoundRectRgn(
            0, 0, max(2, width + 1), max(2, height + 1), ellipse, ellipse)
        if form_rgn:
            user32.SetWindowRgn(hwnd, wt.HANDLE(form_rgn), True)
    except Exception:                                        # pragma: no cover
        log.debug("shape_window falló (cosmético)", exc_info=True)


def dpi_for_window(hwnd: int, user32: Any = None) -> float:
    """Escala de DPI de la ventana (1.0 si el SO no lo dice)."""
    try:
        import ctypes

        user32 = user32 or ctypes.windll.user32
        dpi = getattr(user32, "GetDpiForWindow", None)
        if dpi is not None:
            return max(0.5, min(4.0, dpi(hwnd) / 96.0))
    except Exception:                                        # pragma: no cover
        pass
    return 1.0


def apply_backdrop(hwnd: int, width: int, height: int,
                   dwm: Any = None, gdi: Any = None) -> str:
    """Material de fondo del DWM: 'acrylic' (Win11 22H2+) | 'blur' | 'none'.

    El acrylic lo aporta el SO (Win11); en Win10 el atributo no existe y
    se cae a blur-behind, que shape_window ya deja redondeado.
    """
    try:
        import ctypes

        dwm = dwm or ctypes.windll.dwmapi
        backdrop = ctypes.c_int(_DWMBT_TRANSIENT_ACRYLIC)
        if dwm.DwmSetWindowAttribute(
                hwnd, _DWMWA_SYSTEMBACKDROP, ctypes.byref(backdrop), 4) == 0:
            corner = ctypes.c_int(_DWMWCP_ROUND)
            dwm.DwmSetWindowAttribute(
                hwnd, _DWMWA_CORNER_PREF, ctypes.byref(corner), 4)
            return "acrylic"
    except Exception:                                        # pragma: no cover
        pass
    return "blur" if _blur_only(hwnd, width, height, dwm=dwm,
                                 gdi=gdi) else "none"


def _blur_only(hwnd: int, width: int, height: int,
               dwm: Any = None, gdi: Any = None) -> bool:
    """Solo el esmerilado redondeado (camino Win10 de apply_backdrop)."""
    try:
        import ctypes
        import ctypes.wintypes as wt

        gdi = gdi or ctypes.windll.gdi32
        dwm = dwm or ctypes.windll.dwmapi

        class DWM_BLURBEHIND(ctypes.Structure):
            _fields_ = [("dwFlags", ctypes.c_ulong),
                        ("fEnable", ctypes.c_int),
                        ("hRgnBlur", wt.HANDLE),
                        ("fTransitionOnMaximized", ctypes.c_int)]

        rgn = gdi.CreateRoundRectRgn(
            0, 0, max(2, width + 1), max(2, height + 1),
            _RADIUS_CSS_PX * 2, _RADIUS_CSS_PX * 2)
        if not rgn:
            return False
        bb = DWM_BLURBEHIND(_BB_ENABLE | _BB_BLURREGION, True, rgn, False)
        ok = dwm.DwmEnableBlurBehindWindow(hwnd, ctypes.byref(bb)) == 0
        gdi.DeleteObject(rgn)
        return ok
    except Exception:                                        # pragma: no cover
        log.debug("blur-behind fallo (cosmetico)", exc_info=True)
        return False
