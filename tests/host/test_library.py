"""Actual failure and recovery paths of the Windows model center, without downloads."""

from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

from windows.desktop import library
from windows.desktop.library import CHUNK, DownloadError, Library, Paused


def fixture(filename, data):
    return dict(file=filename, sha256=sha256(data).hexdigest(), size=len(data),
                url="https://huggingface.co/example/" + filename)


class LibraryTests(unittest.TestCase):
    def setUp(self):
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.lib = Library(self.root / "配置")
        self.data = b"owned model" * 50000
        self.asset = fixture("sample.gguf", self.data)
        self.stop = Event()
        self.progress = []
        patches = patch.dict(library.MODELS["hy"], files=[self.asset])
        patches.start()
        self.addCleanup(patches.stop)

    def acquire(self, path=None):
        self.lib.acquire("hy", self.stop, self.progress.append, imported=path)

    def status(self):
        return next(i for i in self.lib.snapshot()["models"] if i["id"] == "hy")

    def test_interrupted_stream_resumes_after_reopening_and_switching_folder(self):
        with patch.object(library, "source", return_value=BytesIO(self.data[:CHUNK])) as source:
            with self.assertRaisesRegex(DownloadError, "未传完"):
                self.acquire()
            source.assert_called_once_with(self.asset, 0)
        self.assertEqual(self.status()["done"], CHUNK)
        self.assertEqual(self.lib.available(), [])
        self.lib.configure(folder=str(self.root / "新位置"))
        self.lib = Library(self.lib.state)
        with patch.object(library, "source", return_value=BytesIO(self.data[CHUNK:])) as source:
            self.acquire()
            source.assert_called_once_with(self.asset, CHUNK)
        self.assertEqual(self.status()["state"], "ready")
        self.assertEqual(self.lib.directory("hy").parent, self.lib.state / "Models")
        self.assertEqual(self.progress[-1]["stage"], "verify")

    def test_pause_and_delete_keep_import_and_unrelated_files(self):
        original = self.root / "自己的模型.gguf"
        original.write_bytes(self.data)
        self.lib.configure(folder=str(self.root / "模型库"))
        self.stop.set()
        with self.assertRaises(Paused):
            self.acquire(original)
        self.assertEqual(self.status()["state"], "paused")
        self.stop.clear()
        with patch.object(library, "source", side_effect=AssertionError("unwanted download")):
            self.acquire(original)
        copy = self.lib.directory("hy")
        note = copy / "说明.txt"
        note.write_text("保留", encoding="utf8")
        self.lib.remove("hy")
        self.assertFalse((copy / self.asset["file"]).exists())
        self.assertTrue(note.exists())
        self.assertEqual(original.read_bytes(), self.data)
        self.assertEqual(self.lib.available(), [])

    def test_bad_hash_does_not_activate_an_import(self):
        original = self.root / "damaged.gguf"
        original.write_bytes(self.data[:-1] + b"!")
        with self.assertRaisesRegex(DownloadError, "校验未通过"):
            self.acquire(original)
        self.assertEqual(self.status()["state"], "paused")
        self.assertIsNone(self.lib.directory("hy"))
        self.lib.remove("hy")
        self.assertEqual(self.status()["state"], "empty")

    def test_wrong_range_is_rejected_without_appending(self):
        response = BytesIO(self.data)
        response.status = 200  # Some mirrors ignore Range.
        with patch.object(library, "build_opener") as builder:
            builder.return_value.open.return_value = response
            with self.assertRaisesRegex(DownloadError, "续传位置"):
                library.source(self.asset, CHUNK)
            self.assertTrue(response.closed)
            builder.return_value.open.assert_called_once()

    def test_speech_import_fetches_only_missing_vad_and_rechecks_saved_files(self):
        speech = self.root / "听写"
        speech.mkdir()
        weights = fixture("model.bin", self.data)
        detector = fixture("silero_vad_v6.onnx", b"vad")
        (speech / "model.bin").write_bytes(self.data)
        with patch.dict(library.MODELS["small"], files=[weights]), patch.object(library, "VAD", detector):
            with patch.object(library, "source", return_value=BytesIO(b"v")) as source:
                with self.assertRaisesRegex(DownloadError, "未传完"):
                    self.lib.acquire("small", self.stop, self.progress.append, imported=speech)
                source.assert_called_once_with(detector, 0)
            self.assertEqual(self.lib.available(), [])
            saved = Path(library.read_json(self.lib.record("small"))["path"])
            (saved / "model.bin").write_bytes(self.data[::-1])
            with self.assertRaisesRegex(DownloadError, "校验未通过"):
                self.lib.acquire("small", self.stop, self.progress.append)
            self.assertEqual(self.lib.available(), [])
