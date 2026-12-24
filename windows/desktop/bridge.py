"""Native Messaging entry point for the self-contained Windows application."""

from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from itertools import chain
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import threading

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from host import main, models, text_runner
from windows.desktop.library import DownloadError, Library, MODELS, Paused


def pick(kind):
    result = subprocess.run([str(ROOT / "ScreenLingo.exe"), kind], stdout=subprocess.PIPE,
                            creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    selection = result.stdout.decode("utf-8").strip()
    return Path(selection) if selection else None


def graphics():
    # Query the shipped runtime only on an explicit click. Vulkan0 can be an integrated GPU.
    root = ROOT / "engine"
    result = subprocess.run([root / "llama-server.exe", "--list-devices"],
                            env=text_runner.engine_environment(root, "vulkan"),
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                            creationflags=subprocess.CREATE_NO_WINDOW, check=True)
    return dict(re.findall(r"^\s*(Vulkan\d+): (.+?) \(\d+ MiB,", result.stdout.decode("utf8"), re.M))


class DesktopModels(models.Models):
    def __init__(self, library):
        super().__init__()
        self.library = library

    def installed(self, key):
        directory = self.library.directory(key)
        if not directory:
            raise models.HostError("请先在「模型管理」中下载 " + MODELS[key]["name"] + "。")
        return directory

    def _speech_files(self, kotoba):
        import faster_whisper.vad as vad

        key = "parakeet" if self.parakeet else "kotoba" if kotoba else "small"
        folder = self.installed(key)
        # The vanilla package ships a model inside its assets. In this build it is
        # supplied by the user's verified speech download, including for soft speech.
        vad.get_assets_path = lambda: str(folder)
        vad.get_vad_model.cache_clear()
        return folder, dict(device="cpu", compute_type="int8", cpu_threads=4)

    def _command(self, install):
        key = "hy" if self.hy_mt else "gemma"
        path = self.installed(key) / MODELS[key]["files"][0]["file"]
        self.text_key = secrets.token_urlsafe(32)
        args, env = text_runner.server_command(ROOT / "engine", path, self.hy_mt, models.ADDRESS,
                                               self.text_key, self.library.backend())
        return args, env, f"listening on http://{models.ADDRESS}"


def center(library, first, incoming, send):
    if first["action"] == "inventory":
        send(dict(type="inventory", installed=library.available(), backend=library.backend()))
        return

    pause = threading.Event()

    def run(message):
        action = message["action"]
        key = message.get("id")
        try:
            if action in ("download", "import"):
                path = None
                if action == "import":
                    path = pick("--speech" if MODELS[key]["kind"] == "speech" else "--gguf")
                    if not path:
                        send(library.snapshot())
                        return
                library.acquire(key, pause, send, imported=path)
            elif action == "remove":
                library.remove(key)
            elif action == "folder":
                path = pick("--directory")
                if path:
                    library.configure(folder=str(path))
            elif action == "devices":
                library.configure(devices=graphics())
            elif action == "backend":
                library.configure(backend={k: k for k in ["cpu", *library.devices()]}[message["value"]])
            send(library.snapshot())
        except Paused:
            send(library.snapshot())
        except DownloadError as exc:
            send(dict(library.snapshot(), error=str(exc), id=key))
        except (OSError, HTTPException, subprocess.SubprocessError) as exc:
            send(dict(library.snapshot(), error=f"操作中断（{type(exc).__name__}）。请检查网络、目录权限和磁盘空间。", id=key))

    # One job at a time. The pipe remains readable while the user is downloading.
    with ThreadPoolExecutor(max_workers=1) as jobs:
        for message in chain([first], incoming):
            if message["action"] == "pause":
                pause.set()
            else:
                pause.clear()
                jobs.submit(run, message)
        pause.set()


if __name__ == "__main__":
    library = Library(Path(os.environ["LOCALAPPDATA"]) / "ScreenLingo")
    main.main(DesktopModels(library), lambda *args: center(library, *args))
