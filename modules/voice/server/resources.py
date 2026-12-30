"""Sample local workers and admit a second generator only with measured headroom."""
import atexit
import os
import sys
from typing import NamedTuple

import psutil
import pynvml as nv

from ..engines import drama, kitten, ming, moss, music
from .catalog import CATALOG, MOSS_VARIANTS

GiB = 2**30

try:
    nv.nvmlInit()
    atexit.register(nv.nvmlShutdown)
    gpu = nv.nvmlDeviceGetHandleByIndex(0)
except (nv.NVMLError, OSError):
    gpu = None


def music_warning():
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        return "此运行库仅支持 Windows x64。"
    if gpu is None:
        return "未检测到 NVIDIA 显卡，请先检查驱动。"
    try:
        if nv.nvmlDeviceGetCudaComputeCapability(gpu)[0] < 8:
            return "当前显卡不支持 YuE2 所需的原生 BF16。"
        if nv.nvmlDeviceGetMemoryInfo(gpu).total < 7.5 * 2**30:
            return "当前显存低于建议的 8 GB，生成可能中断。"
    except nv.NVMLError:
        return "无法读取显卡规格，请先确认显卡与驱动兼容。"
    return ""


def usage():
    # Each HTTP request has its own thread. Sample both CPU counters over the same interval.
    processes = [psutil.Process()]
    pids = {kitten.pid}
    for process in (drama.worker, ming.worker, moss.worker, moss.codec, music.worker):
        if process and process.poll() is None:
            pids.add(process.pid)
    for pid in pids - {None}:
        try:
            processes.append(psutil.Process(pid))
        except psutil.Error:
            pass
    threads = psutil.cpu_count() or 1
    for process in processes:
        try:
            process.cpu_percent()
        except psutil.Error:
            pass
    cpu = psutil.cpu_percent(interval=.5)
    load = resident = 0
    for process in processes:
        try:
            load += process.cpu_percent()
            resident += process.memory_info().rss
        except psutil.Error:
            pass  # The selected model can change during this sample.
    share = round(load / threads, 1)
    ram = psutil.virtual_memory()
    result = {"cpu": cpu, "threads": threads, "ram": {"used": ram.total - ram.available, "total": ram.total},
              "service": {"cpu": share, "ram": resident}, "gpu": None}
    if gpu is not None:
        try:
            # v2 reports driver reservations separately, matching nvidia-smi's memory.used.
            vram = nv.nvmlDeviceGetMemoryInfo(gpu, version=nv.nvmlMemory_v2)
            result["gpu"] = {"name": nv.nvmlDeviceGetName(gpu),
                             "usage": nv.nvmlDeviceGetUtilizationRates(gpu).gpu,
                             "used": vram.used, "total": vram.total}
        except nv.NVMLError:
            pass
    return result


class Capacity(NamedTuple):
    device: str | None
    free: int
    ram: int


def capacity():
    ram = psutil.virtual_memory().available
    # An overridden device map or a second adapter makes the CUDA / NVML mapping ambiguous.
    if gpu is not None and "CUDA_VISIBLE_DEVICES" not in os.environ:
        try:
            if nv.nvmlDeviceGetCount() == 1:
                info = nv.nvmlDeviceGetMemoryInfo(gpu, version=nv.nvmlMemory_v2)
                if 0 <= info.free <= info.total and info.free + info.used + info.reserved == info.total:
                    return Capacity(nv.nvmlDeviceGetUUID(gpu), info.free, ram)
        except (nv.NVMLError, OSError):
            pass
    return Capacity(None, 0, ram)


def resident(job):
    """Breeze uses Vulkan in this process. Ming and CUDA models have dedicated workers."""
    engine = None
    if job.song:
        engine = music
    elif job.model == "drama3-w4a8":
        engine = drama
    elif job.model in MOSS_VARIANTS:
        engine = moss
    elif job.model.startswith("ming-"):
        engine = ming
    if engine:
        worker = engine.worker
        if not worker or worker.poll() is not None:
            return 0, 0
        pid = worker.pid
    else:
        pid = os.getpid()
    processes = (nv.nvmlDeviceGetComputeRunningProcesses if engine in (music, drama, moss)
                 else nv.nvmlDeviceGetGraphicsRunningProcesses)
    try:
        ram = psutil.Process(pid).memory_info().rss
        if engine is moss and (codec := moss.codec) and codec.poll() is None:
            ram += psutil.Process(codec.pid).memory_info().rss
    except psutil.Error:
        return 0, 0
    try:
        used = next((p.usedGpuMemory for p in processes(gpu) if p.pid == pid), 0)
    except (nv.NVMLError, OSError):
        used = None
    return used, ram


class Budget:
    """Learn on solo runs only. Never attribute overlapping allocations to one model."""

    def __init__(self):
        self.peaks = {}
        self.blocked = set()
        self.start = None

    def begin(self, job, now):
        self.start = now
        self.high = (0, 0)
        self.base = resident(job) if now.device and CATALOG[job.model].gpu_gib else (0, 0)

    def sample(self, job, now):
        if self.start is None or self.start.device != now.device:
            self.start = None
            return
        self.high = (max(self.high[0], self.start.free - now.free),
                     max(self.high[1], self.start.ram - now.ram))

    def finish(self, job):
        if not self.start or not self.start.device or self.high[0] < GiB / 8 or self.high[1] < GiB / 8:
            return
        key = (self.start.device, job.model)
        gpu_peak, ram_peak = self.peaks.get(key, (0, 0))
        self.peaks[key] = (max(gpu_peak, self.high[0], CATALOG[job.model].gpu_gib * GiB),
                           max(ram_peak, self.high[1]))

    def block(self, first, second):
        self.blocked.add(frozenset((first, second)))

    def allows(self, running, other, now):
        if frozenset((running.model, other.model)) in self.blocked:
            return False
        if not (CATALOG[running.model].gpu_gib and CATALOG[other.model].gpu_gib):
            return now.ram >= 16 * GiB
        if not self.start or not now.device or self.start.device != now.device:
            return False
        live = self.peaks.get((now.device, running.model))
        new = self.peaks.get((now.device, other.model))
        if not live or not new:
            return False
        # Never credit other programs' allocations. WDDM can hide a PID's VRAM
        # usage, in which case free memory must cover both full peaks.
        used, ram = resident(running)
        growth = 0 if used is None or self.base[0] is None else used - self.base[0]
        credit = max(0, min(growth, self.start.free - now.free))
        ram_credit = max(0, min(ram - self.base[1], self.start.ram - now.ram))
        gpu_left = max(0, max(live[0], self.high[0]) - credit)
        ram_left = max(0, max(live[1], self.high[1]) - ram_credit)
        return (now.free >= new[0] + gpu_left + max(GiB, (new[0] + live[0]) * .1)
                and now.ram >= new[1] + ram_left + 2 * GiB)
