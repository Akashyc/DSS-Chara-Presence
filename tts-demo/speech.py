"""Offline CPU synthesis with the DSS character's own reference recording."""
import io
import json
import os
import time
import wave
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".runtime"
KITTEN = ROOT / "kitten-tts-2"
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
def load():
    from kittenml import KittenTTS
    return KittenTTS(str(KITTEN), device="cpu")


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


def synthesize(data):
    if data.get("model") != "kitten" or data.get("voice") != "estella":
        raise InvalidInput("当前仅支持艾斯特拉声线，请刷新试听室。")
    text = data.get("text")
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 120 or "\x00" in text:
        raise InvalidInput("请填写 1 至 120 字的试听台词。")
    path, transcript, _ = reference()
    start = time.perf_counter()
    engine = load()
    ready = time.perf_counter()
    try:
        samples = engine.generate(text.strip(), reference=str(path), reference_text=transcript,
                                  normalize=False)
    finally:
        # Kitten 0.9.9 keys both caches by path, which stays the same when the recording changes.
        engine._reference_cache.clear()
        engine.codec._ref_cache.clear()
    rate = engine.sample_rate
    elapsed = time.perf_counter() - ready
    import numpy as np
    samples = np.asarray(samples, dtype=np.float32)
    if samples.ndim != 1 or not samples.size or not np.isfinite(samples).all() or abs(samples).max() < .0001:
        raise RuntimeError("Empty audio")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())
    return buf.getvalue(), round(ready - start, 4), round(elapsed, 4)


if __name__ == "__main__":
    print("正在用艾斯特拉声线合成示例", flush=True)
    audio, loading, elapsed = synthesize(dict(model="kitten", voice="estella", text=SAMPLE))
    with wave.open(io.BytesIO(audio)) as wav:
        assert wav.getframerate() == 24000 and wav.getnframes() > 0 and elapsed > 0
        print(f"音频 {wav.getnframes() / wav.getframerate():.2f} 秒，合成 {elapsed:.2f} 秒", flush=True)
    (ROOT / "estella.wav").write_bytes(audio)
    (ROOT / "estella.json").write_text(json.dumps([loading, elapsed]))
