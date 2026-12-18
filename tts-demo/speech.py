"""Local, CPU-only model adapters. Call one synthesis at a time."""
import base64
import binascii
import io
import json
import os
import tempfile
import time
import wave
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / ".runtime"
KOKORO = ROOT / "kokoro-int8-multi-lang-v1_1"
KITTEN = ROOT / "kitten-tts-2"
SAMPLE = "欢迎回来。窗边那本书，我给你留在昨天那一页了。"
DEFAULTS = {"kitten": "Chinese", "kokoro": "3"}
os.environ.update(HF_HOME=str(ROOT / "hf"), TORCH_HOME=str(ROOT / "torch"),
                  HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  NUMBA_CACHE_DIR=str(ROOT / "numba"), OMP_NUM_THREADS="8",
                  TOKENIZERS_PARALLELISM="false")


class InvalidInput(ValueError):
    pass


@lru_cache(maxsize=2)
def load(model):
    if model == "kitten":
        from kittenml import KittenTTS
        return KittenTTS(str(KITTEN), device="cpu")

    import sherpa_onnx as so
    config = so.OfflineTtsConfig()
    config.model.num_threads = 4
    config.model.kokoro.model = str(KOKORO / "model.int8.onnx")
    config.model.kokoro.voices = str(KOKORO / "voices.bin")
    config.model.kokoro.tokens = str(KOKORO / "tokens.txt")
    config.model.kokoro.lexicon = ",".join(str(KOKORO / f"lexicon-{lang}.txt")
                                           for lang in ("zh", "us-en"))
    config.rule_fsts = ",".join(str(KOKORO / f"{key}-zh.fst")
                                for key in ("phone", "date", "number"))
    if not config.validate():
        raise RuntimeError("Incomplete Kokoro model")
    return so.OfflineTts(config)


def reference(data):
    transcript = data.get("transcript")
    if not isinstance(transcript, str) or not 1 <= len(transcript.strip()) <= 500:
        raise InvalidInput("请填写录音实际说出的内容，限 500 字。")
    encoded = data.get("audio")
    if not isinstance(encoded, str) or data.get("consent") is not True:
        raise InvalidInput("请选择有权使用的参考录音并确认授权。")
    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > 16 * 1024 * 1024:
            raise InvalidInput("参考录音不能超过 16 MB。")
        with wave.open(io.BytesIO(raw)) as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            if wav.getnchannels() > 2 or not 8000 <= rate <= 96000 or not 5 <= frames / rate <= 30:
                raise InvalidInput("请使用 5 至 30 秒、8 至 96 kHz 的单声道或双声道 PCM WAV。")
            if len(wav.readframes(frames)) != frames * wav.getnchannels() * wav.getsampwidth():
                raise InvalidInput("录音数据不完整，请重新导出。")
    except (wave.Error, EOFError, binascii.Error, UnicodeError) as error:
        raise InvalidInput("录音无法读取，请选择未压缩的 PCM WAV。") from error
    return raw, transcript.strip()


def synthesize(data):
    model, voice, text = (data.get(k) for k in ("model", "voice", "text"))
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 120 or "\x00" in text:
        raise InvalidInput("请填写 1 至 120 字的试听台词。")
    if model == "kokoro":
        if voice not in map(str, range(3, 103)):
            raise InvalidInput("请选择有效的 Kokoro 中文音色。")
    elif model != "kitten" or voice not in ("Chinese", "clone"):
        raise InvalidInput("请选择有效的模型和音色。")
    if voice == "clone":
        raw, transcript = reference(data)

    start = time.perf_counter()
    engine = load(model)
    ready = time.perf_counter()
    text = text.strip()
    if model == "kokoro":
        audio = engine.generate(text, sid=int(voice), speed=1.0)
        samples, rate = audio.samples, audio.sample_rate
    elif voice == "clone":
        with tempfile.TemporaryDirectory(dir=ROOT) as folder:
            path = Path(folder) / "reference.wav"
            path.write_bytes(raw)
            try:
                samples = engine.generate(text, reference=str(path), reference_text=transcript,
                                          normalize=False)
            finally:
                # Kitten 0.9.9 caches the recording's features by path even after file deletion.
                engine._reference_cache.clear()
                engine.codec._ref_cache.clear()
        rate = engine.sample_rate
    else:
        samples = engine.generate(text, voice=voice, normalize=False)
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
    for key, voice in DEFAULTS.items():
        print("正在合成示例", key, flush=True)
        audio, loading, elapsed = synthesize(dict(model=key, voice=voice, text=SAMPLE))
        with wave.open(io.BytesIO(audio)) as wav:
            assert wav.getframerate() == 24000 and wav.getnframes() > 0 and elapsed > 0
        print(f"{key} 载入 {loading:.2f} 秒，合成 {elapsed:.2f} 秒", flush=True)
        (ROOT / f"{key}.wav").write_bytes(audio)
        (ROOT / f"{key}.json").write_text(json.dumps([loading, elapsed]))
    (ROOT / "ready").touch()
