"""Live sentence translation over the real PCM queue and native session protocol."""
from base64 import b64encode
from queue import Queue
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from host.main import Host
from host.sentences import Sentences
from test_host import FakeModels


class TestLiveSentences(unittest.TestCase):
    def setUp(self):
        self.models = FakeModels()
        self.events = Queue()
        self.remote = Mock(return_value="去年夏天空调坏了。")
        self.host = Host(self.models, self.events.put, self.remote)
        self.addCleanup(self.host.close)
        self.epoch = 0

    def send(self, kind, **data):
        self.host.receive(dict(type=kind, sessionId="lesson", epoch=self.epoch, **data))

    def event(self, kind):
        event = self.events.get(timeout=3)
        self.assertEqual((event["type"], event["epoch"]), (kind, self.epoch), event)
        return event

    def start(self, *parts, language="ja", target="zh-Hans", sentences=True, **options):
        self.epoch += 1
        self.position = 0
        texts = iter(parts)

        def recognize(audio, source, **hints):
            text = next(texts)
            word = SimpleNamespace(word=text, start=0, end=2.7)
            return [SimpleNamespace(text=text, words=[word])], language

        self.models.transcribe = recognize
        self.send("open", mode="live", audioSource="live", sourceLang="auto", targetLang=target,
                  domain="general", terms="", waitForCaptions=True, sentenceTranslation=sentences, **options)
        self.event("ready")

    def audio(self, voice_ms, quiet_ms=0):
        # Distinct levels give consecutive windows distinct recognition cache keys.
        level = self.position // 16 + self.epoch
        pcm = level.to_bytes(2, "little") * (voice_ms * 16) + bytes(quiet_ms * 32)
        self.send("audio", startSample=self.position, pcm=b64encode(pcm).decode())
        self.position += len(pcm) // 2

    def test_three_parts_one_japanese_request_original_times_and_coverage(self):
        parts = ["実はさ、", "去年の夏にエアコンがね", "壊れたの。"]
        self.start(*parts)
        for duration in (3200, 2700):
            self.audio(duration)
            self.assertEqual(self.event("coverage")["throughMs"], 0)
            self.assertFalse(self.models.translated)
        self.audio(300, 500)
        cue = self.event("cue")
        self.assertEqual(self.models.translated, [("".join(parts), "ja", "zh-Hans", "general", "")])
        self.assertEqual((cue["startMs"], cue["endMs"]), (0, 6350))
        self.assertEqual([p["text"] for p in cue["parts"]], parts)
        self.assertEqual([(p["startMs"], p["endMs"]) for p in cue["parts"]],
                         [(0, 2700), (2700, 5400), (5400, 6350)])
        self.assertGreaterEqual(self.event("coverage")["throughMs"], 6200)

    def test_short_reply_new_sentence_and_natural_pause(self):
        # Source times correspond to the three pieces in Japanese conversation 08.
        parts = [(5582, 7562, "実はさ、", True), (7626, 10336, "去年の夏にエアコンがね", False),
                 (10840, 11726, "壊れたの", False), (12200, 14200, "それで", True),
                 (14300, 14700, "うん", False), (14900, 16100, "本当に？", True),
                 (16300, 17900, "はいはい", False), (18200, 19300, "でも、", True),
                 (21000, 22200, "次の話。", False)]
        sentences = Sentences()
        result = []
        for i, (start, end, text, cut) in enumerate(parts):
            result.extend(sentences.add(dict(jobId=i, startMs=start, endMs=end, text=text), "ja", cut))
        self.assertEqual([c["text"] for c in result],
                         ["実はさ、去年の夏にエアコンがね壊れたの", "それで", "うん", "本当に？", "はいはい", "でも、", "次の話。"])

    def test_counter_continues_but_reactions_get_their_own_translation(self):
        # Dialogue 08 includes a short pause between "five years" and the ordinal suffix.
        phrases = [(36602, 39184, "引っ越した時につけたから5年", False), (39648, 40534, "目だったのね", False),
                   (51584, 53674, "そうなんかピチャピチャみたい", True), (53706, 56234, "怖い怖い怖い怖い", True),
                   (56266, 58674, "水の音なってるけど", True), (58674, 61414, "調べたらそういうこともあるみたい", True),
                   (61662, 63392, "そう", True)]
        sentences = Sentences()
        result = [cue["text"] for i, (start, end, text, cut) in enumerate(phrases)
                  for cue in sentences.add(dict(jobId=i, startMs=start, endMs=end, text=text), "ja", cut)]
        self.assertEqual(result, ["引っ越した時につけたから5年目だったのね", "そうなんかピチャピチャみたい",
                                  "怖い怖い怖い怖い", "水の音なってるけど調べたらそういうこともあるみたい", "そう"])

    def test_long_unpunctuated_speech_releases_before_wait_and_flushes_remainder(self):
        self.start("We did not", "say that", "the plan was", "ready", language="en")
        for duration in (3200, 2700, 2700):
            self.audio(duration)
            self.assertEqual(self.event("coverage")["throughMs"], 0)
        self.audio(900)
        self.assertEqual(self.event("cue")["text"], "We did not say that the plan was")
        self.assertEqual(self.event("coverage")["throughMs"], 8100)
        self.send("flush")
        self.assertEqual(self.event("cue")["text"], "ready")
        self.event("flushed")

    def test_silence_commits_an_unfinished_phrase_without_waiting_for_more_words(self):
        self.start("次は、")
        self.audio(900, 450)
        self.assertEqual(self.event("coverage")["throughMs"], 0)
        self.audio(0, 1200)
        self.assertEqual(self.event("cue")["text"], "次は、")
        self.assertGreaterEqual(self.event("coverage")["throughMs"], 1050)

    def test_slow_speech_can_pause_mid_sentence_and_still_keep_original_times(self):
        # A 1.5 s pause in the recording leaves 1.35 s between the padded captions.
        self.start("去年の夏にエアコンがね", "壊れたの。", delayMs=12000)
        self.audio(1600, 1500)
        self.assertEqual(self.event("cue")["text"], "去年の夏にエアコンがね")
        self.event("coverage")
        self.audio(1200, 500)
        self.assertEqual(self.event("cue")["text"], "壊れたの。")
        self.event("coverage")

        self.start("去年の夏にエアコンがね", "壊れたの。", delayMs=20000)
        self.audio(1600, 1500)
        self.assertEqual(self.event("coverage")["throughMs"], 0)
        self.audio(1200, 500)
        cue = self.event("cue")
        self.assertEqual(cue["text"], "去年の夏にエアコンがね壊れたの。")
        self.assertEqual([(p["startMs"], p["endMs"]) for p in cue["parts"]], [(0, 1750), (3100, 4450)])
        self.assertGreaterEqual(self.event("coverage")["throughMs"], 4300)

    def test_slow_dialogue_keeps_stretched_reply_separate(self):
        # In dialogue 08 at 0.65x, the second speaker interjects at 96.23s.
        phrases = [(92190, 94870, "そういうこともあるみたいな"), (94870, 95884, "入れてて"),
                   (96230, 97820, "おー")]
        sentences = Sentences(20000)
        result = [cue["text"] for i, (start, end, text) in enumerate(phrases)
                  for cue in sentences.add(dict(jobId=i, startMs=start, endMs=end, text=text), "ja", True)]
        self.assertEqual(result, ["そういうこともあるみたいな入れてて", "おー"])

    def test_slow_dialogue_distinguishes_an_answer_from_a_negative_ending(self):
        # The first two turns come from dialogue 01. The recognizer omitted the punctuation.
        phrases = [(8006, 10492, "共通の趣味とかないの家族で", False), (11744, 12886, "ないかも", False),
                   (72834, 75192, "みたいになっちゃってるで最近は", False),
                   (76160, 78990, "そうだねなんか自分の両親も", True), (78990, 81540, "最近多いかな", False),
                   (82000, 84400, "今日は行け", True), (84400, 85100, "ないかも", False)]
        sentences = Sentences(20000)
        result = [cue["text"] for i, (start, end, text, cut) in enumerate(phrases)
                  for cue in sentences.add(dict(jobId=i, startMs=start, endMs=end, text=text), "ja", cut)]
        self.assertEqual(result, ["共通の趣味とかないの家族で", "ないかも", "みたいになっちゃってるで最近は",
                                  "そうだねなんか自分の両親も最近多いかな", "今日は行けないかも"])

    def test_long_buffer_does_not_force_a_cut_at_the_old_deadline(self):
        self.start("This summer", "our whole family", "will go", "back to", "our little", "house by the",
                   "sea.", language="en", delayMs=20000)
        for duration in (3200, 2700, 2700, 2700, 2700, 2700):
            self.audio(duration)
            self.assertEqual(self.event("coverage")["throughMs"], 0)
        self.audio(800)  # 17.5 seconds of audio, leaving 2.5 seconds to translate.
        self.assertEqual(self.event("cue")["text"], "This summer our whole family will go back to our little house by the")
        self.assertEqual(self.event("coverage")["throughMs"], 16200)
        self.send("flush")
        self.assertEqual(self.event("cue")["text"], "sea.")
        self.event("flushed")

    def test_shorter_buffer_releases_before_wait_for_captions_reaches_pending_speech(self):
        self.start("去年の夏に", "エアコンが壊れた。", delayMs=8000)
        self.audio(3200)
        self.assertEqual(self.event("coverage")["throughMs"], 0)
        self.audio(2300)
        self.assertEqual(self.event("cue")["text"], "去年の夏に")
        self.assertEqual(self.event("coverage")["throughMs"], 2700)

    def test_reply_can_start_the_next_sentence_and_keep_its_own_continuation(self):
        self.start("お盆の正しい過ごし方だ", "そうだよね、お盆って言ったらやっぱり", "実家に帰るよね")
        self.audio(3200)
        self.event("coverage")
        self.audio(1100, 450)
        self.assertEqual(self.event("cue")["text"], "お盆の正しい過ごし方だ")
        self.event("coverage")
        self.audio(1600, 450)
        self.assertEqual(self.event("cue")["text"], "そうだよね、お盆って言ったらやっぱり実家に帰るよね")

    def test_conditional_across_a_natural_pause(self):
        for lang, target, first, last, joined in (
            ("en", "zh-Hans", "If the train is late", "call me.", "If the train is late call me."),
            ("zh", "en", "如果没赶上车", "就打电话给我。", "如果没赶上车就打电话给我。"),
        ):
            self.start(first, last, language=lang, target=target)
            self.audio(1800, 450)
            self.event("coverage")
            self.audio(1200, 450)
            self.assertEqual(self.event("cue")["text"], joined)
            self.event("coverage")

    def test_number_before_the_unit_survives_a_short_pause(self):
        self.start("あと", "3", "分で着きます。")
        self.audio(3200)
        self.event("coverage")
        self.audio(100, 420)
        self.event("coverage")
        self.audio(1000, 420)
        cue = self.event("cue")
        self.assertEqual(cue["text"], "あと3分で着きます。")
        self.assertEqual([p["text"] for p in cue["parts"]], ["あと", "3", "分で着きます。"])

    def test_seek_discards_unfinished_thought_and_quick_mode_uses_individual_cut(self):
        self.start("この話は")
        self.audio(3200)
        self.event("coverage")
        self.start("次の話です。")
        self.audio(600, 450)
        self.assertEqual(self.event("cue")["text"], "次の話です。")
        self.event("coverage")
        self.start("去年の夏に", sentences=False)
        self.audio(3200)
        self.assertNotIn("parts", self.event("cue"))
        self.assertEqual(self.event("coverage")["throughMs"], 2700)
        self.assertEqual([args[0] for args in self.models.translated], ["次の話です。", "去年の夏に"])

    def test_target_language_and_original_only_do_not_wait_or_translate(self):
        for settings in (dict(target="ja"), dict(originalOnly=True)):
            self.start("実はさ、", **settings)
            self.audio(3200)
            self.assertEqual(self.event("cue")["translation"], "実はさ、")
            self.assertEqual(self.event("coverage")["throughMs"], 2700)
        self.assertFalse(self.models.translated)

    def test_api_receives_one_joined_request_then_coverage_and_flush(self):
        entered, release = Event(), Event()
        self.addCleanup(release.set)

        def serve(*args, done):
            entered.set()
            release.wait(3)
            return "去年夏天空调坏了。"

        self.remote.side_effect = serve
        self.start("去年の夏に", "エアコンが壊れた。", provider="test")
        self.audio(3200)
        self.event("coverage")
        self.audio(600, 500)
        self.send("flush")
        self.assertTrue(entered.wait(2))
        self.assertTrue(self.events.empty())
        release.set()
        cue = self.event("cue")
        self.assertEqual(len(cue["parts"]), 2)
        self.assertEqual(cue["translation"], "去年夏天空调坏了。")
        self.event("coverage")
        self.event("flushed")
        self.assertEqual(self.remote.call_count, 1)
        self.assertEqual(self.remote.call_args.args[:3], ("test", "去年の夏にエアコンが壊れた。", "ja"))
        self.assertFalse(self.models.translated)
