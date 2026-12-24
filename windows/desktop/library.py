"""Per-user storage for models explicitly selected in the Windows edition."""

import hashlib
import json
import os
from pathlib import Path
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from uuid import uuid4


CATALOG = json.loads(Path(__file__).with_name("catalog.json").read_text("utf8"))
MODELS = {key: info for key, info in CATALOG.items() if info["kind"] != "component"}
VAD = CATALOG["vad"]["files"][0]
CHUNK = 256 * 1024


class DownloadError(Exception):
    pass


class Paused(Exception):
    pass


class SourceRedirect(HTTPRedirectHandler):
    """Only the model publishers and their HTTPS distribution hosts."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urlsplit(newurl)
        site = target.hostname or ""
        if (target.scheme != "https" or not (
                site in ("huggingface.co", "registry.ollama.ai", "raw.githubusercontent.com")
                or site.endswith((".hf.co", ".huggingface.co", ".r2.cloudflarestorage.com")))):
            raise DownloadError("文件跳转到了未列入清单的来源，下载已停止。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def source(asset, offset):
    headers = {"User-Agent": "ScreenLingo/0.8", "Accept-Encoding": "identity"}
    if offset:
        headers["Range"] = f"bytes={offset}-"
    request = Request(asset["url"], headers=headers)
    try:
        response = build_opener(SourceRedirect()).open(request, timeout=30)
    except HTTPError as exc:
        exc.close()
        raise DownloadError(f"下载来源返回 HTTP {exc.code}。请检查来源和网络后手动继续。") from None
    except URLError:
        raise DownloadError("无法连接模型来源，请检查网络后手动继续。") from None
    if offset or response.status == 206:
        expected = f'bytes {offset}-{asset["size"]-1}/{asset["size"]}'
        if response.status != 206 or response.headers.get("Content-Range") != expected:
            response.close()
            raise DownloadError("来源返回的续传位置不一致。已保留进度，可清除后重新下载。")
    return response


def files(key):
    info = MODELS[key]
    return info["files"] + ([VAD] if info["kind"] == "speech" else [])


def save_json(path, value):
    path.parent.mkdir(exist_ok=True, parents=True)
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False), "utf8")
    temp.replace(path)


def read_json(path):
    return json.loads(path.read_text("utf8")) if path.is_file() else {}


class Library:
    def __init__(self, state):
        self.state = Path(state)
        self.settings = self.state / "settings.json"

    def record(self, key):
        return self.state / (key + ".json")

    def folder(self):
        return Path(read_json(self.settings).get("folder", self.state / "Models"))

    def configure(self, **changes):
        save_json(self.settings, {**read_json(self.settings), **changes})

    def backend(self):
        return read_json(self.settings).get("backend", "cpu")

    def devices(self):
        return read_json(self.settings).get("devices", {})

    def directory(self, key):
        data = read_json(self.record(key))
        if data.get("ready"):
            return Path(data["path"])

    def available(self):
        return [key for key in MODELS if self.directory(key)]

    def snapshot(self):
        items = []
        for key, info in MODELS.items():
            meta = read_json(self.record(key))
            assets = files(key)
            total = sum(a["size"] for a in assets)
            done = 0
            state = "empty"
            if meta:
                if meta["ready"]:
                    state, done = "ready", total
                else:
                    state = "paused"
                    base = Path(meta["path"])
                    for a in assets:
                        for filename in (a["file"], a["file"] + ".part"):
                            path = base / filename
                            if path.is_file():
                                done += path.stat().st_size
            item = {k: v for k, v in info.items() if k != "files"}
            items.append(dict(**item, id=key, state=state, done=done, size=total,
                              location=meta.get("path", ""), filenames=[a["file"] for a in assets]))
        return dict(type="catalog", models=items, folder=str(self.folder()), backend=self.backend(), devices=self.devices(),
                    vadSource=CATALOG["vad"]["source"])

    def remove(self, key):
        # Each selection gets a unique managed folder. Do not recurse or touch the import source.
        assets = files(key)
        record = self.record(key)
        meta = read_json(record)
        base = Path(meta["path"])
        if (base.name != "ScreenLingo-" + key + "-" + meta["id"] or
                base.resolve() != base):
            raise DownloadError("文件夹与安装记录不符，未删除文件。")
        for asset in assets:
            for name in (asset["file"], asset["file"] + ".part"):
                (base / name).unlink(missing_ok=True)
        if base.is_dir() and not any(base.iterdir()):
            base.rmdir()
        record.unlink()

    def acquire(self, key, pause, report, imported=None):
        assets = files(key)
        record = self.record(key)
        meta = read_json(record)
        if not meta:
            suffix = uuid4().hex
            base = self.folder().resolve() / f"ScreenLingo-{key}-{suffix}"
            base.mkdir(parents=True)
            meta = dict(id=suffix, path=str(base), ready=False)
            save_json(record, meta)
        else:
            base = Path(meta["path"])
        total = sum(a["size"] for a in assets)
        complete = 0
        last = 0
        started = time.monotonic()
        received = 0

        def update(stage, current, filename, force=False):
            nonlocal last
            if pause.is_set():
                raise Paused
            now = time.monotonic()
            if force or now - last >= .25:
                last = now
                report(dict(type="progress", id=key, stage=stage, file=filename,
                            done=complete + current, size=total, rate=int(received / max(.01, now - started))))

        for asset in assets:
            name, size = asset["file"], asset["size"]
            final = base / name
            part = base / (name + ".part")
            saved = final if final.is_file() else part
            offset = saved.stat().st_size if saved.is_file() else 0
            local = None
            if imported:
                local = imported / name if imported.is_dir() else imported
                # The user can include the companion VAD file or request it from its publisher.
                if asset == VAD and not local.is_file():
                    local = None
            if saved == part and offset < size:
                stage = "copy" if local else "download"
                update(stage, offset, name, True)
                if local:
                    if not local.is_file() or local.stat().st_size != size:
                        raise DownloadError(f"导入文件缺失或大小不匹配：{name}。请按模型清单选择文件。")
                    stream = local.open("rb")
                    stream.seek(offset)
                else:
                    stream = source(asset, offset)
                with stream, part.open("ab") as output:
                    while chunk := stream.read(CHUNK):
                        if offset + len(chunk) > size:
                            raise DownloadError(f"{name} 大小超过清单。请检查来源。")
                        output.write(chunk)
                        offset += len(chunk)
                        received += len(chunk)
                        update(stage, offset, name)
            if offset != size:
                raise DownloadError(f"{name} 未传完，请手动继续。")
            update("verify", offset, name, True)
            digest = hashlib.sha256()
            with saved.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    digest.update(chunk)
                    if pause.is_set():
                        raise Paused
            if digest.hexdigest() != asset["sha256"]:
                raise DownloadError(f"{name} 校验未通过，未启用。请清除未完成的文件后重新获取。")
            if saved == part:
                part.replace(final)
            complete += size
        if key == "kotoba":
            # Match the two-layer alignment profile used by the tested Japanese recognizer.
            config = base / "config.json"
            data = read_json(config)
            data["alignment_heads"] = [[1, 11], [1, 16], [1, 17], [1, 8]]
            config.write_text(json.dumps(data), "utf8")
        save_json(record, {**meta, "ready": True})
