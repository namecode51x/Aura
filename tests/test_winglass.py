"""aura.winglass: forma redondeada de la ventana + vidrio del DWM.

El bug del "cuadrado de fondo": el blur-behind usaba una region
rectangular y la ventana misma era cuadrada, asi que por las esquinas
redondeadas de la tarjeta asomaba el esmerilado en cruz. La forma
(SetWindowRgn con CreateRoundRectRgn) recorta la ventana entera y el
vidrio usa la MISMA silueta. resize_window la re-aplica en cada cambio
de tamano porque la region es del instante anterior.
"""

import unittest

from aura import winglass


class FakeUser32:
    def __init__(self, dpi=None):
        self.rgns = []
        self._dpi = dpi

    def SetWindowRgn(self, hwnd, rgn, redraw):
        self.rgns.append(rgn)
        return True

    def GetDpiForWindow(self, hwnd):
        return self._dpi if self._dpi else 96


class FakeGdi:
    def __init__(self):
        self.rounds = []
        self.rects = []
        self.next = 7
        self.deleted = []

    def CreateRoundRectRgn(self, x, y, right, bottom, w, h):
        self.rounds.append((x, y, right, bottom, w, h))
        self.next += 1
        return self.next

    def CreateRectRgn(self, x, y, right, bottom):
        self.rects.append((x, y, right, bottom))
        return self.next + 1

    def DeleteObject(self, obj):
        self.deleted.append(obj)
        return True


class FakeDwm:
    def __init__(self, backdrop_result=1, blur_result=0):
        self.backdrop_result = backdrop_result
        self.blur_result = blur_result
        self.blurs = 0

    def DwmSetWindowAttribute(self, hwnd, attr, value, size):
        return self.backdrop_result

    def DwmEnableBlurBehindWindow(self, hwnd, structure):
        self.blurs += 1
        return self.blur_result


class ShapeWindowTests(unittest.TestCase):
    def test_shape_applies_window_region_and_blur(self):
        user32, gdi = FakeUser32(), FakeGdi()
        dwm = FakeDwm()
        winglass.shape_window(700, 700, 78, radius=16,
                              user32=user32, gdi=gdi, dwm=dwm)
        # una region para el vidrio (blur) y otra para la ventana
        self.assertEqual(len(gdi.rounds), 2)
        self.assertEqual(len(user32.rgns), 1)
        self.assertEqual(dwm.blurs, 1)
        # la region del vidrio se borra (el DWM copia; la ventana no)
        self.assertEqual(len(gdi.deleted), 1)

    def test_round_region_matches_window_size(self):
        gdi = FakeGdi()
        winglass.shape_window(700, 700, 78, radius=16,
                              user32=FakeUser32(), gdi=gdi,
                              dwm=FakeDwm())
        # CreateRoundRectRgn(x, y, right=w+1, bottom=h+1, 2r, 2r)
        self.assertEqual(gdi.rounds[0], (0, 0, 701, 79, 32, 32))
        self.assertEqual(gdi.rounds[1], (0, 0, 701, 79, 32, 32))

    def test_dpi_scales_radius(self):
        gdi = FakeGdi()
        winglass.shape_window(700, 700, 78, radius=None, dpi=1.5,
                              user32=FakeUser32(), gdi=gdi,
                              dwm=FakeDwm())
        # 16 css px * 1.5 = 24 -> elipse 48
        self.assertEqual(gdi.rounds[0][4:], (48, 48))

    def test_zero_size_is_ignored(self):
        user32, gdi = FakeUser32(), FakeGdi()
        winglass.shape_window(700, 0, 0, user32=user32, gdi=gdi)
        self.assertEqual(gdi.rounds, [])
        self.assertEqual(user32.rgns, [])

    def test_missing_gdi_functions_raise_inside_and_swallow(self):
        # sin gdi (Linux o mock incompleto): jamas lanza, solo log
        winglass.shape_window(700, 700, 78, user32=FakeUser32(),
                              gdi=object(), dwm=FakeDwm())

    def test_dpi_for_window_fallback(self):
        class NoDpiUser32:
            pass                        # sin GetDpiForWindow

        self.assertEqual(winglass.dpi_for_window(0, user32=NoDpiUser32()),
                         1.0)


class ApplyBackdropTests(unittest.TestCase):
    def test_windows11_acrylic(self):
        dwm = FakeDwm(backdrop_result=0)
        mode = winglass.apply_backdrop(700, 700, 78, dwm=dwm,
                                       gdi=FakeGdi())
        self.assertEqual(mode, "acrylic")

    def test_windows10_blur_with_round_region(self):
        dwm = FakeDwm(backdrop_result=1)
        gdi = FakeGdi()
        mode = winglass.apply_backdrop(700, 700, 78, dwm=dwm, gdi=gdi)
        self.assertEqual(mode, "blur")
        # la region del blur tambien es redondeada: nunca un cuadrado
        self.assertTrue(gdi.rects or gdi.rounds)
        self.assertEqual(gdi.rounds[-1][4:], (32, 32))

    def test_all_fail_returns_none(self):
        dwm = FakeDwm(backdrop_result=1, blur_result=1)
        mode = winglass.apply_backdrop(700, 700, 78, dwm=dwm,
                                       gdi=FakeGdi())
        self.assertEqual(mode, "none")


if __name__ == "__main__":
    unittest.main()
