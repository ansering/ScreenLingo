"""Fast protocol tests. No GPU, model process, registry or Chrome session required."""

from base64 import b64encode
import io
from queue import Queue
from threading import Event
from types import SimpleNamespace
import unittest

import numpy as np

from host.main import Host, messages, write
from host.models import Models, prompt
from host.speech import CPU_HOTWORDS


class FakeModels:
    def __init__(self):
        self.prepared = []
        self.translated = []
        self.speech_calls = []
        self.speech_models = []
        self.vulkan = False

    def prepare(self, live, translate, status, *, kotoba=False, parakeet=False, hy_mt=False):
        self.hy_mt = hy_mt
        if live:
            self.speech_models.append("parakeet" if parakeet else "kotoba" if kotoba else "small")
        self.prepared.append((live, translate))

    def translate(self, text, source, target, domain, terms):
        self.translated.append((text, source, target, domain, terms))
        return f"{target} {text}"

    def detect(self, audio):
        # Isolate the timeline logic from Silero in these tests.
        speech = np.flatnonzero(audio > 0)
        if not len(speech):
            return []
        return [dict(start=int(speech[0]), end=int(speech[-1]+1))]

    def transcribe(self, audio, source, **hints):
        self.speech_calls.append((source, hints))
        if len(audio) > 48000:
            words = [SimpleNamespace(start=i * .5, end=i * .5 + .45, word=w)
                     for i, w in enumerate((" It", " will", " work", " now.", " But", " wait"))]
            return [SimpleNamespace(text=" It will work now. But wait", words=words)], "en"
        return [SimpleNamespace(text=" But wait.")], "en" if source == "auto" else source

    def close(self):
        pass


class TestHost(unittest.TestCase):
    def setUp(self):
        self.models = FakeModels()
        self.events = Queue()
        self.host = Host(self.models, self.events.put)
        self.addCleanup(self.host.close)

    def event(self, kind):
        msg = self.events.get(timeout=3)
        self.assertEqual(msg["type"], kind)
        return msg

    def send(self, kind, epoch=1, **data):
        self.host.receive(dict(type=kind, sessionId="player", epoch=epoch, **data))

    def start(self, epoch=1, mode="text", target="zh-Hans", source="en", domain="cpu", **options):
        self.send("open", epoch, mode=mode, sourceLang=source, targetLang=target, domain=domain,
                  terms="", **options)
        self.assertEqual(self.event("ready")["epoch"], epoch)

    def audio(self, pos, speech, epoch=1):
        self.send("audio", epoch, startSample=pos, pcm=b64encode(speech.astype("<i2")).decode())

    def supply_cut(self, *words, samples=51_200):
        """Provide word timing for the first pass and a real short word afterwards."""
        def transcribe(audio, source, **hints):
            self.models.speech_calls.append((source, hints))
            if len(audio) == samples:
                timed = [SimpleNamespace(start=a, end=b, word=text) for a, b, text in words]
                return [SimpleNamespace(words=timed)], "en"
            return [SimpleNamespace(text="Wait!")], "en"

        self.models.transcribe = transcribe

    def test_quick_warmup_is_per_host_only(self):
        self.start()
        self.assertFalse(self.models.vulkan)
        self.send("open", epoch=2, mode="live", sourceLang="en", targetLang="zh-Hans",
                  domain="general", terms="", fastStart=True)
        self.event("ready")
        self.assertTrue(self.models.vulkan)
        self.send("stop", epoch=2)
        self.start(epoch=3)
        self.assertTrue(self.models.vulkan)
        self.assertFalse(Models().vulkan)

    def test_windows_native_framing_unicode_and_adjacent_messages(self):
        pipe = io.BytesIO()
        data = [{"text": "音画同步\r\nテスト🙂"}, {"text": "line two"}]
        for item in data:
            write(pipe, item)
        size = int.from_bytes(pipe.getvalue()[:4], "little")
        self.assertIn("テスト".encode(), pipe.getvalue()[4:4+size])
        pipe.seek(0)
        self.assertEqual(list(messages(pipe)), data)

    def test_text_preserves_job_and_reuses_translation_until_stop(self):
        self.start(source="auto")
        for job in ("a", "b"):
            self.send("translate", jobId=job, text="お早う", startMs=999, endMs=2210)
            msg = self.event("cue")
            self.assertEqual((msg["jobId"], msg["startMs"], msg["endMs"]), (job, 999, 2210))
        self.assertEqual(self.models.translated, [("お早う", "ja", "zh-Hans", "cpu", "")])
        self.assertEqual(self.models.prepared, [(False, True)])
        self.send("stop")
        self.start(epoch=2, source="auto")
        self.send("translate", 2, jobId="a", text="お早う", startMs=999, endMs=2210)
        self.event("cue")
        self.assertEqual(len(self.models.translated), 2)

    def test_seek_cancels_inflight_and_queued_jobs(self):
        entered = Event()
        release = Event()
        original = self.models.translate

        def blocked(*args):
            entered.set()
            release.wait(timeout=3)
            return original(*args)

        self.models.translate = blocked
        self.start()
        for text in ("in progress", "queued"):
            self.send("translate", jobId=text, text=text, startMs=0, endMs=1000)
        self.assertTrue(entered.wait(timeout=3))
        self.send("open", 2, mode="text", sourceLang="en", targetLang="ja", domain="cpu", terms="")
        self.send("stop", 1)
        release.set()
        self.assertEqual(self.event("ready")["epoch"], 2)
        self.send("translate", 2, jobId="new", text="new", startMs=4400, endMs=5200)
        self.assertEqual(self.event("cue")["translation"], "ja new")
        self.assertEqual([r[0] for r in self.models.translated], ["in progress", "new"])

    def test_flush_and_retranslate_keep_absolute_position(self):
        samples = np.r_[np.zeros(3200), np.ones(16000)]
        for epoch, target in enumerate(("zh-Hans", "ja"), 1):
            self.start(epoch, "live", target)
            for i in range(0, len(samples), 2048):
                self.audio(160000 + i, samples[i:i+2048], epoch)
            self.send("flush", epoch)
            msg = self.event("cue")
            self.assertEqual((msg["startMs"], msg["endMs"]), (10200, 11200))
            self.assertEqual(msg["translation"], f"{target} But wait.")
            self.event("flushed")
        self.assertEqual(len(self.models.speech_calls), 1)

    def test_mp4_has_time_to_finish_a_four_second_sentence(self):
        # The ordinary delayed path must start a partial translation at 3.2 s.
        # An MP4 has enough future audio for this entire sentence in one call.
        self.start(mode="live", audioSource="mp4", waitForCaptions=True)
        self.audio(0, np.ones(51_200))
        self.assertEqual(self.event("coverage")["throughMs"], 0)
        self.assertFalse(self.models.speech_calls)
        self.audio(51_200, np.r_[np.ones(12_800), np.zeros(6_400)])
        cue = self.event("cue")
        self.assertEqual(cue["text"], "It will work now. But wait")
        self.assertEqual(cue["startMs"], 0)
        self.assertEqual(len(self.models.speech_calls), 1)
        self.assertGreaterEqual(self.event("coverage")["throughMs"], 4000)

    def test_wait_confirms_silence_stops_at_pending_onset_and_flushes_the_tail(self):
        self.start(mode="live", waitForCaptions=True)
        self.audio(0, np.zeros(16000))
        self.assertEqual(self.event("coverage")["throughMs"], 400)
        self.audio(16000, np.r_[np.zeros(3200), np.ones(4800)])
        self.assertEqual(self.event("coverage")["throughMs"], 1000)

        # Silero revised a pending onset by as much as 72 ms in the 180 s fixture.
        detect = self.models.detect

        def revised(audio):
            spans = detect(audio)
            if spans:
                spans[0]["start"] -= 72 * 16
            return spans

        self.models.detect = revised
        self.audio(24000, np.ones(1600))
        self.assertEqual(self.event("coverage")["throughMs"], 1000)
        self.send("flush")
        cue = self.event("cue")
        self.assertEqual((cue["startMs"], cue["endMs"]), (1128, 1600))
        self.event("flushed")

    def test_wait_never_reports_queued_audio_while_translation_is_blocked(self):
        entered = Event()
        release = Event()

        def blocked(*args):
            entered.set()
            release.wait(timeout=3)
            return "译文"

        self.models.translate = blocked
        self.start(mode="live", waitForCaptions=True)
        self.audio(0, np.r_[np.zeros(4800), np.ones(11200)])
        self.assertEqual(self.event("coverage")["throughMs"], 100)
        self.audio(16000, np.zeros(6400))
        self.assertTrue(entered.wait(timeout=3))
        self.audio(22400, np.zeros(12800))
        self.assertTrue(self.events.empty())
        release.set()
        self.assertEqual(self.event("cue")["translation"], "译文")
        self.assertEqual(self.event("coverage")["throughMs"], 1000)
        self.assertEqual(self.event("coverage")["throughMs"], 1600)

    def test_wait_seek_resets_coverage_and_rejects_prior_audio(self):
        self.start(mode="live", waitForCaptions=True)
        self.audio(0, np.ones(51200))
        self.assertEqual(self.event("cue")["endMs"], 1950)
        self.assertEqual(self.event("coverage")["throughMs"], 1950)
        self.start(epoch=2, mode="live", waitForCaptions=True)
        self.audio(51200, np.zeros(16000), epoch=1)
        self.audio(0, np.zeros(2048), epoch=2)
        self.assertEqual(self.event("coverage"), dict(type="coverage", throughMs=0,
                                                      sessionId="player", epoch=2))
        self.send("flush", epoch=2)
        self.event("flushed")

    def test_domain_switch_separates_hinted_transcript_from_plain_cache(self):
        settings = (("en", "general"), ("en", "cpu"), ("en", "general"), ("ja", "cpu"))
        for epoch, (source, domain) in enumerate(settings, 1):
            self.start(epoch, "live", source=source, domain=domain)
            self.audio(0, np.ones(16000), epoch)
            self.send("flush", epoch)
            self.event("cue")
            self.event("flushed")
        self.assertEqual(self.models.speech_calls, [
            ("en", {}), ("en", {"hotwords": CPU_HOTWORDS}), ("ja", {"repetition_penalty": 1.2}),
        ])

    def test_japanese_switch_reuses_only_matching_recognitions(self):
        for epoch, (source, kotoba) in enumerate((("mp4", False), ("live", False),
                                                  ("live", True), ("live", False)), 1):
            self.start(epoch, "live", source="ja", audioSource=source, kotoba=kotoba)
            self.audio(0, np.ones(16000), epoch)
            self.send("flush", epoch)
            self.event("cue")
            self.event("flushed")
        self.assertEqual(self.models.speech_models, ["small", "small", "kotoba", "small"])
        self.assertEqual(self.models.speech_calls, [
            ("ja", {}), ("ja", {"repetition_penalty": 1.2}), ("ja", {}),
        ])

    def test_parakeet_has_its_own_recognition_and_translation_cache_across_seeks(self):
        for epoch, model in enumerate(("kotoba", "parakeet", "parakeet", "kotoba"), 1):
            self.start(epoch, "live", source="ja", audioSource="live", **{model: True})
            self.assertEqual(self.models.hy_mt, model == "parakeet")
            self.audio(0, np.ones(16000), epoch)
            self.send("flush", epoch)
            self.event("cue")
            self.event("flushed")
        self.assertEqual(len(self.models.speech_calls), 3)
        self.assertEqual(len(self.models.translated), 3)

    def test_parakeet_only_pairs_hy_with_local_live_japanese_to_chinese(self):
        for epoch, (target, options, local) in enumerate((
            ("zh-Hans", {"originalOnly": True}, False),
            ("zh-Hans", {"provider": "example"}, False),
            ("en", {}, True),
        ), 1):
            self.start(epoch, "live", source="ja", target=target, audioSource="live", parakeet=True, **options)
            self.assertEqual(self.models.speech_models[-1], "parakeet")
            self.assertEqual(self.models.prepared[-1], (True, local))
            self.assertFalse(self.models.hy_mt)

    def test_soft_speech_keeps_quiet_words_and_voiced_replies_but_skips_uncertain_noise(self):
        # Distinct 128 ms packets stand in for the three recordings. The two
        # confidence signals are independent of pitch in this protocol test.
        evidence = iter([("はい", .96, .08), ("ごめん", .51, .13), ("うん", .27, .91)])

        def transcribe(audio, source, **hints):
            text, word, voice = next(evidence)
            self.models.speech_probabilities = lambda pcm: np.full(len(pcm) // 512, voice)
            return [SimpleNamespace(text=text, words=[SimpleNamespace(word=text, probability=word)])], source

        self.models.transcribe = transcribe
        self.start(mode="live", source="ja", audioSource="live", kotoba=True, softSpeech=True,
                   waitForCaptions=True)
        for index, expected in enumerate(["はい", None, "うん"]):
            packet = (80 + index) * np.sin(np.arange(2048) * .48)
            start = index * 12288
            self.audio(start, packet)
            self.assertLessEqual(self.event("coverage")["throughMs"], start // 16)
            self.audio(start + 2048, np.zeros(10240))
            if expected:
                cue = self.event("cue")
                self.assertEqual(cue["text"], expected)
                self.assertLess(abs(cue["startMs"] - start // 16), 32)  # one analysis frame
            self.assertGreaterEqual(self.event("coverage")["throughMs"], (start + 2048) // 16)
        self.assertEqual([args[0] for args in self.models.translated], ["はい", "うん"])

    def test_switching_soft_speech_does_not_reuse_an_ordinary_transcript(self):
        calls = []

        def transcribe(audio, source, **hints):
            calls.append(audio)
            return [SimpleNamespace(text="ごめん", words=[SimpleNamespace(word="ごめん", probability=.35)])], source

        self.models.transcribe = transcribe
        self.models.speech_probabilities = lambda pcm: np.full(len(pcm) // 512, .12)
        packet = np.tile([35, 50, 65, 50], 1024)
        for epoch, enhanced in enumerate([False, True, False], 1):
            self.start(epoch, "live", source="ja", audioSource="live", kotoba=True,
                       originalOnly=True, softSpeech=enhanced)
            self.audio(0, packet, epoch)
            self.send("flush", epoch)
            if not enhanced:
                self.assertEqual(self.event("cue")["text"], "ごめん")
            self.event("flushed")
        self.assertEqual(len(calls), 2)
        np.testing.assert_array_equal(calls[0], calls[1])

    def test_soft_small_does_not_use_a_repeated_prediction_as_new_evidence(self):
        def transcribe(audio, source, **hints):
            self.models.speech_calls.append(hints)
            words = [SimpleNamespace(word="はぁ", probability=prob) for prob in [.15, .99, .99, .99]]
            return [SimpleNamespace(text="はぁ" * 4, words=words, no_speech_prob=.20)], source

        self.models.transcribe = transcribe
        self.models.speech_probabilities = lambda pcm: np.full(len(pcm) // 512, .12)
        self.start(mode="live", source="ja", audioSource="live", softSpeech=True)
        self.audio(0, np.tile([35, 50, 65, 50], 1024))
        self.send("flush")
        self.event("flushed")
        self.assertEqual(self.models.speech_calls, [{"repetition_penalty": 1.5}])
        self.assertEqual(self.models.translated, [])

    def test_soft_small_recognizes_a_quiet_word_but_not_fluent_text_over_wind(self):
        readings = iter([("ご視聴ありがとうございました", .72, .86), ("はい", .68, .32)])

        def transcribe(audio, source, **hints):
            text, score, no_speech = next(readings)
            word = SimpleNamespace(word=text, probability=score)
            return [SimpleNamespace(text=text, words=[word], no_speech_prob=no_speech)], source

        self.models.transcribe = transcribe
        self.models.speech_probabilities = lambda pcm: np.full(len(pcm) // 512, .08)
        self.start(mode="live", source="ja", audioSource="live", softSpeech=True)
        a = 80 * np.sin(np.arange(2048) * .48)
        self.audio(0, np.r_[a, np.zeros(10240), a])
        self.send("flush")
        self.assertEqual(self.event("cue")["text"], "はい")
        self.event("flushed")
        self.assertEqual([call[0] for call in self.models.translated], ["はい"])

    def test_soft_sentence_keeps_a_pause_and_real_repeated_words_in_the_same_utterance(self):
        calls = []

        def transcribe(audio, source, **hints):
            calls.append(len(audio))
            text = "はいはい、わかりました。"
            words = [SimpleNamespace(word=w, probability=.93) for w in ("はい", "はい", "わかりました。")]
            return [SimpleNamespace(text=text, words=words)], source

        self.models.transcribe = transcribe
        self.start(mode="live", source="ja", audioSource="live", kotoba=True, softSpeech=True,
                   sentenceTranslation=True, delayMs=12000, waitForCaptions=True)
        voice = 80 * np.sin(np.arange(2048) * .48)
        packets = [voice] * 8 + [np.zeros(2048)] * 3 + [voice] * 20
        for i, part in enumerate(packets):
            self.audio(i * 2048, part)
            self.assertEqual(self.event("coverage")["throughMs"], 0)
        self.assertEqual(calls, [])
        self.send("flush")
        self.assertEqual(self.event("cue")["text"], "はいはい、わかりました。")
        self.event("flushed")
        self.assertEqual(calls, [len(packets) * 2048])

    def test_automatic_english_detection_precedes_course_hotwords(self):
        self.start(mode="live", source="auto")
        speech = np.r_[np.ones(16000), np.zeros(6400)]
        for start in (0, len(speech)):
            self.audio(start, speech)
            self.event("cue")
        self.assertEqual(self.models.speech_calls, [("auto", {}), ("en", {"hotwords": CPU_HOTWORDS})])

    def test_auto_japanese_uses_small_after_detection(self):
        def japanese(pcm, source, **hints):
            self.models.speech_calls.append((source, hints))
            return [SimpleNamespace(text="そうだね")], "ja"

        self.models.transcribe = japanese
        self.start(mode="live", source="auto", audioSource="live", originalOnly=True)
        speech = np.r_[np.ones(16000), np.zeros(6400)]
        for start in (0, len(speech)):
            self.audio(start, speech)
            self.event("cue")
        self.assertEqual(self.models.speech_models, ["small"])
        self.assertEqual(self.models.speech_calls, [("auto", {}), ("ja", {"repetition_penalty": 1.2})])

    def test_continuous_speech_commits_only_stable_prefix_and_keeps_tail(self):
        self.start(mode="live")
        for i in range(25):
            self.audio(i * 2048, np.ones(2048))
        prefix = self.event("cue")
        self.assertEqual((prefix["text"], prefix["endMs"]), ("It will work now.", 1950))
        self.audio(51200, np.zeros(6500))
        tail = self.event("cue")
        self.assertEqual((tail["text"], tail["startMs"]), ("But wait.", 1950))
        self.send("flush")
        self.event("flushed")

    def test_mp4_switches_after_the_previous_tail_and_pause(self):
        # After the transcript cut at 5 s there is still 160 ms of the old
        # word, a 320 ms pause, then the new word starts at 5.48 s.
        self.supply_cut((0, 5, "Go."), (5.48, 5.6, " Wait!"), samples=89_600)
        self.start(mode="live", audioSource="mp4")
        self.audio(16000, np.r_[np.ones(82_560), np.zeros(5120), np.ones(1920)])
        self.assertEqual(self.event("cue")["endMs"], 6000)
        self.audio(105600, np.zeros(6400))
        current = self.event("cue")
        self.assertEqual((current["text"], current["startMs"], current["endMs"]),
                         ("Wait!", 6480, 6750))

    def test_mp4_next_word_without_a_pause_stays_on_the_cut(self):
        self.supply_cut((0, 5, "Go."), (5, 5.6, " Wait!"), samples=89_600)
        self.start(mode="live", audioSource="mp4")
        self.audio(0, np.ones(89_600))
        self.assertEqual(self.event("cue")["endMs"], 5000)
        self.audio(89_600, np.zeros(6400))
        self.assertEqual(self.event("cue")["startMs"], 5000)

    def test_live_caption_follows_punctuation_tail_and_pause(self):
        # At 2.6 s the old word has 160 ms left, then 240 ms of silence.
        self.supply_cut((0, 2.6, "Go."), (3, 3.2, " Wait!"))
        self.start(mode="live")
        self.audio(0, np.r_[np.ones(44160), np.zeros(3840), np.ones(3200)])
        self.assertEqual(self.event("cue")["endMs"], 2600)
        self.audio(51200, np.zeros(6400))
        current = self.event("cue")
        self.assertEqual((current["text"], current["startMs"]), ("Wait!", 3000))

    def test_live_short_word_before_a_mid_phrase_pause_starts_on_the_cut(self):
        # A 140 ms word before a longer pause mid-phrase or a brief gap
        # after punctuation. Both occurred in the 30-minute recording.
        for epoch, (previous, gap) in enumerate((("Please", 220), ("Now,", 120)), 1):
            with self.subTest(previous=previous, gap=gap):
                self.supply_cut((0, 2.8, previous), (2.8, 2.94, " wait"))
                self.start(epoch, mode="live")
                self.audio(0, np.r_[np.ones(47040), np.zeros(gap*16), np.ones(4160-gap*16)], epoch)
                self.assertEqual(self.event("cue")["endMs"], 2800)
                self.audio(51200, np.r_[np.ones(1280), np.zeros(6400)], epoch)
                self.assertEqual(self.event("cue")["startMs"], 2800)

    def test_confirmed_residual_advances_coverage_without_phantom_cue(self):
        self.supply_cut((0, 2.82, "Done."))
        for epoch, target in enumerate(("zh-Hans", "ja"), 1):
            self.start(epoch, "live", target, source="auto", domain="general", waitForCaptions=True)
            self.audio(0, np.ones(51200), epoch)
            self.assertEqual(self.event("cue")["text"], "Done.")
            self.assertEqual(self.event("coverage")["throughMs"], 2820)
            self.audio(51200, np.zeros(6400), epoch)
            self.assertEqual(self.event("coverage")["throughMs"], 3200)
            self.send("flush", epoch)
            self.event("flushed")
        self.assertEqual(self.models.speech_calls, [("auto", {})])
        self.assertEqual([row[0] for row in self.models.translated], ["Done.", "Done."])

    def test_repeated_word_straddling_cut_is_kept_after_language_detection(self):
        self.supply_cut((0, 2.82, "Wait!"), (2.82, 3.18, " Wait!"))
        self.start(mode="live", source="auto")
        self.audio(0, np.ones(51200))
        self.assertEqual(self.event("cue")["text"], "Wait!")
        self.send("flush")
        second = self.event("cue")
        self.assertEqual((second["text"], second["startMs"]), ("Wait!", 2820))
        self.event("flushed")
        self.assertEqual([call[0] for call in self.models.speech_calls], ["auto", "en"])

    def test_new_speech_crossing_the_previously_analyzed_audio_is_kept(self):
        self.supply_cut((0, 2.82, "Done."))
        self.start(mode="live")
        self.audio(0, np.ones(51200))
        self.event("cue")
        self.audio(51200, np.r_[np.ones(3200), np.zeros(6400)])
        self.assertEqual(self.event("cue")["text"], "Wait!")

    def test_short_word_after_a_pause_is_separate_even_inside_the_first_window(self):
        self.supply_cut((0, 2.82, "Done."))
        self.start(mode="live")
        self.audio(0, np.r_[np.ones(45120), np.zeros(1280), np.ones(4800)])
        self.event("cue")
        self.send("flush")
        second = self.event("cue")
        self.assertEqual((second["text"], second["startMs"]), ("Wait!", 2900))
        self.event("flushed")

    def test_cpu_context_matches_the_single_line_lecture_prompt(self):
        text = "The load is still waiting for memory."
        result = prompt(text, "en", "zh-Hans", "cpu", "")
        self.assertIn(
            "\nThis is a lecture on CPU architecture. Follow this glossary for computer engineering: "
            "operation=操作, load=加载指令, stall=阻塞, forwarded=前递, registers=寄存器, "
            "pipeline=流水线, cycles=周期, queue=队列, clock=时钟.\nReturn only the translation",
            result,
        )
        self.assertTrue(result.endswith("\n\n\n" + text))

    def test_matched_user_terms_override_cpu_defaults_for_this_sentence(self):
        terms = "Pipeline = 指令流水线\nclock = 节拍\ncache = 高速缓存"
        result = prompt("Use the pipeline and cache.", "en", "zh-Hans", "cpu", terms)
        self.assertIn("pipeline=指令流水线", result)
        self.assertNotIn("pipeline=流水线", result)
        self.assertIn("clock=时钟, cache=高速缓存", result)
        self.assertIn("pipeline=流水线", prompt("pipeline", "en", "zh-Hans", "cpu", ""))

    def test_general_context_uses_only_matched_user_terms(self):
        result = prompt("Use the pipeline.", "en", "zh-Hans", "general", "Pipeline = 管道\nclock = 时钟")
        self.assertIn("\nFollow this glossary: pipeline=管道.\nReturn only the translation", result)
        self.assertNotIn("CPU", result)

    def test_errors_do_not_echo_subtitles(self):
        def fail(text, *_):
            raise ValueError(text)

        self.models.translate = fail
        self.start()
        self.send("translate", jobId="x", text="PRIVATE", startMs=0, endMs=999)
        self.assertNotIn("PRIVATE", self.event("error")["message"])
