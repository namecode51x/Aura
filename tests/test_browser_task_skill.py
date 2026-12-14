"""Tests de la skill browser_task: pasos declarativos con guardas duras."""

import threading
import unittest
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import browser_task


class FakeNode:
    def __init__(self, text):
        self._text = text

    def inner_text(self):
        return self._text


class FakeLocator:
    def __init__(self, text):
        self._text = text

    def count(self):
        return 1

    def nth(self, index):
        return FakeNode(self._text)

    def inner_text(self):
        return self._text


class FakeKeyboard:
    def __init__(self, log):
        self._log = log

    def press(self, key):
        self._log.append(("press", key))


class FakePage:
    def __init__(self, body_text="Contenido normal de la página"):
        self.log = []
        self.url = "https://ejemplo.com/inicio"
        self._body = body_text
        self.keyboard = FakeKeyboard(self.log)

    def title(self):
        return "Ejemplo"

    def goto(self, url, **kwargs):
        self.log.append(("goto", url))
        self.url = url

    def fill(self, selector, text, **kwargs):
        self.log.append(("fill", selector, text))

    def click(self, selector, **kwargs):
        self.log.append(("click", selector))

    def locator(self, selector):
        if selector == "body":
            return FakeLocator(self._body)
        return FakeLocator(f"texto visible de {selector}")


class FakeContext:
    def __init__(self, page):
        self._page = page

    def new_page(self):
        return self._page

    def close(self):
        return None


class FakeBrowser:
    def __init__(self, page):
        self._page = page

    def new_context(self, **kwargs):
        return FakeContext(self._page)

    def close(self):
        return None


class FakePlaywrightManager:
    def __init__(self, page):
        self._page = page

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    @property
    def chromium(self):
        page = self._page

        class Chromium:
            @staticmethod
            def launch(*args, **kwargs):
                return FakeBrowser(page)

        return Chromium


def _fake_api(page):
    manager = FakePlaywrightManager(page)

    class API:
        sync_playwright = staticmethod(lambda: manager)

    return API


FORM_STEPS = [
    {"action": "type", "selector": "#nombre", "text": "Justin"},
    {"action": "click", "selector": "button.buscar"},
    {"action": "extract", "selector": ".resultado"},
]


class BrowserTaskSkillTests(unittest.TestCase):
    def _context(self, cancelled=False):
        context = SkillContext()
        if cancelled:
            context.cancel_event.set()
        return context

    def test_missing_playwright_ends_honestly(self):
        with patch.object(browser_task, "_import_playwright",
                          side_effect=RuntimeError("no play")):
            result = browser_task.execute(
                {"url": "https://ejemplo.com", "steps": FORM_STEPS},
                self._context())
        self.assertFalse(result.success)
        self.assertIn("Playwright", result.summary)

    def test_happy_path_runs_steps_in_order(self):
        page = FakePage()
        with patch.object(browser_task, "_import_playwright",
                          return_value=_fake_api(page)):
            result = browser_task.execute(
                {"url": "https://ejemplo.com/form", "steps": FORM_STEPS},
                self._context())
        self.assertTrue(result.success, result.summary)
        self.assertTrue(result.verified)
        self.assertEqual(
            page.log,
            [("goto", "https://ejemplo.com/form"),
             ("fill", "#nombre", "Justin"), ("click", "button.buscar")])
        self.assertEqual(len(result.evidence), 4)
        self.assertIn("escribí «Justin»", result.evidence[1])
        self.assertIn("texto visible de .resultado", result.evidence[3])

    def test_sensitive_fields_never_typed(self):
        for selector in ("#password", "input[name='tarjeta']",
                         "#cvv", "input[name='codigo-otp']"):
            result = browser_task.execute(
                {"url": "https://ejemplo.com",
                 "steps": [{"action": "type", "selector": selector,
                            "text": "x"}]},
                self._context())
            self.assertFalse(result.success, selector)
            self.assertIn("no escribo", result.summary)

    def test_payment_click_never_pressed(self):
        for selector in ("#boton-pagar", "a.checkout",
                         "button.finalizar-compra"):
            result = browser_task.execute(
                {"url": "https://ejemplo.com",
                 "steps": [{"action": "click", "selector": selector}]},
                self._context())
            self.assertFalse(result.success, selector)
            self.assertIn("no confirmo pagos", result.summary)

    def test_captcha_at_start_stops_without_running_steps(self):
        page = FakePage(body_text="Verifica que eres humano: captcha")
        with patch.object(browser_task, "_import_playwright",
                          return_value=_fake_api(page)):
            result = browser_task.execute(
                {"url": "https://ejemplo.com", "steps": FORM_STEPS},
                self._context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "captcha_or_login")
        self.assertEqual(
            page.log, [("goto", "https://ejemplo.com")])

    def test_captcha_after_click_stops_honestly(self):
        page = FakePage()
        original_click = page.click

        def click_then_captcha(selector, **kwargs):
            original_click(selector, **kwargs)
            page._body = "Iniciar sesión para continuar"

        page.click = click_then_captcha
        with patch.object(browser_task, "_import_playwright",
                          return_value=_fake_api(page)):
            result = browser_task.execute(
                {"url": "https://ejemplo.com",
                 "steps": [{"action": "click", "selector": "a.login"}]},
                self._context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "captcha_or_login")
        self.assertTrue(result.evidence)

    def test_more_than_max_steps_rejected(self):
        steps = [{"action": "press", "key": "Enter"}] * 9
        result = browser_task.execute(
            {"url": "https://ejemplo.com", "steps": steps}, self._context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "invalid_steps")

    def test_unknown_action_rejected_before_browser(self):
        result = browser_task.execute(
            {"url": "https://ejemplo.com",
             "steps": [{"action": "submit", "selector": "form"}]},
            self._context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "unsafe_step")

    def test_local_url_rejected(self):
        result = browser_task.execute(
            {"url": "http://localhost:8080/admin",
             "steps": [{"action": "extract", "selector": "body"}]},
            self._context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "invalid_url")

    def test_step_failure_reports_what_was_done(self):
        page = FakePage()

        def broken_fill(selector, text, **kwargs):
            raise RuntimeError("elemento no encontrado")

        page.fill = broken_fill
        with patch.object(browser_task, "_import_playwright",
                          return_value=_fake_api(page)):
            result = browser_task.execute(
                {"url": "https://ejemplo.com/form", "steps": FORM_STEPS},
                self._context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "step_failed")
        self.assertTrue(result.evidence)
        self.assertIn("no invento el resto", result.summary)

    def test_cancelled_between_steps(self):
        page = FakePage()
        context = SkillContext()
        original_fill = page.fill

        def fill_then_cancel(selector, text, **kwargs):
            original_fill(selector, text, **kwargs)
            context.cancel_event.set()

        page.fill = fill_then_cancel
        with patch.object(browser_task, "_import_playwright",
                          return_value=_fake_api(page)):
            result = browser_task.execute(
                {"url": "https://ejemplo.com/form", "steps": FORM_STEPS},
                context)
        self.assertFalse(result.success)
        self.assertEqual(result.error, "cancelled")

    def test_extract_full_text_appends_final_body(self):
        page = FakePage(body_text="Precio final: $99")
        with patch.object(browser_task, "_import_playwright",
                          return_value=_fake_api(page)):
            result = browser_task.execute(
                {"url": "https://ejemplo.com",
                 "steps": [{"action": "press", "key": "Enter"}],
                 "extract_full_text": True},
                self._context())
        self.assertTrue(result.success)
        self.assertIn("Precio final: $99", result.evidence[-1])

    def test_missing_url_or_steps(self):
        result = browser_task.execute({"steps": FORM_STEPS}, self._context())
        self.assertEqual(result.error, "missing_url")
        result = browser_task.execute({"url": "https://ejemplo.com"},
                                      self._context())
        self.assertEqual(result.error, "invalid_steps")

    def test_skill_loads_from_registry_with_confirmation_tier(self):
        from aura.skill_registry import SkillRegistry

        registry = SkillRegistry(["aura/skills"])
        manifest = registry.manifests.get("browser_task")
        self.assertIsNotNone(manifest)
        self.assertEqual(manifest.risk_level, 2)


if __name__ == "__main__":
    unittest.main()
