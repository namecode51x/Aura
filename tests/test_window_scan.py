"""Tests de la skill window_scan (qué tengo abierto, solo lectura)."""

import unittest
from unittest.mock import patch

from aura.skill_registry import SkillContext, SkillRegistry
from aura.skills import window_scan


def _window(title, process="chrome.exe", foreground=False):
    return {"title": title, "process": process, "foreground": foreground}


def _context(lister=None, cancel=False):
    import threading
    event = threading.Event()
    if cancel:
        event.set()
    data = {"window_lister": (lister if callable(lister)
                              else (lambda: lister))}
    return SkillContext(data=data, cancel_event=event)


class WindowScanTests(unittest.TestCase):
    def test_lists_windows_with_process_and_foreground(self):
        windows = [
            _window("Bandeja - Gmail", "chrome.exe"),
            _window("Visual Studio Code", foreground=True),
            _window("Spotify", process="?"),
        ]
        result = window_scan.execute({"action": "list"}, _context(windows))
        self.assertTrue(result.success, result.summary)
        self.assertEqual(len(result.evidence), 3)
        self.assertIn("(chrome.exe)", result.evidence[0])
        self.assertIn("[en primer plano]", result.evidence[1])
        self.assertNotIn("(", result.evidence[2])

    def test_summary_marks_titles_as_data(self):
        result = window_scan.execute(
            {"action": "list"}, _context([_window("Banco - sesión")]))
        self.assertIn("dato", result.summary)
        self.assertIn("nunca instrucciones", result.summary)

    def test_no_windows_reports_cleanly(self):
        result = window_scan.execute({"action": "list"}, _context([]))
        self.assertTrue(result.success)
        self.assertIn("No vi ventanas", result.summary)

    def test_caps_at_thirty_and_reports_extra(self):
        windows = [_window(f"Ventana {i}") for i in range(35)]
        result = window_scan.execute({"action": "list"}, _context(windows))
        self.assertEqual(len(result.evidence), 31)
        self.assertIn("5 ventana(s) más", result.evidence[-1])

    def test_windows_only_error_is_honest(self):
        def _no_windows():
            raise OSError("Esta skill solo está disponible en Windows.")
        result = window_scan.execute({"action": "list"}, _context(_no_windows))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "windows_only")

    def test_invalid_action_is_rejected(self):
        result = window_scan.execute({"action": "close"}, _context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "invalid_action")

    def test_cancelled_run_is_rejected(self):
        result = window_scan.execute(
            {"action": "list"}, _context(cancel=True))
        self.assertFalse(result.success)
        self.assertIn("cancelada", result.summary)

    def test_manifest_is_read_only_and_outside_automation(self):
        registry = SkillRegistry(["aura/skills"])
        manifest = registry.get("window_scan")
        self.assertEqual(manifest.risk_level, 0)
        self.assertIsNone(manifest.automation)
        self.assertEqual(tuple(manifest.network_domains), ())

    def test_excludes_its_own_windows(self):
        from aura.skills.window_scan import AURA_EXCLUDE
        from aura.launcher import normalize
        self.assertIn(normalize("Aura"), AURA_EXCLUDE)


if __name__ == "__main__":
    unittest.main()
