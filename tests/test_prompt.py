import unittest

from aura import prompt


class PromptTests(unittest.TestCase):
    def test_strips_simple_prefix(self):
        self.assertEqual(prompt.strip_wake_prefix("Aura, abre vscode"), "abre vscode")

    def test_strips_hey_oye_variants(self):
        self.assertEqual(prompt.strip_wake_prefix("hey aura abre chrome"), "abre chrome")
        self.assertEqual(prompt.strip_wake_prefix("OyE Aura! abre chrome"), "abre chrome")

    def test_case_insensitive(self):
        self.assertEqual(prompt.strip_wake_prefix("AURA abre discord"), "abre discord")

    def test_aura_inside_sentence_not_stripped(self):
        self.assertEqual(prompt.strip_wake_prefix("el aura es fresca"), "el aura es fresca")

    def test_normalize_accents(self):
        self.assertEqual(prompt.normalize("Ábreme  Calculator "), "abreme calculator")
        self.assertEqual(prompt.normalize("Cásaca \t Azül "), "casaca azul")


if __name__ == "__main__":
    unittest.main()
