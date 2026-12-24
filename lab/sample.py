"""Build one controlled 180 s MP4 with audio starting after video and a separate VTT."""
import json
from pathlib import Path
import subprocess
import wave

import numpy as np

HERE = Path(__file__).resolve().parent
DATA = HERE.parent / ".lab"
RATE = 16000
DELAY = 0.5


def clock(ms):
    return f"00:{ms // 60000:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def build():
    samples = np.zeros(int((180 - DELAY) * RATE), dtype="<i2")
    cues = []
    vtt = ["WEBVTT\n"]
    lines = (HERE / "lines.txt").read_text(encoding="utf-8").splitlines()
    for idx, line in enumerate(lines):
        if line == "-":
            continue
        with wave.open(str(DATA / "speech" / f"{idx}.wav")) as voice:
            speech = np.frombuffer(voice.readframes(voice.getnframes()), dtype="<i2")
        offset = 4.6 if 10 <= idx < 30 else 0.85
        pos = round((idx * 5 + offset - DELAY) * RATE)
        samples[pos:pos + len(speech)] = speech
        active = np.flatnonzero(np.abs(speech) > 300)
        start, end = [int(round((pos + n) * 1000 / RATE + DELAY * 1000)) for n in (active[0], active[-1])]
        crosses = start < (idx * 5 + 6) * 1000 < end
        cues.append(dict(id=idx, start=start, end=end, en=line, crosses=crosses))
        vtt.append(f"{idx}\n{clock(start)} --> {clock(end)}\n{line}\n")
    print(len(cues), "cues,", sum(c["crosses"] for c in cues), "cross 6 s window ends")
    (HERE / "sample.vtt").write_text("\n".join(vtt), encoding="utf-8")
    (DATA / "truth.json").write_text(json.dumps(cues, indent=2), encoding="utf-8")
    with wave.open(str(DATA / "speech.wav"), "wb") as output:
        output.setparams((1, 2, RATE, 0, "NONE", "not compressed"))
        output.writeframes(samples.tobytes())
    # One video frame per 640 samples. The waveform shows the actual test signal.
    graph = (
        "[0:a]adelay=500:all=1,showwaves=s=640x96:mode=cline:n=1:scale=sqrt:colors=0x64edc5,"
        "format=rgba,colorkey=black:0.01:0,pad=800:450:80:134:color=0x112538@0[wave];"
        "color=c=0x112538:s=800x450:r=25:d=180,drawgrid=w=40:h=40:t=1:c=0x234259@0.5,"
        "drawbox=x=80:y=182:w=640:h=1:color=0x528181:t=fill[grid];"
        "[grid][wave]overlay,drawtext=fontfile=consola.ttf:text='SCREENLINGO   /   AUDIO TEST     16 kHz':"
        "x=80:y=53:fontsize=17:fontcolor=0x94c7d8,"
        r"drawtext=fontfile=consola.ttf:text='%{pts\:hms}':"
        "x=(w-tw)/2:y=249:fontsize=41:fontcolor=white[out]"
    )
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(DATA / "speech.wav"),
                    "-itsoffset", str(DELAY), "-i", str(DATA / "speech.wav"),
                    "-filter_complex", graph, "-map", "[out]", "-map", "1:a",
                    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-threads", "4",
                    "-crf", "21", "-g", "50", "-c:a", "aac", "-b:a", "56k",
                    "-movflags", "+faststart", "-t", "180", str(HERE / "sample.mp4")],
                   check=True, cwd="C:/Windows/Fonts")


if __name__ == "__main__":
    build()
