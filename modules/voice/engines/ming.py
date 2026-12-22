"""Ming 3.0 voice cloning with the audio.cpp v0.9.9 Windows Vulkan library."""
import base64
import ctypes as c
import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import ExitStack
from pathlib import Path

worker = None


def generate(key, text, path, transcript, direction, deliver, check):
    """Isolate the Vulkan DLLs and allow cancellation even during native inference."""
    global worker
    import numpy as np
    import soxr
    from ..server.catalog import CATALOG, MING_RUNTIME
    from ..server.voices import InvalidInput
    from .drama import read_events

    request = [str(CATALOG[key].files[0].path), text, str(path), transcript, direction]
    events = queue.Queue()
    converter = soxr.ResampleStream(44100, 24000, 1, dtype="float32")
    start = time.perf_counter()
    ready = None
    with subprocess.Popen([sys.executable, "-I", "-B", "-X", "utf8", __file__], cwd=MING_RUNTIME.folder,
                          stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          creationflags=subprocess.CREATE_NO_WINDOW) as process:
        worker = process
        try:
            threading.Thread(target=read_events, args=(process.stdout, events), daemon=True).start()
            process.stdin.write(json.dumps(request).encode() + b"\n")
            process.stdin.close()
            while True:
                check()
                try:
                    event = events.get(timeout=.1)
                except queue.Empty:
                    continue
                if event == b"ready":
                    ready = time.perf_counter()
                elif event.startswith(b"part "):
                    samples = np.frombuffer(base64.b64decode(event[5:], validate=True), dtype="<f4")
                    block = converter.resample_chunk(samples)
                    if block.size:
                        deliver(block, 24000)
                elif event == b"memory":
                    raise MemoryError
                elif event == b"exit":
                    if process.wait() or ready is None:
                        raise InvalidInput("Ming 合成失败，请检查 Vulkan 驱动、模型和参考录音。")
                    tail = converter.resample_chunk(np.empty(0, "f"), last=True)
                    if tail.size:
                        deliver(tail, 24000)
                    return ready - start, time.perf_counter() - ready
        finally:
            if process.poll() is None:
                process.terminate()
            worker = None


class Backend(c.Structure):
    _fields_ = [("backend", c.c_char_p), ("device", c.c_int), ("threads", c.c_int)]


def speak(model_path, text, path, transcript, direction):
    import soundfile as sf

    with ExitStack() as stack:
        folder = Path.cwd()
        stack.enter_context(os.add_dll_directory(str(folder)))
        dll = c.CDLL(str(folder / "audiocpp.dll"))
        ptr, string, integer = c.c_void_p, c.c_char_p, c.c_int
        floats = c.POINTER(c.c_float)
        callback = c.CFUNCTYPE(None, ptr, ptr)

        def bind(name, result, *args):
            fn = getattr(dll, "audiocpp_" + name)
            fn.argtypes, fn.restype = args, result
            return fn

        def check(code):
            if code == 5:
                raise MemoryError
            if code:
                raise RuntimeError(f"audio.cpp error {code}")

        def own(name, handle):
            if not handle:
                raise RuntimeError("audio.cpp returned no " + name)
            stack.callback(bind(name + "_free", None, ptr), handle)

        registry, model, session, final = ptr(), ptr(), ptr(), ptr()
        check(bind("registry_create", integer, string, ptr)(None, c.byref(registry)))
        own("registry", registry)
        config = (string * 4)(b"ming3_tts", None, None, None)
        load = bind("model_load", integer, ptr, string, ptr, ptr, ptr)
        check(load(registry, model_path.encode(), config, None, c.byref(model)))
        own("model", model)
        create = bind("session_create", integer, ptr, string, string, ptr, ptr, ptr)
        check(create(model, b"clon", b"streaming", c.byref(Backend(b"vulkan", 0, 8)), None, c.byref(session)))
        own("session", session)
        print("DSS:ready", flush=True)
        request = bind("request_create", ptr)()
        own("request", request)
        audio, rate = sf.read(path, dtype="float32", always_2d=True)
        audio = audio.mean(axis=1)
        voice = bind("request_set_voice_audio", integer, ptr, floats, c.c_size_t, integer, integer)
        check(voice(request, audio.ctypes.data_as(floats), len(audio), rate, 1))
        check(bind("request_set_text", integer, ptr, string, string)(request, text.encode(), b"zh"))
        option = bind("request_set_option", integer, ptr, string, string)
        check(option(request, b"reference_text", transcript.encode()))
        if direction:
            check(option(request, b"instruct", direction.encode()))

        result = bind("event_as_result", ptr, ptr)
        read = bind("result_audio", integer, ptr, ptr, ptr, ptr, ptr)
        failure = None

        @callback
        def emit(event, _):
            nonlocal failure
            try:
                samples, count, rate, channels = floats(), c.c_size_t(), integer(), integer()
                status = read(result(event), c.byref(samples), c.byref(count), c.byref(rate), c.byref(channels))
                if status == 7:  # Event without audio.
                    return
                check(status)
                if count.value:
                    if not samples or rate.value != 44100 or channels.value != 1 or count.value > 44100 * 120:
                        raise RuntimeError("Invalid Ming audio")
                    data = c.string_at(samples, count.value * c.sizeof(c.c_float))
                    sys.stdout.buffer.write(b"DSS:part " + base64.b64encode(data) + b"\n")
                    sys.stdout.buffer.flush()
            except Exception as error:
                failure = error

        check(bind("stream_set_event_callback", integer, ptr, callback, ptr)(session, emit, None))
        check(bind("stream_start", integer, ptr, ptr)(session, request))
        # The final result repeats the audio already delivered by the callback.
        check(bind("stream_finish", integer, ptr, ptr)(session, c.byref(final)))
        own("result", final)
        if failure is not None:
            raise failure


if __name__ == "__main__":
    try:
        speak(*json.loads(sys.stdin.buffer.readline()))
    except MemoryError:
        print("DSS:memory", flush=True)
        sys.exit(1)
