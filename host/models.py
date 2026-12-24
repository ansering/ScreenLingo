"""Shared translation instructions and local speech and translation models."""

from concurrent.futures import ThreadPoolExecutor
import http.client
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import threading

from host import text_runner

DATA = Path(__file__).resolve().parents[1] / ".lab"
ADDRESS = "127.0.0.1:21649"
MODEL = "translategemma:4b"
LANGUAGES = {"en": "English", "zh-Hans": "Chinese", "ja": "Japanese"}
CPU = {
    "operation": "操作", "load": "加载指令", "stall": "阻塞", "forwarded": "前递",
    "registers": "寄存器", "pipeline": "流水线", "cycles": "周期", "queue": "队列",
    "clock": "时钟",
}


class HostError(Exception):
    """Only these fixed messages may be sent verbatim to the browser."""


def language(text):
    if re.search(r"[\u3040-\u30ff]", text):
        return "ja"
    if re.search(r"[\u3400-\u9fff]", text):
        return "zh"
    return "en"


def code(source):
    return "zh-Hans" if source == "zh" else source


def matched_terms(text, source, target, cpu, terms, full_cpu=False):
    folded = text.casefold()
    glossary = {}
    if cpu and source == "en" and target == "zh-Hans":
        glossary = {key: val for key, val in CPU.items() if full_cpu or key in folded}
    for line in terms.splitlines():
        key, _, value = line.partition("=")
        key = key.strip().casefold()
        if key and value.strip() and key in folded:
            glossary[key] = value.strip()
    return glossary


def hy_prompt(text, domain, terms, source="ja", target="zh-Hans"):
    cpu = domain == "cpu"
    glossary = matched_terms(text, code(source), target, cpu, terms)
    context = "这是关于计算机处理器架构的讲座。\n" if cpu else ""
    if glossary:
        context += "请按以下术语表翻译：" + "，".join(f"{k}={v}" for k, v in glossary.items()) + "。\n"
    destination = {"zh-Hans": "简体中文", "en": "英语", "ja": "日语"}[target]
    return context + f"将以下文本翻译为{destination}，注意只需要输出翻译后的结果，不要额外解释：\n\n" + text


def instructions(text, source, target, domain, terms, *, full_cpu=False):
    source = code(source)
    src, dst = LANGUAGES[source], LANGUAGES[target]
    cpu = domain == "cpu"
    glossary = matched_terms(text, source, target, cpu, terms, full_cpu)
    if source == "en" and target == "zh-Hans" and not cpu and not glossary:
        return (
            "You are a professional English (en) to Chinese (zh-Hans) translator. "
            "Translate the spoken words faithfully into natural Simplified Chinese subtitles. "
            "Keep the people, titles, actions, numbers and negations exact. "
            "A line can be part of a longer sentence. Leave an unfinished thought unfinished. "
            "Do not infer a speaker, subject or ending that is not stated.\n"
            "Return only the translation without any commentary. Translate the English text into Chinese:"
        )
    # Keep the tested CPU prompt on one line so the glossary stays out of the source.
    context = "This is a lecture on CPU architecture." if cpu else ""
    if glossary:
        context += " Follow this glossary for computer engineering: " if cpu else "Follow this glossary: "
        context += ", ".join(f"{k}={v}" for k, v in glossary.items()) + "."
    if context:
        context += "\n"
    return (
        f"You are a professional {src} ({source}) to {dst} ({target}) translator. "
        f"Convey the full meaning and nuance of the {src} source in natural {dst}. "
        f"Use correct {dst} vocabulary and grammar.\n{context}"
        f"Return only the translation without any commentary. Translate the {src} text into {dst}:"
    )


def prompt(text, source, target, domain, terms):
    return instructions(text, source, target, domain, terms, full_cpu=True) + "\n\n\n" + text


def post(path, body, key=None):
    # Direct loopback connection. Never send captions to a system HTTP proxy.
    headers = {"Content-Type": "application/json"}
    if key:
        headers["Authorization"] = "Bearer " + key
    client = http.client.HTTPConnection(ADDRESS)
    try:
        client.request("POST", path, json.dumps(body).encode(), headers)
        response = client.getresponse()
        if response.status != 200:
            raise HostError(f"本机翻译服务返回 HTTP {response.status}，请检查所选本机翻译模型。")
        return json.load(response)
    finally:
        client.close()


def discard(stream):
    # Continue draining startup diagnostics without writing any model logs.
    with stream:
        for _ in stream:
            pass


class Models:
    def __init__(self, vulkan=False):
        self.vulkan = vulkan
        self.server = None
        self.text_key = None
        self.ready = False
        self.whisper = None
        self.kotoba = False
        self.parakeet = False
        self.hy_mt = False
        self.lifecycle = threading.Lock()
        self.closing = False

    def _command(self, install):
        if not install and (self.hy_mt or (not self.vulkan and text_runner.enabled(DATA))):
            self.text_key = secrets.token_urlsafe(32)
            model = text_runner.HY_MT if self.hy_mt else MODEL
            args, env = text_runner.command(DATA, model, ADDRESS, self.text_key)
            return args, env, f"listening on http://{ADDRESS}"

        self.text_key = None
        env = dict(os.environ, OLLAMA_HOST=ADDRESS, OLLAMA_MODELS=str(DATA / "ollama-models"),
                   OLLAMA_NO_CLOUD="1", OLLAMA_NUM_PARALLEL="1", OLLAMA_KEEP_ALIVE="-1")
        if self.vulkan:
            # Only the Ollama child changes backend. Whisper keeps access to CUDA.
            env["CUDA_VISIBLE_DEVICES"] = "-1"
        elif (DATA / "ollama-cuda12.enabled").is_file():
            # Opt in per installation. Leave other machines and the user's Ollama alone.
            env["OLLAMA_LLM_LIBRARY"] = "cuda_v12"
        return ["ollama", "serve"], env, f"Listening on {ADDRESS}"

    def start(self, *, install=False):
        with self.lifecycle:
            if self.closing:
                return
            args, env, listening = self._command(install)
            self.server = server = subprocess.Popen(
                args, env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW,
            )
        # close() can stop a loading GPU process while we wait for its listener.
        # Only connect after our own process has bound the port.
        for line in server.stderr:
            if listening.encode() in line:
                threading.Thread(target=discard, args=(server.stderr,), daemon=True).start()
                return
        server.stderr.close()
        server.wait()
        self.server = None
        if self.text_key:
            raise HostError("本机文字推理启动失败，请检查翻译设备是否可用、端口 21649 是否被占用。")
        raise HostError("无法启动项目专用 Ollama，请检查本机端口 21649 是否已被占用。")

    def prepare(self, live, translate, status, *, kotoba=False, parakeet=False, hy_mt=False):
        if translate and self.hy_mt != hy_mt:
            with self.lifecycle:
                self._stop_translation()
                self.hy_mt = hy_mt
        need_translation = translate and not self.ready
        need_speech = live and (self.whisper is None or self.kotoba != kotoba or self.parakeet != parakeet)
        if need_speech:
            self.parakeet = parakeet
        name = "日语对话 Parakeet" if parakeet else "日语专用 Kotoba" if kotoba else "通用 small"
        translator = "Hy-MT3 1.8B Q8" if hy_mt else "TranslateGemma 4B"
        if need_translation and need_speech:
            status(f"正在同时准备{name} 和 {translator}")
            # Translation runs in a separate process. Keep ASR on the audio worker
            # and wait for both first inferences before starting the media clock.
            with ThreadPoolExecutor(max_workers=1) as loader:
                translation = loader.submit(self._prepare_translation)
                self._prepare_speech(kotoba)
                translation.result()
        elif need_translation:
            status(f"正在准备本机翻译模型 {translator}")
            self._prepare_translation()
        elif need_speech:
            status(f"正在准备{name} 和语音分段")
            self._prepare_speech(kotoba)

    def _prepare_translation(self):
        if self.server is None:
            self.start()
        if self.closing:
            return
        # The first translation exercises the real subtitle prompt on both engines.
        text, source = ("今日もよろしくお願いします。", "ja") if self.hy_mt else ("The computer is ready.", "en")
        self.translate(text, source, "zh-Hans", "general", "")
        self.ready = True

    def _speech_files(self, kotoba):
        if self.parakeet:
            return DATA / "parakeet-ja", {}
        speech = DATA / "speech-int8" if (DATA / "speech-int8.enabled").is_file() else DATA
        directory = "kotoba-align" if kotoba else "asr-small"
        return speech / directory, dict(device="cuda", compute_type="int8_float16", cpu_threads=6)

    def _prepare_speech(self, kotoba):
        import numpy as np
        from faster_whisper.vad import get_speech_timestamps, get_vad_model, VadOptions

        self.whisper = None
        folder, settings = self._speech_files(kotoba)
        silence = np.zeros(16000, dtype=np.float32)
        self.vad = VadOptions(min_speech_duration_ms=150, min_silence_duration_ms=320,
                              speech_pad_ms=0)
        self.detect = lambda pcm: get_speech_timestamps(pcm, self.vad)
        self.speech_probabilities = get_vad_model()
        self.detect(silence)
        if self.parakeet:
            from host.parakeet import Parakeet
            model = Parakeet(folder)
            model.transcribe(silence)
        else:
            from faster_whisper import WhisperModel
            model = WhisperModel(str(folder), local_files_only=True, **settings)
            segments, _ = model.transcribe(silence, language="ja" if kotoba else "en", beam_size=1,
                                           condition_on_previous_text=False, word_timestamps=True)
            list(segments)  # transcribe() returns a lazy generator.
        self.whisper = model
        self.kotoba = kotoba

    def transcribe(self, pcm, source, *, temperature=0.0, **hints):
        if self.parakeet:
            return self.whisper.transcribe(pcm)
        segments, info = self.whisper.transcribe(
            pcm, language=None if source == "auto" else source, beam_size=1,
            task="transcribe", temperature=temperature, condition_on_previous_text=False,
            word_timestamps=True, **hints,
        )
        if code(info.language) not in LANGUAGES:
            raise HostError("自动检测未识别为英语、日语或中文，请手动指定原语言。")
        return list(segments), info.language

    def translate(self, text, source, target, domain, terms):
        if self.hy_mt:
            content = hy_prompt(text, domain, terms, source, target)
            template = post("/apply-template", dict(messages=[dict(role="user", content=content)]), self.text_key)
            result = post("/completion", text_runner.hy_completion(template["prompt"]), self.text_key)
            return result["content"].strip()
        content = prompt(text, source, target, domain, terms)
        if self.text_key:
            result = post("/completion", text_runner.completion(content), self.text_key)
            return result["content"].strip()
        result = post("/api/chat", dict(model=MODEL, stream=False,
                                        messages=[dict(role="user", content=content)],
                                        options=dict(temperature=0, num_ctx=2048)))
        return result["message"]["content"].strip()

    def _stop_translation(self):
        server = self.server
        if server and server.poll() is None:
            import psutil

            # A keep_alive=0 reply can arrive before the owned runner exits.
            for runner in psutil.Process(server.pid).children(recursive=True):
                if runner.name() in ("llama-server.exe", "ollama.exe"):
                    runner.terminate()
            server.terminate()
            server.wait()
        self.server = None
        self.text_key = None
        self.ready = False

    def close(self):
        with self.lifecycle:
            self.closing = True
            self._stop_translation()
