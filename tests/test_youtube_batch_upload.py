"""Tests de la skill youtube_batch_upload (lote secuencial con hashtags)."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from aura.skill_registry import SkillContext
from aura.skills import youtube_batch_upload


def _context(cancel=False):
    import threading
    event = threading.Event()
    if cancel:
        event.set()
    return SkillContext(cancel_event=event)


class _FakeUpload:
    def __init__(self, results):
        self.results = list(results)
        self.calls = []

    def __call__(self, file_path, title, description, tags, visibility):
        self.calls.append((Path(file_path).name, title, description,
                           list(tags), visibility))
        item = self.results.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


class HashtagTests(unittest.TestCase):
    def test_normalizes_and_dedupes(self):
        tags = youtube_batch_upload._normalize_hashtags(
            ["#Gatos", "gatos!", "  ,", "123", "#Videos Cortos"])
        self.assertEqual(tags, ["#gatos", "#videoscortos"])

    def test_caps_at_fifteen(self):
        tags = youtube_batch_upload._normalize_hashtags(
            [f"tag{i}" for i in range(25)])
        self.assertEqual(len(tags), 15)


class TitleTests(unittest.TestCase):
    def test_title_from_filename(self):
        self.assertEqual(
            youtube_batch_upload._title_from_filename("mi_video-final.mp4"),
            "mi video final")
        self.assertEqual(youtube_batch_upload._title_from_filename(".mp4"),
                         "Video")


class BatchUploadTests(unittest.TestCase):
    def setUp(self):
        self._tmp = TemporaryDirectory()
        self.folder = Path(self._tmp.name)
        for name in ("b_video.mp4", "a_clip.MP4", "nota.txt", "c.mov",
                     "d.mkv"):
            (self.folder / name).write_bytes(b"x")

    def tearDown(self):
        self._tmp.cleanup()

    def test_uploads_in_order_one_behind_the_other(self):
        fake = _FakeUpload([{"id": f"vid{i}"} for i in range(3)])
        with patch.object(youtube_batch_upload, "_upload_video", fake), \
             patch.object(youtube_batch_upload, "_known_dirs",
                          return_value=[]):
            result = youtube_batch_upload.execute(
                {"folder": str(self.folder), "hashtags": ["#Gatos", "cosas"]},
                _context())
        self.assertTrue(result.success, result.summary)
        self.assertEqual([call[1] for call in fake.calls],
                         ["a clip", "b video", "c"])
        self.assertEqual(fake.calls[0][3], ["gatos", "cosas"])
        self.assertIn("#gatos #cosas", fake.calls[0][2])
        self.assertIn("vid0", result.evidence[0])
        self.assertIn("uno atrás del otro", result.summary)

    def test_stops_on_first_failure_and_reports_rest(self):
        fake = _FakeUpload([{"id": "ok1"}, ValueError("cuota excedida")])
        with patch.object(youtube_batch_upload, "_upload_video", fake), \
             patch.object(youtube_batch_upload, "_known_dirs",
                          return_value=[]):
            result = youtube_batch_upload.execute(
                {"folder": str(self.folder)}, _context())
        self.assertTrue(result.success)
        self.assertEqual(len(fake.calls), 2)
        self.assertIn("cuota excedida", result.summary)
        self.assertIn("Me detuve", result.summary)

    def test_first_failure_uploads_nothing_is_reported_as_error(self):
        fake = _FakeUpload([ValueError("sin OAuth")])
        with patch.object(youtube_batch_upload, "_upload_video", fake), \
             patch.object(youtube_batch_upload, "_known_dirs",
                          return_value=[]):
            result = youtube_batch_upload.execute(
                {"folder": str(self.folder)}, _context())
        self.assertFalse(result.success)
        self.assertIn("No subí ningún video", result.summary)

    def test_caps_uploads_and_reports_pending(self):
        fake = _FakeUpload([{"id": f"v{i}"} for i in range(10)])
        with patch.object(youtube_batch_upload, "_upload_video", fake), \
             patch.object(youtube_batch_upload, "_known_dirs",
                          return_value=[]):
            result = youtube_batch_upload.execute(
                {"folder": str(self.folder)}, _context())
        self.assertEqual(len(fake.calls), 3)
        self.assertIn("quedan 1 video(s)", result.evidence[-1])
        self.assertIn("siguiente grupo", result.summary)

    def test_cancel_between_uploads(self):
        calls = []
        context = _context()

        def upload_and_cancel(file_path, title, description, tags,
                              visibility):
            calls.append(title)
            context.cancel_event.set()
            return {"id": "v0"}

        with patch.object(youtube_batch_upload, "_upload_video",
                          upload_and_cancel), \
             patch.object(youtube_batch_upload, "_known_dirs",
                          return_value=[]):
            result = youtube_batch_upload.execute(
                {"folder": str(self.folder)}, context)
        self.assertTrue(result.success)
        self.assertEqual(len(calls), 1)
        self.assertIn("cancelado", result.summary)

    def test_folder_outside_known_dirs_is_rejected(self):
        home = Path.home()
        with patch.object(youtube_batch_upload, "_known_dirs",
                          return_value=[home / "Videos"]):
            result = youtube_batch_upload.execute(
                {"folder": str(self.folder)}, _context())
        self.assertFalse(result.success)
        self.assertIn("carpetas conocidas", result.summary)

    def test_empty_folder_reports_cleanly(self):
        empty = self.folder / "vacio"
        empty.mkdir()
        with patch.object(youtube_batch_upload, "_known_dirs",
                          return_value=[]):
            result = youtube_batch_upload.execute(
                {"folder": str(empty)}, _context())
        self.assertTrue(result.success)
        self.assertIn("No encontré videos", result.summary)

    def test_missing_folder_is_rejected(self):
        result = youtube_batch_upload.execute({"folder": ""}, _context())
        self.assertFalse(result.success)
        self.assertEqual(result.error, "invalid_folder")

    def test_invalid_visibility_falls_back_to_private(self):
        fake = _FakeUpload([{"id": "v0"}])
        with patch.object(youtube_batch_upload, "_upload_video", fake), \
             patch.object(youtube_batch_upload, "_known_dirs",
                          return_value=[]):
            youtube_batch_upload.execute(
                {"folder": str(self.folder), "visibility": "nose",
                 "max_uploads": 1},
                _context())
        self.assertEqual(fake.calls[0][4], "private")


if __name__ == "__main__":
    unittest.main()
