"""Keep Drama 3's CUDA dependencies and model in a separate local process."""
import base64
import json
import queue
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

worker = None
events = None


def release():
    global worker
    if worker is not None:
        try:
            worker.stdin.close()
        except BrokenPipeError:
            pass
        try:
            worker.wait(timeout=3)
        except subprocess.TimeoutExpired:
            worker.terminate()
            worker.wait()
        worker = None


def read_events(pipe, messages):
    try:
        with pipe:
            for line in pipe:
                if line.startswith(b"DSS:"):
                    messages.put(line[4:].strip())
    finally:
        messages.put(b"exit")


def generate(text, path, transcript, deliver, check):
    global worker, events
    import numpy as np
    import soxr
    from ..config import CACHE
    from ..server.catalog import DRAMA, DRAMA_ENV, DRAMA_PYTHON
    from ..server.voices import InvalidInput

    started = time.perf_counter()
    CACHE.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=CACHE, prefix="take-") as temp:
        if worker is None or worker.poll() is not None:
            worker = subprocess.Popen(
                [DRAMA_PYTHON, "-I", "-B", "-X", "utf8", __file__, DRAMA], cwd=DRAMA_ENV,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            events = queue.Queue()
            threading.Thread(target=read_events, args=(worker.stdout, events), daemon=True).start()
        try:
            request = json.dumps([text, str(path), transcript, temp])
            worker.stdin.write(request.encode() + b"\n")
            worker.stdin.flush()
            ready = None
            index = 0
            while True:
                check()
                try:
                    event = events.get(timeout=.1)
                except queue.Empty:
                    continue
                if event == b"ready":
                    ready = time.perf_counter()
                elif event.startswith(b"part "):
                    index += 1
                    samples = np.frombuffer(base64.b64decode(event[5:], validate=True), dtype="<f4")
                    deliver(soxr.resample(samples, 44100, 24000), 24000)
                elif event == b"done" and index and ready is not None:
                    return ready - started, time.perf_counter() - ready
                elif event == b"memory":
                    raise InvalidInput("Drama 3 可用显存或内存不足，请释放资源后再试。")
                else:
                    raise InvalidInput("Drama 3 未能完成配音，请检查 NVIDIA 驱动、模型和台词标记。")
        except BaseException:
            release()
            raise


def stream_part(audio, output):
    # The pinned workflow calls its writer for each segment, then for the same audio joined.
    if ".part-" in output.name:
        samples = audio.detach().cpu().float().numpy().astype("<f4", copy=False)
        print("DSS:part", base64.b64encode(samples.tobytes()).decode("ascii"), flush=True)


def serve():
    # Use the release's cache directories and import paths without starting its web server.
    import os
    sys.path.insert(0, str(Path.cwd() / "tools"))
    import windows_launcher
    windows_launcher.configure_environment()
    os.environ.update(CUDA_MODULE_LOADING="LAZY", CUBLAS_WORKSPACE_CONFIG=":16:8")
    import torch
    from drama_low_vram.engine import DramaEngine, EngineOptions
    from drama_low_vram import workflows
    from drama_low_vram.workflows import DramaWorkflows, VoiceReference

    # Only this dedicated worker runs the workflow. Do not persist previews, takes or final WAV.
    workflows.write_wav = stream_part
    workflows.save_take = lambda *args, **kwargs: None

    class StagedProjection(torch.nn.Module):
        """Keep a bias-free attention projection in pinned RAM across codec swaps."""
        def __init__(self, linear):
            super().__init__()
            if linear.bias is not None:
                raise ValueError("Unexpected Drama 3 projection bias")
            self.weight = torch.empty_like(linear.weight, device="cpu", pin_memory=True)
            self.weight.copy_(linear.weight.detach())

        def forward(self, x):
            return torch.nn.functional.linear(x, self.weight.to(x.device, non_blocking=True))

    torch.set_num_threads(1)
    small_gpu = torch.cuda.mem_get_info()[1] <= 8 * 1024**3
    engine = DramaEngine(EngineOptions(checkpoint=Path(sys.argv[1]), backbone_graph=True,
                                       combined_decode_bank=True, host_gather="auto", prefix_cache_mib=256,
                                       cache_experts=0 if small_gpu else None, context_bucket_size=128))
    workflow = DramaWorkflows(engine)
    for line in sys.stdin:
        text, path, transcript, folder = json.loads(line)
        reference = VoiceReference(path, transcript)
        if engine.model is None:
            engine.prepare_reference(Path(path), reference.transcript())
            torch.cuda.empty_cache()
            engine.load()
            if small_gpu:
                # 30 × 48 MiB. Keep the engine's VRAM reserve for graphs and audio decoding.
                for layer in engine.model.backbone.model.layers:
                    if hasattr(layer, "linear_attn"):
                        attn = layer.linear_attn
                        attn.in_proj_qkv = StagedProjection(attn.in_proj_qkv)
                        attn.in_proj_z = StagedProjection(attn.in_proj_z)
                torch.cuda.empty_cache()
        print("DSS:ready", flush=True)
        report = workflow.run(
            "tts", VoiceReference("", text).transcript(), Path(folder) / "take.wav",
            references=[reference], max_chunk_chars=24, max_new_tokens=448,
            segment_ready=lambda part: None)
        if report["status"] != "complete":
            raise RuntimeError("Incomplete Drama 3 audio")
        print("DSS:done", flush=True)
    engine.close()


if __name__ == "__main__":
    try:
        serve()
    except (MemoryError, RuntimeError) as error:
        if isinstance(error, MemoryError) or "memory" in str(error).lower() or "VRAM" in str(error):
            print("DSS:memory", flush=True)
        raise
