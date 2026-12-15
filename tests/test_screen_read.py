"""Tests de la skill screen_read (OCR local de la pantalla)."""

import asyncio
import unittest
from unittest.mock import MagicMock, patch

from aura.skill_registry import SkillContext
from aura.skills import screen_read


class FakeLine:
    def __init__(self, text):
        self.text = text


class FakeOcrResult:
    def __init__(self, lines):
        self.lines = lines


def _engine_with(lines):
    async def _recognize(bitmap):
        return FakeOcrResult([FakeLine(text) for text in lines])
    engine = MagicMock()
    engine.recognize_async.side_effect = _recognize
    return engine


def _context(capture=None, cancel=False):
    return SkillContext(data={
        "screen_capture": capture or (lambda: b"jpeg"),
    }, cancel_event=_event(cancel))


def _event(cancel):
    import threading
    event = threading.Event()
    if cancel:
        event.set()
    return event


class ScreenReadTests(unittest.TestCase):
    def test_reads_text_from_the_screen(self):
        with patch.object(screen_read, "_engine",
                          return_value=_engine_with(["Hola mundo", "Aura v2"])), \
             patch.object(screen_read, "_decode_bitmap",
                          return_value=object()):
            result = screen_read.execute({"action": "read"}, _context())
        self.assertTrue(result.success, result.summary)
        self.assertTrue(result.verified)
        self.assertEqual(result.evidence, ["- Hola mundo", "- Aura v2"])

    def test_summary_marks_content_as_data(self):
        with patch.object(screen_read, "_engine",
                          return_value=_engine_with(["texto"])), \
             patch.object(screen_read, "_decode_bitmap",
                          return_value=object()):
            result = screen_read.execute({"action": "read"}, _context())
        self.assertIn("DATO", result.summary)
        self.assertIn("sensible", result.summary)

    def test_without_engine_reports_honestly(self):
        with patch.object(screen_read, "_engine", return_value=None):
            result = screen_read.execute({"action": "read"}, _context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "ocr_unavailable")

    def test_empty_screen_reports_cleanly(self):
        with patch.object(screen_read, "_engine",
                          return_value=_engine_with([])), \
             patch.object(screen_read, "_decode_bitmap",
                          return_value=object()):
            result = screen_read.execute({"action": "read"}, _context())
        self.assertTrue(result.success)
        self.assertIn("No vi texto legible", result.summary)

    def test_capture_failure_is_reported_honestly(self):
        def _broken():
            raise RuntimeError("sesion bloqueada")
        with patch.object(screen_read, "_engine",
                          return_value=_engine_with(["x"])):
            result = screen_read.execute(
                {"action": "read"}, _context(capture=_broken))
        self.assertFalse(result.success)
        self.assertEqual(result.error, "capture_failed")

    def test_caps_lines_and_chars(self):
        lines = [f"linea {i}" for i in range(60)]
        with patch.object(screen_read, "_engine",
                          return_value=_engine_with(lines)), \
             patch.object(screen_read, "_decode_bitmap",
                          return_value=object()):
            result = screen_read.execute({"action": "read"}, _context())
        self.assertEqual(len(result.evidence), 41)
        self.assertIn("recortado", result.evidence[-1])

    def test_ocr_failure_is_reported_honestly(self):
        engine = MagicMock()

        async def _broken(bitmap):
            raise RuntimeError("boom")
        engine.recognize_async.side_effect = _broken
        with patch.object(screen_read, "_engine", return_value=engine), \
             patch.object(screen_read, "_decode_bitmap",
                          return_value=object()):
            result = screen_read.execute({"action": "read"}, _context())
        self.assertFalse(result.success)
        self.assertIn("OCR", result.summary)

    def test_invalid_action_is_rejected(self):
        result = screen_read.execute({"action": "send"}, _context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "invalid_action")

    def test_cancelled_run_is_rejected(self):
        result = screen_read.execute(
            {"action": "read"}, _context(cancel=True))
        self.assertFalse(result.success)
        self.assertIn("cancelada", result.summary)

    def test_manifest_is_risk_1_and_never_automated(self):
        from aura.skill_registry import SkillRegistry
        registry = SkillRegistry(["aura/skills"])
        manifest = registry.get("screen_read")
        self.assertEqual(manifest.risk_level, 1)
        self.assertTrue(manifest.confirmation_required)
        self.assertIsNone(manifest.automation)
        catalog = {item["skill"] for item in registry.automation_catalog()}
        self.assertNotIn("screen_read", catalog)


if __name__ == "__main__":
    unittest.main()
