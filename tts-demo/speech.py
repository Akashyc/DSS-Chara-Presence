"""Local synthesis with the DSS character's own reference recording."""
import io
import os
import time
import wave
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from functools import cache
from multiprocessing import get_context

from catalog import HUB, KITTEN, MODELS, ROOT

kitten_pool = None
kitten_pid = None
VOICE = "艾斯特拉"
VOICE_DIR = ROOT.parents[1] / "DSS-Souls-Data" / "Customize" / "艾斯特拉·柴特基普塔" / "4. 音色"
SAMPLE = "欢迎回来。窗边那本书，还翻在昨天那一页呢。"
os.environ.update(HF_HOME=str(ROOT / "hf"), TORCH_HOME=str(ROOT / "torch"),
                  HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  NUMBA_CACHE_DIR=str(ROOT / "numba"), OMP_NUM_THREADS="8",
                  TOKENIZERS_PARALLELISM="false")


class InvalidInput(ValueError):
    pass


@cache
def load_kitten():
    from kittenml import KittenTTS
    return KittenTTS(str(KITTEN), device="cpu", cache_dir=str(HUB))


def release_kitten():
    global kitten_pool, kitten_pid
    if kitten_pool is not None:
        kitten_pool.shutdown(wait=True)
        kitten_pool = kitten_pid = None


def reference():
    path = VOICE_DIR / "ref.wav"
    try:
        transcript = (VOICE_DIR / "prompt.txt").read_text(encoding="utf-8-sig").strip()
        if not 1 <= len(transcript) <= 500 or "\x00" in transcript:
            raise InvalidInput("艾斯特拉的录音逐字稿无效，请检查角色音色目录。")
        if path.stat().st_size > 16 * 1024 * 1024:
            raise InvalidInput("参考录音不能超过 16 MB。")
        with wave.open(str(path)) as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            if wav.getnchannels() > 2 or not 8000 <= rate <= 96000 or not 5 <= frames / rate <= 30:
                raise InvalidInput("请使用 5 至 30 秒、8 至 96 kHz 的单声道或双声道 PCM WAV。")
            if len(wav.readframes(frames)) != frames * wav.getnchannels() * wav.getsampwidth():
                raise InvalidInput("参考录音不完整，请检查角色音色目录。")
    except (OSError, wave.Error, EOFError, UnicodeError) as error:
        raise InvalidInput("无法读取艾斯特拉的声线，请检查角色「4. 音色」下的 ref.wav 和 prompt.txt。") from error
    return path, transcript, frames / rate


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


def synthesize(data):
    key = data.get("model")
    if not isinstance(key, str) or key not in MODELS or data.get("voice") != "estella":
        raise InvalidInput("模型或声线不可用，请刷新试听室。")
    text = data.get("text")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 120 or "\x00" in text:
        raise InvalidInput("请填写 1 至 120 字的试听台词。")
    path, transcript, _ = reference()
    if key == "kitten":
        samples, rate, loading, elapsed = run_kitten(text.strip(), path, transcript)
    else:
        import breeze
        samples, rate, loading, elapsed = breeze.generate(key, text.strip(), path, transcript)

    import numpy as np
    samples = np.asarray(samples, dtype=np.float32)
    if rate != 24000 or samples.ndim != 1 or not samples.size or not np.isfinite(samples).all() or abs(samples).max() < .0001:
        raise RuntimeError("Empty audio")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue(), round(loading, 4), round(elapsed, 4)


def sample_path(key):
    return ROOT / ("estella" if key == "kitten" else f"estella-{key}")
