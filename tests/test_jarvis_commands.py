"""Parser de comandos del modo Jarvis: determinista y sin robar comandos."""

import unittest

from aura import jarvis, router


class JarvisParseTests(unittest.TestCase):
    def test_agent_prefixes(self):
        for text in (
            "jarvis, organiza mi carpeta de descargas",
            "jarvis: resume este documento",
            "modo agente busca vuelos baratos",
            "usa el agente para comparar precios",
            "delega a jarvis que revise el repo",
            "que jarvis me prepare un plan",
        ):
            command = jarvis.parse_command(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.kind, jarvis.AGENT, text)

    def test_research(self):
        for text, topic in {
            "investiga a fondo la ley de IA de la UE": "la ley de IA de la UE",
            "investigación profunda sobre baterías de sodio":
                "baterías de sodio",
            "haz una investigación profunda de Vyncs": "Vyncs",
        }.items():
            command = jarvis.parse_command(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.kind, jarvis.RESEARCH)
            self.assertEqual(command.payload, topic)

    def test_catalogs_and_status(self):
        cases = {
            "qué skills tienes": jarvis.SKILLS,
            "lista los agentes": jarvis.AGENTS,
            "estado de jarvis": jarvis.STATUS,
            "permisos de jarvis": jarvis.GRANTS,
            "ayuda de jarvis": jarvis.HELP,
        }
        for text, kind in cases.items():
            command = jarvis.parse_command(text)
            self.assertIsNotNone(command, text)
            self.assertEqual(command.kind, kind, text)

    def test_permission_commands(self):
        self.assertEqual(jarvis.parse_command("permite a jarvis usar la terminal").payload, "shell")
        self.assertEqual(jarvis.parse_command("permite a jarvis escribir archivos").payload, "files")
        self.assertEqual(jarvis.parse_command("revoca los permisos de jarvis").payload, "revoke")

    def test_skill_run_extracts_name_and_args(self):
        command = jarvis.parse_command(
            "usa la skill web-summarize con https://example.com/x")
        self.assertIsNotNone(command)
        self.assertEqual(command.kind, jarvis.SKILL_RUN)
        self.assertEqual(command.payload, "web-summarize")
        self.assertEqual(command.arguments["url"], "https://example.com/x")

    def test_skill_run_explicit_pairs(self):
        command = jarvis.parse_command(
            "ejecuta la skill translate-doc con file_path=D:\\notas.md "
            "target_language=inglés")
        self.assertIsNotNone(command)
        self.assertEqual(command.arguments["file_path"], "D:\\notas.md")
        self.assertEqual(command.arguments["target_language"], "inglés")

    def test_knowledge_commands(self):
        index = jarvis.parse_command(
            "indexa la carpeta D:\\Proyectos en mi conocimiento")
        self.assertEqual(index.kind, jarvis.KNOWLEDGE_INDEX)
        self.assertEqual(index.payload, "D:\\Proyectos")
        search = jarvis.parse_command("busca en mi conocimiento sobre Vyncs")
        self.assertEqual(search.kind, jarvis.KNOWLEDGE_SEARCH)
        self.assertEqual(search.payload, "Vyncs")

    def test_does_not_steal_existing_aura_commands(self):
        for text in (
            "abre brave",
            "abre una ventana de Brave",
            "investiga sobre python",
            "agrega gym mañana a las 6",
            "mis tareas",
            "pon música de coding",
            "permite abrir todo",
            "permite ver mi pantalla",
            "revoca todo",
        ):
            self.assertIsNone(jarvis.parse_command(text), text)

    def test_router_still_owns_those(self):
        # blindaje: si el router ya resuelve, Jarvis ni se entera.
        for text in ("abre brave", "investiga sobre python"):
            self.assertIsNotNone(router.route(text), text)
            self.assertIsNone(jarvis.parse_command(text), text)

    def test_jarvis_wins_over_router_on_specific_phrases(self):
        # Estas frases el router viejo TAMBIÉN las reclama (web_search,
        # research, revoke). En la app Jarvis se evalúa primero, así que el
        # parser tiene que reconocerlas para que no se las trague el router.
        self.assertIsNotNone(router.route("investiga a fondo la ley de IA"))
        self.assertEqual(jarvis.parse_command(
            "investiga a fondo la ley de IA").kind, jarvis.RESEARCH)
        self.assertIsNotNone(router.route(
            "busca en mi conocimiento sobre Vyncs"))
        self.assertEqual(jarvis.parse_command(
            "busca en mi conocimiento sobre Vyncs").kind,
            jarvis.KNOWLEDGE_SEARCH)
        self.assertIsNotNone(router.route("revoca los permisos de jarvis"))
        self.assertEqual(jarvis.parse_command(
            "revoca los permisos de jarvis").kind, jarvis.GRANTS)

    def test_adverb_is_not_hijacked(self):
        # «investiga profundamente X» no es «investigación profunda».
        self.assertIsNone(jarvis.parse_command("investiga profundamente esto"))


if __name__ == "__main__":
    unittest.main()
