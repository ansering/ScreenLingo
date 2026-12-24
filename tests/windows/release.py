"""Exercise a freshly built EXE in an isolated, non-ASCII directory without registering it."""

from hashlib import file_digest
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import mkdtemp
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from windows import build_setup as build

ORIGIN = "chrome-extension://jadjjlbomfgimifhgficgmgpanpicdjl/"


def isolated(app):
    system = Path(os.environ["SystemRoot"]) / "System32"
    local = app.parent / "本地用户数据"
    local.mkdir(exist_ok=True)
    return dict(os.environ, LOCALAPPDATA=str(local), PATH=str(system),
                HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", PYTHONPATH="")


def native(app):
    return subprocess.Popen([app / ".runtime/ScreenLingoHost.exe", ORIGIN],
                            cwd=app.parent, env=isolated(app), stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, creationflags=subprocess.CREATE_NO_WINDOW)


def send(proc, **message):
    payload = json.dumps(message, ensure_ascii=False).encode("utf8")
    proc.stdin.write(struct.pack("<I", len(payload)) + payload)
    proc.stdin.flush()


def receive(proc):
    header = proc.stdout.read(4)
    assert len(header) == 4, f"Native channel closed, process exit {proc.poll()}"
    return json.loads(proc.stdout.read(struct.unpack("<I", header)[0]))


def run_python(app, code, *args):
    result = subprocess.run([app / "runtime/python.exe", "-I", "-B", "-X", "utf8", "-u", "-c", code,
                             *map(str, args)], env=isolated(app), cwd=app,
                            creationflags=subprocess.CREATE_NO_WINDOW, capture_output=True)
    print((result.stdout + result.stderr).decode("utf8", errors="replace").strip(), flush=True)
    result.check_returncode()


def validate(app):
    manifest = json.loads((app / ".runtime/com.screenlingo.desktop.json").read_text("utf8"))
    assert manifest["allowed_origins"] == [ORIGIN]
    assert Path(manifest["path"]).samefile(app / ".runtime/ScreenLingoHost.exe")
    with ZipFile(build.INSTALLER) as package:
        assets = set(package.namelist())
        actual = {p.relative_to(app).as_posix() for p in app.rglob("*") if p.is_file()}
        assert actual - assets == {".runtime/com.screenlingo.desktop.json"} and not assets - actual
        for entry in package.infolist():
            with package.open(entry) as src, (app / entry.filename).open("rb") as dest:
                assert file_digest(src, "sha256").digest() == file_digest(dest, "sha256").digest(), entry.filename
        print(f"PASS  {len(assets)} extracted files match build, only the generated manifest is extra")
    with native(app) as proc:
        send(proc, type="models", action="list")
        reply = receive(proc)
        assert len(reply["models"]) == 5 and all(m["state"] == "empty" for m in reply["models"])
        assert reply["folder"] == str(Path(isolated(app)["LOCALAPPDATA"]) / "ScreenLingo/Models")
        send(proc, type="models", action="devices")
        devices = receive(proc)["devices"]
        print("Vulkan devices:", devices, flush=True)
        if devices:
            choice = list(devices)[-1]
            send(proc, type="models", action="backend", value=choice)
            assert receive(proc)["backend"] == choice
        send(proc, type="models", action="backend", value="cpu")
        assert receive(proc)["backend"] == "cpu"
    with native(app) as proc:
        send(proc, type="models", action="inventory")
        assert receive(proc) == dict(type="inventory", installed=[], backend="cpu")
    print("PASS  native host binary, empty library and saved processor selection")
    run_python(app, """
import sys, pathlib, os
root = pathlib.Path.cwd()
assert all(pathlib.Path(p).is_relative_to(root) for p in sys.path), sys.path
sys.path.insert(0, str(root))
from windows.desktop.bridge import DesktopModels
from host import provider, speech, parakeet
import numpy, psutil, onnxruntime, faster_whisper, ctranslate2, tokenizers, sherpa_onnx
print("PASS  isolated Python, Windows API adapter, speech runtime and libraries")
print(sys.version, numpy.__version__, onnxruntime.__version__, ctranslate2.__version__)
""")
    subprocess.run([app / "engine/llama-server.exe", "--version"], env=isolated(app), check=True,
                   cwd=app.parent, creationflags=subprocess.CREATE_NO_WINDOW)


def unpack():
    work = Path(mkdtemp(prefix="全新 测试-", dir=build.BUILD))
    app = work / "ScreenLingo"
    print("Validation folder:", work, flush=True)
    inspector = work / "InspectSetup.exe"
    build.compile_cs(inspector, [build.SRC / "Setup.cs", Path(__file__).with_name("InspectSetup.cs")],
                     main="InspectSetup", setup=True)
    result = subprocess.run([inspector, app, work], cwd=work, creationflags=subprocess.CREATE_NO_WINDOW)
    if result.returncode:
        print((work / "error.txt").read_text(encoding="utf-8"))
        result.check_returncode()
    return app


if __name__ == "__main__":
    application = unpack()
    validate(application)
    print("Verified", build.INSTALLER.name, flush=True)
