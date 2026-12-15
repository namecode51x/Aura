import unittest

from aura import prompt


class PromptTests(unittest.TestCase):
    def test_strips_simple_prefix(self):
        self.assertEqual(prompt.strip_wake_prefix("Aura, abre vscode"), "abre vscode")

    def test_strips_hey_oye_variants(self):
        self.assertEqual(prompt.strip_wake_prefix("hey aura abre chrome"), "abre chrome")
        self.assertEqual(prompt.strip_wake_prefix("OyE Aura! abre chrome"), "abre chrome")

    def test_hola_before_wake_word_stays_as_greeting(self):
        for text in ("hola aura", "hola aura!", "hola, aura", "HOLA AURA."):
            with self.subTest(text=text):
                self.assertEqual(prompt.strip_wake_prefix(text), "hola")

    def test_hola_before_wake_word_with_command_keeps_command(self):
        self.assertEqual(
            prompt.strip_wake_prefix("hola aura, cómo estás"),
            "cómo estás")
        self.assertEqual(
            prompt.strip_wake_prefix("hola aura abre vscode"),
            "abre vscode")

    def test_bare_wake_word_leaves_empty_text(self):
        for text in ("aura", "Aura!", "hey aura", "oye aura,", "hola, aura"):
            expected = "hola" if text.startswith("hola") else ""
            with self.subTest(text=text):
                self.assertEqual(prompt.strip_wake_prefix(text), expected)

    def test_strip_wake_prefix_is_idempotent(self):
        for text in ("hola aura", "hola aura, cómo estás", "aura abre vscode",
                     "el aura es fresca", "oye aura"):
            with self.subTest(text=text):
                once = prompt.strip_wake_prefix(text)
                self.assertEqual(prompt.strip_wake_prefix(once), once)

    def test_case_insensitive(self):
        self.assertEqual(prompt.strip_wake_prefix("AURA abre discord"), "abre discord")

    def test_aura_inside_sentence_not_stripped(self):
        self.assertEqual(prompt.strip_wake_prefix("el aura es fresca"), "el aura es fresca")

    def test_normalize_accents(self):
        self.assertEqual(prompt.normalize("Ábreme  Calculator "), "abreme calculator")
        self.assertEqual(prompt.normalize("Cásaca \t Azül "), "casaca azul")


if __name__ == "__main__":
    unittest.main()
