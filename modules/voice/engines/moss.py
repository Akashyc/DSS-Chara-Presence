"""Keep the CUDA generator and CPU audio codec resident until a switch or cancellation."""
import base64
from contextlib import ExitStack
import json
import os
from pathlib import Path
import queue
import struct
import subprocess
import sys
import threading
import time

worker = codec = events = loaded = None


def release():
    global worker, codec, events, loaded
    for process in (worker, codec):
        if process is not None:
            if process.poll() is None:
                process.terminate()
            process.wait()
            try:
                process.stdin.close()
            except BrokenPipeError:
                pass
    worker = codec = events = loaded = None


def _read(pipe, messages):
    try:
        with pipe:
            for line in pipe:
                messages.put(line.rstrip())
    finally:
        messages.put(b"")


def _start(key):
    global worker, codec, events
    from ..config import KITTEN_ENV, PORTABLE
    from ..server.catalog import MOSS_VARIANTS, MOSS, MOSS_ENV

    files = MOSS_VARIANTS[key].files
    gguf = files[0].path

    hashes = {f.path.relative_to(MOSS).as_posix(): f.sha256
              for f in files if f.path.suffix == ".py"}
    deps = KITTEN_ENV if PORTABLE else Path(sys.prefix) / "Lib/site-packages"
    events = queue.Queue()

    def spawn(args):
        process = subprocess.Popen(args, cwd=MOSS_ENV, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, creationflags=subprocess.CREATE_NO_WINDOW)
        threading.Thread(target=_read, args=(process.stdout, events), daemon=True).start()
        return process

    # Bypass the Windows venv launcher so cancellation stops both actual processes.
    python = [sys._base_executable, "-I", "-B", "-X", "utf8", "-u"]
    if key.startswith("moss-split-"):
        worker = spawn([*python, Path(__file__).with_name("moss_backbone.py"), MOSS, gguf, deps, json.dumps(hashes)])
    else:
        worker = spawn([MOSS_ENV / "moss-stream.exe", gguf])
    codec = spawn([*python, __file__, MOSS, deps, json.dumps(hashes)])


def generate(key, text, path, deliver, check):
    global loaded
    import numpy as np
    from ..server.catalog import MOSS_VARIANTS
    from ..server.voices import InvalidInput

    def receive():
        while True:
            check()
            try:
                return events.get(timeout=.1)
            except queue.Empty:
                continue

    start = time.perf_counter()
    try:
        if loaded != key or not all(p and p.poll() is None for p in (worker, codec)):
            release()
            _start(key)
            if receive() != b"READY":
                raise InvalidInput(f"MOSS 启动失败，请检查模型和 NVIDIA 驱动，建议预留 {MOSS_VARIANTS[key].gpu_gib} GB 空闲显存。")
            loaded = key
        codec.stdin.write(json.dumps([text, str(path)]).encode() + b"\n")
        codec.stdin.flush()
        ready = None
        sent = False
        while True:
            event = receive()
            if event.startswith(b"PROMPT "):
                worker.stdin.write(base64.b64decode(event[7:], validate=True))
                worker.stdin.flush()
                ready = time.perf_counter()
            elif event.startswith(b"FRAME ") or event == b"AUDIO_READY":
                codec.stdin.write(event + b"\n")
                codec.stdin.flush()
            elif event.startswith(b"PART "):
                samples = np.frombuffer(base64.b64decode(event[5:], validate=True), dtype="<f4")
                deliver(samples, 24000)
                sent = True
            elif event == b"DONE" and sent and ready is not None:
                return ready - start, time.perf_counter() - ready
            elif event == b"MEMORY":
                raise MemoryError
            else:
                raise InvalidInput("MOSS 合成失败，请检查 NVIDIA 驱动、可用显存、模型和参考录音。")
    except BaseException as error:
        release()
        if isinstance(error, OSError):
            raise InvalidInput("MOSS 运行库启动或通信失败，请检查运行库和可用显存。") from error
        raise


def _load(root, hashes):
    if __package__:
        from .moss_modules import _load_modules
    else:
        sys.path.insert(0, str(Path(__file__).parent))
        from moss_modules import _load_modules
    modules = _load_modules(root, hashes, (
        "configuration_moss_audio_tokenizer.py", "modeling_moss_audio_tokenizer.py",
        "proc/_constants.py", "proc/sampling.py", "proc/delay_state.py", "proc/processor.py"))
    return modules["modeling_moss_audio_tokenizer"].MossAudioTokenizerModel, modules["processor"]


def _chunks(lines):
    frames = []
    for line in lines:
        if line.strip() == b"AUDIO_READY":
            if frames:
                yield frames
            return
        row = line.split()
        if len(row) != 33 or row[0] != b"FRAME":
            raise ValueError("Malformed MOSS frame")
        codes = list(map(int, row[1:]))
        if min(codes) < 0 or max(codes) >= 1024:
            raise ValueError("Invalid MOSS code")
        frames.append(codes)
        if len(frames) == 4:  # 4 × 1,920 samples at 24 kHz = 320 ms.
            yield frames
            frames = []
    raise EOFError("Incomplete MOSS audio")


def serve():
    root = Path(sys.argv[1])
    sys.path.insert(0, sys.argv[2])
    os.environ.update(HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                      HF_HUB_DISABLE_PROGRESS_BARS="1", TOKENIZERS_PARALLELISM="false")
    import numpy as np
    import soundfile as sf
    import torch
    from scipy.signal import resample_poly

    torch.set_num_threads(8)
    torch.set_grad_enabled(False)
    model_type, processor = _load(root, json.loads(sys.argv[3]))
    model = model_type.from_pretrained(root, local_files_only=True, use_safetensors=True, dtype=torch.float32).eval()
    tokenizer = processor.Tokenizer(root)
    previous = reference = None
    for request in sys.stdin.buffer:
        text, path = json.loads(request)
        with sf.SoundFile(path) as file:
            audio = file.read(6 * file.samplerate, dtype="float32", always_2d=True).mean(1)
            audio = resample_poly(audio, 24000, file.samplerate)
        # Replacing a voice keeps the same filename, so key the in-memory cache by the recording.
        if not np.array_equal(audio, previous):
            encoded = model.encode(torch.from_numpy(audio)[None, None, :], return_dict=True).audio_codes
            reference = encoded[:, 0, :].T.contiguous().numpy()
            previous = audio
        prompt = processor.build_generation_prompt(tokenizer, text, reference_codes=reference, language="zh")
        if prompt.shape != (len(prompt), 33) or not 0 < len(prompt) <= 1024:
            raise ValueError("Invalid MOSS prompt")
        data = struct.pack("<III", len(prompt), 1024, 1234) + prompt.astype("<i4").tobytes()
        print("PROMPT", base64.b64encode(data).decode("ascii"))
        with ExitStack() as stack:
            for layer in model.decoder:
                if hasattr(layer, "streaming"):
                    stack.enter_context(layer.streaming(batch_size=1))
            for frames in _chunks(sys.stdin.buffer):
                codes = torch.tensor(frames, dtype=torch.long).T.contiguous()[:, None, :]
                y = model.decode(codes, return_dict=True).audio.flatten().numpy()
                if len(y) != 1920 * len(frames):
                    raise ValueError("Invalid MOSS chunk")
                print("PART", base64.b64encode(y.astype("<f4", copy=False)).decode("ascii"))
        print("DONE")


if __name__ == "__main__":
    try:
        serve()
    except (MemoryError, RuntimeError) as error:
        if isinstance(error, MemoryError) or "memory" in str(error).lower():
            print("MEMORY")
        raise
