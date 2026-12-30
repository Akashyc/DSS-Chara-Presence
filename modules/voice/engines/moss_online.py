"""MOSS speech API. Use existing cloud voice IDs and keep the returned sample rate."""
import http.client
import io
import json
import socket
import time
import wave
from contextlib import contextmanager
from urllib.parse import urlencode

from ..server.catalog import MOSS_ONLINE
from ..server.voices import InvalidInput
from . import breeze_blue

TARGET = "DSS-Voice-MOSS"
INVALID_REPLY = "MOSS 在线返回的数据不完整，请重新测试连接。"
INVALID_AUDIO = "MOSS 返回的语音格式不支持或音频不完整，未保存文件。"
MAX_AUDIO = 32 * 1024 * 1024
MAX_JSON = 4 * 1024 * 1024
VOICE_PAGE_SIZE = 50


class ListUnavailable(InvalidInput):
    """Temporary failure of one read-only MOSS endpoint."""

    def __init__(self, message, *, retry=False):
        super().__init__(message)
        self.retry = retry


def _read(response, limit, error):
    data = response.read(limit + 1)
    if len(data) > limit or response.length:
        raise InvalidInput(error)
    return data


def _check_format(rate, channels, bits):
    if not 8000 <= rate <= 96000 or channels not in (1, 2) or bits != 16:
        raise InvalidInput(INVALID_AUDIO)


def _mono(pcm, channels):
    if channels == 1:
        return pcm
    import numpy as np

    stereo = np.frombuffer(pcm, dtype="<i2").reshape(-1, 2)
    return stereo.mean(axis=1, dtype=np.float32).astype("<i2").tobytes()


def _read_pcm(response, deliver):
    content_type = response.headers.get_content_type()
    if content_type not in ("audio/pcm", "audio/x-pcm") and not (
            content_type == "application/octet-stream" and "X-Sample-Rate" in response.headers):
        raise InvalidInput(INVALID_AUDIO)
    # These are also the defaults used by the official MOSS playground PCM player.
    try:
        rate = int(response.headers.get("X-Sample-Rate", "48000"))
        channels = int(response.headers.get("X-Channels", "1"))
        bits = int(response.headers.get("X-Bit-Depth", "16"))
    except ValueError:
        raise InvalidInput(INVALID_AUDIO) from None
    _check_format(rate, channels, bits)
    total, tail = 0, b""
    while chunk := response.read1(16384):
        total += len(chunk)
        if total > MAX_AUDIO:
            raise InvalidInput(INVALID_AUDIO)
        pcm = tail + chunk
        end = len(pcm) - len(pcm) % (2 * channels)
        if end:
            deliver(_mono(pcm[:end], channels), rate)
        tail = pcm[end:]
    if not total or tail or response.length:
        raise InvalidInput(INVALID_AUDIO)


def _read_wav(response, deliver):
    raw = _read(response, MAX_AUDIO, INVALID_AUDIO)
    if len(raw) < 44 or int.from_bytes(raw[4:8], "little") + 8 > len(raw):
        raise InvalidInput(INVALID_AUDIO)
    try:
        with wave.open(io.BytesIO(raw), "rb") as wav:
            rate, channels, frames = wav.getframerate(), wav.getnchannels(), wav.getnframes()
            _check_format(rate, channels, wav.getsampwidth() * 8)
            pcm = wav.readframes(frames + 1)  # Include any partial frame in the size check.
    except (wave.Error, EOFError, RuntimeError):
        raise InvalidInput(INVALID_AUDIO) from None
    if not frames or len(pcm) != frames * channels * 2:
        raise InvalidInput(INVALID_AUDIO)
    deliver(_mono(pcm, channels), rate)


class Client:
    def __init__(self, key=None):
        self._key = breeze_blue.credential(TARGET) if key is None else key
        if not self._key or not self._key.isascii() or not self._key.isprintable() or " " in self._key:
            raise breeze_blue.CredentialError("MOSS 凭据格式无效，请检查后重新测试。")
        self._socket = None
        self._interrupted = False

    def interrupt(self):
        self._interrupted = True
        sock = self._socket
        if sock:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def _check(self):
        if self._interrupted:
            raise InvalidInput("已停止 MOSS 在线请求。")

    @contextmanager
    def _request(self, path, body=None, before_send=None):
        self._check()
        headers = {"Authorization": "Bearer " + self._key}
        payload = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            headers["Accept"] = "audio/" + body["response_format"]
            payload = json.dumps(body, ensure_ascii=False).encode()
        conn = http.client.HTTPSConnection("api.moss.cn", timeout=12)
        try:
            conn.connect()
            self._socket = conn.sock
            self._check()
            if payload:
                conn.sock.settimeout(60)
                before_send()
                self._check()
            # A second POST could bill the same text twice. Never retry or follow redirects.
            conn.request("POST" if payload else "GET", "/v1/" + path, payload, headers)
            with conn.getresponse() as response:
                if response.status in (401, 403):
                    raise breeze_blue.CredentialError("MOSS 凭据无效或没有访问权限，请检查后重新测试。")
                if response.status == 402:
                    raise breeze_blue.AccountError("MOSS 在线积分不足，请到官方控制台核对。")
                if response.status == 429:
                    raise breeze_blue.AccountError("MOSS 在线请求过于频繁，请稍后再试。")
                if response.status in (400, 404, 422):
                    raise InvalidInput("MOSS 未接受请求，请刷新模型和音色后重试。")
                if body is None and response.status in (502, 503, 504):
                    resource = "模型列表" if path == "models" else (
                        "私有音色列表" if path.startswith("audio/voices/private?") else "公开音色列表")
                    message = f"MOSS {resource}暂时无法读取（HTTP {response.status}），请稍后再试。"
                    raise ListUnavailable(message, retry=not response.headers.get("Retry-After"))
                if response.status != 200:
                    raise InvalidInput(f"MOSS 服务异常（HTTP {response.status}），未自动重试。")
                yield response
                self._check()
        except (OSError, http.client.HTTPException):
            self._check()
            message = "MOSS 在线连接中断或超时，未自动重试。"
            if body is None:
                raise ListUnavailable(message) from None
            raise InvalidInput(message + "已提交的生成可能计费。") from None
        finally:
            self._socket = None
            conn.close()

    def _list(self, path):
        for attempt in range(2):
            try:
                with self._request(path) as response:
                    raw = _read(response, MAX_JSON, INVALID_REPLY)
                break
            except ListUnavailable as error:
                if attempt or not error.retry:
                    raise
                time.sleep(0.5)
        try:
            page = json.loads(raw)
        except (ValueError, RecursionError):
            raise InvalidInput(INVALID_REPLY) from None
        if not isinstance(page, dict) or not isinstance(page.get("data"), list):
            raise InvalidInput(INVALID_REPLY)
        for row in page["data"]:
            if not isinstance(row, dict) or not isinstance(row.get("id"), str) or not 0 < len(row["id"]) <= 200:
                raise InvalidInput(INVALID_REPLY)
        return page

    def models(self):
        return {row["id"] for row in self._list("models")["data"] if row["id"] in MOSS_ONLINE}

    def voice_page(self, source="public", after=None, keyword=""):
        if source not in ("public", "private"):
            raise InvalidInput("请选择 MOSS 公开音色或私有音色。")
        if not isinstance(keyword, str) or len(keyword) > 200 or (keyword and not keyword.isprintable()):
            raise InvalidInput("请输入有效的 MOSS 音色名称或编号。")
        query = {"limit": VOICE_PAGE_SIZE}
        if after is not None:
            if not isinstance(after, str) or not 0 < len(after) <= 4096 or not after.isprintable():
                raise InvalidInput("MOSS 音色页码已失效，请重新查询。")
            query["after"] = after
        if keyword.strip():
            query["keyword"] = keyword.strip()
        page = self._list(f"audio/voices/{source}?" + urlencode(query))
        cursor = page.get("next_cursor") if page.get("has_more") else None
        if type(page.get("has_more")) is not bool or len(page["data"]) > VOICE_PAGE_SIZE:
            raise InvalidInput(INVALID_REPLY)
        if page["has_more"] and (not isinstance(cursor, str) or not 0 < len(cursor) <= 4096 or cursor == after):
            raise InvalidInput(INVALID_REPLY)
        voices = {}
        for row in page["data"]:
            key, name, language = row["id"], row.get("name"), row.get("language")
            if row.get("status", "ACTIVE") != "ACTIVE" or not key.isprintable():
                continue
            name = name.strip() if isinstance(name, str) else ""
            voices[key] = {"name": (name or key)[:100], "type": source,
                           "language": language[:40] if isinstance(language, str) else ""}
        return voices, cursor

    def generate(self, model, voice, text, deliver, before_send):
        if model not in MOSS_ONLINE or not isinstance(voice, str) or not voice.strip():
            raise InvalidInput("请选择可用的 MOSS 在线模型和音色。")
        stream = model != "moss-tts-1.0-pro"
        body = {"model": model, "input": text, "voice_id": voice, "response_format": "wav"}
        if stream:
            body.update(stream=True, response_format="pcm", stream_format="audio")

        def receive(pcm, rate):
            self._check()
            deliver(pcm, rate)
            self._check()

        with self._request("audio/speech", body, before_send) as response:
            if response.length is not None and response.length > MAX_AUDIO:
                raise InvalidInput(INVALID_AUDIO)
            if stream:
                _read_pcm(response, receive)
            else:
                _read_wav(response, receive)
