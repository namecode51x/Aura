import asyncio
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from aura import mediasess


class MediaSessionTests(unittest.TestCase):
    def test_app_import_does_not_load_winrt_until_media_is_requested(self):
        project_root = Path(__file__).resolve().parents[1]
        result = subprocess.run(
            [
                sys.executable, "-c",
                "import sys; import aura.app; "
                "print(any(name == 'winsdk' or name.startswith('winsdk.') "
                "for name in sys.modules))",
            ],
            cwd=project_root,
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )

        self.assertEqual(result.stdout.strip(), "False")

    def test_timed_out_current_snapshot_keeps_one_winrt_request_alive(self):
        async def test_snapshot():
            started = asyncio.Event()
            release = asyncio.Event()
            cancelled = False

            async def request_manager():
                nonlocal cancelled
                started.set()
                try:
                    await release.wait()
                except asyncio.CancelledError:
                    cancelled = True
                    raise
                return manager

            session = SimpleNamespace(
                source_app_user_model_id="Spotify.exe",
                try_get_media_properties_async=AsyncMock(return_value=SimpleNamespace(
                    title="Tema de prueba",
                    artist="Artista",
                )),
                get_playback_info=lambda: SimpleNamespace(
                    playback_status=SimpleNamespace(name="PLAYING")),
                get_timeline_properties=lambda: None,
            )
            manager = SimpleNamespace(
                get_sessions=lambda: [session],
                get_current_session=lambda: session,
            )
            manager_type = SimpleNamespace(request_async=request_manager)

            with patch.object(mediasess, "_Manager", manager_type):
                self.assertIsNone(await mediasess.snapshot_current_async(timeout=0.01))
                await started.wait()
                read_after_timeout = asyncio.create_task(
                    mediasess.snapshot_current_async(timeout=0.5))
                release.set()
                result = await read_after_timeout

            self.assertEqual(result["title"], "Tema de prueba")
            self.assertFalse(cancelled)

        asyncio.run(test_snapshot())

    def test_sync_snapshot_timeout_does_not_cancel_winrt_request(self):
        release = threading.Event()
        completed = threading.Event()
        cancelled = threading.Event()

        async def request_manager():
            try:
                await asyncio.to_thread(release.wait)
            except asyncio.CancelledError:
                cancelled.set()
                raise
            finally:
                completed.set()
            return SimpleNamespace(
                get_sessions=lambda: [],
                get_current_session=lambda: None,
            )

        manager_type = SimpleNamespace(request_async=request_manager)
        try:
            with patch.object(mediasess, "_Manager", manager_type):
                self.assertIsNone(mediasess.snapshot(timeout=0.02))
                release.set()
                self.assertTrue(completed.wait(1))
                self.assertIsNone(mediasess.snapshot(timeout=0.5))
            self.assertFalse(cancelled.is_set())
        finally:
            release.set()

    def test_snapshot_current_reports_generic_windows_session(self):
        session = SimpleNamespace(
            source_app_user_model_id="Microsoft.MicrosoftEdge.Stable!App",
            try_get_media_properties_async=AsyncMock(return_value=SimpleNamespace(
                title="Video de YouTube",
                artist="Canal de prueba",
            )),
            get_playback_info=lambda: SimpleNamespace(
                playback_status=SimpleNamespace(name="PLAYING")),
            get_timeline_properties=lambda: SimpleNamespace(
                position=timedelta(seconds=30),
                end_time=timedelta(seconds=90)),
        )
        manager = SimpleNamespace(
            get_sessions=lambda: [session],
            get_current_session=lambda: session,
        )
        manager_type = SimpleNamespace(request_async=AsyncMock(return_value=manager))

        with patch.object(mediasess, "_Manager", manager_type):
            result = asyncio.run(mediasess.snapshot_current_async())

        self.assertEqual(result, {
            "title": "Video de YouTube",
            "artist": "Canal de prueba",
            "appName": "Microsoft Edge",
            "sourceAppUserModelId": "Microsoft.MicrosoftEdge.Stable!App",
            "playing": True,
            "positionSeconds": 30.0,
            "durationSeconds": 90.0,
        })

    def test_control_current_sends_native_skip_command(self):
        skip_next = AsyncMock(return_value=True)
        session = SimpleNamespace(
            source_app_user_model_id="Spotify.exe",
            get_playback_info=lambda: SimpleNamespace(
                playback_status=SimpleNamespace(name="PLAYING")),
            try_skip_next_async=skip_next,
        )
        manager = SimpleNamespace(
            get_sessions=lambda: [session],
            get_current_session=lambda: session,
        )
        manager_type = SimpleNamespace(request_async=AsyncMock(return_value=manager))

        with patch.object(mediasess, "_Manager", manager_type):
            result = asyncio.run(mediasess.control_current_async("next"))

        self.assertTrue(result)
        skip_next.assert_awaited_once()

    def test_control_current_rejects_unknown_action(self):
        with patch.object(mediasess, "_Manager", object()):
            result = asyncio.run(mediasess.control_current_async("delete"))
        self.assertFalse(result)

    def test_app_name_and_timeline_are_bounded(self):
        self.assertEqual(mediasess._app_name("chrome.exe"), "Google Chrome")
        self.assertEqual(mediasess._seconds(None), None)
        self.assertEqual(mediasess._seconds(timedelta(seconds=12)), 12.0)


if __name__ == "__main__":
    unittest.main()
