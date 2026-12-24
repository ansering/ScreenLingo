"""Loopback fixture server, random-access reader and PTS probe. No external URLs."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
from pathlib import Path
import threading
import urllib.request

import av
import numpy as np

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / ".lab"
VIDEO = HERE / "sample.mp4"
RATE = 16000


class Fixture(BaseHTTPRequestHandler):
    video_file = VIDEO

    def log_message(self, *args):
        pass  # Browser probes report measurements via the test runner.

    def do_GET(self):
        if self.path == "/sample.mp4":
            size = self.video_file.stat().st_size
            request = self.headers.get("Range")
            if request:
                first, last = request.removeprefix("bytes=").split("-")
                a = int(first)
                # The browser abandons open-ended ranges while seeking or switching clips.
                b = int(last) + 1 if last else min(size, a + 512 * 1024)
                self.send_response(206)
                self.send_header("Content-Range", f"bytes {a}-{b-1}/{size}")
            else:
                a, b = 0, size
                self.send_response(200)
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(b-a))
            self.end_headers()
            with self.video_file.open("rb") as f:
                f.seek(a)
                while f.tell() < b:
                    self.wfile.write(f.read(min(262144, b-f.tell())))
        elif self.path == "/sample.vtt":
            self.send_response(200)
            self.send_header("Content-Type", "text/vtt; charset=utf-8")
            self.end_headers()
            self.wfile.write((HERE / "sample.vtt").read_bytes())
        elif self.path == "/":
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(b'<!doctype html><style>body{background:#112538;margin:0}video{width:800px}</style>'
                             b'<video muted preload="auto" src="/sample.mp4"></video>')
        else:
            self.send_error(404)


@contextmanager
def fixture(handler=Fixture):
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


class RangeFile(io.RawIOBase):
    """One fixed MP4 on the loopback server. File length is known for this fixture."""
    def __init__(self, origin):
        self.url = origin + "sample.mp4"
        self.opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self.pos = 0
        self.size = VIDEO.stat().st_size
        self.reads = []

    def readable(self):
        return True

    def seekable(self):
        return True

    def seek(self, offset, whence=0):
        self.pos = [0, self.pos, self.size][whence] + offset
        return self.pos

    def tell(self):
        return self.pos

    def read(self, n):
        if self.pos >= self.size:
            return b""
        end = min(self.size, self.pos + n)
        req = urllib.request.Request(self.url, headers={"Range": f"bytes={self.pos}-{end-1}"})
        with self.opener.open(req) as response:
            assert response.status == 206
            assert response.headers["Content-Range"] == f"bytes {self.pos}-{end-1}/{self.size}"
            data = response.read()
        self.reads.append([self.pos, len(data)])
        self.pos += len(data)
        return data


def clip(container, start, end):
    """The fixture is AAC mono 16 kHz, video begins at zero. Return [start, end)."""
    stream = container.streams.audio[0]
    # Include decoder preroll, then trim on the absolute presentation timeline.
    container.seek(int(max(0, start - 0.25) / stream.time_base), stream=stream)
    left = round(start * RATE)
    right = round(end * RATE)
    out = np.zeros(right - left, dtype=np.float32)
    first = None
    for frame in container.decode(stream):
        pos = round(frame.pts * frame.time_base * RATE)
        if first is None:
            first = pos / RATE
        a, b = max(left, pos), min(right, pos + frame.samples)
        if b > a:
            out[a-left:b-left] = frame.to_ndarray()[0, a-pos:b-pos]
        if pos + frame.samples >= right:
            break
    return out, first


def probe():
    truth = json.loads((DATA / "truth.json").read_text())
    with fixture() as root, RangeFile(root) as file, av.open(file, buffer_size=131072) as container:
        audio = container.streams.audio[0]
        report = dict(bytes=file.size, audio_start_s=float(audio.start_time * audio.time_base), seeks=[])
        for idx, start in [(0, 0), (25, 128.9), (4, 19.9), (10, 54.1), (35, 174.2)]:
            stop = min(start + 6, 180)
            signal, first = clip(container, start, stop)
            first_sound = start * 1000 + np.flatnonzero(np.abs(signal) > 300 / 32768)[0] / 16
            ref = next(c["start"] for c in truth if c["id"] == idx)
            report["seeks"].append(dict(request_s=start, first_frame_s=first, ref_ms=ref,
                                        detected_ms=round(float(first_sound), 2),
                                        diff_ms=round(float(first_sound - ref), 2)))
        report.update(requests=len(file.reads), transferred=sum(n for _, n in file.reads))
    result = json.dumps(report, indent=2)
    print(result)
    (HERE / "range.json").write_text(result + "\n", encoding="utf-8")
    assert max(abs(t["diff_ms"]) for t in report["seeks"]) < 50


if __name__ == "__main__":
    probe()
