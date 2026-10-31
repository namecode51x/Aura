"""Tests de los comandos propios de Aura (sin app, sin red, sin claves)."""

from __future__ import annotations

import unittest

from aura import commands


class ParseTests(unittest.TestCase):
    def test_skills_with_aura_and_jarvis_alias(self):
        for text in ("Aura, qué skills tienes", "jarvis, que habilidades tienes",
                     "qué skills tienes", "lista tus skills"):
            command = commands.parse(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.kind, commands.SKILLS, text)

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
                ("re-indexa", commands.KNOWLEDGE_REINDEX),
                ("modo jarvis", commands.JARVIS_MODE_STATUS)):
            command = commands.parse(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.kind, kind, text)
            self.assertFalse(command.typed_only, text)

    def test_search_argument(self):
        command = commands.parse("busca en mi conocimiento sobre el acta")
        self.assertEqual(command.arg, "el acta")

    def test_jarvis_mode_toggles(self):
        self.assertEqual(commands.parse("activa el modo jarvis").kind,
                         commands.JARVIS_MODE_ON)
        self.assertEqual(commands.parse("desactiva el modo jarvis").kind,
                         commands.JARVIS_MODE_OFF)
        self.assertEqual(commands.parse("estado del modo jarvis").kind,
                         commands.JARVIS_MODE_STATUS)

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
    def test_off_by_default_leaves_prompt_untouched(self):
        self.assertEqual(commands.persona_for(None, False), None)
        self.assertEqual(commands.persona_for("base", False), "base")

    def test_on_appends_butler_rules(self):
        result = commands.persona_for("base", True)
        self.assertTrue(result.startswith("base"))
        self.assertIn("señor", result)
        self.assertIn("mayordomo", result)

    def test_default_setting_is_off(self):
        from aura import config

        self.assertFalse(config.DEFAULT_SETTINGS["jarvis_mode"])


class BrainPersonaTests(unittest.TestCase):
    def test_brain_uses_the_config_flag(self):
        from aura import brain

        class Settings:
            jarvis_mode = False

            def __init__(self, jarvis):
                self.jarvis_mode = jarvis

            def get(self, key, default=None):
                if key == "persona_prompt":
                    return "base"
                if key == "jarvis_mode":
                    return self.jarvis_mode
                if key == "user_name":
                    return ""
                return default

        instance = object.__new__(brain.Brain)
        instance.settings = Settings(False)
        self.assertEqual(instance._persona_settings()[0], "base")
        instance.settings = Settings(True)
        self.assertIn("señor", instance._persona_settings()[0])


if __name__ == "__main__":
    unittest.main()
