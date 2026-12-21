"""A desktop session has one studio. Only its live document can keep it running."""
import base64
import ctypes
import sys
import time
from contextlib import contextmanager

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
        self.deadline = None
        self.expired = False

    def attach(self, key, previous=None):
        with self.tasks.changed:
            if self.expired or self.tasks.closed or self.tasks.enabled:
                return False
            if self.key and (previous != self.key or key == previous or time.monotonic() >= self.deadline):
                return False
            self.key = key
            self.deadline = None
            self.tasks.enabled = True
            self.tasks.changed.notify_all()
            return True

    def owns(self, key):
        with self.tasks.changed:
            return bool(key and key == self.key and self.tasks.enabled and not self.tasks.closed)

    def detach(self, key):
        with self.tasks.changed:
            if self.owns(key):
                self.tasks.enabled = False
                self.deadline = time.monotonic() + GRACE
                self.tasks.changed.notify_all()

    def expire(self):
        with self.tasks.changed:
            if not self.expired and self.deadline is not None and time.monotonic() >= self.deadline:
                self.expired = True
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
                if job and job.pcm:
                    if current is not job:
                        current = job
                        cursor = 0
                        ended = False
                        packet.update(begin=job.id, offset=job.offset, waited=time.monotonic() - job.submitted)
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
