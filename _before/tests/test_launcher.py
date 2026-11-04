import pathlib
import tempfile
import unittest
from unittest import mock

from aura import launcher_defaults
from aura.launcher import AppEntry, LauncherError, LauncherModule

YARD_PATH = "C:/YardApps/fakeassistant.exe"


class _FakePopen:
    """Record how the launcher tried to start things."""

    calls = []

    def __init__(self, cmd, *, shell=False, **kw):
        self.calls.append({"cmd": cmd, "shell": shell})
        raise FileNotFoundError(2, "not found", cmd[0])


def make_launcher(entries):
    return LauncherModule(entries, audit=lambda e, d: None)


class ResolutionTests(unittest.TestCase):
    def setUp(self):
        entries = [
            {"id": "vscode", "name": "Visual Studio Code",
             "aliases": ["vscode", "vs code", "code"], "type": "exe",
             "target": "C:/Apps/vscode.exe", "args": []},
            {"id": "notepad", "name": "Bloc de notas",
             "aliases": ["notepad", "bloc de notas"], "type": "exe",
             "target": "C:/Windows/System32/notepad.exe", "args": []},
            {"id": "broken", "name": "App rota", "aliases": [], "type": "exe",
             "target": "", "args": []},
        ]
        self.la = make_launcher(entries)

    def test_alias_resolution_with_accents(self):
        self.assertEqual(self.la.resolve("nòtepad").name, "Bloc de notas")
        self.assertEqual(self.la.resolve("visual studió code").name, "Visual Studio Code")
        self.assertIsNone(self.la.resolve("qué=hack"))

    def test_unavailable_entry_reports_honestly(self):
        entry = self.la.resolve("app rota")
        self.assertFalse(entry.available)

    def test_rejects_non_allowlisted_target(self):
        with self.assertRaises(LauncherError):
            _ = self.la.launch("cmd")
        with self.assertRaises(LauncherError):
            _ = self.la.launch("C:/Windows/System32/cmd.exe")

    def test_help_lists_known_names(self):
        self.assertIn("Visual Studio Code", self.la.known_names())


class LaunchBehaviourTests(unittest.TestCase):
    def _launcher(self):
        return make_launcher([
            {"id": "okapp", "name": "Ok App", "aliases": ["okapp"],
             "type": "exe", "target": "C:/ok/okapp.exe", "args": ["--flag"]},
        ])

    def test_popen_without_shell_and_args_passed(self):
        recorded = {}

        class Proc:
            def __init__(self):
                self.returncode = None  # still running

            def poll(self):
                return None

        def fake_popen(cmd, **kw):
            recorded["cmd"] = cmd
            recorded["kw"] = kw
            return Proc()

        result = self._launcher().launch(
            "okapp", popen=fake_popen, sleep=lambda _s: None)
        self.assertTrue(result["ok"])
        self.assertEqual(recorded["cmd"], ["C:/ok/okapp.exe", "--flag"])
        self.assertFalse(recorded["kw"]["shell"])

    def test_instant_exit_zero_counts_as_started(self):
        class Proc:
            returncode = 0

            def poll(self):
                return 0

        result = self._launcher().launch(
            "okapp", popen=lambda *_a, **_k: Proc(), sleep=lambda _s: None)
        self.assertTrue(result["ok"])

    def test_instant_exit_nonzero_counts_as_failure(self):
        class Proc:
            returncode = 1

            def poll(self):
                return 1

        result = self._launcher().launch(
            "okapp", popen=lambda *_a, **_k: Proc(), sleep=lambda _s: None)
        self.assertFalse(result["ok"])

    def test_missing_binary_honest_error(self):
        def missing_popen(*_a, **_k):
            raise FileNotFoundError(2, "no", "x")

        with self.assertRaises(LauncherError):
            self._launcher().launch("okapp", popen=missing_popen,
                                    sleep=lambda _s: None)

    def test_permission_error_reports_admin_required(self):
        def denied_popen(*_a, **_k):
            raise PermissionError()

        with self.assertRaises(LauncherError) as ctx:
            self._launcher().launch("okapp", popen=denied_popen,
                                    sleep=lambda _s: None)
        self.assertIn("administrador", str(ctx.exception))


class ExtraArgTests(unittest.TestCase):
    """Argumento dinamico (URL/URI) enviado por el LLM al launcher."""

    def _launcher(self):
        return make_launcher([
            {"id": "spotify", "name": "Spotify", "aliases": ["spotify"],
             "type": "exe", "target": "C:/Apps/Spotify.exe", "args": []},
            {"id": "enlace", "name": "Enlace", "aliases": ["enlace"],
             "type": "open", "target": "https://ejemplo.com", "args": []},
        ])

    def test_extra_arg_appended_as_single_token(self):
        recorded = {}

        class Proc:
            returncode = None

            def poll(self):
                return None

        def fake_popen(cmd, **kw):
            recorded["cmd"] = cmd
            return Proc()

        result = self._launcher().launch(
            "spotify", extra_arg="https://open.spotify.com/playlist/x",
            popen=fake_popen, sleep=lambda _s: None)
        self.assertTrue(result["ok"])
        self.assertEqual(recorded["cmd"],
                         ["C:/Apps/Spotify.exe",
                          "https://open.spotify.com/playlist/x"])

    def test_extra_arg_spotify_uri_allowed(self):
        recorded = {}

        class Proc:
            returncode = None

            def poll(self):
                return None

        def fake_popen(cmd, **kw):
            recorded["cmd"] = cmd
            return Proc()

        self._launcher().launch(
            "spotify", extra_arg="spotify:playlist:37i9dQZF1DXcBWIG",
            popen=fake_popen, sleep=lambda _s: None)
        self.assertEqual(recorded["cmd"][1], "spotify:playlist:37i9dQZF1DXcBWIG")

    def test_extra_arg_rejects_switches_and_noise(self):
        for bad in ("--exec", "/c calc", '"quoted & evil', "normal texto",
                    "ftp://host/x", "javascript:alert(1)", "cmd /k dir"):
            with self.assertRaises(LauncherError, msg=bad):
                self._launcher().launch("spotify", extra_arg=bad,
                                        popen=lambda *_a, **_k: None,
                                        sleep=lambda _s: None)

    def test_extra_arg_rejects_control_chars(self):
        with self.assertRaises(LauncherError):
            self._launcher().launch(
                "spotify", extra_arg="https://x.com/embed\t EXIT",
                popen=lambda *_a, **_k: None, sleep=lambda _s: None)

    def test_open_entry_rejects_extra_arg(self):
        with self.assertRaises(LauncherError) as ctx:
            self._launcher().launch(
                "enlace", extra_arg="https://otro.com",
                startfile=lambda _t: None, sleep=lambda _s: None)
        self.assertIn("ENLACE", str(ctx.exception))


class FullModeTests(unittest.TestCase):
    """Modo completo (con permiso del usuario): rutas y apps instaladas."""

    def setUp(self):
        self.audits = []
        self.la = LauncherModule(
            [], audit=lambda e, d: self.audits.append((e, d)))
        self.started = []

    def _startfile(self, target):
        self.started.append(target)

    def test_launch_path_opens_and_audits(self):
        result = self.la.launch_path("C:/Documents/nota.txt",
                                     startfile=self._startfile)
        self.assertTrue(result["ok"])
        self.assertEqual(self.started, ["C:/Documents/nota.txt"])
        self.assertEqual(self.audits, [("app_launch_full",
                                        "target=C:/Documents/nota.txt")])

    def test_launch_path_missing_route_is_honest(self):
        def missing(_t):
            raise FileNotFoundError(2, "no", "x")

        with self.assertRaises(LauncherError) as ctx:
            self.la.launch_path("C:/no/existe.txt", startfile=missing)
        self.assertIn("no existe", str(ctx.exception))
        self.assertEqual(self.audits, [])

    def test_launch_path_permission_is_honest(self):
        def denied(_t):
            raise PermissionError()

        with self.assertRaises(LauncherError) as ctx:
            self.la.launch_path("C:/sistema", startfile=denied)
        self.assertIn("administrador", str(ctx.exception))

    def test_find_installed_app_scans_start_menu(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = pathlib.Path(tmp_name)
            user_menu = (tmp / "user" / "Microsoft" / "Windows" /
                         "Start Menu" / "Programs" / "Spotify")
            user_menu.mkdir(parents=True)
            (user_menu / "Spotify.lnk").write_bytes(b"fake-lnk")
            common_menu = (tmp / "common" / "Microsoft" / "Windows" /
                           "Start Menu" / "Programs")
            common_menu.mkdir(parents=True)
            (common_menu / "Regedit.lnk").write_bytes(b"fake-lnk")
            la = make_launcher([])
            with mock.patch.dict("os.environ", {
                    "APPDATA": str(tmp / "user"),
                    "PROGRAMDATA": str(tmp / "common")}):
                found = la.find_installed_app("spotify")
                self.assertTrue(found.lower().endswith("spotify.lnk"))
                self.assertEqual(la.find_installed_app("regedit"),
                                 str(common_menu / "Regedit.lnk"))
                self.assertIsNone(la.find_installed_app("inventada"))
            # cache activa: la segunda busqueda en otra env no re-escanea
            with mock.patch.dict("os.environ",
                                 {"APPDATA": "", "PROGRAMDATA": ""}):
                self.assertTrue(la.find_installed_app("spotify"))


class BraveDiscoveryTests(unittest.TestCase):
    def test_brave_is_discovered_at_supported_windows_install_paths(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = pathlib.Path(tmp_name)
            brave_exe = (root / "Program Files" / "BraveSoftware" /
                         "Brave-Browser" / "Application" / "brave.exe")
            brave_exe.parent.mkdir(parents=True)
            brave_exe.touch()
            with mock.patch.dict("os.environ", {
                    "LOCALAPPDATA": str(root / "Local"),
                    "ProgramFiles": str(root / "Program Files"),
                    "ProgramFiles(x86)": str(root / "Program Files (x86)"),
                    "SystemRoot": str(root / "Windows")}):
                brave = next(app for app in launcher_defaults.discover()
                             if app["id"] == "brave")
            self.assertTrue(brave["available"])
            self.assertEqual(brave["target"], str(brave_exe))
            self.assertIn("navegador brave", brave["aliases"])

    def test_brave_migration_preserves_custom_allowlist_and_is_one_time(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            root = pathlib.Path(tmp_name)
            brave_exe = (root / "Local" / "BraveSoftware" / "Brave-Browser" /
                         "Application" / "brave.exe")
            brave_exe.parent.mkdir(parents=True)
            brave_exe.touch()
            custom = {"id": "custom", "name": "Mi app",
                      "aliases": ["mi app"], "target": "C:/custom.exe"}
            with mock.patch.dict("os.environ", {
                    "LOCALAPPDATA": str(root / "Local"),
                    "ProgramFiles": str(root / "Program Files"),
                    "ProgramFiles(x86)": str(root / "Program Files (x86)"),
                    "SystemRoot": str(root / "Windows")}):
                migrated, done = launcher_defaults.migrate_brave_allowlist(
                    [custom], False)
                unchanged, still_done = \
                    launcher_defaults.migrate_brave_allowlist([], done)
            self.assertTrue(done)
            self.assertTrue(still_done)
            self.assertEqual(migrated[0], custom)
            self.assertEqual([entry["id"] for entry in migrated],
                             ["custom", "brave"])
            self.assertEqual(unchanged, [])

    def test_find_installed_app_matches_partial_names(self):
        with tempfile.TemporaryDirectory() as tmp_name:
            tmp = pathlib.Path(tmp_name)
            menu = (tmp / "Microsoft" / "Windows" / "Start Menu" /
                    "Programs" / "Visual Studio Code")
            menu.mkdir(parents=True)
            (menu / "Visual Studio Code.lnk").write_bytes(b"fake-lnk")
            la = make_launcher([])
            with mock.patch.dict("os.environ", {
                    "APPDATA": str(tmp), "PROGRAMDATA": str(tmp)}):
                self.assertIsNotNone(la.find_installed_app("code"))


if __name__ == "__main__":
    unittest.main()
