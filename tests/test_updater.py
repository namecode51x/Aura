"""Updater tests: version maths, honest replies, staging, boot-time swap.

Everything runs against temporary directories and fake transports; no
network access is ever performed.
"""

import io
import json
import shutil
import tempfile
import unittest
import zipfile
from pathlib import Path

from aura import updater as updater_mod


def make_zip_bytes(entries: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as bundle:
        for name, content in entries.items():
            bundle.writestr(name, content)
    return buffer.getvalue()


class FakeApp:
    def __init__(self, settings):
        self.settings = settings


class FakeSettings:
    def __init__(self, update=None):
        self.values = {"update": dict(update or {})}

    def get(self, key, default=None):
        return self.values.get(key, default)

    def set(self, key, value):
        self.values[key] = value


class FakeResponse:
    def __init__(self, status_code=200, text="", content=b"",
                 headers=None, json_data=None):
        self.status_code = status_code
        self.text = text
        self.content = content
        self.headers = dict(headers or {})
        self._json = json_data

    def json(self):
        if self._json is None:
            return {}
        return self._json


class FakeTransport:
    """URL -> (status, text, content); soporta headers (GitHub private).

    records every request (url + si llevo Authorization)."""

    def __init__(self, table):
        self.table = table
        self.calls = []
        self.authed = []
        self.authorization_headers = []

    def __call__(self, url, timeout=None, headers=None):
        self.calls.append(url)
        if headers and "Authorization" in headers:
            self.authed.append(url)
            self.authorization_headers.append(headers["Authorization"])
        value = self.table.get(url, (404, "", b""))
        if isinstance(value, dict):          # {"status": n, "json": {...}}
            return FakeResponse(value.get("status", 200), "", b"",
                                json_data=value.get("json"))
        status, text, content = value
        return FakeResponse(status, text, content)


MANIFEST_URL = "http://updates.example/manifest.json"
ZIP_URL = "http://updates.example/aura.zip"


def make_updater(update_cfg, root, table=None):
    table = table or {}
    table.setdefault(MANIFEST_URL, (404, "", b""))
    return updater_mod.Updater(FakeApp(FakeSettings(update_cfg)),
                               FakeTransport(table), root)


def manifest_cfg(version="9.9.9", table=None, sha256=None):
    cfg = {"url": MANIFEST_URL, "auto_download": True}
    if table is not None:
        text = json.dumps({"version": version, "url": ZIP_URL,
                           **({"sha256": sha256} if sha256 else {})})
        table[MANIFEST_URL] = (200, text, b"")
    return cfg


class VersionMathTests(unittest.TestCase):
    def test_parse_version(self):
        self.assertEqual(updater_mod.parse_version("0.5.0-ui-web"), (0, 5, 0))
        self.assertEqual(updater_mod.parse_version("v1.2"), (1, 2))
        self.assertEqual(updater_mod.parse_version("0.10.1"), (0, 10, 1))

    def test_parse_garbage(self):
        self.assertIsNone(updater_mod.parse_version(""))
        self.assertIsNone(updater_mod.parse_version("next"))
        self.assertIsNone(updater_mod.parse_version("9.9.x"))

    def test_is_newer(self):
        self.assertTrue(updater_mod.is_newer("0.6.10", "0.6.9"))
        self.assertTrue(updater_mod.is_newer("1.0.0", "0.9.9"))
        self.assertFalse(updater_mod.is_newer("0.6.0", "0.6.0-updates"))
        self.assertIsNone(updater_mod.is_newer("zzz", "0.6.0"))


class PrivateGitHubTests(unittest.TestCase):
    """Repo PRIVADO: alias de github.com responde 404 sin sesion; con
    token en Credential Manager el updater baja igual por la API."""

    GH_MANIFEST = ("https://github.com/namecode51x/Aura/releases/latest"
                   "/download/manifest.json")
    GH_ZIP = ("https://github.com/namecode51x/Aura/releases/latest"
              "/download/aura-update.zip")
    GH_REPO = "namecode51x/Aura"

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aura-gh-private-"))
        import unittest.mock as mock
        self._patch_key = mock.patch.object(
            updater_mod.Updater, "_github_token", return_value="gh-token")
        self._patch_key.start()

    def tearDown(self):
        self._patch_key.stop()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _asset_url(self, alias: str) -> str:
        return f"https://api.github.com/repos/{self.GH_REPO}" \
               f"/releases/assets/{alias.rsplit('/', 1)[-1]}"

    def _table(self, *, version="9.9.9"):
        zip_bytes = make_zip_bytes({"aura/__init__.py": "#",
                                    "scripts/install.ps1": "#",
                                    "requirements.txt": "pystray\n"})
        release_json = {"assets": [
            {"name": "manifest.json", "url": self._asset_url(self.GH_MANIFEST)},
            {"name": "aura-update.zip", "url": self._asset_url(self.GH_ZIP)}]}
        latest_url = f"https://api.github.com/repos/{self.GH_REPO}" \
                     "/releases/latest"
        table = {
            self.GH_MANIFEST: (404, "", b""),
            self.GH_ZIP: (404, "", b""),
            latest_url: {"status": 200, "json": release_json},
            self._asset_url(self.GH_MANIFEST): (
                200, json.dumps({"version": version,
                                 "url": self.GH_ZIP}), b""),
            self._asset_url(self.GH_ZIP): (200, "", zip_bytes),
        }
        return table

    def test_repo_privado_con_token_baja_y_etapa(self):
        transport = FakeTransport(self._table())
        up = updater_mod.Updater(
            FakeApp(FakeSettings({"url": self.GH_MANIFEST,
                                  "auto_download": True})),
            transport, self.tmp)
        reply = up.check_now()
        self.assertIn("9.9.9", reply.message)
        self.assertTrue((self.tmp / updater_mod.MARKER_NAME).exists())
        self.assertTrue(transport.authorization_headers)
        self.assertEqual(set(transport.authorization_headers),
                         {"Bearer gh-token"})

    def test_sin_token_el_fallo_es_honesto(self):
        import unittest.mock as mock

        with mock.patch.object(updater_mod.Updater, "_github_token",
                               return_value=None):
            up = updater_mod.Updater(
                FakeApp(FakeSettings({"url": self.GH_MANIFEST})),
                FakeTransport({self.GH_MANIFEST: (404, "", b"")}),
                self.tmp)
            reply = up.check_now()
        self.assertIn("HTTP 404", reply.message)

    def test_sin_token_explica_el_acceso_requerido_para_repo_privado(self):
        import unittest.mock as mock

        with mock.patch.object(updater_mod.Updater, "_github_token",
                               return_value=None):
            up = updater_mod.Updater(
                FakeApp(FakeSettings({"url": self.GH_MANIFEST})),
                FakeTransport({self.GH_MANIFEST: (404, "", b"")}),
                self.tmp)
            reply = up.check_now()
        self.assertIn("no tiene una clave de GitHub", reply.message)
        self.assertIn("guarda la clave de github", reply.message)
        self.assertEqual(reply.toast,
                         "AURA: falta acceso al release de GitHub")



class BaseTempTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="aura-update-test-"))

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)


class CheckTests(BaseTempTests):
    def _zip(self) -> bytes:
        return make_zip_bytes({
            "aura/version.py": 'VERSION = "9.9.9"\n',
            "scripts/run.ps1": "exit 0",
            "requirements.txt": "pystray==0.19.5\n",
        })

    def test_no_url_is_honest(self):
        reply = make_updater({}, self.tmp).check_now()
        self.assertTrue(reply.handled)
        self.assertIn("No hay fuente", reply.message)

    def test_explicitly_disabled_updates_do_not_contact_the_server(self):
        transport = FakeTransport({MANIFEST_URL: (200, "{}", b"")})
        updater = updater_mod.Updater(
            FakeApp(FakeSettings({"url": MANIFEST_URL, "enabled": False})),
            transport, self.tmp)
        reply = updater.check_now()
        self.assertIn("No hay fuente", reply.message)
        self.assertEqual(transport.calls, [])

    def test_transport_failure_is_honest(self):
        reply = make_updater({"url": MANIFEST_URL}, self.tmp).check_now()
        self.assertIn("No pude revisar", reply.message)
        self.assertIn("HTTP 404", reply.message)

    def test_incomplete_manifest_is_honest(self):
        table = {MANIFEST_URL: (200, json.dumps({"version": "9.9.9"}), b"")}
        reply = make_updater({"url": MANIFEST_URL}, self.tmp,
                             table).check_now()
        self.assertIn("No pude revisar", reply.message)
        self.assertIn("manifest", reply.message)

    def test_up_to_date_reply(self):
        from aura.version import VERSION
        table = {MANIFEST_URL: (200, json.dumps(
            {"version": VERSION, "url": ZIP_URL}), b"")}
        reply = make_updater({"url": MANIFEST_URL}, self.tmp,
                             table).check_now()
        self.assertIn("Estas al dia", reply.message)

    def test_up_to_date_quiet_for_periodic(self):
        from aura.version import VERSION
        table = {MANIFEST_URL: (200, json.dumps(
            {"version": VERSION, "url": ZIP_URL}), b"")}
        reply = make_updater({"url": MANIFEST_URL}, self.tmp,
                             table).check_now(quiet_when_current=True)
        self.assertEqual(reply.message, "")
        self.assertTrue(reply.handled)

    def test_dev_root_never_downloads(self):
        (self.tmp / ".git").mkdir()
        table = {}
        cfg = manifest_cfg(table=table)
        reply = make_updater(cfg, self.tmp, table).check_now()
        self.assertIn("modo dev", reply.message)
        self.assertFalse((self.tmp / updater_mod.STAGING_NAME).exists())
        self.assertFalse((self.tmp / updater_mod.MARKER_NAME).exists())

    def test_stages_new_version(self):
        table = {}
        cfg = manifest_cfg(table=table)
        payload = self._zip()
        table[ZIP_URL] = (200, "", payload)
        reply = make_updater(cfg, self.tmp, table).check_now()
        self.assertIn("descargada y lista", reply.message)
        self.assertIn("Reinicia AURA", reply.message)
        staged = self.tmp / updater_mod.STAGING_NAME / "aura" / "version.py"
        self.assertEqual(staged.read_text(encoding="utf-8"),
                         'VERSION = "9.9.9"\n')
        marker = self.tmp / updater_mod.MARKER_NAME
        self.assertTrue(marker.exists())
        self.assertEqual(json.loads(marker.read_text())["version"], "9.9.9")

    def test_second_check_reports_waiting(self):
        table = {}
        cfg = manifest_cfg(table=table)
        table[ZIP_URL] = (200, "", self._zip())
        make_updater(cfg, self.tmp, table).check_now()
        reply = make_updater(cfg, self.tmp, table).check_now()
        self.assertIn("ya esta descargada", reply.message)

    def test_checksum_mismatch_blocks_staging(self):
        table = {}
        cfg = manifest_cfg(table=table, sha256="0" * 64)
        table[ZIP_URL] = (200, "", self._zip())
        reply = make_updater(cfg, self.tmp, table).check_now()
        self.assertIn("fallo la descarga", reply.message)
        self.assertIn("sha256", reply.message)
        self.assertFalse((self.tmp / updater_mod.MARKER_NAME).exists())

    def test_checksum_ok_allows_staging(self):
        import hashlib
        payload = self._zip()
        table = {}
        cfg = manifest_cfg(table=table,
                           sha256=hashlib.sha256(payload).hexdigest())
        table[ZIP_URL] = (200, "", payload)
        reply = make_updater(cfg, self.tmp, table).check_now()
        self.assertIn("descargada y lista", reply.message)

    def test_bad_zip_leftovers_cleared(self):
        table = {}
        cfg = manifest_cfg(table=table)
        table[ZIP_URL] = (200, "", make_zip_bytes({"junk.txt": "x"}))
        reply = make_updater(cfg, self.tmp, table).check_now()
        self.assertIn("no tenia la forma correcta", reply.message)
        self.assertFalse((self.tmp / updater_mod.MARKER_NAME).exists())
        self.assertFalse((self.tmp / updater_mod.STAGING_NAME).exists())

    def test_manual_download_when_auto_off(self):
        table = {}
        cfg = manifest_cfg(table=table)
        cfg["auto_download"] = False
        table[ZIP_URL] = (200, "", self._zip())
        reply = make_updater(cfg, self.tmp, table).check_now()
        self.assertIn("actualiza ahora", reply.message)
        self.assertFalse((self.tmp / updater_mod.MARKER_NAME).exists())


class InstallCommandTests(BaseTempTests):
    def _table(self) -> dict:
        table = {}
        manifest_cfg(table=table)
        table[ZIP_URL] = (200, "", make_zip_bytes({
            "aura/version.py": 'VERSION = "9.9.9"\n'}))
        return table

    def test_install_no_url(self):
        reply = make_updater({}, self.tmp).install_now()
        self.assertIn("No hay fuente", reply.message)

    def test_install_dev_refuses(self):
        (self.tmp / ".git").mkdir()
        reply = make_updater({"url": MANIFEST_URL}, self.tmp,
                             self._table()).install_now()
        self.assertIn("Modo dev", reply.message)

    def test_install_stages_when_newer(self):
        reply = make_updater({"url": MANIFEST_URL}, self.tmp,
                             self._table()).install_now()
        self.assertIn("descargada y lista", reply.message)
        self.assertTrue((self.tmp / updater_mod.MARKER_NAME).exists())

    def test_install_skips_when_marker_exists(self):
        table = self._table()
        make_updater({"url": MANIFEST_URL}, self.tmp, table).install_now()
        reply = make_updater({"url": MANIFEST_URL}, self.tmp,
                             table).install_now()
        self.assertIn("Ya hay una version", reply.message)

    def test_install_nothing_newer(self):
        from aura.version import VERSION
        table = {}
        manifest_cfg(version=VERSION, table=table)
        reply = make_updater({"url": MANIFEST_URL}, self.tmp,
                             table).install_now()
        self.assertIn("Estas al dia", reply.message)


class StatusAndCommandTests(BaseTempTests):
    def test_status_without_url(self):
        reply = make_updater({}, self.tmp).status_now()
        self.assertIn("sin configurar", reply.message)

    def test_status_lists_state(self):
        reply = make_updater({"url": MANIFEST_URL}, self.tmp).status_now()
        self.assertIn(MANIFEST_URL, reply.message)
        self.assertIn("pendiente de aplicar: no", reply.message)

    def test_command_routing(self):
        up = make_updater({}, self.tmp)
        self.assertEqual(up.command("busca actualizaciones").thread_step,
                         "check")
        self.assertEqual(up.command("actualiza ahora").thread_step,
                         "install")
        self.assertEqual(up.command("Actualiza   Ahora").thread_step,
                         "install")
        self.assertEqual(up.command("  INSTALA la actualizacion "),
                         up.command("instala la actualizacion"))
        self.assertFalse(up.command("abre chrome").handled)
        status = up.command("estado de actualizaciones")
        self.assertTrue(status.handled)
        self.assertTrue(status.message.startswith("Actualizaciones:"))
        self.assertFalse(status.thread_needed)

    def test_periodic_interval_keeps_min(self):
        up = make_updater({"check_seconds": 5}, self.tmp)
        self.assertEqual(up.interval_seconds(), 300)
        up2 = make_updater({"check_seconds": "bad"}, self.tmp)
        self.assertEqual(up2.interval_seconds(), 21600)


class ApplyTests(BaseTempTests):
    def test_no_marker_is_silent(self):
        self.assertIsNone(updater_mod.apply_pending_update(self.tmp))

    def test_dev_root_refuses(self):
        (self.tmp / ".git").mkdir()
        (self.tmp / updater_mod.MARKER_NAME).write_text(
            json.dumps({"version": "9.9.9"}))
        notice = updater_mod.apply_pending_update(self.tmp)
        self.assertIn("repo dev", notice)
        self.assertTrue((self.tmp / updater_mod.MARKER_NAME).exists())

    def test_corrupt_marker_cleared(self):
        (self.tmp / updater_mod.MARKER_NAME).write_text("{oops")
        notice = updater_mod.apply_pending_update(self.tmp)
        self.assertIn("corrupto", notice)
        self.assertFalse((self.tmp / updater_mod.MARKER_NAME).exists())

    def test_staging_without_aura_discarded(self):
        (self.tmp / updater_mod.MARKER_NAME).write_text(
            json.dumps({"version": "9.9.9"}))
        notice = updater_mod.apply_pending_update(self.tmp)
        self.assertIn("incompleto", notice)
        self.assertFalse((self.tmp / updater_mod.MARKER_NAME).exists())

    def test_full_swap(self):
        (self.tmp / "aura").mkdir()
        (self.tmp / "aura" / "version.py").write_text('VERSION = "0.1.0"\n')
        (self.tmp / "scripts").mkdir()
        (self.tmp / "scripts" / "old.ps1").write_text("old")
        (self.tmp / "requirements.txt").write_text("old-req\n")
        staging = self.tmp / updater_mod.STAGING_NAME
        (staging / "aura").mkdir(parents=True)
        (staging / "aura" / "version.py").write_text('VERSION = "9.9.9"\n')
        (staging / "scripts").mkdir()
        (staging / "scripts" / "new.ps1").write_text("new")
        (staging / "requirements.txt").write_text("new-req\n")
        (self.tmp / updater_mod.MARKER_NAME).write_text(
            json.dumps({"version": "9.9.9"}))

        notice = updater_mod.apply_pending_update(self.tmp)

        self.assertIn("9.9.9", notice)
        self.assertIn("(3 piezas)", notice)
        self.assertEqual(
            (self.tmp / "aura" / "version.py").read_text(),
            'VERSION = "9.9.9"\n')
        self.assertEqual(
            (self.tmp / "requirements.txt").read_text(), "new-req\n")
        self.assertEqual((self.tmp / "scripts" / "new.ps1").read_text(),
                         "new")
        self.assertFalse((self.tmp / updater_mod.MARKER_NAME).exists())
        self.assertFalse((self.tmp / updater_mod.STAGING_NAME).exists())
        self.assertFalse((self.tmp / updater_mod.BACKUP_NAME).exists())


if __name__ == "__main__":
    unittest.main()
