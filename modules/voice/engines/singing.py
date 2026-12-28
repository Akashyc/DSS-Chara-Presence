"""Local stereo YuE2 mix -> Kim Vocal 2 stem -> SoulX SVC -> stereo role performance."""
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr

from ..config import CACHE
from ..server.catalog import AUDIO_ENV, SOULX_ENV, SOULX_MODEL, VOCAL_MODEL
from ..server.prepare import check_location
from ..server.voices import InvalidInput
from . import music, speech

RATE = 48000


def separate(track, send):
    import onnxruntime as ort
    from scipy.fft import irfft, rfft
    from scipy.signal.windows import hann

    options = ort.SessionOptions()
    options.intra_op_num_threads, options.inter_op_num_threads = 8, 1
    net = ort.InferenceSession(str(VOCAL_MODEL.path), options, providers=["CPUExecutionProvider"])
    source = soxr.resample(track, RATE, 44100, quality="VHQ").T
    # Kim Vocal 2 takes 256 frames of stereo complex spectra, with the top bins omitted.
    size, hop, bins = 7680, 1024, 3072
    length = 255 * hop
    step = length // 2
    window = hann(size, sym=False).astype("f")
    blend = np.hanning(length).astype("f")
    scale = np.zeros(length + size, "f")
    for pos in range(0, length + 1, hop):
        scale[pos:pos + size] += window**2

    def extract(chunk):
        half = size // 2
        padded = np.pad(chunk, ((0, 0), (half, half)), mode="reflect")
        frames = np.lib.stride_tricks.sliding_window_view(padded, size, axis=1)[:, ::hop]
        freq = rfft(frames * window, workers=3)[:, :, :bins].copy()
        spec = freq.view("f").reshape(2, 256, bins, 2).transpose(0, 3, 2, 1).reshape(1, 4, bins, 256).copy()
        spec[:, :, :3] = 0
        positive = net.run(None, {"input": spec})[0]
        result = (positive - net.run(None, {"input": -spec})[0]) * .5
        freq = result.reshape(2, 2, bins, 256).transpose(0, 3, 2, 1).copy().view("complex64")
        frames = irfft(freq.reshape(2, 256, bins), n=size, workers=3) * window
        output = np.zeros_like(padded)
        for i, pos in enumerate(range(0, length + 1, hop)):
            output[:, pos:pos + size] += frames[:, i]
        return output[:, half:-half] / scale[half:-half]

    padded = np.pad(source, ((0, 0), (step, length)))
    stem = np.zeros_like(padded)
    weight = np.zeros(padded.shape[1], "f")
    offsets = range(0, source.shape[1] + step, step)
    for i, pos in enumerate(offsets):
        send({"stage": "separate", "done": i, "total": len(offsets)})
        stem[:, pos:pos + length] += extract(padded[:, pos:pos + length]) * blend
        weight[pos:pos + length] += blend
    region = slice(step, step + source.shape[1])
    vocal = (stem[:, region] / weight[region]).T * 1.009
    vocal = soxr.resample(vocal, 44100, RATE, quality="VHQ")
    return np.pad(vocal, ((0, max(0, len(track) - len(vocal))), (0, 0)))[:len(track)]


def vocal_range(dry):
    from scipy.ndimage import maximum_filter1d

    # Estimate phrase boundaries on 20 ms frames so long intros do not condition the singer.
    frame = 480
    rms = np.sqrt(np.mean(dry[:len(dry) // frame * frame].reshape(-1, frame)**2, axis=1))
    if not rms.size or not np.isfinite(rms).all() or rms.max() < .001:
        raise InvalidInput("没有分离出有效人声，请检查曲风与歌词。")
    mask = maximum_filter1d(rms, 9) > max(np.percentile(rms, 97) * 10**(-27/20), .0001)
    edges = np.flatnonzero(np.diff(np.r_[False, mask, False])).reshape(-1, 2)
    runs = [(int(a), int(b)) for a, b in edges if b - a > 8]
    if not runs or sum(b - a for a, b in runs) < 50:
        raise InvalidInput("分离出的人声太短，请增加歌词或更换曲风。")
    start = max(0, (runs[0][0] - 30) // 50 * 50)
    end = min(len(rms), ((runs[-1][1] + 99) // 50) * 50)
    return start, end, runs


def convert(folder, dry, guidance, stop):
    source, target = folder / "voice.wav", folder / "sung.wav"
    sf.write(source, dry, 24000, subtype="FLOAT")
    command = [AUDIO_ENV / "audiocpp_cli.exe", "--task", "svc", "--family", "soulx_singer",
               "--model", SOULX_MODEL.path, "--backend", "vulkan", "--device-name", "Vulkan0",
               "--threads", "8", "--audio", source, "--voice-ref", folder / "reference.wav",
               "--request-option", "seed=2026", "--request-option", "num_steps=40",
               "--request-option", f"guidance_scale={guidance}", "--request-option", "pitch_shift=0",
               "--request-option", "auto_pitch_shift=false", "--out", target, "--out-format", "float32"]
    if stop.is_set():
        raise speech.Cancelled
    with subprocess.Popen(command, cwd=AUDIO_ENV, creationflags=subprocess.CREATE_NO_WINDOW,
                          stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as process:
        music.worker = process
        try:
            while process.poll() is None:
                if stop.wait(.2):
                    raise speech.Cancelled
            if process.returncode or not target.is_file():
                raise InvalidInput("SoulX-Singer 演唱失败，请检查 Vulkan 驱动、可用显存和语音参考。")
        finally:
            music.release()
            music.worker = None
    result, rate = sf.read(target, dtype="float32", always_2d=True)
    target.unlink()
    result = soxr.resample(result.mean(axis=1), rate, RATE, quality="VHQ")
    expected = len(dry) * 2
    if (abs(len(result) - expected) > RATE * .05 or not np.isfinite(result).all()
            or not result.size or np.max(np.abs(result)) < .0001):
        raise InvalidInput("演唱音轨无效或与原曲不同步，请检查人声和歌词。")
    return np.pad(result[:expected], (0, max(0, expected - len(result))))


def sing(folder, dry, start, end, runs, send, stop):
    # Recondition the second half at a breath, never in the middle of a sung syllable.
    length = end - start
    gaps = [(b + a) // 2 for (_, b), (a, _) in zip(runs, runs[1:]) if a - b >= 10]
    cuts = []
    if length > 30 * 50:
        cuts = [p for p in gaps if start + length * .32 < p < end - length * .32]
    cut = min(cuts, key=lambda p: abs(p - (start + end) / 2)) - 3 if cuts else None
    send({"stage": "sing"})
    lead = convert(folder, dry[start * 480:end * 480], 4.5 if cut else 3, stop)
    if cut:
        send({"stage": "sing", "done": 1, "total": 2})
        tail = convert(folder, dry[cut * 480:end * 480], 3, stop)
        n = round(.14 * RATE)
        tail[:n] = lead[-len(tail):][:n] + (tail[:n] - lead[-len(tail):][:n]) * np.linspace(0, 1, n)
        lead[-len(tail):] = tail
    return lead


def mix(track, vocal, lead, start, *, stems=False):
    import pyloudnorm
    from scipy.ndimage import gaussian_filter1d, maximum_filter1d

    meter = pyloudnorm.Meter(RATE)
    n = RATE // 100
    segment = slice(start * 960, start * 960 + len(lead))
    original = vocal[segment].copy()
    for edge, seconds in ((slice(None), .45), (slice(None, None, -1), .55)):
        count = min(round(seconds * RATE), len(lead) // 2)
        fade = np.sin(np.linspace(0, np.pi/2, count))**2
        original[edge][:count] *= fade[:, None]
        lead[edge][:count] *= fade
    center = original.mean(axis=1)

    def level(audio):
        rms = np.sqrt(np.mean(audio.reshape(-1, n)**2, axis=1))
        return 20 * np.log10(np.maximum(rms, 1e-8))

    def envelope(values):
        return gaussian_filter1d(maximum_filter1d(values, 21), 23)

    raw = level(center)
    gain = np.clip(envelope(raw) - envelope(level(lead)), -8.5, 2.5)
    gate = gaussian_filter1d(np.clip((maximum_filter1d(raw, 25) + 62) / 18, 0, 1), 4)
    lead *= np.interp(np.arange(len(lead)) / n, np.arange(len(gain)) + .5, gate * 10**(gain / 20))
    delta = meter.integrated_loudness(center) - meter.integrated_loudness(lead)
    if not np.isfinite(delta):
        raise InvalidInput("没有得到有效演唱音轨。")
    sung = (lead * 10**(delta/20))[:, None]
    if stems:
        track -= vocal
        track[segment] += sung
    else:
        track[segment] += sung - original
    peak = np.max(np.abs(soxr.resample(track, RATE, RATE * 4, quality="HQ")))
    level_db = meter.integrated_loudness(track)
    if not np.isfinite(level_db) or not np.isfinite(peak) or not peak:
        raise InvalidInput("合成歌曲音量异常。")
    gain = min(10**((-18.55 - level_db) / 20), 10**(-1.55/20) / peak)
    track *= gain
    if stems:
        isolated = np.zeros_like(track)
        isolated[segment] = sung
        return isolated, float(gain)


def render(stream, reference, stop, send, *, stems=None):
    if SOULX_ENV.is_dir() and str(SOULX_ENV) not in sys.path:
        sys.path.append(str(SOULX_ENV))
    check_location(CACHE, CACHE)
    CACHE.mkdir(parents=True, exist_ok=True)
    send({"stage": "separate"})
    track, rate = sf.read(stream, dtype="float32", always_2d=True)
    if rate != RATE or track.shape[1] != 2 or len(track) < RATE:
        raise InvalidInput("需要 YuE2 生成有效的立体声歌曲。")
    if stems and stems.vocal:
        vocal, rate = sf.read(stems.vocal, dtype="float32", always_2d=True)
        if rate != RATE or track.shape != vocal.shape:
            raise InvalidInput("已保存的人声与原曲不同步，请检查作品文件。")
    else:
        vocal = separate(track, send)
    dry = soxr.resample(vocal.mean(axis=1), RATE, 24000, quality="VHQ")
    start, end, runs = vocal_range(dry)
    if stems and not stems.vocal:
        stems.split(track, vocal)
    with tempfile.TemporaryDirectory(dir=CACHE, prefix="sing-") as temp:
        folder = Path(temp)
        (folder / "reference.wav").write_bytes(reference())
        lead = sing(folder, dry, start, end, runs, send, stop)
    send({"stage": "mix"})
    if stems:
        stems.sung(*mix(track, vocal, lead, start, stems=True))
    else:
        mix(track, vocal, lead, start)
    if stop.is_set():
        raise speech.Cancelled
    stream.seek(0)
    with wave.open(stream, "wb") as wav:
        wav.setparams((2, 2, RATE, 0, "NONE", ""))
        wav.writeframes((np.clip(track, -1, 1) * 32767).astype("<i2").tobytes())
