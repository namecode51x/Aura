import unittest

from aura import router


class AssistCommandRoutingTests(unittest.TestCase):
    def test_emergency_stop(self):
        for text in ("para", "Aura, para", "detente", "cancela todo"):
            command = router.route(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.intent, "stop_all", text)

    def test_stop_talking_is_still_speech_only(self):
        command = router.route("para de hablar")
        self.assertEqual(command.intent, "stop_speech")

    def test_how_is_it_going(self):
        for text in ("cómo vas", "como vas?", "¿en qué vas?", "qué estás haciendo"):
            command = router.route(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.intent, "work_status", text)

    def test_dnd_durations(self):
        cases = {
            "no me molestes": ("dnd", 60, False),
            "Aura, no me molestes por una hora": ("dnd", 60, False),
            "no me molestes por 30 minutos": ("dnd", 30, False),
            "no me molestes hoy": ("dnd", 0, True),
            "no me molestes hasta mañana": ("dnd", 0, True),
        }
        for text, (intent, minutes, midnight) in cases.items():
            command = router.route(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.intent, intent, text)
            self.assertEqual(command.slots.get("minutes"), minutes, text)
            self.assertEqual(command.slots.get("until_midnight"), midnight,
                             text)

    def test_dnd_off(self):
        for text in ("desactiva el no molestar",
                     "quita el modo no molestar",
                     "vuelve a avisarme"):
            command = router.route(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.intent, "dnd", text)
            self.assertEqual(command.arg, "off", text)

    def test_talkativeness(self):
        self.assertEqual(router.route("habla menos").intent, "talk_less")
        self.assertEqual(router.route("habla más").intent, "talk_more")
        self.assertEqual(router.route("sigue hablando").intent, "talk_more")

    def test_never_notify_about_this(self):
        for text in ("ya no me avises de esto", "no me avises más de esto",
                     "deja de avisarme de esto"):
            command = router.route(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.intent, "never_notify_this", text)

    def test_watch_when(self):
        cases = {
            "avísame cuando termine la sincronización": "la sincronización",
            "avisame cuando la investigacion termine": "la investigacion",
            "me avisas cuando acabe la copia": "la copia",
        }
        for text, expected in cases.items():
            command = router.route(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.intent, "watch_when", text)
            self.assertEqual(command.arg, expected, text)

    def test_proactive_controls(self):
        self.assertEqual(router.route("prueba el aviso proactivo").intent,
                         "proactive_test")
        self.assertEqual(router.route("estado de los avisos").intent,
                         "proactive_status")

    def test_ordinary_commands_are_not_hijacked(self):
        self.assertEqual(router.route("completa gym").intent,
                         "complete_task")
        self.assertEqual(router.route("pon música").intent, "play_music")
        self.assertEqual(router.route("pasa gym para el domingo").intent,
                         "reschedule_task")


if __name__ == "__main__":
    unittest.main()
