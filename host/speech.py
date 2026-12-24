"""One 16 kHz PCM timeline. Keep only the undecided tail in memory."""

import base64
from hashlib import blake2b

import numpy as np

from host.sentences import DEFAULT_BUFFER_MS, Sentences

RATE = 16_000
PAD = 2400              # 150 ms context on either side of a complete utterance
QUIET = 5760            # 360 ms to confirm an ending
MAX_PENDING = 51_200    # 3.2 s of speech in the live delay line
LONG_PENDING = 89_600   # 5.6 s with MP4 lookahead or the longer sentence buffer
VAD_FRAME = 512         # one Silero frame at 16 kHz
SOFT_PAUSE = 16 * VAD_FRAME  # 512 ms between groups of quiet syllables
PUNCTUATION = (".", "!", "?", ",", "。", "！", "？", "，")
CPU_HOTWORDS = ("processor, instruction, decoder, cache, register, registers, load, memory, pipeline, "
                "queue, clock, clock cycles, stall, operation, forwarding, buffer")


def soft_spans(audio):
    """Keep faint syllables together before asking Silero and Whisper about speech."""
    frames = np.pad(audio, (0, -len(audio) % VAD_FRAME)).reshape(-1, VAD_FRAME)
    # Pre-emphasis reduces low rumble. Only use this copy for locating sounds.
    power = np.mean(np.diff(frames, axis=1) ** 2, axis=1)
    # Within 27 dB of the local peak, above a -70 dBFS noise floor.
    active = np.flatnonzero(power > max(power.max() * .002, 1e-7))
    pauses = np.flatnonzero(np.diff(active) > SOFT_PAUSE // VAD_FRAME) + 1
    for group in np.split(active, pauses):
        if len(group) >= 3:  # 96 ms of activity, including short replies
            return [dict(start=int(group[0]) * VAD_FRAME,
                         end=min(len(audio), (int(group[-1]) + 1) * VAD_FRAME))]
    return []


def phrase(segments, cut, duration):
    """Return text, optional cut offset, and already-heard samples after that cut."""
    if cut:
        words = [w for segment in segments for w in segment.words]
        # Reserve at least 300 ms for words still being spoken. Prefer punctuation
        # or a short pause in the latter half of the stable words.
        candidates = [i for i, w in enumerate(words) if 0 < w.end <= duration - .3]
        if candidates:
            def rank(i):
                word = words[i]
                pause = i + 1 < len(words) and words[i+1].start - word.end >= .12
                boundary = pause or word.word.endswith(PUNCTUATION)
                return (word.end >= duration / 2 and boundary, i)

            i = max(candidates, key=rank)
            offset = round(words[i].end * RATE)
            residual = 0
            if words[i].word.endswith(PUNCTUATION):
                # A following word, including an intentional repeat, owns its audio.
                limit = min(duration, words[i+1].start) if i + 1 < len(words) else duration
                residual = max(0, round(limit * RATE) - offset)
            return "".join(w.word for w in words[:i+1]).strip(), offset, residual
    return "".join(s.text for s in segments).strip(), None, 0


def after_cut_pause(audio, gap, minimum_ms):
    """Locate the next onset when a word ending and a pause survive a hard cut."""
    frame = RATE // 50  # 20 ms
    size = min(len(audio), RATE) // frame
    blocks = audio[:size * frame].reshape(size, frame)
    power = np.mean(blocks * blocks, axis=1)
    # Measure pauses 20 dB below the local peak. Only look for pauses
    # beginning within the same 360 ms used to confirm speech ends.
    first_quiet = 0
    for i, level in enumerate(power >= power.max() * .01):
        if not level:
            continue
        if (i - first_quiet) * 20 >= minimum_ms:
            return i * frame
        first_quiet = i + 1
        if gap + first_quiet * frame >= QUIET:
            break
    return 0


class Stream:
    def __init__(self, models, cache, domain, *, mp4=False, kotoba=False, soft_speech=False,
                 sentence_target=None, delay_ms=DEFAULT_BUFFER_MS):
        self.mp4 = mp4
        self.kotoba = kotoba
        self.soft_speech = soft_speech
        self.cut_at = None
        self.sentence_target = sentence_target
        self.sentences = Sentences(delay_ms) if sentence_target else None
        self.max_pending = LONG_PENDING if mp4 else MAX_PENDING
        if soft_speech and self.sentences:
            self.max_pending = min(LONG_PENDING, self.sentences.listen_ms * RATE // 1000)
        self.quiet = SOFT_PAUSE if soft_speech else QUIET
        self.models = models
        self.cache = cache
        self.domain = domain
        self.buffer = np.empty(0, dtype=np.float32)
        self.origin = 0
        self.residual = 0
        self.through_ms = 0
        self.count = 0

    def append(self, start, encoded):
        pcm = np.frombuffer(base64.b64decode(encoded), dtype="<i2").astype(np.float32) / 32768
        self.origin = start - len(self.buffer)
        self.buffer = np.concatenate((self.buffer, pcm))

    def discard(self, n):
        self.origin += n
        self.buffer = self.buffer[n:]
        if n:
            self.residual = 0

    def speech_evidence(self, audio, segments):
        # A whisper can have little voicing but clear words. A short voiced reply
        # can do the opposite. Only omit a candidate when both signals are weak.
        # Count only the first prediction of each word as evidence, keeping
        # actual repetitions in the caption.
        confidence = {}
        for segment in segments:
            for word in segment.words:
                confidence.setdefault(word.word, word.probability)
        word_score = sum(confidence.values()) / len(confidence) if confidence else 0.0
        voice_threshold = .60
        if self.kotoba:
            if word_score >= .75:
                return True
        else:
            # small often completes a fluent phrase over wind or a residual
            # breath. Its no-speech probability covers this whole short window.
            spoken = 1 - segments[0].no_speech_prob
            if spoken * word_score >= .30:
                return True
            if spoken < .5:
                voice_threshold = .90
        padded = np.pad(audio, (0, VAD_FRAME - len(audio) % VAD_FRAME))
        probabilities = self.models.speech_probabilities(padded)
        # Require a sustained voice signal over three 32 ms frames.
        return np.convolve(probabilities, [1 / 3] * 3, "valid").max() >= voice_threshold

    def recognize(self, audio, cut):
        # Only apply language-specific settings once the source is known.
        source = self.cache.source
        hints = {}
        if source == "en" and self.domain == "cpu":
            hints["hotwords"] = CPU_HOTWORDS
        if source == "ja" and not self.mp4 and not self.kotoba:
            # Short live windows otherwise turn some Japanese reactions into hundreds of tokens.
            hints["repetition_penalty"] = 1.5 if self.soft_speech else 1.2
        key = (blake2b(audio, digest_size=16).digest(), cut, self.kotoba, self.soft_speech, tuple(hints.items()))
        if key not in self.cache.speech:
            segments, lang = self.models.transcribe(audio, source, **hints)
            text, offset, residual = phrase(segments, cut, len(audio) / RATE)
            if self.soft_speech and text and not self.speech_evidence(audio, segments):
                text = ""
            if text:
                self.cache.source = lang
            self.cache.speech[key] = text, offset, residual
        return self.cache.speech[key]

    def cues(self, final=False):
        while self.buffer.size:
            spans = soft_spans(self.buffer) if self.soft_speech else self.models.detect(self.buffer)
            if not spans:
                # The very beginning of a word can be shorter than the VAD minimum.
                self.discard(len(self.buffer) if final else max(0, len(self.buffer) - 9600))
                break
            start, end = spans[0]["start"], spans[0]["end"]
            pending = not final and end + self.quiet > len(self.buffer)
            # Re-running Whisper on an isolated word ending can invent a new
            # sentence. Consume only a complete VAD span attached to the cut and
            # wholly contained in the already-heard part before the next word.
            if not pending and start <= VAD_FRAME and end <= self.residual:
                self.discard(end)
                continue
            if pending and end - start < self.max_pending:
                # Silero can revise its onset earlier on the next block. Keep the
                # 200 ms of recognition context outside the confirmed interval.
                self.discard(max(0, start - 3200))
                break

            left = max(0, start - PAD)
            right = min(len(self.buffer), end + PAD)
            text, offset, residual = self.recognize(self.buffer[left:right], pending)
            if offset is not None:
                end = right = left + offset
            # Adjust only the display clock. The transcript, consumed samples,
            # short-word handling and the previous cue's end stay unchanged.
            onset = self.origin + start
            if self.cut_at is not None and onset - self.cut_at < PAD:
                onset += after_cut_pause(self.buffer[start:right], onset - self.cut_at,
                                         120 if self.mp4 else 200)
            # Short live windows often end mid-phrase. Only use the pause
            # after punctuation there, so a short first word keeps its onset.
            boundary = offset is not None and (self.mp4 or text.endswith(PUNCTUATION))
            self.cut_at = self.origin + end if boundary else None
            start_ms = round(onset / 16)
            end_ms = round((self.origin + right) / 16)
            self.discard(end)
            self.residual = residual
            if text:
                self.count += 1
                part = dict(jobId=f"speech-{self.count}", text=text, startMs=start_ms, endMs=end_ms)
                if self.sentences and self.cache.source != self.sentence_target:
                    yield from self.sentences.add(part, self.cache.source, pending)
                else:
                    yield part

        through = self.origin // 16
        if self.sentences:
            heard = (self.origin + len(self.buffer)) // 16
            yield from self.sentences.advance(heard, through, final)
            through = self.sentences.coverage(through)
        # Host releases this coverage marker after all earlier translations.
        self.through_ms = max(self.through_ms, through)
