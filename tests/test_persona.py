import unittest

from aura.persona import AcknowledgementPicker, spoken_version


class PersonaTests(unittest.TestCase):
    def test_spoken_version_removes_formatting_urls_and_limits_sentences(self):
        spoken = spoken_version(
            "**Listo.** Mira [la fuente](https://example.com). "
            "Tercer dato. Cuarto dato.")
        self.assertEqual(spoken, "Listo. Mira la fuente. Tercer dato.")
        self.assertNotIn("https://", spoken)
        self.assertNotIn("**", spoken)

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


if __name__ == "__main__":
    unittest.main()
