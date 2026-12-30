"""Shared text validation, streaming and WAV output for the selected engine."""
import io
import re
import time
import unicodedata
import wave
from contextlib import nullcontext

from ..server import moss_cloud, online, voices
from ..server.catalog import MODELS, MOSS_ONLINE, MOSS_VARIANTS, ONLINE
from ..server.voices import InvalidInput
from . import drama, kitten, ming, moss

SAMPLE = "欢迎回来。窗边那本书，还翻在昨天那一页呢。"


class Cancelled(Exception):
    pass


def release(keep=None):
    for key, engine in (("kitten", kitten), ("drama3-w4a8", drama)):
        if key != keep:
            engine.release()
    if keep not in MOSS_VARIANTS:
        moss.release()


def phrases(text):
    # Kitten's default 380-character chunk is longer than the entire demo input.
    parts = re.split(r'(?<=[。！？!?…])(?=[^。！？!?…”’」』])|(?<=\.)\s+|\n+', text)
    pending = ""
    for part in parts:
        pending += part
        if len(pending.strip()) >= 4:
            yield pending.strip()
            pending = ""
    if pending.strip():
        yield pending.strip()


def validate(data):
    key = data.get("model")
    if not isinstance(key, str) or key not in MODELS:
        raise InvalidInput("模型不可用，请刷新试听室。")
    text = data.get("text")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 120 or "\x00" in text:
        raise InvalidInput("请填写 1 至 120 字的试听台词。")
    direction = data.get("performance")
    if direction is not None and (
        not isinstance(direction, str) or len(direction) > 120
        or any(unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Zl", "Zp") for ch in direction)
    ):
        raise InvalidInput("表演控制请写在一行内，最多 120 字，不含控制字符。")
    if key in ONLINE:
        if any(unicodedata.category(ch) == "Cs" for ch in text):
            raise InvalidInput("台词包含无效字符。")
        if key in MOSS_ONLINE:
            if not moss_cloud.valid_choice(data.get("voice")):
                raise InvalidInput("请选择 MOSS 在线音色。")
        elif not online.valid_choice(data.get("voice")):
            raise InvalidInput("请选择 Breeze 在线音色。")
        reference = None
    else:
        voice = data.get("voice", voices.DEFAULT)
        if voice is not None:
            voices.usage(voice, purpose="local")
        reference = voices.reference(voice)
    return key, text.strip(), reference, (direction or "").strip()


def synthesize(data, emit=None, stop=None, *, want_wav=True):
    if isinstance(data.get("clone"), online.Clone):
        key, text, reference, direction = data["model"], "", None, ""
    else:
        key, text, reference, direction = validate(data)
    import numpy as np

    def check():
        if stop is not None and stop.is_set():
            raise Cancelled

    audible = False
    buf = io.BytesIO() if want_wav else None
    with (wave.open(buf, "wb") if want_wav else nullcontext()) as wav:
        if wav is not None:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))

        def write_pcm(pcm):
            check()
            if wav is not None:
                wav.writeframesraw(pcm)
            if emit is not None:
                emit(pcm)

        def deliver(samples, rate):
            nonlocal audible
            samples = np.asarray(samples, dtype=np.float32)
            if rate != 24000 or samples.ndim != 1 or not samples.size or not np.isfinite(samples).all():
                raise RuntimeError("Invalid audio")
            audible = audible or np.abs(samples).max() >= .0001
            write_pcm((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())

        stream_rate = None

        def receive(pcm, rate=24000):
            nonlocal audible, stream_rate
            if stream_rate is None:
                stream_rate = rate
                if wav is not None:
                    wav.setframerate(rate)
                if emit is not None and key in MOSS_ONLINE:
                    emit({"sampleRate": rate})
            elif rate != stream_rate:
                raise InvalidInput("在线音频的采样率发生变化，已停止播放。")
            samples = np.frombuffer(pcm, dtype="<i2")
            audible = audible or samples.min() < -3 or samples.max() > 3
            write_pcm(pcm)

        check()
        if reference is not None:
            path, transcript, _ = reference
        release(keep=key)
        if key in ONLINE:
            started = time.monotonic()
            try:
                online.for_model(key).generate(data, text, direction, receive, stop, check)
            except InvalidInput:
                check()
                raise
            loading, elapsed = 0, time.monotonic() - started
        elif key == "kitten":
            loading = elapsed = 0
            for phrase in phrases(text) if emit is not None else [text]:
                check()
                samples, rate, load, duration = kitten.generate(phrase, path, transcript, stop)
                deliver(samples, rate)
                loading += load
                elapsed += duration
        elif key in MOSS_VARIANTS:
            loading, elapsed = moss.generate(key, text, path, deliver, check)
        elif key == "drama3-w4a8":
            loading, elapsed = drama.generate(text, path, transcript, deliver, check)
        elif key.startswith("ming-"):
            loading, elapsed = ming.generate(key, text, path, transcript, direction, deliver, check)
        else:
            from . import breeze
            loading, elapsed = breeze.generate(key, text, path, transcript, deliver, performance=direction)
        check()
        if not audible:
            raise RuntimeError("Empty audio")
    return (buf.getvalue() if want_wav else None), round(loading, 4), round(elapsed, 4)
