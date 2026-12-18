"""Local synthesis with a selected DSS reference voice."""
import io
import os
import re
import time
import wave
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from functools import cache
from multiprocessing import get_context

from catalog import HUB, KITTEN, MODELS, ROOT
import voices
from voices import InvalidInput

kitten_pool = None
kitten_pid = None
SAMPLE = "欢迎回来。窗边那本书，还翻在昨天那一页呢。"
os.environ.update(HF_HOME=str(ROOT / "hf"), TORCH_HOME=str(ROOT / "torch"),
                  HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  NUMBA_CACHE_DIR=str(ROOT / "numba"), OMP_NUM_THREADS="8",
                  TOKENIZERS_PARALLELISM="false")


@cache
def load_kitten():
    from kittenml import KittenTTS
    return KittenTTS(str(KITTEN), device="cpu", cache_dir=str(HUB))


def release_kitten():
    global kitten_pool, kitten_pid
    if kitten_pool is not None:
        kitten_pool.shutdown(wait=True)
        kitten_pool = kitten_pid = None


def kitten(text, path, transcript):
    start = time.perf_counter()
    engine = load_kitten()
    ready = time.perf_counter()
    try:
        samples = engine.generate(text, reference=str(path), reference_text=transcript,
                                  normalize=False)
    finally:
        # Kitten 0.9.9 keys both caches by path, which stays the same when the recording changes.
        engine._reference_cache.clear()
        engine.codec._ref_cache.clear()
    return samples, engine.sample_rate, ready - start, time.perf_counter() - ready


def run_kitten(text, path, transcript):
    # PyTorch can retain several GiB after deleting an engine. Exit the worker on model switch.
    global kitten_pool, kitten_pid
    start = time.perf_counter()
    try:
        if kitten_pool is None:
            kitten_pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
            kitten_pid = kitten_pool.submit(os.getpid).result()
        setup = time.perf_counter() - start
        samples, rate, loading, elapsed = kitten_pool.submit(kitten, text, path, transcript).result()
        return samples, rate, setup + loading, elapsed
    except BrokenProcessPool:
        release_kitten()
        raise


class Cancelled(Exception):
    pass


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
    return key, text.strip(), voices.reference(data.get("voice", voices.DEFAULT))


def synthesize(data, emit=None, stop=None):
    key, text, (path, transcript, _) = validate(data)
    import numpy as np

    def check():
        if stop is not None and stop.is_set():
            raise Cancelled

    audible = False
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, 24000, 0, "NONE", ""))

        def deliver(samples, rate):
            nonlocal audible
            check()
            samples = np.asarray(samples, dtype=np.float32)
            if rate != 24000 or samples.ndim != 1 or not samples.size or not np.isfinite(samples).all():
                raise RuntimeError("Invalid audio")
            audible = audible or np.abs(samples).max() >= .0001
            pcm = (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
            wav.writeframesraw(pcm)
            if emit is not None:
                emit(pcm)

        check()
        if key == "kitten":
            loading = elapsed = 0
            for phrase in phrases(text) if emit is not None else [text]:
                check()
                samples, rate, load, duration = run_kitten(phrase, path, transcript)
                deliver(samples, rate)
                loading += load
                elapsed += duration
        else:
            import breeze
            loading, elapsed = breeze.generate(key, text, path, transcript, deliver)
        check()
        if not audible:
            raise RuntimeError("Empty audio")
    return buf.getvalue(), round(loading, 4), round(elapsed, 4)


def sample_path(key, voice="estella"):
    return voices.STORE / voice / "samples" / key
