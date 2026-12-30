"""Breeze Blue HTTPS client. Only this module handles the Windows credential."""
import ctypes
import http.client
import json
import logging
import math
import re
import socket
import time
import uuid
from contextlib import contextmanager
from ctypes import wintypes
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urlencode

from ..server.catalog import BREEZE_ONLINE
from ..server.voices import InvalidInput

TARGET = "DSS-Voice-BreezeBlue"
INVALID_REPLY = "Breeze 在线返回的数据不完整，请稍后重新测试连接。"


class AccountError(InvalidInput):
    """Account-wide failures must propagate even during an optional lookup."""


class CredentialError(AccountError):
    pass


class VoiceNotFound(InvalidInput):
    pass


def voice_items(rows, source=None):
    items = {}
    for item in rows:
        kind = item.get("voice_type")
        if kind not in ("default", "personal") or (source and kind != source):
            continue
        key, name, language = item["voice_id"], item["name"], item["language_code"]
        if (isinstance(key, str) and 0 < len(key) <= 200 and key.isprintable() and key not in (".", "..")
                and isinstance(name, str) and name.strip() and isinstance(language, str)
                and re.fullmatch("[a-z]{2}", language)):
            items[key] = {"name": name[:100], "language": language, "type": kind}
    return items


class _Credential(ctypes.Structure):
    # The portion of CREDENTIALW through CredentialBlob.
    _fields_ = [("flags", wintypes.DWORD), ("kind", wintypes.DWORD),
                ("target", wintypes.LPWSTR), ("comment", wintypes.LPWSTR), ("last", wintypes.FILETIME),
                ("size", wintypes.DWORD), ("blob", ctypes.c_void_p)]


def credential(target=TARGET, *, with_version=False):
    credential_ptr = ctypes.POINTER(_Credential)()
    win = ctypes.WinDLL("Advapi32.dll", use_last_error=True)
    win.CredReadW.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(type(credential_ptr)))
    win.CredReadW.restype = wintypes.BOOL
    win.CredFree.argtypes = (ctypes.c_void_p,)
    win.CredFree.restype = None
    if not win.CredReadW(target, 1, 0, ctypes.byref(credential_ptr)):  # CRED_TYPE_GENERIC
        raise CredentialError(f"请在 Windows 凭据管理器中配置普通凭据 {target}。")
    try:
        record = credential_ptr.contents
        if record.blob and 0 < record.size <= 2560 and record.size % 2 == 0:
            value = ctypes.string_at(record.blob, record.size).decode("utf-16-le", "replace").rstrip("\0")
            if re.fullmatch(r"[!-~]+", value):
                if with_version:
                    return value, record.last.dwHighDateTime << 32 | record.last.dwLowDateTime
                return value
        raise CredentialError(f"{target} 凭据格式无效，请在 Windows 凭据管理器中更新。")
    finally:
        win.CredFree(credential_ptr)


def credit(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise InvalidInput(INVALID_REPLY)
    return max(0, value)


def retry_seconds(value):
    try:
        delay = int(value) if value.isdigit() else parsedate_to_datetime(value).timestamp() - time.time()
        return max(1, math.ceil(delay))
    except (ValueError, TypeError, OverflowError, OSError):
        return 60


class Limited(AccountError):
    def __init__(self, seconds):
        self.seconds = seconds
        super().__init__(f"Breeze 在线暂时限流，请在 {seconds} 秒后再试。")


class Client:
    def __init__(self):
        self._key = credential()
        self._socket = None

    def interrupt(self):
        # Closing HTTPConnection alone cannot unblock a response already being read.
        sock = self._socket
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    @contextmanager
    def request(self, path, body=None, before_send=None, content_type="application/json"):
        headers = {"xi-api-key": self._key}
        payload = None
        if body is not None:
            payload = body if isinstance(body, bytes) else json.dumps(body, ensure_ascii=False).encode()
            headers["Content-Type"] = content_type
        conn = http.client.HTTPSConnection("api.breeze.blue", timeout=12)
        try:
            conn.connect()
            self._socket = conn.sock
            if payload:
                conn.sock.settimeout(120 if path == "voice-previews/clone" else 60)
                before_send()
            conn.request("POST" if payload else "GET", "/v1/" + path, payload, headers)
            with conn.getresponse() as response:
                if response.status == 403 and path.startswith("voice-previews/"):
                    raise InvalidInput("Breeze 拒绝了音色操作，请检查个人音色名额和平台验证要求。")
                if response.status in (401, 403):
                    raise CredentialError("Breeze 凭据无效或没有访问权限，请检查后重新测试。")
                if response.status == 402:
                    raise AccountError("Breeze 余额或密钥额度不足，请在模型库核对。")
                if response.status == 429 or (response.status == 503 and response.getheader("Retry-After")):
                    raise Limited(retry_seconds(response.getheader("Retry-After", "")))
                if response.status == 404 and path.startswith("voices/"):
                    raise VoiceNotFound("该在线音色已不可用，请重新选择。")
                if response.status in (400, 404, 422) and path.startswith("voice-previews/"):
                    raise InvalidInput("Breeze 无法处理这份录音或预览，请核对录音、语言和预览有效期。")
                if response.status in (400, 404, 422):
                    raise InvalidInput("Breeze 不接受当前请求，请核对模型、语言和音色。")
                if response.status != 200:
                    raise InvalidInput(f"Breeze 服务暂不可用（HTTP {response.status}），未自动重试。")
                yield response
        except (OSError, http.client.HTTPException):
            raise InvalidInput("Breeze 在线连接中断或超时，未自动重试。已提交的生成可能计费。") from None
        finally:
            self._socket = None
            conn.close()

    @staticmethod
    def read_json(response):
        try:
            return json.loads(response.read(2 * 1024 * 1024))
        except (ValueError, RecursionError):
            raise InvalidInput(INVALID_REPLY) from None

    def get(self, path):
        started = time.monotonic()
        try:
            with self.request(path) as response:
                return self.read_json(response)
        except VoiceNotFound:
            raise
        except InvalidInput as error:
            # Never log the URL, query, headers, response or exception text.
            category = path.partition("?")[0].partition("/")[0]
            cause = error.__context__ or error
            logging.getLogger(__name__).warning("Breeze %s %.0f ms %s", category,
                                                (time.monotonic() - started) * 1000, type(cause).__name__)
            raise

    def _optional(self, path, decode):
        try:
            return decode(self.get(path))
        except (AccountError, VoiceNotFound):
            raise
        except (InvalidInput, KeyError, TypeError, AttributeError, OverflowError):
            return None

    def key_info(self):
        key = self.get("api-keys/current")["api_key"]
        if key.get("status") not in ("active", "expiring"):
            raise CredentialError("Breeze 凭据未启用。")
        identity = key["id"]
        if not isinstance(identity, str) or not re.fullmatch(r"[-A-Za-z0-9_]{1,128}", identity):
            raise InvalidInput(INVALID_REPLY)
        remaining = key["credit_remaining"]
        return {"id": identity, "remaining": None if remaining is None else credit(remaining)}

    def balance(self):
        key = self.key_info()
        balance = self.get("balance")
        return {**key, "balance": credit(balance["balance"]), "pending": balance.get("settlement_pending") is True}

    def inspect(self):
        account = self.balance()
        rights = self.get("entitlements")
        models = {}
        for model in self.get("models"):
            key = model["model_id"]
            if key in BREEZE_ONLINE:
                languages = [lang["language_id"] for lang in model["languages"]]
                models[key] = [lang for lang in languages if re.fullmatch("[a-z]{2}", lang)]
        return {**account, "models": {k: v for k, v in models.items() if v}, "slots": rights.get("saved_voice_limit"),
                "commercial": rights["commercial_use_allowed"] is True}

    def voice_page(self, number, source="default"):
        if source not in ("default", "personal"):
            raise InvalidInput("请选择个人音色或官方音色。")
        query = urlencode({"voice_type": source, "page_size": 100, "page": number})
        page = self.get("voices?" + query)
        size, total = page["page_size"], page["total"]
        if (type(size) is not int or not 1 <= size <= 100 or type(total) is not int or total < 0
                or page["page"] != number or not isinstance(page["voices"], list)):
            raise InvalidInput(INVALID_REPLY)
        return {"voices": voice_items(page["voices"], source), "page": number,
                "pages": max(1, (total + size - 1) // size), "total": total}

    def saved_voices(self, choices):
        catalog = {}
        for key in {pair["voice"] for pair in choices.values()}:
            if not key or key in (".", "..") or len(key) > 200 or not key.isprintable():
                continue
            try:
                # None marks a saved but unverified voice. A confirmed 404 stays absent.
                catalog[key] = self._optional("voices/" + quote(key, safe=""),
                                             lambda item: voice_items([item]).get(key))
            except VoiceNotFound:
                continue
        return catalog

    def check_slot(self):
        limit = self.get("entitlements")["saved_voice_limit"]
        used = self.get("voices?voice_type=personal&page_size=1&page=1")["total"]
        if type(limit) is not int or type(used) is not int or limit < 0 or used < 0:
            raise InvalidInput(INVALID_REPLY)
        if used >= limit:
            raise InvalidInput("Breeze 个人音色名额已满，可直接选择已有音色。")

    def clone(self, recording, language, before_send):
        boundary = uuid.uuid4().hex
        start = b"--" + boundary.encode()
        field = b""
        if language == "zh":
            field = start + b'\r\nContent-Disposition: form-data; name="reference_language_code"\r\n\r\nzh\r\n'
        data = (field + start + b'\r\nContent-Disposition: form-data; name="files"; filename="reference.wav"\r\n'
                b'Content-Type: audio/wav\r\n\r\n' + recording + b"\r\n" + start + b"--\r\n")
        with self.request("voice-previews/clone", data, before_send, "multipart/form-data; boundary=" + boundary) as res:
            result = self.read_json(res)
        key = result["generated_voice_id"]
        if not isinstance(key, str) or not re.fullmatch(r"[-A-Za-z0-9_]{1,200}", key):
            raise InvalidInput(INVALID_REPLY)
        return result

    def preview_audio(self, key, deliver):
        with self.request(f"voice-previews/{key}/stream?output_format=pcm") as response:
            self.read_pcm(response, deliver)

    def save_preview(self, key, name, language, before_send):
        payload = {"voice_name": name, "language_code": language}
        with self.request(f"voice-previews/{key}/save", payload, before_send) as res:
            saved = self.read_json(res)
        items = voice_items([{"voice_type": "personal", **saved}], "personal")
        if not items:
            raise InvalidInput("平台已返回保存结果，请先在个人音色中核对，避免重复保存。")
        return next(iter(items.items()))

    def usage(self, identity):
        query = urlencode({"days": 30, "api_key_id": identity, "page_size": 1})
        return self._optional("usage?" + query, lambda data: credit(data["summary"]["total_cost"]))

    def generate(self, model, voice, language, text, direction, deliver, before_send):
        payload = {"model_id": model, "language_code": language, "text": text,
                   "voice_settings": {"use_speaker_boost": True, "guidance_scale": 1.0}}
        if direction:
            payload["instructions"] = direction
        path = "text-to-speech/" + quote(voice, safe="") + "/stream?output_format=pcm"
        with self.request(path, payload, before_send) as response:
            self.read_pcm(response, deliver)

    @staticmethod
    def read_pcm(response, deliver):
        if response.headers.get_content_type() != "audio/pcm":
            raise InvalidInput("Breeze 未返回预期的 PCM 语音。")
        tail = b""
        while chunk := response.read1(16384):
            pcm = tail + chunk
            end = len(pcm) & ~1
            if end:
                deliver(pcm[:end])
            tail = pcm[end:]
        if tail or response.length:
            raise InvalidInput("Breeze 返回的语音不完整，未保存残缺文件。")
