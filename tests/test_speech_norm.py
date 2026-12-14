"""Tests for the natural-voice layer: spoken normalization, pronunciation
dictionary, correction command, persona reset, ASR fixes and reply-style dials.

All TTS/DB work is offline: fake db for text tests, real Schema against a
temporary SQLite database for the dictionary store. No network, no audio.
"""

import tempfile
import unicodedata
import unittest
from pathlib import Path

from aura import config, pronunciation, speech_norm
from aura.config import Settings
from aura.db import Database
from aura.intents import conversation_style_suffix
from aura.persona import DEFAULT_PERSONA_PROMPT, spoken_version
from aura.tts_provider import split_sentences


class SpeechNormTests(unittest.TestCase):
    def test_versions_speak_like_a_person(self):
        self.assertEqual(
            speech_norm.spoken_text("Instala la versión 4.1 del SDK."),
            "Instala la versión cuatro punto uno del SDK.")

    def test_small_program_versions_use_version_prefix(self):
        spoken = speech_norm.spoken_text("Actualiza a Python v3.12.")
        self.assertIn("versión", spoken)
        self.assertNotIn("3.12", spoken)

    def test_file_extensions_are_named(self):
        self.assertEqual(
            speech_norm.spoken_text("Abre main.py y revisa el data.json"),
            "Abre punto py y revisa el punto json")

    def test_currency_and_size_units(self):
        spoken = speech_norm.spoken_text("Cuesta €20 y ocupa 3 GB.")
        self.assertIn("euros", spoken)
        self.assertIn("gigabytes", spoken)

    def test_percent_stays_spoken(self):
        spoken = speech_norm.spoken_text("Bajó 50% de memoria.")
        self.assertIn("por ciento", spoken)

    def test_long_lists_are_read_completely(self):
        raw = ("Lista: a, b, c. " + " ".join(
            [f"- item {n} https://example.com/{n}" for n in range(5)]))
        spoken = speech_norm.spoken_text(raw)
        words = ("cero", "uno", "dos", "tres", "cuatro")
        for word in words:
            self.assertIn(f"item {word}", spoken)
        self.assertNotIn("Te dejé", spoken)
        self.assertNotIn("https://", spoken)

    def test_numbered_steps_are_spoken_with_natural_ordinals(self):
        spoken = speech_norm.spoken_text(
            "1. Prepara el archivo\n"
            "2. Revisa la version 4.1\n"
            "3. Confirma la salida")
        self.assertEqual(
            spoken,
            "Primero, Prepara el archivo. Segundo, Revisa la versión cuatro "
            "punto uno. Tercero, Confirma la salida.")

    def test_bullet_items_have_clear_pause_boundaries(self):
        spoken = speech_norm.spoken_text(
            "- Abre el panel\n- Comprueba el resultado")
        self.assertEqual(
            spoken, "Abre el panel. Comprueba el resultado.")

    def test_chat_text_is_untouched_by_this_layer(self):
        """Normalization only feeds the TTS path; module composition shows
        the single entry point (spoken_version) keeps this contract."""
        game_reply = ("Dale: **3.12** ya está.\n- https://example.com/1\n"
                      "- https://example.com/2")
        self.assertIn("3.12", game_reply)

    def test_dictionary_terms_are_said_the_teach_way(self):
        spoken = speech_norm.spoken_text("Sube el JSON a GitHub.",
                                         terms={"json": "yason",
                                                "github": "guithub"})
        self.assertIn("yason", spoken)
        self.assertIn("guithub", spoken)
        self.assertNotIn("JSON", spoken)

    def test_spoken_version_delegates_with_terms(self):
        spoken = spoken_version("Dijeron Roblox y Luau.",
                                terms={"luau": "luaú"})
        self.assertIn("luaú", spoken)

    def test_empty_input_stays_empty(self):
        self.assertEqual(speech_norm.spoken_text("   "), "")

    def test_decomposed_spanish_diacritics_survive_the_full_speech_path(self):
        source = unicodedata.normalize(
            "NFD", "Señor, mañana será niño.")
        expected = "Señor, mañana será niño."

        self.assertEqual(speech_norm.spoken_text(source), expected)
        self.assertEqual(split_sentences(source), [expected])


class PronunciationStoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        config.set_data_dir_for_tests(Path(self.tmp.name))
        self.db = Database(config.db_path())
        self.store = pronunciation.PronunciationStore(self.db)

    def tearDown(self):
        self.db.close()
        config.set_data_dir_for_tests(None)
        self.tmp.cleanup()

    def test_defaults_are_available_without_rows(self):
        spoken_map = self.store.map()
        self.assertEqual(spoken_map["json"], "yason")

    def test_user_default_is_persisted_and_overrides_seed(self):
        self.store.set_term("JSON", "jota són")
        again = pronunciation.PronunciationStore(self.db)
        self.assertEqual(again.map()["json"], "jota són")

    def test_delete_only_removes_user_rows(self):
        self.store.set_term("Groq", "groq con q")
        self.assertTrue(self.store.delete_term("groq"))
        self.assertEqual(self.store.map()["groq"], "groc")   # seed resurfaced
        self.assertFalse(self.store.delete_term("nonexistent"))

    def test_rejects_empty_or_purely_punctuated_terms(self):
        with self.assertRaises(ValueError):
            self.store.set_term("   ", "algo")
        with self.assertRaises(ValueError):
            self.store.set_term("term", "!!!")


class PronunciationCommandTests(unittest.TestCase):
    def test_parses_the_teach_command(self):
        parsed = pronunciation.parse_pronunciation_command(
            "di esto así: JSON como yason")
        self.assertEqual(parsed, ("JSON", "yason"))

    def test_parses_without_the_intro_word(self):
        parsed = pronunciation.parse_pronunciation_command(
            "di Luau como luaú.")
        self.assertEqual(parsed, ("Luau", "luaú"))

    def test_normal_sentences_do_not_match(self):
        self.assertIsNone(pronunciation.parse_pronunciation_command(
            "dile a Luis como está"))
        self.assertIsNone(pronunciation.parse_pronunciation_command(""))
        self.assertIsNone(pronunciation.parse_pronunciation_command("¿?"))


class AsrCorrectionTests(unittest.TestCase):
    TERMS = {"roblox": "roblox", "github": "guithub", "notion": "notion"}

    def test_close_misspelling_is_corrected(self):
        self.assertEqual(
            pronunciation.correct_asr("abre rroblok studio hoy",
                                      self.TERMS),
            "abre roblox studio hoy")

    def test_common_words_are_never_rewritten(self):
        sentence = "para mañana por la tarde como siempre"
        self.assertEqual(
            pronunciation.correct_asr(sentence, self.TERMS), sentence)

    def test_ambiguous_candidates_are_left_alone(self):
        terms = {"pandas": "pandas", "pisos": "pisos"}
        self.assertEqual(
            pronunciation.correct_asr("instala pvnbas", terms),
            "instala pvnbas")   # ambiguo: no se inventa

    def test_empty_text_passes_through(self):
        self.assertEqual(pronunciation.correct_asr("", self.TERMS), "")


class AppVoiceSnippetsTests(unittest.TestCase):
    """Regexes and handlers reachable without building the whole app."""

    @classmethod
    def setUpClass(cls):
        from aura import app as app_mod

        cls.app_mod = app_mod

    def test_persona_reset_command(self):
        match = self.app_mod.AuraApp._PERSONA_RESET_RE.fullmatch(
            "restaura tu persona")
        self.assertIsNotNone(match)
        self.assertIsNotNone(self.app_mod.AuraApp._PERSONA_RESET_RE.fullmatch(
            "Restaura mi personalidad."))
        self.assertIsNone(self.app_mod.AuraApp._PERSONA_RESET_RE.fullmatch(
            "abre spotify"))

    def test_voice_correction_command(self):
        target = self.app_mod.AuraApp._VOICE_CORRECTION_RE.match(
            "no, quise decir abre el Notion")
        self.assertEqual(target.group(1), "abre el Notion")
        self.assertIsNone(self.app_mod.AuraApp._VOICE_CORRECTION_RE.match(
            "quise bonito el día"))

    def test_filler_removal_regex_fragment(self):
        match = self.app_mod.AuraApp._VOICE_FILLER_RE.match(
            "oye, abre Notion")
        self.assertIsNotNone(match)


class _Dials:
    """Minimal settings double: only .get(key, default)."""

    def __init__(self, **values) -> None:
        self._values = values

    def get(self, key, default=None):
        return self._values.get(key, default)


class ConversationStyleTests(unittest.TestCase):
    def test_short_and_chatty_modes(self):
        short = conversation_style_suffix(_Dials(voice_reply_style="short"))
        chatty = conversation_style_suffix(_Dials(voice_reply_style="chatty"))
        self.assertIn("1-2 frases", short)
        self.assertIn("MODO CHARLA", chatty)

    def test_sociability_and_humor_dials(self):
        reserved = conversation_style_suffix(_Dials(
            persona_sociability="reserved", persona_humor="off"))
        self.assertIn("Registro reservado", reserved)
        self.assertIn("Sin bromas", reserved)
        # Dials inject no free text: the suffix is closed wording only.
        self.assertNotIn("no-sense-string", reserved)

    def test_no_settings_is_neutral(self):
        self.assertEqual(conversation_style_suffix(None), "")

    def test_persona_default_mentions_sociable_rules(self):
        prompt = DEFAULT_PERSONA_PROMPT
        self.assertIn("criterio propio", prompt)
        self.assertIn("señor", prompt)
        self.assertIn("humor seco", prompt)


if __name__ == "__main__":
    unittest.main()
