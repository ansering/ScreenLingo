"""Test user-selected local imports and the packaged CPU engines, one model at a time."""

import argparse
from base64 import b64encode
import json
from pathlib import Path
import shutil
import sys
from tempfile import TemporaryDirectory
from time import perf_counter, sleep
import wave

from release import ROOT, native, send, receive, run_python

DATA = ROOT / ".lab"
CATALOG = json.loads((ROOT / "windows/desktop/catalog.json").read_text("utf8"))
VOICE = Path(sys.prefix) / "Lib/site-packages/faster_whisper/assets/silero_vad_v6.onnx"
START = """
from pathlib import Path
import os, sys, threading
sys.path.insert(0, str(Path.cwd()))
from windows.desktop.bridge import DesktopModels
from windows.desktop.library import Library
library = Library(Path(os.environ['LOCALAPPDATA']) / 'ScreenLingo')
"""
IMPORT = START + """
key = sys.argv[1]
if not library.directory(key):
    library.acquire(key, threading.Event(), lambda msg: None, imported=Path(sys.argv[2]))
assert key in library.available()
print('PASS  verified local copy:', key, flush=True)
"""
TRANSLATE = START + """
from host import models
from windows.desktop.bridge import graphics
from contextlib import closing
from socket import socket
import time
# Keep the daily listener free and never contact it.
with closing(socket()) as sock:
    sock.bind(('127.0.0.1', 0))
    models.ADDRESS = '127.0.0.1:' + str(sock.getsockname()[1])
devices = graphics() if sys.argv[2] != 'cpu' else {}
backend = next(k for k, name in {'cpu':'cpu', **devices}.items() if sys.argv[2] in name)
print('Selected device', backend, devices.get(backend, 'CPU'), flush=True)
previous = library.backend()
library.configure(backend=backend)
model = DesktopModels(library)
try:
    t = time.perf_counter()
    model.prepare(False, True, print, hy_mt=sys.argv[1] == 'hy')
    print('Ready %.1f s' % (time.perf_counter() - t))
    for original, lang in [('The train leaves at eight.', 'en'), ('明日は学校に行きます。', 'ja')]:
        result = model.translate(original, lang, 'zh-Hans', 'general', '')
        print(lang, result, flush=True)
        assert result and result != original
finally:
    model.close()
    library.configure(backend=previous)
"""


def import_model(app, key):
    if key in ("hy", "gemma"):
        data = CATALOG[key]["files"][0]
        path = DATA / data["file"] if key == "hy" else DATA / "ollama-models/blobs" / ("sha256-" + data["sha256"])
        run_python(app, IMPORT, key, path)
        return
    folder = DATA / {"parakeet":"parakeet-ja", "small":"asr-small", "kotoba":"asr-kotoba-v2"}[key]
    with TemporaryDirectory(dir=app.parent) as source:
        for item in CATALOG[key]["files"]:
            shutil.copyfile(folder / item["file"], Path(source) / item["file"])
        shutil.copyfile(VOICE, Path(source) / VOICE.name)
        run_python(app, IMPORT, key, source)


def transcribe(app, key, sample, expected):
    with native(app) as proc:
        session = dict(sessionId="local-speech-qa", epoch=0)
        t = perf_counter()
        send(proc, type="open", mode="live", sourceLang="ja", targetLang="ja", audioSource="live",
             originalOnly=True, kotoba=key == "kotoba", parakeet=key == "parakeet",
             domain="general", terms="", waitForCaptions=False, **session)
        while True:
            msg = receive(proc)
            assert msg["type"] != "error", msg
            if msg["type"] == "ready":
                break
        print(key, "ready in %.2fs" % (perf_counter() - t), flush=True)
        with wave.open(str(sample), "rb") as f:
            assert f.getframerate() == 16000 and f.getsampwidth() == 2 and f.getnchannels() == 1
            # Play just the first normal Japanese sentence at its actual 1x rate.
            for _ in range(18):
                start = f.tell()
                pcm = f.readframes(4000)
                sleep(.25)
                send(proc, type="audio", startSample=start, pcm=b64encode(pcm).decode(), **session)
        send(proc, type="flush", **session)
        cues = []
        while True:
            msg = receive(proc)
            assert msg["type"] != "error", msg
            if msg["type"] == "cue":
                assert msg["translation"] == msg["text"]
                cues.append(msg["text"])
            if msg["type"] == "flushed":
                break
        print("Local sample:", cues, flush=True)
        assert cues and expected in "".join(cues), cues
        send(proc, type="stop", **session)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("model", choices=["small","parakeet","kotoba","hy","gemma"])
    parser.add_argument("--import-only", action="store_true")
    parser.add_argument("--sample", type=Path, default=DATA / "listening/mixed-ja.wav")
    parser.add_argument("--expected", default="", help="Expected phrase in the first 4.5 seconds")
    parser.add_argument("--device", default="cpu", help="cpu or part of a Vulkan device name")
    args = parser.parse_args()
    app = args.app.resolve()
    import_model(app, args.model)
    if args.import_only:
        return
    if args.model in ("hy","gemma"):
        run_python(app, TRANSLATE, args.model, args.device)
    else:
        transcribe(app, args.model, args.sample, args.expected)


if __name__ == "__main__":
    main()
