"""Pruebas de la geometria del overlay (sin Qt app real, objetos falsos).

taskbar_band / _band_from_insets son funciones puras sobre duck-objects,
asi se pueden probar bordes de barra, DPI y autoocultar sin mover (ni
petar) la barra de tareas real del desarrollador.
"""

import pytest

pytest.importorskip('PySide6')
import json                                        # noqa: E402
import socket                                      # noqa: E402
import unittest                                    # noqa: E402
from unittest import mock                          # noqa: E402

from PySide6.QtCore import QRect                   # noqa: E402
from PySide6.QtWidgets import QApplication         # noqa: E402

from aura import overlay_visualizer as ov           # noqa: E402


class FakeScreen:
    """Qt-like: geometry / availableGeometry / devicePixelRatio."""

    def __init__(self, geometry, available, dpr=1.0):
        self._geometry = geometry
        self._available = available
        self._dpr = dpr

    def geometry(self):
        return self._geometry

    def availableGeometry(self):
        return self._available

    def devicePixelRatio(self):
        return self._dpr


class TaskbarInsetTests(unittest.TestCase):
    def test_bottom(self):
        screen = FakeScreen(QRect(0, 0, 1920, 1080),
                            QRect(0, 0, 1920, 1032))
        edge, band = ov.taskbar_band(screen)
        self.assertEqual(edge, 'bottom')
        self.assertEqual(band.height(), 48)
        self.assertEqual(band.width(), 1920)

    def test_glow_radius_fits_window(self):
        """El halo muere DENTRO del widget: sin lineas rectas alrededor."""
        self.assertEqual(ov.glow_radius(296, 286), 286 / 2.0 - 0.5)
        self.assertEqual(ov.glow_radius(120, 32), 32 / 2.0 - 0.5)
        # ventana diminuta no rompe (radio minimo 1)
        self.assertGreaterEqual(ov.glow_radius(1, 1), 1.0)

    def test_top(self):
        screen = FakeScreen(QRect(0, 0, 1920, 1080),
                            QRect(0, 48, 1920, 1080))
        edge, band = ov.taskbar_band(screen)
        self.assertEqual(edge, 'top')
        self.assertEqual(band.top(), 0)
        self.assertEqual(band.height(), 48)

    def test_left(self):
        screen = FakeScreen(QRect(0, 0, 1920, 1080),
                            QRect(96, 0, 1920, 1080))
        edge, band = ov.taskbar_band(screen)
        self.assertEqual(edge, 'left')
        self.assertEqual(band.width(), 96)

    def test_right(self):
        available = QRect(0, 0, 1920 - 120, 1080)   # barra a la derecha
        screen = FakeScreen(QRect(0, 0, 1920, 1080), available)
        edge, band = ov.taskbar_band(screen)
        self.assertEqual(edge, 'right')
        self.assertEqual(band.width(), 120)

    def test_autohide_falls_back_classic_bottom_48(self):
        """Autoocultar sin respuesta de Windows: supuesto clasico abajo 48."""
        screen = FakeScreen(QRect(0, 0, 1920, 1080),
                            QRect(0, 0, 1920, 1080))
        self.assertTrue(hasattr(ov, 'taskbar_rect_physical'))
        with mock.patch.object(ov, 'taskbar_rect_physical',
                               lambda m: None):
            edge, band = ov.taskbar_band(screen)
        self.assertEqual(edge, 'bottom')
        self.assertEqual(band.height(), 48)
        self.assertEqual(band.bottom(), 1079)

    def test_autohide_queries_real_rect_bottom(self):
        """Autoocultar: Windows contesta rect fisico; conversion a logico."""
        try:
            from unittest import mock
        except ImportError:                             # pragma: no cover
            pass
        screen = FakeScreen(QRect(0, 0, 1280, 720),
                            QRect(0, 0, 1280, 720), dpr=1.5)
        with mock.patch.object(ov, 'taskbar_rect_physical',
                               lambda m: ('bottom', (0, 1080, 1920, 1140))):
            edge, band = ov.taskbar_band(screen)
        # fisico 1920x720, barra 60 px fis = 40 px logicos a 150%
        self.assertEqual(edge, 'bottom')
        self.assertEqual(band.height(), 40)
        self.assertEqual(band.width(), 1280)

    def test_autohide_real_rect_left(self):
        from unittest import mock

        screen = FakeScreen(QRect(0, 0, 1600, 900), QRect(0, 0, 1600, 900),
                            dpr=2.0)
        with mock.patch.object(ov, 'taskbar_rect_physical',
                               lambda m: ('left', (0, 0, 96, 1800))):
            edge, band = ov.taskbar_band(screen)
        self.assertEqual(edge, 'left')
        self.assertEqual(band.width(), 48)
        self.assertEqual(band.height(), 900)


class OverlayColorUpdateTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_config_packet_applies_color_without_restarting_overlay(self):
        overlay = ov.Overlay(port=0)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sender.sendto(
                json.dumps({"t": "config",
                            "overlay_color": "#4D9DE0"}).encode("utf-8"),
                ("127.0.0.1", overlay.sock.localPort()))
            overlay._read()
            for _ in range(5):
                self.app.processEvents()
            self.assertEqual(overlay._color.name().upper(), "#4D9DE0")
        finally:
            sender.close()
            overlay.sock.close()
            overlay.deleteLater()

    def test_presence_states_are_distinct_and_static_states_have_no_timer(self):
        overlay = ov.Overlay(port=0)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        config = {
            'overlay_style': 'orb',
            'overlay_position': 'center',
            'overlay_color': '#FFB25B',
            'overlay_enabled': True,
            'overlay_screen': 'primary',
        }
        try:
            with mock.patch.object(ov, 'load_cfg', lambda: dict(config)), \
                    mock.patch.object(
                        ov, 'overlay_rect', lambda _cfg: QRect(100, 100, 200, 200)):
                for state, expected_opacity in (
                        ('attentive', 0.6), ('resting', 0.24)):
                    sender.sendto(
                        json.dumps(
                            {'t': 'presence', 'mode': state}).encode('utf-8'),
                        ('127.0.0.1', overlay.sock.localPort()))
                    overlay._read()
                    self.app.processEvents()
                    self.assertEqual(overlay._visual_state, state)
                    self.assertEqual(overlay._appear, expected_opacity)
                    self.assertTrue(overlay.isVisible())
                    self.assertFalse(overlay._timer.isActive())

                sender.sendto(
                    b'{"t":"presence","mode":"working"}',
                    ('127.0.0.1', overlay.sock.localPort()))
                overlay._read()
                self.assertEqual(overlay._visual_state, 'working')
                self.assertTrue(overlay._timer.isActive())

                overlay.set_speaking(True)
                self.assertEqual(overlay._visual_state, 'speaking')
                overlay.set_speaking(False)
                self.assertEqual(overlay._visual_state, 'working')

                sender.sendto(
                    b'{"t":"presence","mode":null}',
                    ('127.0.0.1', overlay.sock.localPort()))
                overlay._read()
                overlay._appear = 0.0
                overlay._tick()
                self.assertEqual(overlay._visual_state, 'hidden')
                self.assertFalse(overlay._timer.isActive())
                self.assertFalse(overlay._top_timer.isActive())
                self.assertFalse(overlay.isVisible())
        finally:
            sender.close()
            overlay.sock.close()
            overlay.deleteLater()


class OverlayRectTests(unittest.TestCase):
    def _cfg(self, position):
        return {'overlay_position': position, 'overlay_screen': 'primary',
                'overlay_style': 'waveform', 'overlay_color': '#FFB25B',
                'overlay_enabled': True}

    def test_taskbar_compact_size_and_left_alignment(self):
        from unittest import mock

        screen = FakeScreen(QRect(0, 0, 1920, 1080),
                            QRect(0, 0, 1920, 1032))
        # dock determinista: el hueco real entre botones de apps y bandeja
        # depende del taskbar FISICO de la maquina (Win11/Server/traylab);
        # se stuba None para probar SIEMPRE el desenlace clasico (margen).
        with mock.patch.object(ov, 'pick_screen', lambda mode: screen), \
                mock.patch.object(ov, 'taskbar_dock',
                                  lambda m, dpr: None):
            rect = ov.overlay_rect(self._cfg('taskbar'))
        self.assertEqual(rect.width(), 120)
        self.assertEqual(rect.height(), 32)
        # a la izquierda del band, con margen
        self.assertEqual(rect.left(), ov.TASKBAR_MARGIN)
        # verticalmente centrado en la barra de tareas (docked abajo)
        self.assertLessEqual(abs(rect.center().y() - 1056), 2)

    def test_center_mode_sizes(self):
        from unittest import mock

        screen = FakeScreen(QRect(0, 0, 1920, 1080),
                            QRect(0, 0, 1920, 1032))
        with mock.patch.object(ov, 'pick_screen', lambda mode: screen):
            rect = ov.overlay_rect(self._cfg('center'))
        self.assertEqual(rect.width(), ov.CENTER_SIZE[0])
        self.assertEqual(rect.height(), ov.CENTER_SIZE[1])
        self.assertLessEqual(abs(rect.center().x() - 960), 2)
        self.assertLessEqual(abs(rect.center().y() - 540), 2)

    # -- orillas y esquinas (pon tu voz a la izquierda / en una esquina) --
    def test_edge_positions_respect_the_taskbar(self):
        from unittest import mock

        # barra de tareas abajo (1080-1032): las orillas usan el area
        # DISPONIBLE, nunca se meten donde vive la barra
        screen = FakeScreen(QRect(0, 0, 1920, 1080),
                            QRect(0, 0, 1920, 1032))
        with mock.patch.object(ov, 'pick_screen', lambda mode: screen):
            left = ov.overlay_rect(self._cfg('left'))
            right = ov.overlay_rect(self._cfg('right'))
            tl = ov.overlay_rect(self._cfg('top-left'))
            br = ov.overlay_rect(self._cfg('bottom-right'))
        for rect in (left, right, tl, br):
            self.assertEqual(rect.width(), ov.EDGE_SIZE[0])
            self.assertEqual(rect.height(), ov.EDGE_SIZE[1])
        self.assertEqual(left.left(), ov.EDGE_MARGIN)
        # area.right() = 1919 (QRect inclusivo): x = right - margen - ancho
        self.assertEqual(right.left(), 1919 - ov.EDGE_MARGIN
                         - ov.EDGE_SIZE[0])
        self.assertEqual(tl.top(), ov.EDGE_MARGIN)
        self.assertEqual(br.bottom(), 1031 - ov.EDGE_MARGIN - 1)
        # orillas: centradas verticalmente en el AREA disponible
        self.assertLessEqual(abs(left.center().y() - 516), 2)

    def test_edge_positions_survive_a_side_docked_taskbar(self):
        from unittest import mock

        # barra acoplada a la IZQUIERDA (caso raro pero real): area
        # disponible desplazada y "left" no tapa la barra
        screen = FakeScreen(QRect(0, 0, 1920, 1080),
                            QRect(100, 0, 1820, 1080))
        with mock.patch.object(ov, 'pick_screen', lambda mode: screen):
            left = ov.overlay_rect(self._cfg('left'))
            tl = ov.overlay_rect(self._cfg('top-left'))
        self.assertEqual(left.left(), 100 + ov.EDGE_MARGIN)
        self.assertEqual(tl.left(), 100 + ov.EDGE_MARGIN)
        self.assertEqual(tl.top(), ov.EDGE_MARGIN)

    def test_positions_whitelist(self):
        for pos in ('center', 'taskbar', 'left', 'right', 'top-left',
                    'top-right', 'bottom-left', 'bottom-right'):
            self.assertIn(pos, ov.POSITIONS)


if __name__ == "__main__":
    unittest.main()
