"""Resident CUDA worker for the OpenMOSS Qwen3 GGUF with external embedding and output tables."""
import ctypes
import json
import os
from pathlib import Path
import struct
import sys


def generate(backbone, embed, heads, delay, prompt, limit):
    import numpy as np

    if (np.any(prompt < 0) or np.any(prompt[:, 0] >= backbone.n_vocab)
            or np.any(prompt[:, 1:] > delay.AUDIO_PAD_CODE)):
        raise ValueError("Invalid MOSS token")
    backbone.clear_kv()
    backbone.decode_batch(embed(prompt))
    state = delay.init_delay_state(prompt)
    config = delay.SamplingConfig()
    for step in range(limit):
        logits = heads.audio_all(backbone.get_hidden_state())
        token = delay.step(state, backbone.get_logits(), logits, config)
        if step + 1 >= delay.N_VQ:
            # Each channel is delayed by its index. The newest complete frame is this diagonal.
            frame = state.audio_history()[-delay.N_VQ:].diagonal()
            if not np.all(frame == delay.AUDIO_PAD_CODE):
                if np.any(frame < 0) or np.any(frame >= delay.AUDIO_PAD_CODE):
                    raise ValueError("Incomplete MOSS frame")
                print("FRAME", *frame)
        if state.is_stopping:
            return
        backbone.decode_single(embed(token[None, :])[0], pos=len(prompt) + step)
    raise RuntimeError("MOSS generation length exceeded")


def serve():
    root, model, deps = map(Path, sys.argv[1:4])
    sys.path[:0] = [str(Path(__file__).parent), str(deps)]
    os.environ["OPENBLAS_NUM_THREADS"] = "4"
    import numpy as np
    from moss_modules import _load_modules

    files = ("proc/_constants.py", "proc/sampling.py", "proc/delay_state.py",
             "proc/backbone.py", "proc/embedding.py", "proc/lm_heads.py")
    modules = _load_modules(root, json.loads(sys.argv[4]), files)
    api = modules["backbone"]
    runtime = Path.cwd()
    api._find_bridge_lib = lambda: runtime / "moss-backbone.dll"
    llama = ctypes.CDLL(str(runtime / "llama.dll"))
    llama.llama_supports_gpu_offload.restype = ctypes.c_bool
    if not llama.llama_supports_gpu_offload():
        raise RuntimeError("CUDA device required")
    with api.LlamaCppBackbone(model, n_ctx=2048, n_batch=192, n_gpu_layers=37, flash_attn="enabled") as backbone:
        if backbone.n_embd != 4096 or backbone.n_vocab != 155648:
            raise ValueError("Incompatible MOSS GGUF")
        embed = modules["embedding"].EmbeddingLookup(root / "embeddings")
        heads = modules["lm_heads"].NumpyLMHeads(root / "lm_heads")
        print("READY")
        stream = sys.stdin.buffer
        while header := stream.read(12):
            rows, limit, seed = struct.unpack("<III", header)
            if not 1 <= rows <= 1024 or not 1 <= limit <= 1024:
                raise ValueError("Invalid MOSS request length")
            prompt = np.frombuffer(stream.read(rows * 33 * 4), "<i4").reshape(rows, 33)
            np.random.seed(seed)
            generate(backbone, embed, heads, modules["delay_state"], prompt, limit)
            print("AUDIO_READY")


if __name__ == "__main__":
    try:
        serve()
    except MemoryError:
        print("MEMORY")
        raise
