"""OpenAI-compatible text translation with per-user Windows credentials."""

from concurrent.futures import CancelledError, Future
from contextlib import closing, suppress
import ctypes as c
from ctypes import wintypes as w
from http.client import HTTPException, HTTPSConnection
import json
import re
import socket
from threading import Event, Thread
from time import perf_counter
from urllib.parse import quote, unquote, urlsplit
from uuid import uuid4

from host.models import HostError, instructions


TIMEOUT = 20
ROUTE = "/chat/completions"
CRED_TYPE_GENERIC = 1
CRED_PERSIST_LOCAL_MACHINE = 2
ERROR_NOT_FOUND = 1168


class _Credential(c.Structure):
    _fields_ = [
        ("Flags", w.DWORD), ("Type", w.DWORD), ("TargetName", w.LPWSTR), ("Comment", w.LPWSTR),
        ("LastWritten", w.FILETIME), ("CredentialBlobSize", w.DWORD), ("CredentialBlob", w.LPBYTE),
        ("Persist", w.DWORD), ("AttributeCount", w.DWORD), ("Attributes", w.LPVOID),
        ("TargetAlias", w.LPWSTR), ("UserName", w.LPWSTR),
    ]


class _WindowsStore:
    def __init__(self):
        api = self.api = c.WinDLL("advapi32", use_last_error=True)
        pointer = c.POINTER(_Credential)
        api.CredReadW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, c.POINTER(pointer)]
        api.CredWriteW.argtypes = [pointer, w.DWORD]
        api.CredDeleteW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD]
        api.CredReadW.restype = api.CredWriteW.restype = api.CredDeleteW.restype = w.BOOL
        api.CredFree.argtypes = [w.LPVOID]
        api.CredFree.restype = None

    def read(self, name):
        entry = c.POINTER(_Credential)()
        if not self.api.CredReadW(name, CRED_TYPE_GENERIC, 0, c.byref(entry)):
            if c.get_last_error() == ERROR_NOT_FOUND:
                return None
            raise HostError("无法从 Windows 凭据管理器读取翻译配置。")
        try:
            cred = entry.contents
            return json.loads(c.string_at(cred.CredentialBlob, cred.CredentialBlobSize))
        finally:
            self.api.CredFree(entry)

    def write(self, name, profile):
        data = json.dumps(profile, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        blob = c.create_string_buffer(data)
        cred = _Credential(Type=CRED_TYPE_GENERIC, TargetName=name, UserName="ScreenLingo",
                           CredentialBlobSize=len(data), CredentialBlob=c.cast(blob, w.LPBYTE),
                           Persist=CRED_PERSIST_LOCAL_MACHINE)
        if not self.api.CredWriteW(c.byref(cred), 0):
            raise HostError("无法将翻译配置保存到 Windows 凭据管理器。")

    def delete(self, name):
        if not self.api.CredDeleteW(name, CRED_TYPE_GENERIC, 0):
            raise HostError("无法从 Windows 凭据管理器删除翻译配置。")


store = _WindowsStore()


def _name(provider):
    if not re.fullmatch(r"[0-9a-f]{32}:[0-9a-f]{32}", provider):
        raise HostError("请选择已保存的翻译接口。")
    return "ScreenLingo/Translation/" + provider.split(":")[0]


def _saved(provider):
    profile = store.read(_name(provider))
    if not profile or profile["id"] != provider:
        raise HostError("翻译接口配置已更改或不存在，请重新选择。")
    return profile


def _base_url(value):
    value = value.strip()
    try:
        url = urlsplit(value)
        port = url.port
        if (url.scheme != "https" or not url.hostname or url.username is not None
                or any(ch in value for ch in "?#\\") or any(ch.isspace() for ch in url.netloc)
                or any(unquote(part) in (".", "..") for part in url.path.split("/"))):
            raise ValueError
        host = url.hostname.encode("idna").decode("ascii")
    except ValueError:
        raise HostError("请填写 HTTPS 服务地址，去掉登录信息、相对路径、查询参数和片段。") from None
    if ":" in host:
        host = f"[{host}]"
    if port is not None and port != 443:
        host += f":{port}"
    path = url.path.rstrip("/").removesuffix(ROUTE).rstrip("/")
    return "https://" + host + quote(path, safe="/%:@!$&'()*+,;=")


def configure(message):
    kind = message["type"]
    provider = message.get("provider", "")
    previous = _saved(provider) if provider else None
    if kind == "apiDelete":
        store.delete(_name(provider))
        return {"type": "apiDeleted"}

    base = _base_url(message["baseUrl"])
    model = message["model"].strip()
    if not model:
        raise HostError("请填写翻译模型名。")
    key = message["apiKey"].strip()
    if not key:
        if previous is None:
            raise HostError("请填写 API Key。")
        if previous["baseUrl"] != base:
            raise HostError("服务地址已更改，请为新地址重新填写 API Key。")
        key = previous["apiKey"]
    if not re.fullmatch(r"[!-~]+", key):
        raise HostError("请检查 API Key 是否包含空格、换行或非英文字符。")
    profile = dict(baseUrl=base, model=model)
    if kind == "apiTest":
        start = perf_counter()
        text = _translate(dict(profile, apiKey=key), "The computer is ready.", "en", "zh-Hans", "general", "")
        return dict(type="apiTested", translation=text, elapsedMs=round((perf_counter() - start) * 1000))

    target = provider.split(":")[0] if provider else uuid4().hex
    profile["id"] = target + ":" + uuid4().hex
    store.write(_name(profile["id"]), dict(profile, apiKey=key))
    return dict(type="apiSaved", profile=profile)


def translate(provider: str, text, source, target, domain, terms, *, done=None) -> str:
    return _translate(_saved(provider), text, source, target, domain, terms, done)


def _translation(response):
    if response.status != 200:
        status = response.status
        if 300 <= status < 400:
            raise HostError("翻译接口要求跳转，已停止请求。请直接填写最终 HTTPS 服务地址。")
        if status in (401, 403):
            raise HostError(f"翻译接口拒绝访问（HTTP {status}），请检查 API Key 和模型权限。")
        if status == 429:
            raise HostError("翻译接口已限流或额度不足（HTTP 429）。")
        raise HostError(f"翻译接口返回 HTTP {status}，请检查服务地址、模型名和服务状态。")
    try:
        choice = json.load(response)["choices"][0]
        content = choice["message"]["content"]
    except (ValueError, TypeError, KeyError, IndexError):
        raise HostError("翻译接口响应格式不正确，请确认服务支持 Chat Completions。") from None
    if (not isinstance(content, str) or not content.strip()
            or choice.get("finish_reason") in ("length", "content_filter", "tool_calls", "function_call")):
        raise HostError("翻译接口未返回完整的文字译文，请检查模型设置。")
    return content.strip()


def _translate(profile, text, source, target, domain, terms, done=None):
    url = urlsplit(profile["baseUrl"])
    messages = [dict(role="system", content=instructions(text, source, target, domain, terms)),
                dict(role="user", content=text)]
    payload = json.dumps(dict(model=profile["model"], messages=messages, stream=False),
                         ensure_ascii=False).encode("utf-8")
    headers = {"Authorization": "Bearer " + profile["apiKey"], "Content-Type": "application/json"}

    # Socket timeouts alone restart on each read. Bound the entire exchange,
    # including DNS and the TLS handshake, and stop a trickling response.
    deadline = perf_counter() + TIMEOUT
    result = Future()
    # A stop, seek or provider switch can also wake the waiting job.
    done = done or Event()
    sock = None

    def request():
        nonlocal sock
        try:
            with closing(HTTPSConnection(url.netloc, timeout=TIMEOUT)) as client:
                client.connect()
                sock = client.sock
                if done.is_set() or perf_counter() >= deadline:
                    return  # A late connection must never send a billable request.
                client.request("POST", url.path + ROUTE, payload, headers)
                with client.getresponse() as response:
                    translation = _translation(response)
        except Exception as error:
            result.set_exception(error)
        else:
            result.set_result(translation)
        finally:
            done.set()

    Thread(target=request, daemon=True).start()
    try:
        signalled = done.wait(deadline - perf_counter())
        if signalled and result.done():
            return result.result()
        done.set()
        if sock is not None:
            with suppress(OSError):  # The worker may already have closed the socket.
                sock.shutdown(socket.SHUT_RDWR)
        if signalled and perf_counter() < deadline:
            raise CancelledError
        raise TimeoutError
    except TimeoutError:
        raise HostError(f"翻译接口请求超时（{TIMEOUT:g} 秒），请检查网络或服务状态。") from None
    except (HTTPException, OSError, ValueError):
        raise HostError("无法连接翻译接口，请检查服务地址、网络和 HTTPS 证书。") from None
