"""API/session tests with local fake speech and explicitly controlled network jobs."""

from base64 import b64encode
from queue import Queue
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from host.main import Host
from host.models import HostError
from test_host import FakeModels


class TestApiJobs(unittest.TestCase):
    def setUp(self):
        self.models = FakeModels()
        self.remote = Mock(side_effect=lambda provider, text, *args, done: provider + " " + text)
        self.events = Queue()
        self.host = Host(self.models, self.events.put, self.remote)
        self.addCleanup(self.host.close)
        self.epoch = 0

    def send(self, kind, **data):
        self.host.receive(dict(type=kind, sessionId="player", epoch=self.epoch, **data))

    def event(self, kind):
        item = self.events.get(timeout=3)
        self.assertEqual((item["type"], item["epoch"]), (kind, self.epoch))
        return item

    def start(self, provider="A", mode="text", source="en", terms="", **options):
        self.epoch += 1
        self.send("open", mode=mode, provider=provider, sourceLang=source, targetLang="zh-Hans",
                  domain="general", terms=terms, **options)
        self.event("ready")

    def line(self, text="Hello", job=1):
        self.send("translate", jobId=job, text=text, startMs=job * 1000, endMs=job * 1000 + 800)

    def audio(self, position, level):
        pcm = level.to_bytes(2, "little") * 8000 + bytes(6400 * 2)
        self.send("audio", startSample=position, pcm=b64encode(pcm).decode())

    def test_speech_continues_but_coverage_waits_for_earlier_translation(self):
        second, release = Event(), Event()
        self.addCleanup(release.set)
        self.models.transcribe = Mock(side_effect=[
            ([SimpleNamespace(text="First")], "en"), ([SimpleNamespace(text="Second")], "en")
        ])

        def translate(provider, text, *args, done):
            if text == "First":
                release.wait(3)
            return text + "!"

        completed = self.host.completed

        def observe(session, key, job):
            completed(session, key, job)
            if key[1] == "Second":
                second.set()

        self.host.completed = observe
        self.remote.side_effect = translate
        self.start(mode="live", waitForCaptions=True)
        self.audio(0, 1)
        self.audio(14400, 2)
        self.send("flush")
        self.assertTrue(second.wait(2))
        self.assertTrue(self.events.empty())
        self.assertEqual(self.models.prepared, [(True, False)])
        release.set()
        for word, start in [("First!", 0), ("Second!", 900)]:
            cue = self.event("cue")
            self.assertEqual((cue["translation"], cue["startMs"], cue["endMs"]), (word, start, start + 650))
            self.assertEqual(self.event("coverage")["throughMs"], start + 500)
        self.event("flushed")

    def test_same_text_is_shared_only_for_matching_profile_and_glossary(self):
        self.start()
        self.line(job=1)
        self.line(job=2)
        for i in (1, 2):
            cue = self.event("cue")
            self.assertEqual((cue["jobId"], cue["translation"]), (i, "A Hello"))
        for provider, terms in [("A", ""), ("B", ""), ("B", "Hello=您好")]:
            self.start(provider, terms=terms)
            self.line()
            self.assertEqual(self.event("cue")["translation"], provider + " Hello")
        self.assertEqual([(c.args[0], c.args[-1]) for c in self.remote.call_args_list],
                         [("A", ""), ("B", ""), ("B", "Hello=您好")])
        self.assertFalse(self.models.translated)
        self.assertEqual(self.models.prepared, [(False, False)] * 4)

    def test_original_and_detected_target_bypass_translation(self):
        self.start(source="auto")
        self.line("你好")
        self.assertEqual(self.event("cue")["translation"], "你好")
        self.start(mode="live", originalOnly=True)
        self.audio(0, 1)
        self.assertEqual(self.event("cue")["translation"], "But wait.")
        self.remote.assert_not_called()
        self.assertFalse(self.models.translated)
        self.assertEqual(self.models.prepared, [(False, False), (True, False)])

    def test_seek_cancels_old_request_and_discards_its_late_reply(self):
        entered, cancelled = Event(), Event()

        def translate(provider, *args, done):
            if provider == "A":
                entered.set()
                if done.wait(3):
                    cancelled.set()
                return "old"
            return "new"

        self.remote.side_effect = translate
        self.start()
        self.line()
        self.assertTrue(entered.wait(2))
        self.start("B")
        self.assertTrue(cancelled.wait(2))
        self.line()
        self.assertEqual(self.event("cue")["translation"], "new")

    def test_error_stops_pending_speech_without_retry_or_fallback(self):
        self.remote.side_effect = HostError("HTTP 429")
        self.start(mode="live", waitForCaptions=True)
        self.audio(0, 1)
        self.send("flush")
        self.assertEqual(self.event("error")["message"], "HTTP 429")
        self.audio(14400, 2)
        self.start("B")
        self.remote.assert_called_once()
        self.assertFalse(self.models.translated)
