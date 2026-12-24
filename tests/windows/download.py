"""Explicit network acceptance on a clean extracted copy. Downloads Whisper small once (~487 MB)."""

import argparse
from pathlib import Path
from time import monotonic

from inference import transcribe
from release import native, receive, send


def item(response):
    assert response["type"] == "catalog" and not response.get("error"), response.get("error")
    return next(model for model in response["models"] if model["id"] == "small")


def transfer(proc, pause=False):
    send(proc, type="models", action="download", id="small")
    checkpoint = 0
    while True:
        reply = receive(proc)
        if reply["type"] == "catalog":
            return item(reply)
        if reply["stage"] == "verify":
            print("Verifying", reply["file"], flush=True)
        if pause and reply["done"] > 2 * 1024 * 1024:
            send(proc, type="models", action="pause")
            pause = False
        if reply["done"] >= checkpoint:
            checkpoint += 50_000_000
            print(f"{reply['done']:,} / {reply['size']:,} bytes", flush=True)


def run(app, sample=None, expected=""):
    with native(app) as proc:
        send(proc, type="models", action="list")
        assert item(receive(proc))["state"] == "empty", "Use an empty test installation"
        started = monotonic()
        pending = transfer(proc, pause=True)
        assert pending["state"] == "paused" and pending["done"] >= 2 * 1024 * 1024
        print("Paused at", pending["done"], "bytes, closing the native channel", flush=True)
    with native(app) as proc:
        send(proc, type="models", action="list")
        assert item(receive(proc))["done"] == pending["done"]
        completed = transfer(proc)
        assert completed["state"] == "ready" and completed["size"] == completed["done"]
        print("PASS  new process resumed and verified", completed["done"], "bytes in",
              round(monotonic() - started, 1), "s", flush=True)
    if sample:
        transcribe(app, "small", sample, expected)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("app", type=Path)
    parser.add_argument("--sample", type=Path, help="Optional 16 kHz mono Japanese speech in a PCM16 WAV")
    parser.add_argument("--expected", default="", help="Expected phrase in the first 4.5 seconds")
    args = parser.parse_args()
    run(args.app.resolve(), args.sample, args.expected)
