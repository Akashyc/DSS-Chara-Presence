"""Local binding for the Breeze-TTS-2.cpp v0.1.7 Windows Vulkan release."""
import ctypes as c
import os
import time
from functools import cache

import numpy as np
import soundfile as sf

from ..server.catalog import CATALOG, LIBRARY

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
    dll = c.CDLL(str(LIBRARY.path))
    dll.breeze_init.argtypes = [c.c_char_p, c.c_int]
    dll.breeze_init.restype = c.c_void_p
    dll.breeze_free.argtypes = [c.c_void_p]
    dll.breeze_free.restype = None
    dll.breeze_sample_rate.argtypes = [c.c_void_p]
    dll.breeze_generate.argtypes = [c.c_void_p, c.POINTER(Request), AudioCallback, c.c_void_p]
    return dll


def generate(model, text, path, transcript, emit, *, performance=""):
    start = time.perf_counter()
    dll = library()
    # This DLL cannot open a UTF-8 absolute path containing Chinese folder names.
    model_path = os.path.relpath(CATALOG[model].files[0].path)
    ctx = dll.breeze_init(model_path.encode(), 1)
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
        req = Request(text=text.encode(), instruction=performance.encode() if performance else None,
                      ref_text=transcript.encode(), cfg_scale=1, seed=42,
                      ref_audio=recording.ctypes.data_as(Floats), ref_audio_len=len(recording))
        failure = None

        @AudioCallback
        def deliver(samples, count, _):
            nonlocal failure
            # ctypes cannot propagate Python exceptions through a C callback.
            try:
                if count > 0:
                    emit(np.ctypeslib.as_array(samples, shape=(count,)), rate)
                return 0
            except Exception as error:
                failure = error
                return 1

        code = dll.breeze_generate(ctx, c.byref(req), deliver, None)
        if failure is not None:
            raise failure
        if code:
            raise RuntimeError("Breeze synthesis failed")
        return ready - start, time.perf_counter() - ready
    finally:
        dll.breeze_free(ctx)
