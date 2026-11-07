import io
import unittest
from types import SimpleNamespace

from PIL import Image

from aura import screen


def jpeg_of(color, size=(320, 200)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=90)
    return buf.getvalue()


class DataUrlTests(unittest.TestCase):
    def test_to_data_url_format(self):
        url = screen.to_data_url(jpeg_of((10, 20, 30)))
        self.assertTrue(url.startswith("data:image/jpeg;base64,"))
        import base64
        raw = base64.b64decode(url.split(",", 1)[1])
        self.assertEqual(raw, jpeg_of((10, 20, 30)))


class DiffTests(unittest.TestCase):
    def test_identical_not_significant(self):
        shot = jpeg_of((120, 120, 120))
        self.assertFalse(screen.diff_significant(shot, shot))

    def test_big_change_is_significant(self):
        a = jpeg_of((250, 250, 250))
        b = jpeg_of((5, 5, 5))
        self.assertTrue(screen.diff_significant(a, b))

    def test_small_noise_stays_quiet(self):
        # jpeg recompress minor noise should not trip the watcher
        a = jpeg_of((128, 128, 128))
        buf = io.BytesIO()
        img = Image.new("RGB", (320, 200), (130, 132, 133))
        img.save(buf, format="JPEG", quality=60)
        self.assertFalse(screen.diff_significant(a, buf.getvalue()))


class WatcherTests(unittest.TestCase):
    def _run_watcher(self, shots, seconds=0.1):
        events = {"starts": [], "changes": [], "errors": []}
        state = {"i": 0}
        captures = list(shots) + [shots[-1]] * 10

        def fake_capture():
            shot = captures[min(state["i"], len(captures) - 1)]
            state["i"] += 1
            return shot

        calls = {"n": 0}

        def on_change(shot):
            events["changes"].append(shot)
            if len(events["changes"]) >= 1:
                watcher.stop()      # corta el loop en cuanto reporta

        watcher = screen.ScreenWatcher(
            seconds, on_start=lambda s: events["starts"].append(s),
            on_change=on_change,
            on_error=lambda m: events["errors"].append(m))
        orig = screen.capture
        screen.capture = fake_capture
        try:
            watcher.start()
            calls["n"] += 1
            watcher._thread.join(timeout=5)
        finally:
            screen.capture = orig
        return events

    def test_watcher_reports_initial_and_real_change(self):
        quiet = jpeg_of((100, 100, 100))
        changed = jpeg_of((250, 250, 250))
        events = self._run_watcher([quiet, changed])
        self.assertEqual(events["errors"], [])
        self.assertEqual(len(events["starts"]), 1)
        self.assertEqual(events["changes"], [changed])

    def test_watcher_capture_error_is_honest(self):
        events = {"starts": [], "changes": [], "errors": []}
        watcher = screen.ScreenWatcher(
            0.1, on_start=lambda s: events["starts"].append(s),
            on_change=lambda s: events["changes"].append(s),
            on_error=lambda m: events["errors"].append(m))

        def broken():
            raise screen.ScreenUnavailable("sesion bloqueada")

        orig = screen.capture
        screen.capture = broken
        try:
            watcher.start()
            watcher._thread.join(timeout=5)
        finally:
            screen.capture = orig
        self.assertEqual(events["starts"], [])
        self.assertEqual(len(events["errors"]), 1)
        self.assertIn("sesion bloqueada", events["errors"][0])

    def test_context_watcher_captures_only_on_relevant_change(self):
        shots = [jpeg_of((100, 100, 100)), jpeg_of((250, 250, 250))]
        capture_count = []
        snapshots = iter((
            SimpleNamespace(relevant_key=("code.exe", "one.py")),
            SimpleNamespace(relevant_key=("code.exe", "one.py")),
            SimpleNamespace(relevant_key=("code.exe", "two.py")),
        ))
        events = {"starts": [], "changes": [], "errors": []}
        watcher = screen.ScreenWatcher(
            0.1,
            on_start=lambda shot: events["starts"].append(shot),
            on_change=lambda shot: (
                events["changes"].append(shot), watcher.stop()),
            on_error=events["errors"].append,
            snapshot_fn=lambda: next(snapshots),
            context_guard=lambda _: True,
        )

        def fake_capture():
            index = len(capture_count)
            capture_count.append(index)
            return shots[min(index, len(shots) - 1)]

        orig_capture = screen.capture
        screen.capture = fake_capture
        try:
            watcher._stop.wait = lambda _timeout: False
            watcher.start()
            watcher._thread.join(timeout=5)
        finally:
            screen.capture = orig_capture

        self.assertEqual(len(capture_count), 2)
        self.assertEqual(len(events["starts"]), 1)
        self.assertEqual(len(events["changes"]), 1)
        self.assertEqual(events["errors"], [])

    def test_context_watcher_does_not_capture_private_context(self):
        private_context = SimpleNamespace(relevant_key=("bank.exe", "private"))
        captures = []
        watcher = screen.ScreenWatcher(
            0.1,
            on_start=lambda _: self.fail("private window was captured"),
            on_change=lambda _: self.fail("private window was captured"),
            on_error=lambda message: self.fail(message),
            snapshot_fn=lambda: private_context,
            context_guard=lambda _: False,
        )
        watcher._stop.wait = lambda _timeout: (watcher.stop() or True)
        orig_capture = screen.capture
        screen.capture = lambda: captures.append(True)
        try:
            watcher.start()
            watcher._thread.join(timeout=5)
        finally:
            screen.capture = orig_capture
        self.assertEqual(captures, [])


if __name__ == "__main__":
    unittest.main()
