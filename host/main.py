"""ScreenLingo Chrome Native Messaging host. stdout is exclusively for binary frames."""

from collections import deque
from concurrent.futures import ThreadPoolExecutor
import io
import json
import os
from pathlib import Path
import struct
import sys
import threading

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from host.models import code, HostError, language, Models


def translate_api(*args, done):
    from host.provider import translate
    return translate(*args, done=done)


class NativeInput(io.RawIOBase):
    """Read Chrome's binary pipe directly, with BufferedReader joining short reads."""

    def __init__(self):
        import msvcrt
        self.handle = msvcrt.get_osfhandle(sys.stdin.fileno())

    def readable(self):
        return True

    def readinto(self, dest):
        from _winapi import ReadFile
        try:
            data, _ = ReadFile(self.handle, len(dest))
        except BrokenPipeError:
            return 0  # Chrome disconnected.
        dest[:len(data)] = data
        return len(data)


def messages(pipe):
    while header := pipe.read(4):
        size, = struct.unpack("<I", header)
        yield json.loads(pipe.read(size))


def write(pipe, message):
    data = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    pipe.write(struct.pack("<I", len(data)) + data)
    pipe.flush()


class Cache:
    def __init__(self, source):
        self.source = source
        self.speech = {}
        self.translations = {}


class Session:
    def __init__(self, options, previous):
        self.options = options
        self.key = options["sessionId"], options["epoch"]
        self.stage = "准备本机模型"
        self.provider = options.get("provider", "")
        self.original_only = options.get("originalOnly", False)
        source = options["sourceLang"]
        self.parakeet = (options["mode"] == "live" and options.get("audioSource") == "live"
                         and source == "ja" and options.get("parakeet", False))
        if (previous and previous.key[0] == self.key[0] and previous.options["sourceLang"] == source
                and self.parakeet == previous.parakeet
                and options.get("localModel") == previous.options.get("localModel")):
            self.cache = previous.cache
        else:
            self.cache = Cache(source)

    def handle(self, msg, models, emit, active):
        opts = self.options
        live = opts["mode"] == "live"
        target = opts["targetLang"]
        kind = msg["type"]
        if kind == "open":
            def status(message):
                self.stage = message
                emit("status", message=message)

            # A dedicated toolbar action can warm this host process with Vulkan.
            # The choice is discarded when the user unloads the models.
            if opts.get("fastStart"):
                models.vulkan = True
            local = not self.provider and not self.original_only and code(opts["sourceLang"]) != target
            mp4 = opts.get("audioSource") == "mp4"
            japanese_live = live and not mp4 and opts["sourceLang"] == "ja"
            kotoba = japanese_live and opts.get("kotoba", False)
            hy = (opts["localModel"] == "hy" if "localModel" in opts
                  else self.parakeet and target == "zh-Hans")
            models.prepare(live, local, status, kotoba=kotoba, parakeet=self.parakeet, hy_mt=local and hy)
            if live:
                from host.sentences import DEFAULT_BUFFER_MS
                from host.speech import Stream
                sentences = not mp4 and not self.original_only and opts.get("sentenceTranslation")
                # Both Japanese models use token confidence without Whisper's no-speech score.
                self.stream = Stream(models, self.cache, opts["domain"], mp4=mp4,
                                     kotoba=kotoba or self.parakeet,
                                     soft_speech=japanese_live and opts.get("softSpeech", False),
                                     sentence_target=target.split("-")[0] if sentences else None,
                                     delay_ms=opts.get("delayMs", DEFAULT_BUFFER_MS))
            emit("ready")
            return

        if kind == "translate":
            cue = {key: msg[key] for key in ("jobId", "text", "startMs", "endMs")}
            self.translate(cue, models, emit)
        elif kind in ("audio", "flush"):
            self.stage = "本机语音识别"
            if kind == "audio":
                self.stream.append(msg["startSample"], msg["pcm"])
            for cue in self.stream.cues(final=kind == "flush"):
                if not active():
                    return
                self.translate(cue, models, emit)
                self.stage = "本机语音识别"
            if kind == "flush":
                emit("flushed")
            elif opts.get("waitForCaptions"):
                emit("coverage", throughMs=self.stream.through_ms)

    def translate(self, cue, models, emit):
        self.stage = "本机字幕翻译"
        opts = self.options
        text = cue["text"]
        source = self.cache.source
        if source == "auto":
            source = language(text)
        if self.original_only or code(source) == opts["targetLang"]:
            emit("cue", translation=text, **cue)
            return
        args = text, source, opts["targetLang"], opts["domain"], opts["terms"]
        key = (self.provider, *args)
        if self.provider:
            emit("api", key=key, cue=cue)
            return
        if key not in self.cache.translations:
            self.cache.translations[key] = models.translate(*args)
        emit("cue", translation=self.cache.translations[key], **cue)


class Host:
    """Run GPU work sequentially. Network requests may overlap, but cues stay in order."""

    def __init__(self, models, send, remote=translate_api):
        self.models = models
        self.send = send
        self.current = None
        self.pending = deque()
        self.remote = remote
        self.pool = ThreadPoolExecutor(max_workers=2, thread_name_prefix="subtitle-api")
        self.requests = {}
        self.outbox = deque()
        self.cv = threading.Condition()
        self.closed = False
        self.worker = threading.Thread(target=self.run)
        self.worker.start()

    def release(self):
        self.current = None
        self.pending.clear()
        self.outbox.clear()
        for job, done in self.requests.values():
            done.set()
            job.cancel()
        self.requests.clear()

    def receive(self, msg):
        with self.cv:
            if msg["type"] == "open":
                previous = self.current
                self.release()
                self.current = Session(msg, previous)
            elif not self.current or self.current.key != (msg["sessionId"], msg["epoch"]):
                return
            elif msg["type"] == "stop":
                self.release()
                return
            self.pending.append((self.current, msg))
            self.cv.notify()

    def run(self):
        while True:
            with self.cv:
                self.cv.wait_for(lambda: self.pending or self.closed)
                if self.closed:
                    return
                job = self.pending.popleft()
            self.process(*job)
            del job

    def send_event(self, session, kind, **fields):
        self.send(dict(type=kind, sessionId=session.key[0], epoch=session.key[1], **fields))
        if kind == "error":
            self.release()

    def drain(self, session):
        # A coverage/flush marker must never pass an untranslated earlier cue.
        while self.outbox:
            kind, fields, key = self.outbox[0]
            if key is not None:
                if key not in session.cache.translations:
                    return
                fields["translation"] = session.cache.translations[key]
            self.outbox.popleft()
            self.send_event(session, kind, **fields)

    def completed(self, session, key, job):
        with self.cv:
            if self.current is not session:
                return
            del self.requests[key]
            try:
                session.cache.translations[key] = job.result()
            except HostError as exc:
                self.send_event(session, "error", message=str(exc))
                return
            except Exception:
                self.send_event(session, "error", message="翻译接口调用失败，请检查配置。")
                return
            self.drain(session)

    def process(self, session, msg):
        def emit(kind, **fields):
            with self.cv:
                if self.current is not session:
                    return
                if kind == "api":
                    key = fields["key"]
                    self.outbox.append(("cue", fields["cue"], key))
                    if key not in session.cache.translations and key not in self.requests:
                        done = threading.Event()
                        job = self.pool.submit(self.remote, *key, done=done)
                        self.requests[key] = job, done
                        job.add_done_callback(lambda result: self.completed(session, key, result))
                    self.drain(session)
                elif self.outbox and kind in ("cue", "coverage", "flushed"):
                    self.outbox.append((kind, fields, None))
                else:
                    self.send_event(session, kind, **fields)

        try:
            session.handle(msg, self.models, emit, lambda: self.current is session)
        except HostError as exc:
            emit("error", message=str(exc))
        except Exception as exc:
            # Libraries can include audio, captions or prompts in exception details.
            emit("error", message=f"{session.stage}失败（{type(exc).__name__}），请检查本机模型和运行环境。")

    def close(self):
        with self.cv:
            self.release()
            self.closed = True
            self.cv.notify()
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.models.close()
        self.worker.join()


def main(engine=None, manager=None):
    import msvcrt
    msvcrt.setmode(sys.stdout.fileno(), os.O_BINARY)
    host = Host(engine or Models(), lambda msg: write(sys.stdout.buffer, msg))
    try:
        with io.BufferedReader(NativeInput()) as pipe:
            incoming = messages(pipe)
            for msg in incoming:
                if manager and msg["type"] == "models":
                    manager(msg, incoming, host.send)
                    break
                if msg["type"] in ("apiSave", "apiTest", "apiDelete"):
                    from host.provider import configure
                    try:
                        reply = configure(msg)
                    except HostError as exc:
                        reply = dict(type="error", message=str(exc))
                    except Exception:
                        reply = dict(type="error", message="无法处理翻译服务配置，请检查本机助手。")
                    write(sys.stdout.buffer, reply)
                    break
                if msg["type"] == "open" and msg["mode"] == "live":
                    # NumPy's Windows DLLs inspect stdio. Import before the next blocking pipe read.
                    import numpy
                host.receive(msg)
    finally:
        host.close()


if __name__ == "__main__":
    main()
