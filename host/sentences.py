"""Group live recognition cuts for translation without retiming the source captions."""

import re


DEFAULT_BUFFER_MS = 12000
TRANSLATE_MS = 2500
DEFAULT_PAUSE_MS = 700
CLOSERS = "\"'”’」』）)]"
STOPS = (".", "?", "!", "。", "！", "？")
EN_LINK = re.compile(r"\b(a|an|the|and|or|but|if|because|that|which|to|of|with|in|for|from|my|your|our|their|"
                     r"is|was|are|were|will|would|should|could)$", re.I)
EN_CLAUSE = re.compile(r"^(?:if|when|while|although|unless|because|even though)\b[^,;]*$", re.I)
JA_REPLY = re.compile(r"(?:うー?ん|はい|いいえ|え[ぇーぉ]?|おー?|いや|あ[ーっ]?|そう|そうか|そうね|そうだよ?ね|そうですね|"
                      r"そうなの|そうなんだ|なるほど|わかった|分かった|了解|ごめん|ありがとう(?:ございます|ございました)?)+")
JA_TURN = ("うん", "そうだよね", "そうだね", "そうですね", "そうなんだ、", "なるほど、", "はい、", "いいえ、")
JA_REPEAT = re.compile(r"(.{2,5})\1{2,}")
JA_COUNTER = re.compile(r"[0-9一二三四五六七八九十百千]+(?:年|月|日|回|人|時間)$")
JA_FINAL = ("です", "ます", "でした", "ました", "ません", "ください", "だよ", "ですよ", "たよ",
            "いね", "よね", "だね", "たのね", "たのよ")


def is_reply(text, source, gap_ms):
    # A standalone backchannel can start immediately after a forced cut.
    words = text.strip().rstrip(CLOSERS).rstrip("。！？!?.、,，")
    if source == "ja":
        words = words.replace("、", "")
        # With no pause, these can finish the prior phrase, as in 行け + ないかも.
        if words in ("ないかも", "すごい"):
            return gap_ms >= DEFAULT_PAUSE_MS
        return bool(JA_REPLY.fullmatch(words) or JA_REPEAT.fullmatch(words))
    if source == "zh":
        return words in ("嗯", "嗯嗯", "对", "是的", "好的", "好吧", "明白了")
    return words.casefold() in ("yes", "yeah", "no", "nope", "okay", "ok", "uh-huh", "thanks", "thank you")


def continues(text, source, cut):
    tail = text.rstrip(CLOSERS)
    if tail.endswith(STOPS):
        return False
    if tail.endswith((",", "，", "、", ":", "：", "—")):
        return True
    # A time cut alone says nothing about whether the sentence is complete.
    # Across a natural pause, join only when the wording suggests a continuation.
    if source == "ja":
        if tail.endswith(JA_FINAL):
            return False
        return cut or tail[-1:].isdigit() or bool(JA_COUNTER.search(tail)) or tail.endswith((
            "が", "がね", "は", "を", "に", "と", "で", "て", "けど", "から", "ので", "のに",
            "たら", "なら", "って", "ながら", "みたいな", "という", "とか", "なんか", "こんな", "そんな", "どんな",
            "この", "その", "あの", "どの", "そういう", "こういう", "やっぱり", "けれど", "からさ", "ってさ",
            "けどさ", "てもさ", "はね", "をね", "にね"))
    if source == "zh":
        clause = tail.startswith(("如果", "虽然", "因为", "除非", "即使")) and "，" not in tail
        return cut or clause or tail.endswith(("的", "把", "被", "如果", "因为", "所以", "虽然", "但是", "为了", "然后"))
    return cut or bool(EN_LINK.search(tail) or EN_CLAUSE.match(tail))


def join_text(pieces, source):
    if source != "en":
        return "".join(pieces)
    return re.sub(r" (?=[,.;:!?]|['’](?:s|d|ll|ve|re|m)\b|n['’]t\b)", "", " ".join(pieces))


class Sentences:
    def __init__(self, delay_ms=DEFAULT_BUFFER_MS):
        self.parts = []
        # Finish collecting cuts before the delayed player reaches the first word.
        self.listen_ms = delay_ms - TRANSLATE_MS
        # Each extra second allows 100 ms more silence in an unfinished thought.
        self.join_pause_ms = DEFAULT_PAUSE_MS + max(0, delay_ms - DEFAULT_BUFFER_MS) // 10

    def take(self):
        parts, self.parts = self.parts, []
        if len(parts) == 1:
            return parts[0]
        return dict(jobId=parts[0]["jobId"], startMs=parts[0]["startMs"], endMs=parts[-1]["endMs"],
                    text=join_text([p["text"] for p in parts], self.source), parts=parts)

    def add(self, part, source, cut):
        gap_ms = part["startMs"] - self.parts[-1]["endMs"] if self.parts else 0
        reply = is_reply(part["text"], source, gap_ms)
        # A speaker can answer and start a new thought within one recognition cut.
        new_turn = reply or (source == "ja" and part["text"].startswith(JA_TURN))
        if self.parts and (new_turn or gap_ms >= self.join_pause_ms):
            yield self.take()
        self.source = source
        self.parts.append(part)
        if reply or not continues(part["text"], source, cut):
            yield self.take()

    def advance(self, heard, through, final):
        # Use captured audio time, not elapsed wall time. Pausing must not split a thought.
        if self.parts and (final or heard - self.parts[0]["startMs"] >= self.listen_ms
                           or through - self.parts[-1]["endMs"] >= self.join_pause_ms):
            yield self.take()

    def coverage(self, through):
        # Untranslated words are not confirmed silence, even after ASR has consumed their PCM.
        return min(through, self.parts[0]["startMs"]) if self.parts else through
