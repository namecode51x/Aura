import tempfile
import unittest
from pathlib import Path

from aura import config
from aura.db import Database
from aura.recall import (ConversationRecall, normalize_text,
                         tokens_for_query)


class TokenTests(unittest.TestCase):
    def test_tokens_drop_accents_stopwords_and_short_words(self):
        tokens = tokens_for_query("¿Cuándo es la REUNIÓN con Ana?")
        self.assertEqual(tokens, ["reunion", "ana"])

    def test_tokens_are_deduplicated_and_capped(self):
        tokens = tokens_for_query("vyncs vyncs vyncs proyecto proyecto")
        self.assertEqual(tokens, ["vyncs", "proyecto"])
        self.assertLessEqual(len(tokens_for_query(" ".join(
            f"palabra{i}" for i in range(40)))), 12)

    def test_normalize_text(self):
        self.assertEqual(normalize_text("  Mañana   REUNIÓN "), "manana reunion")


class RecallTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.recall = ConversationRecall(self.db)

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def _seed(self, recent: int = 12):
        self.db.add_message(
            "user", "mañana tengo reunión con Ana por el proyecto Vyncs")
        self.db.add_message("aura", "Anotado: reunión con Ana mañana.")
        for index in range(recent):
            self.db.add_message("user", f"mensaje reciente {index}")

    def test_finds_old_turn_with_accent_insensitive_search(self):
        self._seed()
        hits = self.recall.search("cuando es la reunion con ana")
        self.assertTrue(hits)
        self.assertIn("Ana", hits[0].text)

    def test_recent_turns_are_excluded_by_default(self):
        self._seed()
        hits = self.recall.search("mensaje reciente")
        self.assertEqual(hits, [])

    def test_exclude_recent_zero_can_search_everything(self):
        self._seed()
        hits = self.recall.search("mensaje reciente", exclude_recent=0)
        self.assertTrue(hits)

    def test_lines_are_labeled_and_dated(self):
        self._seed()
        lines = self.recall.context_lines("reunion con ana")
        self.assertTrue(lines)
        self.assertTrue(all(line.startswith("- [") for line in lines))
        joined = "\n".join(lines)
        self.assertIn("Tú:", joined)
        self.assertIn("Aura:", joined)

    def test_exact_duplicate_turns_appear_once(self):
        text = "mañana tengo reunión con Ana por el proyecto Vyncs"
        self.db.add_message("user", text)
        self.db.add_message("user", text)
        lines = self.recall.context_lines("reunion con ana", limit=6,
                                          exclude_recent=0)
        self.assertEqual(len(lines), 1)

    def test_texts_already_in_context_are_skipped(self):
        self._seed(recent=0)
        lines = self.recall.context_lines(
            "reunion con ana",
            exclude_texts=("mañana tengo reunión con Ana por el proyecto "
                           "Vyncs",))
        self.assertFalse(any("Vyncs" in line for line in lines))

    def test_budget_limits_the_number_of_lines(self):
        self.db.add_message("user", "reunion con ana uno")
        self.db.add_message("user", "reunion con ana dos")
        lines = self.recall.context_lines("reunion con ana", budget_chars=60,
                                          exclude_recent=0)
        self.assertLessEqual(len(lines), 1)

    def test_empty_or_irrelevant_query_returns_nothing(self):
        self._seed()
        self.assertEqual(self.recall.search(""), [])
        self.assertEqual(self.recall.search("   "), [])
        self.assertEqual(self.recall.search("ornitorrinco"), [])


if __name__ == "__main__":
    unittest.main()
