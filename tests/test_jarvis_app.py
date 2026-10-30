"""Cableado del modo Jarvis dentro de AuraApp (sin Qt, sin OpenJarvis).

Prueba el despacho de comandos, los permisos y el formato de respuesta que
termina en el chat y en la voz. Usa un puente falso: si el día de mañana se
rompe la integración app <-> bridge, estos tests lo ven sin cargar el
framework ni tocar la red.
"""

import threading
import unittest

from aura import access, jarvis
from aura.app import AuraApp
from aura.jarvis.bridge import JarvisRun


class FakeSettings:
    def __init__(self, data=None):
        self.data = dict(data or {})
        self.saved = []

    def get(self, key, default=None):
        return self.data.get(key, default)

    def set(self, key, value):
        self.data[key] = value
        self.saved.append((key, value))


class FakeDB:
    def __init__(self):
        self.audits = []

    def audit(self, event, detail):
        self.audits.append((event, detail))


class FakeBridge:
    def __init__(self):
        self.calls = []
        self.refreshed = 0
        self.run = JarvisRun(True, "Listo desde el agente.",
                             agent="orchestrator",
                             tools_used=["web_search", "aura_system"])
        self.skill = JarvisRun(True, "Resumen de la skill.",
                               agent="skill:web-summarize",
                               tools_used=["http_request", "think"])

    def describe_status(self):
        return "Estado de Jarvis (OpenJarvis dentro de AURA): OK"

    def describe_agents(self):
        return "Agentes de OpenJarvis disponibles: orchestrator"

    def describe_skills(self):
        return "Skills disponibles (20): web-summarize"

    def describe_grants(self):
        return "Permisos de Jarvis en tu PC: terminal no; archivos no"

    def run_agent(self, task, agent="orchestrator", **kwargs):
        self.calls.append(("agent", task, agent, kwargs))
        return self.run

    def research(self, topic, **kwargs):
        self.calls.append(("research", topic, kwargs))
        return self.run

    def run_skill(self, name, arguments=None, **kwargs):
        self.calls.append(("skill", name, arguments, kwargs))
        return self.skill

    def index_path(self, path):
        self.calls.append(("index", path))
        return JarvisRun(True, "Indexé 3 fragmentos.")

    def search_knowledge(self, query):
        self.calls.append(("search", query))
        return JarvisRun(True, "Esto encontré: ...")

    def refresh_grants(self):
        self.refreshed += 1


def make_app(settings=None):
    app = AuraApp.__new__(AuraApp)      # sin __init__ (no Qt, no DB real)
    app.settings = FakeSettings(settings or {"grants": {}, "hotkey": "Ctrl+Alt+J"})
    app.db = FakeDB()
    app.secrets = None
    app.log = __import__("logging").getLogger("test.jarvis")
    app._jarvis_bridge_obj = FakeBridge()
    app._jarvis_lock = threading.Lock()
    app._messages = []

    def fake_chat(role, text, **kwargs):
        app._messages.append((role, text, kwargs))

    app._chat_message = fake_chat
    app._spoken = lambda text, max_sentences=3: (text or "")[:160]
    app._jarvis_progress = lambda detail: None
    return app


class JarvisDispatchTests(unittest.TestCase):
    def test_status_goes_to_chat_and_voice(self):
        app = make_app()
        text, spoken, speak = app._run_jarvis_command(
            jarvis.JarvisCommand(jarvis.STATUS))
        self.assertIn("Estado de Jarvis", text)
        self.assertTrue(spoken)
        self.assertTrue(speak)

    def test_agent_command_uses_orchestrator(self):
        app = make_app()
        text, spoken, speak = app._run_jarvis_command(
            jarvis.JarvisCommand(jarvis.AGENT, "organiza descargas"))
        call = app._jarvis_bridge_obj.calls[0]
        self.assertEqual(call[0], "agent")
        self.assertEqual(call[2], "orchestrator")
        self.assertIn("Listo desde el agente.", text)
        self.assertIn("web_search", text)
        self.assertTrue(speak)

    def test_research_command_uses_deep_research(self):
        app = make_app()
        app._run_jarvis_command(
            jarvis.JarvisCommand(jarvis.RESEARCH, "baterías de sodio"))
        self.assertEqual(app._jarvis_bridge_obj.calls[0][0], "research")

    def test_skill_command_passes_arguments(self):
        app = make_app()
        command = jarvis.JarvisCommand(
            jarvis.SKILL_RUN, "web-summarize", {"url": "https://x.com"})
        text, _spoken, _speak = app._run_jarvis_command(command)
        call = app._jarvis_bridge_obj.calls[0]
        self.assertEqual(call[0], "skill")
        self.assertEqual(call[2], {"url": "https://x.com"})
        self.assertIn("Resumen de la skill.", text)

    def test_index_and_search(self):
        app = make_app()
        app._run_jarvis_command(
            jarvis.JarvisCommand(jarvis.KNOWLEDGE_INDEX, "D:\\Proyectos"))
        app._run_jarvis_command(
            jarvis.JarvisCommand(jarvis.KNOWLEDGE_SEARCH, "Vyncs"))
        kinds = [call[0] for call in app._jarvis_bridge_obj.calls]
        self.assertEqual(kinds, ["index", "search"])

    def test_failed_run_is_honest_and_spoken(self):
        app = make_app()
        app._jarvis_bridge_obj.run = JarvisRun(
            False, "", error="Falta la clave de Groq.")
        text, spoken, speak = app._run_jarvis_command(
            jarvis.JarvisCommand(jarvis.AGENT, "haz algo"))
        self.assertIn("Falta la clave", text)
        self.assertIn("No pude terminar", spoken)
        self.assertTrue(speak)

    def test_grant_shell_persists_and_refreshes(self):
        app = make_app()
        text, _spoken, _speak = app._run_jarvis_command(
            jarvis.JarvisCommand(jarvis.GRANTS, "shell"))
        self.assertTrue(app.settings.get("grants")["jarvis_shell"])
        self.assertEqual(app._jarvis_bridge_obj.refreshed, 1)
        self.assertIn("terminal", text)
        self.assertIn(("grant", access.GRANT_JARVIS_SHELL), app.db.audits)

    def test_grant_files_persists(self):
        app = make_app()
        app._run_jarvis_command(jarvis.JarvisCommand(jarvis.GRANTS, "files"))
        self.assertTrue(app.settings.get("grants")["jarvis_files"])

    def test_revoke_removes_both_grants(self):
        app = make_app({
            "grants": {"jarvis_shell": True, "jarvis_files": True},
            "hotkey": "Ctrl+Alt+J",
        })
        app._run_jarvis_command(jarvis.JarvisCommand(jarvis.GRANTS, "revoke"))
        grants = app.settings.get("grants")
        self.assertFalse(grants.get("jarvis_shell"))
        self.assertFalse(grants.get("jarvis_files"))
        self.assertEqual(app._jarvis_bridge_obj.refreshed, 1)

    def test_permission_status(self):
        app = make_app()
        text, _spoken, _speak = app._run_jarvis_command(
            jarvis.JarvisCommand(jarvis.GRANTS, "status"))
        self.assertIn("Permisos de Jarvis", text)

    def test_native_tool_hooks_use_aura_data(self):
        """Los hooks de las tools nativas leen la DB/servicios reales de Aura."""
        app = make_app()

        class Task:
            id = 7
            title = "comprar pan"
            due_utc = None
            due_display = ""

        class FakeTasks:
            def __init__(self):
                self.completed = []

            def list_pending(self):
                return [Task()]

            def unique_match(self, query):
                return Task()

            def complete(self, task_id):
                self.completed.append(task_id)
                Task.status = "completed"
                return Task()

        class FakeMemory:
            def remember(self, content):
                return 3, True

            def search_items(self, query, limit=10):
                class Item:
                    kind = "preference"
                    content = "prefiere café"
                return [Item()]

        app.tasks = FakeTasks()
        app.memory = FakeMemory()
        app.settings.set("timezone", "America/Santo_Domingo")

        self.assertEqual(app._jarvis_list_tasks()[0]["title"], "comprar pan")
        self.assertIn("completada",
                      app._jarvis_complete_task("comprar pan")["message"])
        self.assertIn("Guardado", app._jarvis_remember("algo")["message"])
        self.assertIn("café", app._jarvis_search_memory("cafe")[0])


if __name__ == "__main__":
    unittest.main()
