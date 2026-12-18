"""Local binding for the Breeze-TTS-2.cpp v0.1.7 Windows Vulkan release."""
import ctypes as c
import os
import time
from functools import cache
from pathlib import Path

import numpy as np
import soundfile as sf

FOLDER = Path(__file__).resolve().parents[1] / ".runtime" / "breeze"
WEIGHTS = {"breeze-q8": "breeze-tts-2-q8_0.gguf", "breeze-q6": "breeze-tts-2-q6_k.gguf"}
Floats = c.POINTER(c.c_float)
AudioCallback = c.CFUNCTYPE(c.c_int, Floats, c.c_int, c.c_void_p)


class Request(c.Structure):
    # Match include/breeze/breeze.h, including the trailing sampling fields.
    _fields_ = [
        ("text", c.c_char_p), ("instruction", c.c_char_p), ("ref_text", c.c_char_p),
        ("ref_audio", Floats), ("ref_audio_len", c.c_int), ("cfg_scale", c.c_float),
        ("seed", c.c_int), ("max_new_tokens", c.c_int), ("split_chars", c.c_int),
        ("temperature", c.c_float), ("top_k", c.c_int), ("top_p", c.c_float),
        ("repetition_penalty", c.c_float),
    ]


@cache
def library():
    # Keep the text encoder off the 8 GB GPU to avoid paging while the desktop is running.
    os.environ.update(BREEZE_TE_CPU="1", BREEZE_TE_THREADS="8")
    dll = c.CDLL(str(FOLDER / "libbreeze.dll"))
    dll.breeze_init.argtypes = [c.c_char_p, c.c_int]
    dll.breeze_init.restype = c.c_void_p
    dll.breeze_free.argtypes = [c.c_void_p]
    dll.breeze_free.restype = None
    dll.breeze_sample_rate.argtypes = [c.c_void_p]
    dll.breeze_generate.argtypes = [c.c_void_p, c.POINTER(Request), AudioCallback, c.c_void_p]
    return dll


def generate(model, text, path, transcript):
    start = time.perf_counter()
    dll = library()
    ctx = dll.breeze_init(str(FOLDER / WEIGHTS[model]).encode(), 1)
    if not ctx:
        raise RuntimeError("Breeze initialization failed")
    try:
        ready = time.perf_counter()
        rate = dll.breeze_sample_rate(ctx)
        recording, source_rate = sf.read(path, dtype="float32", always_2d=True)
        recording = recording.mean(axis=1)
        if source_rate != rate:
            import soxr
            recording = soxr.resample(recording, source_rate, rate)
        req = Request(text=text.encode(), ref_text=transcript.encode(), cfg_scale=1, seed=42,
                      ref_audio=recording.ctypes.data_as(Floats), ref_audio_len=len(recording))
        chunks = []

        @AudioCallback
        def collect(samples, count, _):
            chunks.append(np.ctypeslib.as_array(samples, shape=(count,)).copy())
            return 0

        if dll.breeze_generate(ctx, c.byref(req), collect, None) or not chunks:
            raise RuntimeError("Breeze synthesis failed")
        return np.concatenate(chunks), rate, ready - start, time.perf_counter() - ready
    finally:
        # Both weights won't fit together on an 8 GB GPU.
        dll.breeze_free(ctx)
