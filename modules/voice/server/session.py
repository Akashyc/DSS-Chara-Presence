"""One playback page per studio, with a bounded lifetime for background work."""
import base64
import ctypes
import sys
import time
from contextlib import contextmanager

from .voices import InvalidInput

GRACE = 5
DUPLICATE = "语音室已打开，请返回原页面。"


@contextmanager
def single_instance():
    if sys.platform != "win32":
        yield True
        return
    from ctypes import wintypes
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateMutexW.restype = wintypes.HANDLE
    kernel.CreateMutexW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR)
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel.CreateMutexW(None, False, r"Local\DSS-Voice-Studio")
    if not handle:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        yield ctypes.get_last_error() != 183  # ERROR_ALREADY_EXISTS
    finally:
        kernel.CloseHandle(handle)


class PageSession:
    def __init__(self, tasks):
        self.tasks = tasks
        self.tasks.enabled = False
        self.key = None
        self.recovery = None
        self.deadline = None
        self.expired = False

    def attach(self, key, recovery):
        with self.tasks.changed:
            if self.expired or self.tasks.closed or self.tasks.enabled or key == recovery or self._idle():
                return False
            if self.key and (recovery != self.recovery or key == self.key):
                return False
            self.key = key
            self.recovery = recovery
            self.sequence = 0
            self.deadline = None
            self.tasks.enabled = True
            self.tasks.changed.notify_all()
            return True

    def owns(self, key):
        with self.tasks.changed:
            return bool(key and key == self.key and self.tasks.enabled and not self.tasks.closed)

    def playback(self, key, data):
        with self.tasks.changed:
            sequence = data.get("sequence")
            if type(sequence) is not int or sequence <= 0:
                raise InvalidInput("播放回执序号无效。")
            # Older progress requests may arrive after a pause, or even after a reload.
            if not self.owns(key) or sequence <= self.sequence:
                return
            self.tasks.playback(data.get("id"), data.get("state"), data.get("offset"))
            self.sequence = sequence

    def detach(self, key):
        with self.tasks.changed:
            if self.owns(key):
                self.tasks.enabled = False
                self.tasks.last_activity = time.monotonic()
                self.deadline = self.tasks.last_activity + GRACE
                self.tasks.changed.notify_all()

    def _idle(self):
        now = time.monotonic()
        if self.deadline is not None and now >= self.deadline:
            # A later visit can resume from disk, but must not start speaking on its own.
            self.key = self.recovery = self.deadline = None
            for job in self.tasks.jobs.values():
                job.play = ""
                job.pcm.clear()
        last = self.tasks.last_activity
        if last is None or now < last + GRACE or self.tasks.exchanges:
            return False
        return not any(not job.done.is_set() or (not job.revoked and job.pickup_until > now)
                       for job in self.tasks.jobs.values())

    def expire(self):
        with self.tasks.changed:
            if not self.expired and not self.tasks.enabled and self._idle():
                self.expired = True
                self.tasks.close()
                return True
            return False

    def events(self, key):
        """Restore the full clip for replay, with the exact sample to resume from."""
        previous = current = None
        while True:
            with self.tasks.changed:
                if not self.owns(key):
                    return
                packet = {}
                state = self.tasks.snapshot()
                if state != previous:
                    packet["tasks"] = previous = state
                job = self.tasks.head()
                if job and job.song and current is not job:
                    current = job
                    packet.update(begin=job.id, offset=job.offset, waited=0)
                elif job and job.pcm:
                    if current is not job:
                        current = job
                        cursor = 0
                        ended = False
                        packet.update(begin=job.id, offset=job.offset, waited=time.perf_counter() - job.submitted)
                    if cursor < len(job.pcm):
                        end = min(cursor + 96 * 1024, len(job.pcm))
                        packet.update(id=job.id, pcm=base64.b64encode(job.pcm[cursor:end]).decode("ascii"))
                        cursor = end
                    if not ended and job.done.is_set() and cursor == len(job.pcm):
                        packet["end"] = job.id
                        ended = True
                if not packet and self.tasks.changed.wait(.5):
                    continue
            yield packet
