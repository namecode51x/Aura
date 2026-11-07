"""Unit tests de la barra nativa (aura.qbar): logica no visual.

Todo corre OFFSCREEN (QT_QPA_PLATFORM=offscreen) o con falsos de Windows:
- maquina de estados y retencion de texto (BarState);
- seleccion de efectos con dwm/gdi/user32 falsos (acrylic/painted);
- geografia pura (posicion, clamp de ancho);
- build del SO y "reducir animaciones";
- ventana: ciclo completo con animaciones a 0 (offscreen).
"""

import os
import subprocess
import sys
import time
import unittest
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from aura import qbar


class WindowsBuildTests(unittest.TestCase):
    def test_win11_22h2_supports_acrylic(self):
        self.assertTrue(qbar.build_supports_acrylic(22621))
        self.assertTrue(qbar.build_supports_acrylic(26100))

    def test_win10_and_older_win11_do_not(self):
        self.assertFalse(qbar.build_supports_acrylic(19044))   # Win10 21H2
        self.assertFalse(qbar.build_supports_acrylic(22000))   # Win11 21H2

    def test_zero_build_is_conservative(self):
        self.assertFalse(qbar.build_supports_acrylic(0))


class AnimationsTests(unittest.TestCase):
    def test_reduce_animations_disables(self):
        class FakeUser32:
            @staticmethod
            def SystemParametersInfoW(action, size, pointer, flags):
                # ANIMATIONINFO.iMinAnimate = 0 -> animaciones apagadas
                pointer._obj_.iMinAnimate if False else None
                import ctypes
                info = ctypes.cast(pointer,
                                   ctypes.POINTER(qbar.ctypes.c_int * 2))
                info[0][1] = 0
                return 1

        self.assertFalse(qbar.animations_allowed(FakeUser32))

    def test_default_on(self):
        class FakeUser32:
            @staticmethod
            def SystemParametersInfoW(action, size, pointer, flags):
                import ctypes
                info = ctypes.cast(pointer,
                                   ctypes.POINTER(qbar.ctypes.c_int * 2))
                info[0][1] = 1
                return 1

        self.assertTrue(qbar.animations_allowed(FakeUser32))

    def test_failure_means_animations_on(self):
        class Boom:
            def __getattr__(self, name):
                raise OSError("sin user32")

        self.assertTrue(qbar.animations_allowed(Boom()))


class EffectSelectionTests(unittest.TestCase):
    """Seleccion acrylic/painted con falsos del DWM (como test_barwin)."""

    E_INVALIDARG = -2144927146

    class FakeDwm:
        def __init__(self, backdrop_result=0):
            self.backdrop_result = backdrop_result
            self.attrs = []

        def DwmSetWindowAttribute(self, hwnd, attr, value, size):
            self.attrs.append(attr)
            return self.backdrop_result

    class FakeGdi:
        def CreateRoundRectRgn(self, *a):
            return 7

        def DeleteObject(self, obj):
            return True

    class FakeUser32:
        def SetWindowRgn(self, hwnd, rgn, redraw):
            return True

        def GetDpiForWindow(self, hwnd):
            return 96

    def test_win11_uses_system_acrylic(self):
        dwm = self.FakeDwm(backdrop_result=0)
        mode = qbar.select_effect(1234, 22621, 640, 58, dwm=dwm)
        self.assertEqual(mode, "acrylic")
        self.assertIn(38, dwm.attrs)          # SYSTEMBACKDROP
        self.assertIn(33, dwm.attrs)          # esquinas
        self.assertIn(20, dwm.attrs)          # oscuro inmersivo

    def test_win10_goes_straight_to_painted(self):
        """Win10 SIN blur DWM: la region GDI recorta sin anti-aliasing y
        granula; la losa pintada propia es nitida (remodel 2026-10-22)."""
        dwm = mock.MagicMock()
        dwm.DwmSetWindowAttribute.return_value = self.E_INVALIDARG
        dwm.DwmEnableBlurBehindWindow.return_value = 0
        mode = qbar.select_effect(1234, 19044, 640, 58, dwm=dwm,
                                  gdi=self.FakeGdi(),
                                  user32=self.FakeUser32())
        self.assertEqual(mode, "painted")
        # jamas vuelve a intentar blur-behind ni regiones de GDI
        self.assertFalse(dwm.DwmEnableBlurBehindWindow.called)

    def test_everything_failing_falls_back_to_painted(self):
        dwm = mock.MagicMock()
        dwm.DwmSetWindowAttribute.return_value = self.E_INVALIDARG
        dwm.DwmEnableBlurBehindWindow.return_value = self.E_INVALIDARG
        mode = qbar.select_effect(1234, 19044, 640, 58, dwm=dwm,
                                  gdi=self.FakeGdi(),
                                  user32=self.FakeUser32())
        self.assertEqual(mode, "painted")

    def test_win11_backdrop_rejected_falls_back_to_painted(self):
        dwm = mock.MagicMock()
        dwm.DwmSetWindowAttribute.return_value = self.E_INVALIDARG
        dwm.DwmEnableBlurBehindWindow.return_value = 0
        mode = qbar.select_effect(1234, 22621, 640, 58, dwm=dwm,
                                  gdi=self.FakeGdi(),
                                  user32=self.FakeUser32())
        self.assertEqual(mode, "painted")


class BarStateTests(unittest.TestCase):
    def test_stash_and_retain(self):
        state = qbar.BarState()
        state.stash_text("hola")
        self.assertEqual(state.retained_text(), "hola")

    def test_retention_expires(self):
        state = qbar.BarState()
        state.stash_text("hola")
        self.assertEqual(
            state.retained_text(now=qbar.time.monotonic()
                                + qbar.TEXT_RETENTION_S + 1), "")

    def test_submit_clears_retention(self):
        state = qbar.BarState()
        state.stash_text("borrador")
        state.mark_submitted()
        self.assertEqual(state.retained_text(), "")

    def test_initial_state_hidden(self):
        self.assertEqual(qbar.BarState().state, qbar.BarState.HIDDEN)
        self.assertFalse(qbar.BarState().thinking)


class GeometryTests(unittest.TestCase):
    def test_clamp_width(self):
        self.assertEqual(qbar.clamp_width(None), 440)      # default compacto
        self.assertEqual(qbar.clamp_width(700), 620)       # techo
        self.assertEqual(qbar.clamp_width(200), 400)       # piso
        self.assertEqual(qbar.clamp_width("basura"), 440)
        self.assertEqual(qbar.clamp_width(430), 430)

    def test_position_upper_third_centered(self):
        x, y = qbar.bar_position(0, 0, 1920, 1080, 640, 58)
        self.assertEqual(x, (1920 - 640) // 2)
        # tercio superior: centro del tercio (1080/3=360; centro 180; -29)
        self.assertEqual(y, 151)
        self.assertLess(y + 58, 1080 / 3)

    def test_position_on_secondary_monitor(self):
        x, y = qbar.bar_position(-1920, 0, 1920, 1080, 640, 58)
        self.assertEqual(x, -1920 + (1920 - 640) // 2)

    def test_position_never_glued_to_top(self):
        _, y = qbar.bar_position(0, 0, 800, 300, 640, 58)
        self.assertGreaterEqual(y, 8)

    def test_design_constants_in_spec_ranges(self):
        """Pildora premium compacta (spec 5): no crece a barra de chat."""
        self.assertTrue(430 <= qbar.BAR_W_DEFAULT <= 470)
        self.assertTrue(380 <= qbar.BAR_W_MIN <= 430)
        self.assertTrue(42 <= qbar.BAR_H <= 50)
        # radio = mitad del alto: los extremos son una pildora real
        self.assertEqual(qbar.RADIUS, qbar.BAR_H // 2)
        self.assertTrue(qbar.PAD_X >= 14)
        self.assertTrue(160 <= qbar.OPEN_MS <= 220)
        self.assertTrue(110 <= qbar.CLOSE_MS <= 160)
        self.assertTrue(qbar.ICON_D >= 12)
        self.assertEqual(qbar.input_left(),
                         qbar.PAD_X + qbar.ICON_D + qbar.ICON_GAP)


class BarWindowTests(unittest.TestCase):
    """Ciclo completo de la ventana en offscreen (animaciones a 0)."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _window(self, effect=None):
        Win = qbar.build_bar_window(anim_ms=0,
                                    forced_effect=effect)
        return Win(on_submit=None, bar_w=700)

    def test_open_send_close_cycle(self):
        sent = []
        win = self._window("painted")
        win._on_submit = sent.append
        win.open_bar()
        self.app.processEvents()
        self.assertEqual(win.state, win.OPEN)
        self.assertTrue(win.isVisible())
        # clamp 700->BAR_W_MAX + margenes de sombra del modo pintado
        self.assertEqual(win.width(), qbar.BAR_W_MAX + 2 * win._margin)
        win._input.setText("  hola  ")
        win._input.returnPressed.emit()
        self.app.processEvents()
        self.assertEqual(sent, ["hola"])            # recortado al enviar
        self.assertEqual(win.state, win.HIDDEN)
        self.assertFalse(win.isVisible())
        self.assertEqual(win.retained_text(), "")   # lo enviado no se retiene

    def test_escape_keeps_draft(self):
        win = self._window("painted")
        win.open_bar()
        self.app.processEvents()
        win._input.setText("borrador")
        win._input.escape.emit()
        self.app.processEvents()
        self.assertEqual(win.state, win.HIDDEN)
        self.assertEqual(win.retained_text(), "borrador")
        # reabrir: el borrador vuelve
        win.open_bar()
        self.app.processEvents()
        self.assertEqual(win._input.text(), "borrador")
        win._input.setText("")                       # limpiar para el siguiente
        win.close_without_send()
        self.app.processEvents()

    def test_draft_expires_before_reopen(self):
        win = self._window("painted")
        win.open_bar()
        self.app.processEvents()
        win._input.setText("viejo")
        win.close_without_send()
        self.app.processEvents()
        win._kept_at -= qbar.TEXT_RETENTION_S + 1    # forzar vencimiento
        win.open_bar()
        self.app.processEvents()
        self.assertEqual(win._input.text(), "")
        win.close_without_send()
        self.app.processEvents()

    def test_empty_enter_closes_without_send(self):
        sent = []
        win = self._window("painted")
        win._on_submit = sent.append
        win.open_bar()
        self.app.processEvents()
        win._input.returnPressed.emit()
        self.app.processEvents()
        self.assertEqual(sent, [])

    def test_blur_mode_has_no_margin_and_painted_has_shadow_room(self):
        blur = self._window("blur")
        self.assertEqual(blur._margin, 0)
        self.assertEqual(blur.width(), qbar.BAR_W_MAX)
        painted = self._window("painted")
        self.assertEqual(painted._margin, 26)
        self.assertEqual(painted.width(), qbar.BAR_W_MAX + 52)

    def test_painting_all_effects_and_thinking(self):
        for effect in ("painted", "blur", "acrylic"):
            win = self._window(effect)
            win.open_bar()
            self.app.processEvents()
            win.set_thinking(True)
            self.assertTrue(win.thinking)
            for _ in range(4):
                win._tick_think()
            win._input.setText("texto")     # hint ↵ visible
            pixmap = win.grab()
            self.assertFalse(pixmap.isNull())
            win.set_thinking(False)
            win.close_without_send()
            self.app.processEvents()

    def test_painted_shadow_does_not_import_numpy(self):
        project_root = os.path.dirname(os.path.dirname(__file__))
        script = (
            "import sys; "
            "from PySide6.QtWidgets import QApplication; "
            "from aura.qbar import build_bar_window; "
            "app = QApplication([]); "
            "window = build_bar_window(anim_ms=0, forced_effect='painted')"
            "(on_submit=None); "
            "pixmap = window._render_shadow(); "
            "print(not pixmap.isNull(), "
            "any(name == 'numpy' or name.startswith('numpy.') "
            "for name in sys.modules))"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=project_root,
            env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )

        self.assertEqual(result.stdout.strip(), "True False")

    def test_layout_input_geometry(self):
        win = self._window("blur")
        geo = win._input.geometry()
        # entra en la tarjeta tras la estrella y deja hueco para el ↵
        self.assertEqual(geo.left(), qbar.input_left())
        self.assertLessEqual(geo.right(), win._bar_w - qbar.PAD_X - 20)
        self.assertGreater(geo.width(), 400)


class BarControllerTests(unittest.TestCase):
    def test_safety_net_finishes_a_stuck_close(self):
        # Si el event loop se cuelga un RATO y la animacion de cierre queda
        # a medias (barra visible, state CLOSING), la red de seguridad
        # garantiza que LA BARRA SIEMPRE termina oculta.
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        Win = qbar.build_bar_window(anim_ms=None, forced_effect="painted")
        win = Win(on_submit=None)
        win.open_bar()
        app.processEvents()
        win._input.setText("medias anim")
        win.close_without_send()      # arma la red + arranca la salida
        app.processEvents()
        win._slide.stop()             # congelar: como un event loop muerto
        self.assertEqual(win.state, win.CLOSING)
        self.assertTrue(win.isVisible())
        # vence la red (close_ms + 250) y termina el cierre en seco
        win._safety_net()
        app.processEvents()
        self.assertEqual(win.state, win.HIDDEN)
        self.assertFalse(win.isVisible())
        win.deleteLater()
        app.processEvents()

    def test_safety_net_finishes_a_stuck_open(self):
        # Igual que el de cierre pero en la APERTURA: si la animacion queda
        # a medias, la barra debe quedar COMPLETA (opacidad 1.0, en su
        # posicion final) y abierta, no medio transparente para siempre.
        from PySide6.QtWidgets import QApplication

        app = QApplication.instance() or QApplication([])
        Win = qbar.build_bar_window(anim_ms=None, forced_effect="painted")
        win = Win(on_submit=None)
        win.open_bar()
        app.processEvents()
        win._slide.stop()         # congelar la entrada a medias
        self.assertEqual(win.state, win.OPENING)
        self.assertLess(win.windowOpacity(), 1.0)
        win._safety_net()
        app.processEvents()
        self.assertEqual(win.state, win.OPEN)
        self.assertEqual(win.windowOpacity(), 1.0)
        self.assertTrue(win.isVisible())
        # y que Escape siga funcionando normalmente despues del rescate
        win._input.setText("still usable")
        win._input.escape.emit()
        for _ in range(40):              # desagota el fade real (~100 ms)
            if win.state == win.HIDDEN and not win.isVisible():
                break
            app.processEvents()
            app.thread().msleep(10)
        self.assertEqual(win.state, win.HIDDEN)
        win.deleteLater()
        app.processEvents()

    def test_invoke_before_start_is_silent(self):
        controller = qbar.BarController(lambda text: None)
        controller.show_bar()               # no lanza aunque no haya ventana
        controller.set_thinking(True)
        controller.toggle()
        controller.stop()                   # sin hilo: no lanza


class EnqueuePathTests(unittest.TestCase):
    """El camino del atajo: invokeMethod debe ENCOLAR de verdad.

    Regresion: sin el decorador @Slot en open_bar, QMetaObject.invokeMethod
    devolvia False y BarController.show_bar() fallaba EN SILENCIO (la barra
    nunca abria por esa via, ni habia error en el log).
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_open_bar_is_a_real_slot(self):
        from PySide6.QtCore import QMetaObject, Qt

        Win = qbar.build_bar_window(anim_ms=0, forced_effect="painted")
        win = Win(on_submit=None)
        ok = QMetaObject.invokeMethod(win, "open_bar",
                                      Qt.ConnectionType.QueuedConnection)
        self.assertTrue(ok, "open_bar no se encolo (falta @Slot?)")
        self.app.processEvents()
        self.assertTrue(win.isVisible())
        win.close_without_send()
        self.app.processEvents()

    def test_letter_spacing_is_total_percent_semantics(self):
        # Qt interpreta PercentageSpacing como el porcentaje TOTAL del
        # avance natural: 3.0 colapsa TODO el texto en un glu (regresion
        # vista en esta maquina). "+3% de aire" es 103.0.
        self.assertGreaterEqual(qbar.LETTER_SPACING_PCT, 100.0)
        self.assertLessEqual(qbar.LETTER_SPACING_PCT, 106.0)


class SettingsSpecTests(unittest.TestCase):
    """El spec de ajustes es la fuente de verdad del panel (sin Qt)."""

    def test_spec_items_are_valid_and_unique(self):
        seen = set()
        for item in qbar.SETTINGS_ITEMS:
            if "group" in item:
                self.assertNotIn("key", item)
                continue
            if seen is not None:
                pass
            key = item["key"]
            ident = f"{key}.{item['sub']}" if item.get("sub") else key
            try:
                self.assertNotIn(ident, seen)
                self.assertIn(item["type"],
                              ("toggle", "choice", "number", "text",
                               "action", "color_palette"))
                if item["type"] == "choice":
                    self.assertTrue(item.get("options"))
                if item["type"] == "action":
                    # acciones puntuales (boton), no valores persistidos
                    self.assertFalse(item.get("restart"))
            finally:
                seen.add(ident)
        # tiene los grupos y ajustes clave que el usuario pide siempre
        self.assertIn("spotify_ui_automation", seen)
        self.assertIn("tts_engine", seen)
        self.assertIn("edge_voice", seen)
        self.assertIn("overlay_position", seen)
        self.assertIn("overlay_screen", seen)
        self.assertIn("overlay_color", seen)
        self.assertEqual(len(qbar.OVERLAY_COLOR_PALETTE), 6)
        self.assertIn("integrations.open", seen)
        self.assertIn("hotkey", seen)
        self.assertIn("profile.name", seen)
        self.assertIn("profile.formality", seen)
        self.assertIn("profile.reset", seen)
        # cero webs: la fila que abria la web de integraciones YA NO existe
        self.assertNotIn("open_web_integrations", seen)

    def test_width_control_matches_design_limits(self):
        """El spin de ancho debe mover EXACTAMENTE el rango que clamp_width
        aplica: si no, el panel muestra 380 mientras la barra mide 400."""
        item = next(i for i in qbar.SETTINGS_ITEMS
                    if i.get("key") == "bar_width")
        self.assertEqual(item["min"], qbar.BAR_W_MIN)
        self.assertEqual(item["max"], qbar.BAR_W_MAX)

    def test_filter_settings(self):
        todos = qbar.filter_settings()
        self.assertGreater(len(todos), 10)
        spotify = qbar.filter_settings(qbar.SETTINGS_ITEMS, "spotify")
        self.assertIn("spotify_ui_automation", spotify)
        self.assertNotIn("hotkey", spotify)
        # sin acentos: 'configuracion' matchea si existiera la palabra
        voz = qbar.filter_settings(qbar.SETTINGS_ITEMS, "voz")
        self.assertIn("tts_engine", voz)
        self.assertIn("edge_voice",
                      qbar.filter_settings(qbar.SETTINGS_ITEMS, "voz y orbe"))
        self.assertIn("integrations",
                      qbar.filter_settings(qbar.SETTINGS_ITEMS,
                                           "integraciones"))
        # filtro sin resultados -> vacio, no todas las filas
        self.assertEqual(
            qbar.filter_settings(qbar.SETTINGS_ITEMS, "zzz-nada-que-ver"),
            [])


class SettingsModeTests(unittest.TestCase):
    """El modo AJUSTES de la barra: /settings expande el panel nativo."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _win(self, values=None, changes=None):
        Win = qbar.build_bar_window(anim_ms=0, forced_effect="painted")
        store = dict(values or {})
        handler = None
        if changes is not None:
            handler = lambda key, value: changes.append((key, value))
        return Win(on_submit=None, bar_w=430,
                   on_setting=handler,
                   get_setting=store.get)

    def test_send_settings_command_opens_the_panel(self):
        """La barra INTERCEPTA /settings: no se sube a la app."""
        changes = []
        win = self._win(changes=changes)
        win.open_bar()
        self.app.processEvents()
        win._input.setText("/settings")
        win._input.returnPressed.emit()
        self.app.processEvents()
        self.assertTrue(win._settings_mode)
        panel = win._ensure_panel()
        self.assertTrue(panel._menu.isVisible())
        self.assertLessEqual(panel._menu.width(), panel.width())
        self.assertLessEqual(panel.widget().width(), panel.viewport().width())
        self.assertTrue(all(
            button.geometry().right() <= panel._menu.width()
            for button in panel._category_buttons.values()))
        visible = [row["key"] for row in panel._rows
                   if not row.get("group") and row["frame"].isVisible()]
        self.assertEqual(visible, [])
        self.assertTrue(win.isVisible())     # la barra queda viva
        win._input.escape.emit()
        self.app.processEvents()
        self.assertFalse(win._settings_mode)
        self.assertTrue(win.isVisible())     # 1er Esc: solo cierra el panel
        self.assertEqual(changes, [])
        win._input.escape.emit()
        self.app.processEvents()
        self.assertFalse(win.isVisible())    # 2do Esc: cierra la barra

    def test_toggle_persists_through_callback(self):
        changes = []
        win = self._win(values={"spotify_ui_automation": False},
                        changes=changes)
        win.open_settings()
        self.app.processEvents()
        self.assertTrue(win._settings_mode)
        panel = win._panel
        panel.select_category("Integraciones")
        target = next(row for row in panel._rows
                      if row.get("key") == "spotify_ui_automation")
        target["frame"].setChecked(True)
        self.app.processEvents()
        self.assertIn(("spotify_ui_automation", True), changes)
        win.close_without_send()
        self.app.processEvents()

    def test_panel_defers_category_controls_until_selected(self):
        win = self._win()
        win.open_settings()
        self.app.processEvents()
        panel = win._panel
        self.assertEqual(panel._rows, [])
        panel.select_category("General")
        self.assertIn(
            "bar_width", {row.get("key") for row in panel._rows})
        self.assertNotIn(
            "spotify_ui_automation",
            {row.get("key") for row in panel._rows})
        win.close_without_send()
        self.app.processEvents()

    def test_bar_width_change_resizes_live(self):
        changes = []
        win = self._win(values={"bar_width": 430}, changes=changes)
        win.open_settings()
        self.app.processEvents()
        panel = win._panel
        panel.select_category("General")
        target = next(row for row in panel._rows
                      if row.get("key") == "bar_width")
        target["control"].setValue(500)
        self.app.processEvents()
        self.assertIn(("bar_width", 500), changes)
        self.assertEqual(win._bar_w, 500)
        win.close_without_send()
        self.app.processEvents()

    def test_searching_the_panel_filters_rows(self):
        win = self._win()
        win.open_settings()
        self.app.processEvents()
        win._input.setText("spotify")
        self.app.processEvents()
        panel = win._panel
        target = next(row for row in panel._rows
                      if row.get("key") == "spotify_ui_automation")
        self.assertTrue(target["frame"].isVisible())
        self.assertNotIn(
            "power_commands_enabled",
            {row.get("key") for row in panel._rows})
        win._input.escape.emit()
        self.app.processEvents()
        win.close_without_send()
        self.app.processEvents()

    def test_voice_category_exposes_model_and_orb_location(self):
        win = self._win()
        win.open_settings()
        self.app.processEvents()
        panel = win._panel
        panel._category_buttons["Voz y orbe"].click()
        self.app.processEvents()
        visible = {
            row.get("key") for row in panel._rows
            if not row.get("group") and row["frame"].isVisible()
        }
        self.assertIn("edge_voice", visible)
        self.assertIn("overlay_position", visible)
        self.assertIn("overlay_screen", visible)
        self.assertNotIn("profile", visible)
        win.close_without_send()
        self.app.processEvents()

    def test_color_palette_saves_selection_and_marks_current_color(self):
        from PySide6.QtWidgets import QPushButton

        changes = []
        win = self._win(values={"overlay_color": "#FFB25B"},
                        changes=changes)
        win.open_settings()
        self.app.processEvents()
        panel = win._panel
        panel.select_category("Voz y orbe")
        row = next(item for item in panel._rows
                   if item.get("key") == "overlay_color")
        swatches = row["control"].findChildren(QPushButton)
        self.assertEqual(len(swatches), 6)
        self.assertEqual(sum(button.isChecked() for button in swatches), 1)
        blue = next(button for button in swatches
                    if button.accessibleName() == "Azul")
        blue.click()
        self.app.processEvents()
        self.assertIn(("overlay_color", "#4D9DE0"), changes)
        win.close_without_send()
        self.app.processEvents()

    def test_open_settings_when_hidden_opens_the_bar(self):
        win = self._win()
        win.open_settings()
        self.app.processEvents()
        self.assertTrue(win.isVisible())
        self.assertTrue(win._settings_mode)
        win._input.escape.emit()           # panel fuera
        self.app.processEvents()
        win.close_without_send()           # barra fuera
        self.app.processEvents()


class ClickAwayGuardTests(unittest.TestCase):
    """"Clic fuera de la barra la cierra" (guard WH_MOUSE_LL, logica pura).

    El hook real de Windows no se testea aqui (necesita input de verdad):
    se prueban las reglas de decision `_click_guard_hit`, que es la unica
    parte con criterio (el hook solo translate coordenadas -> llamada).
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _win(self):
        Win = qbar.build_bar_window(anim_ms=0, forced_effect="painted")
        win = Win(on_submit=None)
        win.open_bar()
        self.app.processEvents()
        # simular que la gracia tras abrir ya paso (el open real la activa)
        win._shown_at = time.monotonic() - (qbar.FOCUS_GRACE_MS + 1) / 1000.0
        return win

    def test_click_outside_closes_the_bar(self):
        win = self._win()
        self.assertTrue(win.isVisible())
        rect = win._bar_screen_rect()
        win._click_guard_hit(rect.right() + 500, rect.top() + 300)
        self.app.processEvents()           # singleShot(0) se ejecuta aqui
        self.assertFalse(win.isVisible())
        self.assertEqual(win.state, qbar.BarState.HIDDEN)

    def test_click_inside_the_bar_stays(self):
        win = self._win()
        rect = win._bar_screen_rect()
        win._click_guard_hit(rect.center().x(), rect.center().y())
        self.app.processEvents()
        self.assertTrue(win.isVisible())
        self.assertEqual(win.state, qbar.BarState.OPEN)
        win.close_without_send()
        self.app.processEvents()

    def test_the_click_that_opened_the_bar_does_not_close_it(self):
        win = self._win()
        win._shown_at = time.monotonic()   # gracia vigente (abrio de una)
        rect = win._bar_screen_rect()
        win._click_guard_hit(rect.right() + 500, rect.top() + 300)
        self.app.processEvents()
        self.assertTrue(win.isVisible())
        win.close_without_send()
        self.app.processEvents()

    def test_guard_rules_on_a_hidden_bar_are_a_pass(self):
        win = self._win()
        win.close_without_send()
        self.app.processEvents()
        win._click_guard_hit(99999, 99999)   # sin barra visible: nada que hacer
        self.app.processEvents()

    def test_open_bar_installs_and_hide_removes_the_hook(self):
        win = self._win()                       # open_bar ya corrio
        if sys.platform != "win32":
            self.skipTest("hook de Windows")
        self.assertIsNotNone(win._hook_ref)    # ref viva: nunca GC-eable
        self.assertTrue(win._click_hook)        # el hook esta vivo
        win.close_without_send()
        self.app.processEvents()
        self.assertIsNone(win._click_hook)
        self.assertIsNone(win._hook_ref)
        # desinstalar de nuevo: idempotente, sin explotar
        win._remove_click_guard()


class FocusRefollowTests(unittest.TestCase):
    """El enfocado es CONFIABLE: recien abierta, Windows puede negar el
    foreground; la barra DEBE insistir (forceForeground) y NO esconderse.
    (Regresion: el re-chequeo de foco estaba invertido y SALTABA el
    reintento exactamente cuando hacia falta; la gracia entonces escondia
    la barra recien abierta por el atajo — parpadeo intermitente.)
    """

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def _win(self):
        Win = qbar.build_bar_window(anim_ms=0, forced_effect="painted")
        win = Win(on_submit=None)
        win.open_bar()
        self.app.processEvents()
        # `open_bar` instala el hook GLOBAL de ratón: si el usuario hace clic
        # en cualquier sitio durante los ~350 ms que dura el test, la barra se
        # cierra y esta prueba de FOCO se vuelve intermitente. Las reglas del
        # guard de clic tienen sus propios tests deterministas (ClickGuardTests)
        # llamando a `_click_guard_hit` sin hook del sistema.
        win._remove_click_guard()
        return win

    def _send_activation_change(self, win):
        from PySide6.QtCore import QEvent

        win.event(QEvent(QEvent.Type.ActivationChange))

    def test_refocus_window_retries_foreground_and_keeps_the_bar(self):
        win = self._win()
        self.addCleanup(win.close_without_send)
        calls = []
        with mock.patch.object(win, "isActiveWindow",
                               return_value=False, create=True), \
                mock.patch.object(win, "_force_foreground",
                                  side_effect=lambda *a: calls.append(1)):
            win._shown_at = time.monotonic()   # edad 0: ventana de reagrupe
            self._send_activation_change(win)
            self.app.processEvents()
            time.sleep(0.35)                   # deja correr los 40..300 ms
            self.app.processEvents()
        self.assertGreaterEqual(len(calls), 1)
        self.assertTrue(win.isVisible())       # NUNCA se escondio sola
        self.assertFalse(win._focus_grace.isActive())

    def test_after_refollow_window_focus_loss_hides_as_a_courtesy(self):
        win = self._win()
        self.addCleanup(win.close_without_send)
        with mock.patch.object(win, "isActiveWindow",
                               return_value=False, create=True), \
                mock.patch.object(win, "_force_foreground",
                                  side_effect=lambda *a: None):
            # edad VIEJA: el usuario ya tenia la barra a su gusto (alt-tab)
            win._shown_at = (time.monotonic()
                             - qbar.REFOLLOW_WINDOW_S - 1.0)
            self._send_activation_change(win)
            from PySide6.QtTest import QTest

            QTest.qWait(qbar.FOCUS_GRACE_MS + 120)
        self.assertFalse(win.isVisible())      # foco ajeno = se va
        self.assertEqual(win.state, qbar.BarState.HIDDEN)

    def test_fully_active_bar_never_schedules_anything(self):
        win = self._win()
        self.addCleanup(win.close_without_send)
        with mock.patch.object(win, "isActiveWindow",
                               return_value=True, create=True), \
                mock.patch.object(win, "_force_foreground",
                                  side_effect=lambda *a: None) as ff:
            win._shown_at = time.monotonic() - 10.0
            self._send_activation_change(win)
            from PySide6.QtTest import QTest

            QTest.qWait(qbar.FOCUS_GRACE_MS + 120)
        self.assertTrue(win.isVisible())
        ff.assert_not_called()
        self.assertFalse(win._focus_grace.isActive())

    def test_toggle_bar_decides_with_windows_foreground(self):
        """El ATAZO no mira el cache de Qt: Windows manda."""
        win = self._win()
        self.addCleanup(win.close_without_send)
        # Windows dice: la barra SI es el foreground -> toggle la OCULTA
        with mock.patch.object(win, "_is_windows_foreground",
                               return_value=True):
            win.toggle_bar()
            self.app.processEvents()
        self.assertFalse(win.isVisible())
        # Windows dice: NO es foreground (Qt dice otra cosa) -> REABRE
        win.state = qbar.BarState.HIDDEN
        with mock.patch.object(win, "isActiveWindow",
                               return_value=True, create=True), \
                mock.patch.object(win, "_is_windows_foreground",
                                  return_value=False):
            win.toggle_bar()
            self.app.processEvents()
        self.assertTrue(win.isVisible())
        win.close_without_send()
        self.app.processEvents()


class NativePanelActionTests(unittest.TestCase):
    """Conexiones OAuth se derivan al panel web local protegido."""

    @classmethod
    def setUpClass(cls):
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication([])

    def test_integrations_category_offers_web_connection_action(self):
        changes = []
        Win = qbar.build_bar_window(anim_ms=0, forced_effect="painted")
        win = Win(on_submit=None, on_setting=lambda *args: changes.append(args))
        self.addCleanup(win.close_without_send)
        win.open_settings()
        self.app.processEvents()
        panel = win._panel
        panel.select_category("Integraciones")
        self.assertIn("Conectar o administrar Notion y TickTick",
                      [row.get("label") for row in panel._rows])
        target = next(row for row in panel._rows
                      if row.get("key") == "integrations")
        target["frame"].click()
        self.app.processEvents()
        self.assertIn(("integrations:open", True), changes)
        self.assertTrue(all(row.get("frame") is not None
                            for row in panel._rows))
        win._input.escape.emit()
        self.app.processEvents()
        win.close_without_send()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
