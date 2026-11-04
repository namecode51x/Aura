import unittest

from aura.skill_router import match_stream_status, match_twitch_live_status, should_route_to_agent


class SkillRouterTests(unittest.TestCase):
    def test_action_phrases_route_after_accent_normalization(self):
        for text in (
                "Aura, apágala en treinta minutos",
                "pon a Ibai en Twitch",
                "busca en Google recetas de pan",
                "métele el Twitch de X"):
            with self.subTest(text=text):
                self.assertTrue(should_route_to_agent(text))

    def test_regular_chat_stays_on_the_existing_chat_path(self):
        for text in ("¿Cómo estás?", "Explícame qué es SQLite",
                     "Aura, cuéntame algo interesante"):
            with self.subTest(text=text):
                self.assertFalse(should_route_to_agent(text))

    def test_twitch_live_status_and_monitor_requests_route_to_skills(self):
        for text in (
                "Aura, avisa si Ibai está haciendo directo",
                "Aura, avísame cuando Ibai haga directo",
                "Aura, dime si Ibai está en directo",
                "Aura, revisa si X streamer está en live",
                "Aura, revisa si X streamer está en Twitch o Kick streameando",
                "Puedes ver si El Rubius está streameando en Kick",
                "Ibai streamer está live"):
            with self.subTest(text=text):
                self.assertTrue(should_route_to_agent(text))

    def test_explicit_live_status_requests_extract_channel(self):
        examples = (
            ("Aura, revisa si X streamer está en live", "X"),
            ("Revisa si el streamer Ibai está haciendo directo", "Ibai"),
            ("Dime si Ibai está en vivo ahora, por favor", "Ibai"),
            ("Comprueba si El Rubius está live bro", "El Rubius"),
        )
        for text, expected in examples:
            with self.subTest(text=text):
                self.assertEqual(match_twitch_live_status(text), expected)

    def test_stream_status_parser_selects_one_or_both_platforms(self):
        examples = (
            ("Aura, revisa si X streamer está en Twitch o Kick streameando",
             ("X", "auto")),
            ("Puedes ver si El Rubius está streameando en Kick",
             ("El Rubius", "kick")),
            ("Dime si Ibai está en Twitch live", ("Ibai", "twitch")),
            ("Revisa si X está en live", ("X", "auto")),
        )
        for text, expected in examples:
            with self.subTest(text=text):
                self.assertEqual(match_stream_status(text), expected)

    def test_live_status_parser_ignores_non_status_requests(self):
        for text in (
                "Aura, cuéntame qué es un streamer",
                "revisa si Ibai hará directo mañana",
                "abre el Twitch de Ibai"):
            with self.subTest(text=text):
                self.assertIsNone(match_twitch_live_status(text))


if __name__ == "__main__":
    unittest.main()
