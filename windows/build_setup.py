"""Build a fresh-install, current-user ScreenLingo Windows x64 installer."""

import argparse
from hashlib import file_digest
import importlib.metadata as metadata
import json
from pathlib import Path
import os
import shutil
import struct
import subprocess
import sys
from urllib.request import urlopen
from zipfile import ZipFile, ZIP_DEFLATED


ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "windows/desktop"
BUILD = ROOT / ".lab/desktop-build"
DIST = ROOT / "dist"
VERSION = "0.8.0"
INSTALLER = DIST / f"ScreenLingo-{VERSION}-Setup-x64.exe"
FRAMEWORK = Path(os.environ["SystemRoot"]) / "Microsoft.NET/Framework64/v4.0.30319"
PAYLOAD = BUILD / "app.zip"
RUNTIME = Path(sys.base_prefix)
SITE = Path(sys.prefix) / "Lib/site-packages"
ENGINE = Path(shutil.which("ollama")).parent / "lib/ollama"
NOTICES = json.loads((SRC / "notices.json").read_text("utf8"))
PACKAGES = {
    "colorama", "ctranslate2", "faster-whisper", "flatbuffers", "numpy", "onnxruntime",
    "packaging", "protobuf", "psutil", "pyyaml", "sherpa-onnx", "sherpa-onnx-core",
    "tokenizers", "tqdm", "typing-extensions",
}


def fetch_notices():
    """Build machine only. Recipients never need to request notices over the network."""
    place = BUILD / "notices"
    place.mkdir(parents=True, exist_ok=True)
    for name, url in NOTICES.items():
        print("License:", name, flush=True)
        with urlopen(url, timeout=30) as response:
            (place / name).write_bytes(response.read())


def generate_metadata():
    png = (ROOT / "extension/icons/sl128.png").read_bytes()
    ico = struct.pack("<HHHBBBBHHII", 0, 1, 1, 128, 128, 0, 0, 1, 32, len(png), 22)
    (BUILD / "sl.ico").write_bytes(ico + png)
    (BUILD / "version.cs").write_text(
        'using System.Reflection;\n'
        '[assembly: AssemblyProduct("ScreenLingo")]\n'
        '[assembly: AssemblyTitle("ScreenLingo for Windows")]\n'
        f'[assembly: AssemblyVersion("{VERSION}.0")]\n', "ascii")


def compile_cs(output, sources, *, setup=False, wpf=True, main=None):
    args = [str(FRAMEWORK / "csc.exe"), "/nologo", "/platform:x64", "/optimize+",
            "/codepage:65001", "/target:" + ("winexe" if wpf and not main else "exe"),
            "/out:" + str(output), "/win32icon:" + str(BUILD / "sl.ico")]
    if wpf:
        args += ["/r:" + str(FRAMEWORK / "WPF" / (name + ".dll")) for name in
                 ("WindowsBase", "PresentationCore", "PresentationFramework")]
        args += ["/r:" + name + ".dll" for name in ("System.Xaml", "System.Web.Extensions",
                 "System.Windows.Forms", "System.IO.Compression", "System.IO.Compression.FileSystem",
                 "Microsoft.CSharp")]
        args.append("/resource:" + str(SRC / "setup.xaml") + ",setup.xaml")
    else:
        args.append("/d:SCREENLINGO_DESKTOP")
    if setup:
        args += ["/d:SETUP", "/resource:" + str(PAYLOAD) + ",app.zip"]
    if main:
        args.append("/main:" + main)
    args.extend(str(src) for src in [BUILD / "version.cs", *sources])
    subprocess.run(args, check=True, cwd=BUILD)


def offline_whisper(path):
    """Trim faster-whisper 1.2.1 for decoded PCM arrays and complete local directories.

    The extension already decodes audio. This variant contains neither the file/FFmpeg
    decoder nor the Hub download helpers. Preserve the upstream MIT notice.
    """
    code = path.read_text("utf8")
    if path.name == "__init__.py":
        return ("from faster_whisper.transcribe import WhisperModel\n"
                "from faster_whisper.version import __version__\n")
    if path.name == "audio.py":
        return "import numpy as np\n\n\ndef pad_or_trim(" + code.split("def pad_or_trim(", 1)[1]
    if path.name == "utils.py":
        before = code[:code.index("def download_model")].replace("import huggingface_hub\n", "")
        return before + code[code.index("def format_timestamp"):]
    if path.name == "transcribe.py":
        code = code.replace("import decode_audio, pad_or_trim", "import pad_or_trim")
        code = code.replace("import download_model, format_timestamp", "import format_timestamp")
        code = code.replace("        if not isinstance(audio, np.ndarray):\n"
                            "            audio = decode_audio(audio, sampling_rate=sampling_rate)\n", "")
        start = code.index("        elif os.path.isdir(model_size_or_path)")
        end = code.index("        self.model = ctranslate2.models.Whisper(", start)
        code = code[:start] + "        else:\n            model_path = model_size_or_path\n\n" + code[end:]
        start = code.index("        elif os.path.isfile(tokenizer_file)")
        end = code.index("        self.feat_kwargs", start)
        code = (code[:start] + "        else:\n"
                "            self.hf_tokenizer = tokenizers.Tokenizer.from_file(tokenizer_file)\n"
                + code[end:])
        assert "decode_audio(" not in code and "download_model(" not in code
    return code


def add_python(z):
    assert sys.version_info[:2] == (3, 11) and sys.maxsize > 2**32
    assert metadata.version("faster-whisper") == "1.2.1"
    for name in ("python.exe", "python311.dll", "python3.dll", "LICENSE.txt",
                 "vcruntime140.dll", "vcruntime140_1.dll"):
        z.write(RUNTIME / name, "runtime/" + name)
    z.writestr("runtime/python311._pth", ".\nDLLs\nLib\nLib\\site-packages\n")
    skip = {"__pycache__", "tests", "test", "idlelib", "tkinter", "venv", "turtledemo",
            "site-packages", "ensurepip", "lib2to3", "distutils", "__phello__"}
    for file in sorted((RUNTIME / "Lib").rglob("*.py")):
        path = file.relative_to(RUNTIME)
        if not skip.intersection(path.parts):
            z.write(file, "runtime/" + path.as_posix())
    for file in sorted((RUNTIME / "DLLs").iterdir()):
        if file.suffix.lower() in {".dll", ".pyd"} and not file.name.startswith(
                ("_test", "tcl", "tk", "_tk", "_ctypes_test")):
            z.write(file, "runtime/DLLs/" + file.name)

    packages = []
    for name in sorted(PACKAGES):
        dist = metadata.distribution(name)
        packages.append(f"{dist.name} {dist.version}")
        for file in sorted(dist.files):
            parts = file.parts
            if ".." in parts or "__pycache__" in parts:
                continue
            path = Path(dist.locate_file(file))
            target = "runtime/Lib/site-packages/" + path.relative_to(SITE).as_posix()
            if parts[0].endswith(".dist-info"):
                if path.name == "METADATA" or "licenses" in parts or path.name.startswith(("LICENSE", "LICENCE")):
                    z.write(path, target)
                continue
            if set(parts).intersection({"tests", "test", "include", "benchmarks", "datasets", "examples"}):
                continue
            if parts[0] == "onnxruntime" and parts[1] not in ("capi", "__init__.py", "LICENSE", "ThirdPartyNotices.txt"):
                continue
            if path.name.startswith("cudnn"):
                continue
            if parts[0] == "faster_whisper" and path.suffix == ".py":
                z.writestr(target, offline_whisper(path))
            elif path.suffix in (".py", ".pyd", ".dll") or path.name in ("LICENSE", "ThirdPartyNotices.txt"):
                z.write(path, target)
    z.writestr("licenses/python-packages.txt", "Python " + sys.version + "\n" + "\n".join(packages) + "\n")


def add_app(z):
    z.write(ROOT / "LICENSE", "LICENSE")
    z.write(BUILD / "ScreenLingo.exe", "ScreenLingo.exe")
    z.write(BUILD / "ScreenLingoHost.exe", ".runtime/ScreenLingoHost.exe")
    for pattern in ("host/*.py", "extension/*.js", "extension/*.css", "extension/*.html",
                    "extension/icons/*.png", "extension/vendor/*", "extension/manifest.json",
                    "windows/desktop/*.py", "windows/desktop/catalog.json"):
        for file in sorted(ROOT.glob(pattern)):
            dest = file.relative_to(ROOT).as_posix()
            if file.name == "manifest.json":
                manifest = json.loads(file.read_text("utf8"))
                manifest["version"] = VERSION
                z.writestr(dest, json.dumps(manifest, ensure_ascii=False, indent=2))
            elif file.name == "platform.js":
                code = file.read_text("utf8").replace("com.screenlingo.host", "com.screenlingo.desktop")
                z.writestr(dest, code.replace("const DESKTOP = false;", "const DESKTOP = true;"))
            elif file.name == "ui.css":
                z.writestr(dest, file.read_text("utf8") + "\n" + (SRC / "page/desktop.css").read_text("utf8"))
            else:
                z.write(file, dest)
    for suffix in ("html", "js", "css"):
        name = "models." + suffix
        z.write(SRC / "page" / name, "extension/" + name)
    for name in ("使用说明", "第三方组件"):
        text = (SRC / (name + ".txt")).read_text("utf8").replace("\n", "\r\n")
        z.writestr(name + ".txt", text.encode("utf-8-sig"))


def add_engine(z):
    for file in sorted(ENGINE.glob("*.dll")):
        z.write(file, "engine/" + file.name)
    for name in ("llama-server.exe", "vulkan/ggml-vulkan.dll"):
        z.write(ENGINE / name, "engine/" + name)
    for name in NOTICES:
        z.write(BUILD / "notices" / name, "licenses/" + name)
    z.write(SRC / "notices.json", "licenses/sources.json")


def check_payload():
    forbidden = {".onnx", ".gguf", ".bin", ".safetensors", ".npy", ".npz", ".pth", ".pt",
                 ".ckpt", ".tflite", ".wav", ".mp3", ".mp4", ".pyc", ".enabled", ".pem", ".key"}
    with ZipFile(PAYLOAD) as package:
        names = package.namelist()
        assert len(set(names)) == len(names)
        assert package.testzip() is None
        for name in names:
            assert Path(name).suffix.lower() not in forbidden, name
            assert not any(folder in Path(name).parts for folder in (".lab", "tests", "__pycache__", ".git")), name
            if name.endswith((".js", ".css", ".json", ".html", ".py", ".txt")):
                data = package.read(name)
                assert str(ROOT).encode() not in data and os.environ["USERPROFILE"].encode() not in data, name
        print(len(names), "entries,", sum(f.file_size for f in package.infolist()), "bytes uncompressed")
        print("No model, recording, local marker or developer directory in payload.")


def build():
    BUILD.mkdir(parents=True, exist_ok=True)
    DIST.mkdir(exist_ok=True)
    generate_metadata()
    compile_cs(BUILD / "ScreenLingoHost.exe", [ROOT / "windows/NativeHost.cs"], wpf=False)
    compile_cs(BUILD / "ScreenLingo.exe", [SRC / "Setup.cs"])
    with ZipFile(PAYLOAD, "w", compression=ZIP_DEFLATED, compresslevel=5) as z:
        add_app(z)
        add_python(z)
        add_engine(z)
    check_payload()
    compile_cs(INSTALLER, [SRC / "Setup.cs"], setup=True)
    with INSTALLER.open("rb") as stream:
        digest = file_digest(stream, "sha256").hexdigest()
    (DIST / (INSTALLER.name + ".sha256")).write_text(digest + "  " + INSTALLER.name + "\n", "ascii")
    print(INSTALLER.name, INSTALLER.stat().st_size, digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fetch-notices", action="store_true", help="fetch upstream license texts on this build machine")
    args = parser.parse_args()
    if args.fetch_notices:
        fetch_notices()
    build()
