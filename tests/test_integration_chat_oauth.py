"""Flujo "conectar por cuenta" de Notion/TickTick (OAuth como Spotify).

Cubre el comando de credenciales, la conexion (ventana del propio
servicio), la desconexion y la eleccion del destino POR NOMBRE via chat.
Sin red: todo con dobles.
"""

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from aura.app import AuraApp
from aura.integrations import IntegrationError


class FakeSettings:
    def __init__(self, initial=None):
        self._data = dict(initial or {})

    def get(self, key, default=None):
        return self._data.get(key, default)

    def set(self, key, value):
        self._data[key] = value


def make_app():
    app = AuraApp.__new__(AuraApp)
    app._chat_message = Mock()
    app._audit = Mock()
    app.db = Mock()
    app.log = Mock()
    app.tray = SimpleNamespace(notify=Mock())
    app.secrets = Mock()
    app.secrets.get_integration_oauth_client.return_value = ("cid", "csec")
    app.secrets.get_integration_secret.return_value = None
    app.settings = FakeSettings({"integrations": {}})
    app.window = SimpleNamespace(server=Mock())
    app._pending_integration_pick = None
    return app


def spoken(app):
    return [c.args[1] for c in app._chat_message.call_args_list
            if c.kwargs.get("speak")]


def messages(app):
    return [c.args[1] for c in app._chat_message.call_args_list]


class ClientCommandTests(unittest.TestCase):
    def test_guarda_credenciales_y_explica_el_siguiente_paso(self):
        app = make_app()
        self.assertTrue(app._integration_account_command(
            "notion cliente abc123xyz def456xyz"))
        app.secrets.set_integration_oauth_client.assert_called_once_with(
            "notion", "abc123xyz", "def456xyz")
        self.assertTrue(any("conecta notion" in m for m in spoken(app)))

    def test_credenciales_muy_cortas_no_se_guardan(self):
        app = make_app()
        self.assertTrue(app._integration_account_command(
            "ticktick cliente corto x"))
        app.secrets.set_integration_oauth_client.assert_not_called()
        self.assertTrue(any("cortos" in m for m in spoken(app)))

    def test_conecta_sin_credenciales_da_ruta_exacta(self):
        app = make_app()
        app.secrets.get_integration_oauth_client.return_value = None
        self.assertTrue(app._integration_account_command("conecta notion"))
        app.window.server.begin_oauth.assert_not_called()
        self.assertTrue(any("notion cliente" in m for m in messages(app)))

    def test_conecta_abre_la_ventana_del_servicio_con_begin_oauth(self):
        app = make_app()
        app.window.server.begin_oauth.return_value = (
            {"state": "x"},
            "https://ticktick.com/oauth/authorize?client_id=cid")
        with patch("webbrowser.open", return_value=True):
            self.assertTrue(
                app._integration_account_command("conecta ticktick"))
        app.window.server.begin_oauth.assert_called_once_with(
            "ticktick", "cid")
        self.assertTrue(any("Permitir" in m for m in spoken(app)))

    def test_desconecta_borra_token_credenciales_y_bandera(self):
        app = make_app()
        self.assertTrue(
            app._integration_account_command("desconecta notion"))
        app.secrets.delete_integration_secret.assert_called_once_with("notion")
        app.secrets.delete_integration_oauth_client.assert_called_once_with(
            "notion")
        self.assertFalse(app.settings.get("integrations")["notion"])

    def test_borra_las_credenciales(self):
        app = make_app()
        app.secrets.delete_integration_oauth_client.return_value = True
        self.assertTrue(app._integration_account_command(
            "borra credenciales de ticktick"))

    def test_textos_que_no_coinciden_devuelven_False(self):
        app = make_app()
        self.assertFalse(app._integration_account_command("conecta spotify"))
        self.assertFalse(app._integration_account_command("hola"))
        self.assertFalse(app._integration_account_command("notion base"))

    def test_listado_de_conectores_indica_estado_y_mcp(self):
        app = make_app()
        app.settings._data = {
            "integrations": {"gmail": True, "ticktick": False},
            "mcp_servers": [{"id": "drive-helper", "enabled": True, "transport": "stdio"}],
        }
        self.assertTrue(app._integration_account_command("qué conectores tengo"))
        output = "\n".join(messages(app))
        self.assertIn("Gmail", output)
        self.assertIn("conectado", output)
        self.assertIn("MCP drive-helper", output)

    def test_conecta_gmail_explica_la_estrategia_oficial_y_lectura(self):
        app = make_app()
        self.assertTrue(app._integration_account_command("conecta gmail"))
        output = "\n".join(messages(app))
        self.assertIn("API oficial", output)
        self.assertIn("solo lectura", output)
        self.assertIn("gmail.metadata", output)
        self.assertIn("no descarga cuerpos ni envía correos", output)


class AfterOauthTests(unittest.TestCase):
    @patch("aura.integrations.list_notion_data_sources",
           return_value=[{"name": "Tareas", "id": "ds1",
                          "data_source_id": "ds1"}])
    def test_unica_base_de_notion_se_conecta_sola(self, _catalog):
        app = make_app()
        app.secrets.get_integration_secret.return_value = "token"
        app.after_integration_oauth("notion")
        cfg = app.settings.get("integrations")
        self.assertEqual(cfg["notion_data_source_id"], "ds1")
        self.assertTrue(cfg["notion"])
        self.assertEqual(app._pending_integration_pick, None)
        self.assertFalse(app._chat_message.call_count == 0)

    @patch("aura.integrations.list_notion_data_sources",
           return_value=[{"name": "Personal", "data_source_id": "ds-a"},
                         {"name": "Trabajo", "data_source_id": "ds-b"}])
    def test_varias_bases_de_notion_preguntan_por_el_chat(self, _catalog):
        app = make_app()
        app.secrets.get_integration_secret.return_value = "token"
        app.after_integration_oauth("notion")
        pending = app._pending_integration_pick
        self.assertIsNotNone(pending)
        self.assertEqual(pending["key"], "notion_data_source_id")
        listing = "\n".join(messages(app))
        self.assertIn("1. Personal", listing)
        self.assertIn("2. Trabajo", listing)

    @patch("aura.integrations.list_notion_data_sources", return_value=[])
    def test_notion_sin_bases_explica_seleccion_de_paginas(self, _catalog):
        app = make_app()
        app.secrets.get_integration_secret.return_value = "token"
        app.after_integration_oauth("notion")
        self.assertIsNone(app._pending_integration_pick)
        self.assertTrue(any("Seleccion de paginas" in m
                            for m in messages(app)))

    @patch("aura.integrations.list_ticktick_projects",
           return_value=[{"name": "Notas", "id": "n1", "kind": "NOTE"},
                         {"name": "Tareas", "id": "t1", "kind": "TASK"}])
    def test_ticktick_activa_todas_las_listas_sin_preguntar(self, _catalog):
        app = make_app()
        app.secrets.get_integration_secret.return_value = "token"
        app._schedule_integration_sync = Mock()
        app.after_integration_oauth("ticktick")
        # Conectar ya activa el sync; sin lista elegida se sincroniza todo.
        self.assertIsNone(app._pending_integration_pick)
        cfg = app.settings.get("integrations")
        self.assertEqual(cfg["ticktick_project_id"], "")
        self.assertTrue(cfg["ticktick"])
        app._schedule_integration_sync.assert_called_once()
        self.assertTrue(any("Bandeja" in m for m in messages(app)))

    @patch("aura.integrations.list_ticktick_projects", return_value=[])
    def test_ticktick_sin_listas_usa_la_por_defecto(self, _catalog):
        app = make_app()
        app.secrets.get_integration_secret.return_value = "token"
        app.after_integration_oauth("ticktick")
        self.assertIsNone(app._pending_integration_pick)
        self.assertTrue(any("por defecto" in m for m in messages(app)))

    def test_catalogo_fallo_da_mensaje_honesto(self):
        app = make_app()
        app.secrets.get_integration_secret.return_value = "token"
        with patch("aura.integrations.list_notion_data_sources",
                   side_effect=IntegrationError("Notion: red caida")):
            app.after_integration_oauth("notion")
        self.assertTrue(any("red caida" in m for m in messages(app)))


class IntegrationRepairTests(unittest.TestCase):
    def test_reactiva_ticktick_con_token_y_bandera_falsa(self):
        app = make_app()
        app.settings = FakeSettings({"integrations": {"ticktick": False}})
        app.secrets.get_integration_secret.side_effect = (
            lambda service: "token" if service == "ticktick" else None)
        app._repair_integration_state()
        self.assertTrue(app.settings.get("integrations")["ticktick"])
        app.db.audit.assert_called_once()

    def test_no_activa_sin_token(self):
        app = make_app()
        app.settings = FakeSettings({"integrations": {"ticktick": False}})
        app._repair_integration_state()
        self.assertFalse(app.settings.get("integrations")["ticktick"])
        app.db.audit.assert_not_called()

    def test_no_repite_la_reparacion(self):
        app = make_app()
        app.settings = FakeSettings({"integrations": {"ticktick": False}})
        app.secrets.get_integration_secret.side_effect = (
            lambda service: "token" if service == "ticktick" else None)
        app._repair_integration_state()
        app._repair_integration_state()
        app.db.audit.assert_called_once()


class PickReplyTests(unittest.TestCase):
    def _app_with_pending(self):
        app = make_app()
        app._pending_integration_pick = {
            "service": "notion", "key": "notion_data_source_id",
            "options": [
                {"name": "Personal", "data_source_id": "ds-a", "id": "ds-a"},
                {"name": "Trabajo", "data_source_id": "ds-b", "id": "ds-b"}]}
        return app

    def test_responde_con_numero(self):
        app = self._app_with_pending()
        app._handle_integration_pick("2")
        cfg = app.settings.get("integrations")
        self.assertEqual(cfg["notion_data_source_id"], "ds-b")
        self.assertTrue(cfg["notion"])
        self.assertIsNone(app._pending_integration_pick)

    def test_responde_con_nombre_normalizado(self):
        app = self._app_with_pending()
        app._pending_integration_pick["options"][1] = {
            "name": "Trabajo 2026", "id": "ds-b"}
        app._handle_integration_pick("el trabajo 2026 please")
        self.assertEqual(
            app.settings.get("integrations")["notion_data_source_id"], "ds-b")

    def test_ninguna_deja_sin_destino_pero_clear_pending(self):
        app = self._app_with_pending()
        app._handle_integration_pick("ninguna")
        self.assertIsNone(app._pending_integration_pick)
        self.assertNotIn("notion_data_source_id",
                         app.settings.get("integrations"))

    def test_respuesta_inentendible_mantiene_la_pregunta(self):
        app = self._app_with_pending()
        app._handle_integration_pick("que onda")
        self.assertIsNotNone(app._pending_integration_pick)


if __name__ == "__main__":
    unittest.main()
