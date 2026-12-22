"""One offline YuE2 process per song. Never import its CUDA stack into the voice server."""
import json
import os
from pathlib import Path
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import wave
from contextlib import nullcontext

worker = None


def validate(data):
    from ..server.voices import InvalidInput
    request = {}
    for field, label, limit in (("style", "曲风", 500), ("lyrics", "歌词", 2000), ("abc", "乐谱", 24000)):
        value = data.get(field, "")
        if not isinstance(value, str) or "\0" in value or len(value) > limit:
            raise InvalidInput(f"请检查{label}，最多 {limit} 字。")
        if value.strip():
            request[field] = value.strip()
        elif field != "abc":
            raise InvalidInput(f"请填写{label}。")
    return request


def reference_text(lyrics):
    """Read at most two lyric lines, preferring the first chorus and skipping section tags."""
    from ..server.voices import InvalidInput
    chorus = re.search(r"\[\s*(?:chorus|副歌)[^]]*\]", lyrics, re.I)
    for section in ([lyrics[chorus.end():], lyrics] if chorus else [lyrics]):
        lines = []
        for line in section.splitlines():
            line = re.sub(r"\[[^]]*\]", "", line).strip()
            if not any(c.isalnum() for c in line):
                continue
            line = re.sub(r"(?<=[一-鿿])\s+(?=[一-鿿])", "，", " ".join(line.split()))
            lines.append(line if line[-1] in "。！？.!?" else line + ("。" if re.search("[一-鿿]", line) else "."))
            if len(lines) == 2:
                break
        if lines:
            return ("" if lines[0].endswith(("。", "！", "？")) else " ").join(lines)[:120]
    raise InvalidInput("角色演唱需要可朗读的歌词，请加入实际唱词。")


def release():
    process = worker
    if process and process.poll() is None:
        process.terminate()
        process.wait()


def generate(request, stop, send, *, destination=None):
    global worker
    from ..config import CACHE, MUSIC_DIR, OUTPUT, YUE_ENV
    from ..server.prepare import check_location
    from ..server.voices import InvalidInput
    from .drama import read_events
    from .speech import Cancelled

    if destination is None:
        check_location(CACHE, CACHE)
        CACHE.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    with (tempfile.TemporaryDirectory(dir=CACHE, prefix="song-") if destination is None else nullcontext()) as folder:
        target = destination if destination is not None else Path(folder) / "song.wav"
        check_location(target, OUTPUT if destination is not None else CACHE)
        events = queue.Queue()
        # On Windows the venv launcher would leave its CUDA child running after cancellation.
        worker = subprocess.Popen(
            [sys._base_executable, "-I", "-B", "-X", "utf8", "-u", __file__, YUE_ENV, MUSIC_DIR, target],
            cwd=YUE_ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW)
        try:
            threading.Thread(target=read_events, args=(worker.stdout, events), daemon=True).start()
            with worker.stdin:
                worker.stdin.write(json.dumps(request, ensure_ascii=False).encode())
            heartbeat = time.monotonic()
            while not stop.is_set():
                try:
                    event = events.get(timeout=.2)
                except queue.Empty:
                    if time.monotonic() - heartbeat > 5:
                        send({})
                        heartbeat = time.monotonic()
                    continue
                if event == b"exit":
                    raise InvalidInput("音乐进程已退出，请检查运行库、可用内存和 NVIDIA 驱动。")
                item = json.loads(event)
                if item.get("memory"):
                    raise MemoryError
                if "error" in item:
                    raise InvalidInput(item["error"])
                if "score" in item:
                    with wave.open(str(target), "rb") as wav:
                        if (wav.getnchannels(), wav.getframerate(), wav.getsampwidth()) != (2, 48000, 2):
                            raise InvalidInput("音乐文件格式异常，请重新生成。")
                    if destination is None:
                        with target.open("rb") as stream:
                            while block := stream.read(192 * 1024):
                                if stop.is_set():
                                    raise Cancelled
                                send(block)
                    send({**item, "elapsed": time.monotonic() - started})
                    return
                send(item)
            raise Cancelled
        finally:
            release()
            worker = None


def report(**item):
    print("DSS:" + json.dumps(item), flush=True)


def render():
    runtime, models, target = map(Path, sys.argv[1:])
    sys.path[:] = [str(runtime)] + [p for p in sys.path if "site-packages" not in p.lower()]
    os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HUB_DISABLE_IMPLICIT_TOKEN="1", TOKENIZERS_PARALLELISM="false")
    request = json.load(sys.stdin)
    import secrets
    try:
        import numpy as np
        import torch
        from yue2 import YuE2Pipeline
        from yue2.modeling_vae import YuE2VAE
    except (ImportError, OSError):
        return report(error="YuE2 依赖加载失败。请检查运行库是否完整，若缺少 DLL 请检查 Microsoft Visual C++ v14 x64 运行库。")

    if not torch.cuda.is_available() or not torch.cuda.is_bf16_supported(including_emulation=False):
        return report(error="YuE2 需要支持 BF16 的 NVIDIA 显卡及兼容 CUDA 12.8 的驱动。")
    vae = models / "YuE2-Vae"
    started = time.monotonic()
    try:
        with YuE2Pipeline.from_pretrained(models / "YuE2-3B", vae=vae, device="cuda", low_vram=True,
                                         memory_budget_gib=8, local_files_only=True, progress=False) as pipe:
            load = time.monotonic() - started
            report(stage="plan")
            plan = pipe.plan(**request, cot="full", seed=secrets.randbits(32))
            if plan.truncated:
                return report(error="乐谱超出模型长度，请减少段落后重新生成。")
            report(stage="song")
            semantic = pipe.generate_semantic(plan, sampling={"max_tokens": 6000})
            report(stage="synthesize")
            latent = pipe.synthesize(semantic, on_progress=lambda n, total: report(
                stage="synthesize", done=n, total=total))
        # Apply gain before the stock decoder's hard clamp, preserving dynamics and stereo.
        report(stage="decode")
        decoder = YuE2VAE.from_pretrained(vae, decoder_only=True, device="cpu", local_files_only=True)
        decoder.to("cuda")
        with torch.inference_mode():
            audio = decoder.decode_tiled(latent.T[None], core_frames=512, halo_frames=16,
                                         output_device="cpu")[0].float().T.numpy()
        if audio.ndim != 2 or audio.shape[1] != 2 or not audio.size or not np.isfinite(audio).all():
            return report(error="未得到有效的立体声，请缩短歌词后重试。")
        peak = float(np.abs(audio).max())
        if peak < .0001:
            return report(error="生成的歌曲没有声音，请更换曲风或歌词后重试。")
        with wave.open(str(target), "wb") as wav:
            wav.setparams((2, 2, 48000, 0, "NONE", ""))
            wav.writeframes((audio * (32767 * min(1, .84 / peak))).astype("<i2").tobytes())
        report(score=plan.abc, load=load, truncated=semantic.truncated)
    except (MemoryError, torch.OutOfMemoryError):
        report(memory=True)
    except ValueError:
        report(error="请检查歌词和乐谱长度，或在模型库重新扫描 YuE2 文件。")


if __name__ == "__main__":
    try:
        render()
    except Exception as error:
        report(error=f"YuE2 生成失败（{type(error).__name__}），请检查驱动、模型文件和可用显存。")
