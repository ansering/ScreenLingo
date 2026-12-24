"""Local opt-in for the text engine bundled with this PC's Ollama installation."""

import json
import os
from pathlib import Path
import shutil

HY_MT = "Hy-MT3-1.8B-Q8_0.gguf"


def enabled(data):
    # A per-process selection also lets the acceptance suite compare both paths
    # without changing the installation used by the user's browser.
    mode = os.environ.get("SCREENLINGO_TRANSLATOR")
    return mode == "text" if mode else (data / "ollama-text.enabled").is_file()


def ollama_weights(data, model):
    name, tag = model.split(":")
    store = data / "ollama-models"
    manifest = store / "manifests/registry.ollama.ai/library" / name / tag
    layers = json.loads(manifest.read_text("utf8"))["layers"]
    digest = next(layer["digest"] for layer in layers
                  if layer["mediaType"] == "application/vnd.ollama.image.model")
    return store / "blobs" / digest.replace(":", "-")


def command(data, model, address, key):
    weights = data / HY_MT if model == HY_MT else ollama_weights(data, model)
    root = Path(shutil.which("ollama")).parent / "lib/ollama"
    return server_command(root, weights, model == HY_MT, address, key, "cuda")


def engine_environment(root, backend):
    env = dict(os.environ)
    if backend == "cpu":
        env.pop("GGML_BACKEND_PATH", None)
    else:
        api = "cuda" if backend == "cuda" else "vulkan"
        folder = root / ("cuda_v12" if api == "cuda" else "vulkan")
        env["GGML_BACKEND_PATH"] = str(folder / ("ggml-" + api + ".dll"))
        env["PATH"] = os.pathsep.join([str(folder), str(root), os.environ["PATH"]])
    return env


def server_command(root, weights, hy, address, key, backend):
    template = ["--jinja"] if hy else ["--no-jinja", "--chat-template", "chatml"]
    host, port = address.split(":")
    # Only this child receives the temporary credential. Never put it in argv.
    env = engine_environment(root, backend)
    env["LLAMA_API_KEY"] = key
    if backend == "cpu":
        device = ["--device", "none", "-ngl", "0", "--threads", "4"]
    else:
        device = ["--device", "CUDA0" if backend == "cuda" else backend, "-ngl", "all"]
    args = [
        str(root / "llama-server.exe"), "--model", str(weights), "--host", host, "--port", port,
        "--offline", "--no-ui", "--no-mmproj", "--no-warmup", "-c", "2048", "-np", "1",
        "-b", "512", "-ub", "512", "--flash-attn", "auto", *template,
        "--context-shift", "--keep", "4", "--fit", "off",
        *device, "--load-mode", "none",
        "--no-log-prefix", "--no-log-timestamps",
    ]
    return args, env


def completion(content):
    # The model's single-turn template and parameters, plus the repetition
    # penalty measured against this installation's Ollama chat results.
    return dict(prompt=f"<start_of_turn>user\n{content}<end_of_turn>\n<start_of_turn>model\n",
                temperature=0, stop=["<end_of_turn>"], top_k=64, top_p=0.95,
                repeat_penalty=1.1, repeat_last_n=64, min_p=0)


def hy_completion(prompt):
    return dict(prompt=prompt, stop=["<｜hy_place▁holder▁no▁2｜>"], temperature=0, top_k=20,
                top_p=.6, repeat_penalty=1.05, min_p=0, seed=42, n_predict=256)
