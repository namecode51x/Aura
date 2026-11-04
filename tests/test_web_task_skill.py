import unittest
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import web_task


class FakeLocator:
    def __init__(self, text=""):
        self._text = text

    def count(self):
        return 1

    def nth(self, index):
        return FakeNode(self._text)

    def inner_text(self):
        return self._text


class FakeNode:
    def __init__(self, text, href="https://example.com/item"):
        self._text = text
        self._href = href

    def inner_text(self):
        return self._text

    def text_content(self):
        return self._text

    def locator(self, selector):
        if selector == "a":
            return FakeLocator(self._text)
        return FakeLocator(self._text)

    def count(self):
        return 1

    def get_attribute(self, name):
        if name == "href":
            return self._href
        return None


class FakePage:
    def __init__(self, body_text, items=None):
        self._body_text = body_text
        self._items = items or []

    def locator(self, selector):
        if selector == "body":
            return FakeLocator(self._body_text)
        return FakeLocator("\n".join(item["text"] for item in self._items))

    def goto(self, *args, **kwargs):
        return None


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


class FakeChromium:
    @staticmethod
    def launch(*args, **kwargs):
        return FakeBrowser(FakePage("body"))


class FakePlaywrightAPI:
    class sync_playwright:
        @staticmethod
        def __call__():
            return FakePlaywrightManager()


class FakePlaywrightManager:
    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    chromium = FakeChromium


class WebTaskSkillTests(unittest.TestCase):
    def test_missing_playwright_ends_honestly(self):
        with patch.object(web_task, "_import_playwright", side_effect=RuntimeError("no play")):
            result = web_task.execute({"query": "teclados mecánicos"}, SkillContext())
        self.assertFalse(result.success)
        self.assertIn("Playwright", result.summary)

    def test_extracts_top_results(self):
        page = FakePage(
            "Teclados mecánicos\n$79.900\nVendedor: AuraStore\nEnvío gratis\n4.8 de 5 reseñas",
            [{"text": "Teclados mecánicos\n$79.900\nVendedor: AuraStore\nEnvío gratis\n4.8 de 5 reseñas"}],
        )
        browser = FakeBrowser(page)

        class FakeChromiumReal(FakeChromium):
            @staticmethod
            def launch(*args, **kwargs):
                return browser

        fake_manager = FakePlaywrightManager()
        fake_manager.chromium = FakeChromiumReal
        fake_api = type("API", (), {"sync_playwright": staticmethod(lambda: fake_manager)})

        with patch.object(web_task, "_import_playwright", return_value=fake_api), \
             patch.object(web_task, "_product_cards", return_value=[{
                 "title": "Teclados mecánicos",
                 "price": "$79.900",
                 "vendor": "AuraStore",
                 "shipping": "envío gratis",
                 "reviews": "4.8 de 5 reseñas",
                 "url": "https://example.com/item"
             }]):
            result = web_task.execute({"query": "teclados mecánicos", "max_results": 3}, SkillContext())
        self.assertTrue(result.success)
        self.assertIn("Teclados mecánicos", result.summary)
        self.assertIn("$79.900", result.summary)

    def test_detects_captcha_and_stops(self):
        page = FakePage("Verifica que eres humano para seguir")
        browser = FakeBrowser(page)

        class FakeChromiumCaptcha(FakeChromium):
            @staticmethod
            def launch(*args, **kwargs):
                return browser

        fake_manager = FakePlaywrightManager()
        fake_manager.chromium = FakeChromiumCaptcha
        fake_api = type("API", (), {"sync_playwright": staticmethod(lambda: fake_manager)})

        with patch.object(web_task, "_import_playwright", return_value=fake_api):
            result = web_task.execute({"query": "teclados mecánicos"}, SkillContext())
        self.assertFalse(result.success)
        self.assertIn("captcha", result.summary.lower())


if __name__ == "__main__":
    unittest.main()
