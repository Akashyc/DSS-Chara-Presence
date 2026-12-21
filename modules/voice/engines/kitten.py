"""CPU inference in a disposable worker so switching models returns its memory."""
import os
import sys
import time
from concurrent.futures import ProcessPoolExecutor, wait
from concurrent.futures.process import BrokenProcessPool
from functools import cache
from multiprocessing import active_children, get_context

from ..config import CACHE, KITTEN_ENV, MODELS_DIR, PORTABLE
from ..server.catalog import HUB, KITTEN

pool = None
pid = None
os.environ.update(HF_HOME=str(MODELS_DIR / "hf"), TORCH_HOME=str(CACHE / "torch"),
                  HF_HUB_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1",
                  NUMBA_CACHE_DIR=str(CACHE / "numba"), OMP_NUM_THREADS="8",
                  TOKENIZERS_PARALLELISM="false")


@cache
def load():
    if PORTABLE:
        sys.path.insert(0, str(KITTEN_ENV))
    from kittenml import KittenTTS
    return KittenTTS(str(KITTEN), device="cpu", cache_dir=str(HUB))


def release():
    global pool, pid
    if pool is not None:
        pool.shutdown(wait=True)
        pool = pid = None


def infer(text, path, transcript):
    start = time.perf_counter()
    engine = load()
    ready = time.perf_counter()
    try:
        samples = engine.generate(text, reference=str(path), reference_text=transcript,
                                  normalize=False)
    finally:
        # Kitten 0.9.9 keys both caches by path, which stays the same when the recording changes.
        engine._reference_cache.clear()
        engine.codec._ref_cache.clear()
    return samples, engine.sample_rate, ready - start, time.perf_counter() - ready


def generate(text, path, transcript, stop=None):
    # PyTorch can retain several GiB after deleting an engine. Exit the worker on model switch.
    global pool, pid
    start = time.perf_counter()
    try:
        if pool is None:
            pool = ProcessPoolExecutor(max_workers=1, mp_context=get_context("spawn"))
            pid = pool.submit(os.getpid).result()
        setup = time.perf_counter() - start
        future = pool.submit(infer, text, path, transcript)
        while stop is not None and not wait([future], timeout=.1).done:
            if stop.is_set():
                from .speech import Cancelled
                # Python 3.12 cannot cancel an executing Future. End only this pool's child.
                for child in active_children():
                    if child.pid == pid:
                        child.terminate()
                        break
                release()
                raise Cancelled
        samples, rate, loading, elapsed = future.result()
        return samples, rate, setup + loading, elapsed
    except BrokenProcessPool:
        release()
        raise
