"""Tests de las guardas del motor de UI Automation (aura.ui_automation)."""

import threading
import unittest

from aura import ui_automation


class FoldTests(unittest.TestCase):
    def test_folds_accents_and_case(self):
        self.assertEqual(ui_automation.fold("Contraseña"), "contrasena")
        self.assertEqual(ui_automation.fold("  Mi   Banco "), "mi banco")


class WindowGuardTests(unittest.TestCase):
    def test_browser_process_is_blocked(self):
        reason = ui_automation.check_window_allowed("Google", "chrome.exe")
        self.assertIn("browser_task", reason)

    def test_sensitive_process_is_blocked(self):
        self.assertIsNotNone(
            ui_automation.check_window_allowed("Vault", "keepassxc.exe"))
        self.assertIsNotNone(
            ui_automation.check_window_allowed("Caja", "powershell.exe"))

    def test_sensitive_title_word_is_blocked(self):
        self.assertIsNotNone(
            ui_automation.check_window_allowed(
                "Mi Banco Online", "app.exe"))
        self.assertIsNotNone(
            ui_automation.check_window_allowed(
                "Cambiar contraseña", "app.exe"))

    def test_normal_window_passes(self):
        self.assertIsNone(
            ui_automation.check_window_allowed(
                "Documento1 - Word", "winword.exe"))
        self.assertIsNone(
            ui_automation.check_window_allowed(
                "Spotify", "spotify.exe"))


class ComboTests(unittest.TestCase):
    def test_valid_combos_pass(self):
        self.assertEqual(ui_automation.validate_combo("ctrl+s"), ["ctrl", "s"])
        self.assertEqual(ui_automation.validate_combo("enter"), ["enter"])
        self.assertEqual(
            ui_automation.validate_combo("ctrl+shift+tab"),
            ["ctrl", "shift", "tab"])

    def test_forbidden_keys_are_rejected(self):
        for combo in ("win", "meta+d", "alt+f4", "ctrl+alt+del", "del"):
            with self.assertRaises(ui_automation.UiGuardError):
                ui_automation.validate_combo(combo)

    def test_too_many_parts_and_unknown_keys(self):
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_combo("ctrl+alt+shift+del")
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_combo("hibernar")
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_combo("")


class StepsValidationTests(unittest.TestCase):
    def test_valid_plan_passes(self):
        plan = ui_automation.validate_steps([
            {"text": "hola mundo", "into": "Editor"},
            {"press": ["ctrl+s"]},
            {"click": "Guardar"},
            {"read": "Estado"},
        ])
        self.assertEqual(len(plan), 4)
        self.assertEqual(plan[2], {"click": "Guardar"})

    def test_limits_and_shape(self):
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_steps([])
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_steps(
                [{"click": "x"}] * (ui_automation.MAX_STEPS + 1))
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_steps(["click Guardar"])
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_steps([{"click": "a", "read": "b"}])
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_steps([{"click": "a", "boom": 1}])

    def test_click_needs_a_name(self):
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_steps([{"click": "   "}])

    def test_type_rules(self):
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_steps([{"text": ""}])
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.validate_steps(
                [{"text": "x" * (ui_automation.MAX_TEXT_CHARS + 1)}])

    def test_sensitive_fields_are_never_touched(self):
        for step in ({"click": "Campo de Contraseña"},
                     {"read": "PIN de acceso"},
                     {"text": "1234", "into": "Código OTP"}):
            with self.assertRaises(ui_automation.UiGuardError):
                ui_automation.validate_steps([step])

    def test_normal_fields_are_allowed(self):
        plan = ui_automation.validate_steps(
            [{"text": "nota", "into": "Título de la nota"}])
        self.assertEqual(plan[0]["into"], "Título de la nota")


class FakeBackend:
    def __init__(self, title="Bloc de notas", process="notepad.exe",
                 fail_on=None):
        self.title = title
        self.process = process
        self.fail_on = fail_on
        self.calls = []

    def find_window(self, query):
        self.calls.append(("find", query))
        return self.title, self.process

    def click(self, title, name):
        self.calls.append(("click", name))
        if self.fail_on == name:
            raise ui_automation.UiError("el control ya no existe")
        return name

    def read(self, title, name):
        self.calls.append(("read", name))
        return "contenido"

    def type_text(self, title, into, text):
        self.calls.append(("type", into, text))

    def press(self, combos):
        self.calls.append(("press", combos))
        return ", ".join("+".join(combo) for combo in combos)


class RunStepsTests(unittest.TestCase):
    def test_runs_in_order_and_collects_evidence(self):
        backend = FakeBackend()
        steps = ui_automation.validate_steps([
            {"text": "hola", "into": "Editor"},
            {"press": ["ctrl+s"]},
            {"read": "Estado"},
        ])
        lines, done = ui_automation.run_steps(
            "notas", steps, backend=backend)
        self.assertEqual(done, 3)
        self.assertEqual(len(backend.calls), 4)
        self.assertIn("contenido", lines[2])

    def test_blocks_sensitive_window_before_any_step(self):
        backend = FakeBackend(title="Mi Banco", process="app.exe")
        with self.assertRaises(ui_automation.UiGuardError):
            ui_automation.run_steps(
                "banco", [{"click": "x"}], backend=backend)
        self.assertEqual(backend.calls, [("find", "banco")])

    def test_stops_on_step_failure_and_reports_progress(self):
        backend = FakeBackend(fail_on="Publicar")
        steps = ui_automation.validate_steps(
            [{"click": "Guardar"}, {"click": "Publicar"},
             {"click": "Cerrar"}])
        with self.assertRaises(ui_automation.UiError) as caught:
            ui_automation.run_steps("app", steps, backend=backend)
        self.assertIn("1 paso(s) completado(s)", str(caught.exception))

    def test_cancel_between_steps(self):
        backend = FakeBackend()
        event = threading.Event()
        steps = ui_automation.validate_steps(
            [{"click": "uno"}, {"click": "dos"}])
        event.set()
        with self.assertRaises(ui_automation.UiCancelledError):
            ui_automation.run_steps("app", steps, backend=backend,
                                    cancel_event=event)

    def test_progress_hook_is_called_per_step(self):
        backend = FakeBackend()
        notes = []
        steps = ui_automation.validate_steps([{"click": "a"}, {"click": "b"}])
        ui_automation.run_steps("app", steps, backend=backend,
                                progress=lambda **kw: notes.append(kw))
        self.assertEqual(len(notes), 2)


if __name__ == "__main__":
    unittest.main()
