import unittest

from aura.persona import (AcknowledgementPicker, DEFAULT_ACKNOWLEDGEMENTS,
                          address_user, spoken_version)


class PersonaTests(unittest.TestCase):
    def test_spoken_version_removes_formatting_and_reads_full_reply(self):
        spoken = spoken_version(
            "**Listo.** Mira [la fuente](https://example.com). "
            "Tercer dato. Cuarto dato.")
        self.assertEqual(
            spoken, "Listo. Mira la fuente. Tercer dato. Cuarto dato.")
        self.assertNotIn("https://", spoken)
        self.assertNotIn("**", spoken)

    def test_sentence_limit_is_available_for_short_narration(self):
        spoken = spoken_version(
            "Uno. Dos. Tres. Cuatro.", max_sentences=2)
        self.assertEqual(spoken, "Uno. Dos.")

    def test_spoken_version_says_dates_and_times_naturally(self):
        self.assertEqual(
            spoken_version("La cita es mañana a las 14:00."),
            "La cita es mañana a las dos de la tarde.")

    def test_acknowledgements_never_repeat_consecutively(self):
        picker = AcknowledgementPicker(
            choices=("Dale", "Listo"),
            choose=lambda choices: choices[0])
        self.assertEqual(picker.next(), "Dale")
        self.assertEqual(picker.next(), "Listo")
        self.assertEqual(picker.next(), "Dale")

    def test_default_acknowledgements_are_formal_and_natural(self):
        self.assertTrue(all("señor" in item.lower()
                            for item in DEFAULT_ACKNOWLEDGEMENTS))

    def test_default_personality_is_feminine_bilingual_and_security_neutral(self):
        from aura.persona import (DEFAULT_PERSONA_PROMPT,
                                  NEUTRAL_PERSONA_PROMPT,
                                  compose_persona_prompt)

        self.assertIn("asistente personal de escritorio mujer",
                      DEFAULT_PERSONA_PROMPT)
        self.assertIn("español o inglés", DEFAULT_PERSONA_PROMPT)
        self.assertIn("transiciones naturales", DEFAULT_PERSONA_PROMPT)
        self.assertIn("transiciones naturales", NEUTRAL_PERSONA_PROMPT)
        self.assertIn("nunca concede permisos", DEFAULT_PERSONA_PROMPT)
        self.assertIn("confirmaciones", DEFAULT_PERSONA_PROMPT)
        custom = compose_persona_prompt("Llámame de otra forma.")
        self.assertIn("Llámame de otra forma.", custom)
        self.assertIn("Identidad invariable", custom)
        self.assertIn("hablas de ti en femenino", custom)

    def test_address_user_adds_honorific_without_repeating_it(self):
        self.assertEqual(address_user("Listo, ya quedó."),
                         "Señor, listo, ya quedó.")
        addressed = "Por supuesto, señor, abriendo Visual Studio Code."
        self.assertEqual(address_user(addressed), addressed)

    def test_address_user_obeys_profile_without_duplicate_titles(self):
        self.assertEqual(
            address_user("Listo, ya quedó.",
                         {"name": "Justin", "address_style": "name"}),
            "Justin, listo, ya quedó.")
        addressed = address_user(
            "Señor, ya quedó.",
            {"name": "Justin", "address_style": "sir_name"})
        self.assertEqual(addressed, "Señor Justin, ya quedó.")
        self.assertNotIn("Justin Justin", addressed)


if __name__ == "__main__":
    unittest.main()
