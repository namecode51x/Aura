"""Tests de los comandos propios de Aura (sin app, sin red, sin claves)."""

from __future__ import annotations

import unittest

from aura import commands


class ParseTests(unittest.TestCase):
    def test_skills_with_aura_alias(self):
        for text in ("Aura, qué skills tienes", "oye aura, que habilidades tienes",
                     "qué skills tienes", "lista tus skills"):
            command = commands.parse(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.kind, commands.SKILLS, text)
        self.assertIsNone(commands.parse("jarvis, que habilidades tienes"))

    def test_other_commands_are_not_hijacked(self):
        for text in ("abre vscode", "recuérdame comprar pan",
                     "qué hora es", "investiga sobre Python"):
            self.assertIsNone(commands.parse(text), text)

    def test_add_folder_keeps_path_case_and_asks_typed_phrase(self):
        command = commands.parse(r"indexa la carpeta D:\Proyectos\Notas")
        self.assertEqual(command.kind, commands.KNOWLEDGE_ADD)
        self.assertEqual(command.arg, r"D:\Proyectos\Notas")
        self.assertTrue(command.typed_only)
        self.assertEqual(command.confirmation_phrase,
                         r"CONFIRMO INDEXAR D:\Proyectos\Notas")

    def test_remove_folder(self):
        command = commands.parse(r"quita la carpeta D:\Proyectos\Notas")
        self.assertEqual(command.kind, commands.KNOWLEDGE_REMOVE)
        self.assertTrue(command.typed_only)
        self.assertIn("CONFIRMO QUITAR", command.confirmation_phrase)

    def test_clear_index(self):
        command = commands.parse("borra el índice")
        self.assertEqual(command.kind, commands.KNOWLEDGE_CLEAR)
        self.assertTrue(command.typed_only)
        self.assertEqual(command.confirmation_phrase,
                         "CONFIRMO BORRAR EL INDICE")

    def test_read_only_commands_are_not_typed_only(self):
        for text, kind in (
                ("busca en mi conocimiento sobre presupuesto",
                 commands.KNOWLEDGE_SEARCH),
                ("qué carpetas tengo", commands.KNOWLEDGE_FOLDERS),
                ("re-indexa", commands.KNOWLEDGE_REINDEX)):
            command = commands.parse(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.kind, kind, text)
            self.assertFalse(command.typed_only, text)

    def test_search_argument(self):
        command = commands.parse("busca en mi conocimiento sobre el acta")
        self.assertEqual(command.arg, "el acta")

    def test_jarvis_is_not_a_command_or_assistant_alias(self):
        for text in ("activa el modo jarvis", "desactiva el modo jarvis",
                     "estado del modo jarvis", "jarvis, que habilidades tienes"):
            self.assertIsNone(commands.parse(text))

    def test_empty(self):
        self.assertIsNone(commands.parse(""))
        self.assertIsNone(commands.parse("   "))


class NativeSkillCommandParseTests(unittest.TestCase):
    """El chat lleva skills, investigación y agente al executor de Aura."""

    def test_skill_run_keeps_id_and_json(self):
        command = commands.parse(
            'usa la skill web_summarize con {"url": "https://ejemplo.com"}')
        self.assertEqual(command.kind, commands.SKILL_RUN)
        self.assertEqual(command.arg, "web_summarize")
        self.assertEqual(command.payload, '{"url": "https://ejemplo.com"}')

    def test_skill_run_without_arguments(self):
        command = commands.parse("ejecuta la skill system_info")
        self.assertEqual(command.kind, commands.SKILL_RUN)
        self.assertEqual(command.arg, "system_info")
        self.assertEqual(command.payload, "")

    def test_research_command(self):
        for text in ("investiga a fondo la ley de IA de la UE",
                     "investigación profunda sobre el clima"):
            command = commands.parse(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.kind, commands.RESEARCH, text)
            self.assertTrue(command.arg, text)

    def test_research_does_not_hijack_plain_investiga(self):
        self.assertIsNone(commands.parse("investiga sobre Python"))

    def test_agent_command(self):
        command = commands.parse("agente busca en mis notas el presupuesto")
        self.assertEqual(command.kind, commands.AGENT)
        self.assertEqual(command.arg, "busca en mis notas el presupuesto")

    def test_help_command(self):
        self.assertEqual(commands.parse("ayuda").kind, commands.HELP)
        self.assertEqual(commands.parse("qué puedes hacer").kind,
                         commands.HELP)


class PersonaTests(unittest.TestCase):
    def test_default_persona_is_aura_feminine_and_bilingual(self):
        from aura.persona import DEFAULT_PERSONA_PROMPT

        self.assertIn("Aura", DEFAULT_PERSONA_PROMPT)
        self.assertIn("mujer", DEFAULT_PERSONA_PROMPT)
        self.assertIn("español o inglés", DEFAULT_PERSONA_PROMPT)
        self.assertIn("señor", DEFAULT_PERSONA_PROMPT)
        self.assertIn("Jarvis", DEFAULT_PERSONA_PROMPT)
        self.assertIn("no imites su voz ni sus frases", DEFAULT_PERSONA_PROMPT)

    def test_brain_uses_persona_without_a_jarvis_switch(self):
        from aura import brain

        class Settings:
            def __init__(self):
                self.requested = []

            def get(self, key, default=None):
                self.requested.append(key)
                if key == "persona_prompt":
                    return "base"
                if key == "user_name":
                    return "Justin"
                return default

        instance = object.__new__(brain.Brain)
        instance.settings = Settings()
        self.assertEqual(instance._persona_settings(),
                         ("base", "Justin", None))
        self.assertNotIn("jarvis_mode", instance.settings.requested)


if __name__ == "__main__":
    unittest.main()
