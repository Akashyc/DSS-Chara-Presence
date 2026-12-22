"""One local queue for speech and music. Generation and playback finish independently."""
import io
import os
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .. import config
from ..engines import drama, music, speech
from . import prepare, resources
from .catalog import CATALOG
from .voices import InvalidInput


@dataclass(eq=False)
class Job:
    data: dict
    mode: str
    owner: str = ""
    scope: str = ""
    host: str = ""
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    stop: threading.Event = field(default_factory=threading.Event)
    done: threading.Event = field(default_factory=threading.Event)
    state: str = "queued"
    play: str = ""
    offset: int = 0
    pcm: bytearray = field(default_factory=bytearray)
    progress: dict = field(default_factory=dict)
    error: str = ""
    wait: str = ""
    path: Path | None = None
    score: str = ""
    load: float = 0
    elapsed: float = 0
    peer: str = ""
    source: int = 0
    legacy: bool = False
    revoked: bool = False
    memory: bytes | None = None
    stamp: os.stat_result | None = None
    truncated: bool = False
    submitted: float = field(default_factory=time.monotonic)

    def __post_init__(self):
        self.data = self.data.copy()
        self.model = self.data["model"]
        self.voice = self.data.get("voice")
        self.notice = ""
        if (self.data.get("performance") or "").strip() and not CATALOG[self.model].performance:
            self.notice = config.PERFORMANCE_NOTICE
            del self.data["performance"]
        self.song = self.mode == "song"
        if self.mode in ("speak", "both") or (self.mode == "preview" and self.data.get("stream")):
            self.play = "waiting"

    @property
    def status(self):
        if self.play in ("playing", "paused") or (self.play and self.state == "finished"):
            return self.play
        return self.state

    @property
    def active(self):
        return not self.done.is_set() or bool(self.play)

    @property
    def replayable(self):
        return (not self.song and self.status == "finished" and not self.active
                and bool(self.pcm or self.path or self.memory))

    def info(self):
        return {"id": self.id, "host": self.host, "mode": self.mode, "model": self.model,
                "voice": self.voice, "status": self.status, "generating": self.state == "generating",
                "active": self.active, "play": self.play, "wait": self.wait, "progress": self.progress,
                "error": self.error, "download": self.path is not None or self.memory is not None,
                "source": self.source, "notice": self.notice, "replayable": self.replayable,
                "unconfirmed": self.memory is not None, "score": bool(self.score),
                "load": self.load, "elapsed": self.elapsed, "truncated": self.truncated}

    def audio(self):
        if self.memory is not None:
            return io.BytesIO(self.memory)
        if not self.path or self.path.resolve() != self.path or not self.stamp:
            raise FileNotFoundError
        stream = self.path.open("rb")
        current = os.fstat(stream.fileno())
        if (not os.path.samestat(current, self.stamp) or current.st_nlink != 1
                or current.st_size != self.stamp.st_size or current.st_mtime_ns != self.stamp.st_mtime_ns):
            stream.close()
            raise FileNotFoundError
        return stream

    def save_agent(self, wav):
        if self.legacy:
            self.memory = wav
            return
        target = config.agent_file(self.id)
        prepare.check_location(target, config.OUTPUT)
        target.parent.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(".part")
        with part.open("xb") as stream:
            try:
                stream.write(wav)
                stream.flush()
            except OSError:
                stream.close()
                part.unlink(missing_ok=True)
                raise
        try:
            if target.exists():
                raise FileExistsError
            part.rename(target)
            self.path = target
        finally:
            part.unlink(missing_ok=True)


class Results:
    """Only the files created for this run are eligible for removal."""

    def __init__(self):
        self.folder = None
        self.owned = {}
        self.lock = threading.Lock()

    def create(self, job):
        with self.lock:
            if self.folder is None:
                prepare.check_location(config.CACHE, config.CACHE)
                config.CACHE.mkdir(parents=True, exist_ok=True)
                self.folder = Path(tempfile.mkdtemp(prefix="results-", dir=config.CACHE))
            path = self.folder / (job.id + ".wav")
            prepare.check_location(path, self.folder)
            with path.open("xb") as stream:
                self.owned[path] = os.fstat(stream.fileno())
            return path

    def remove(self, path):
        try:
            current = path.lstat()
            if (path.resolve() != path or path.parent != self.folder or current.st_nlink != 1
                    or not os.path.samestat(self.owned[path], current)):
                raise OSError("文件归属已变化")
            path.unlink()
            del self.owned[path]
        except OSError as error:
            print(f"已保留临时结果 {path.name}（{error}）。", flush=True)

    def close(self):
        if self.folder:
            for path in list(self.owned):
                self.remove(path)
            try:
                if self.folder.resolve() == self.folder:
                    self.folder.rmdir()
            except OSError as error:
                print(f"临时目录仍有文件，已保留（{error}）。", flush=True)


class TaskQueue:
    def __init__(self):
        self.changed = threading.Condition()
        self.jobs = {}
        self.running = {}
        self.results = Results()
        self.budget = resources.Budget()
        self.enabled = True
        self.closed = False
        self.scheduler = None

    def submit(self, job):
        with self.changed:
            if self.closed or not self.enabled:
                raise InvalidInput("语音室页面未连接，请先打开语音室。")
            self.jobs[job.id] = job
            if self.scheduler is None:
                self.scheduler = threading.Thread(target=self._schedule, daemon=True)
                self.scheduler.start()
            self.changed.notify_all()
            return job

    def uses(self, model=None):
        with self.changed:
            return any(not job.done.is_set() and (job.model == model if model else not job.song)
                       for job in self.jobs.values())

    def snapshot(self):
        with self.changed:
            return [job.info() for job in self.jobs.values()]

    def head(self):
        with self.changed:
            return next((job for job in self.jobs.values() if job.play), None)

    def playback(self, job_id, state, offset):
        with self.changed:
            job = self.head()
            if not job or job.id != job_id:
                return
            if state not in ("playing", "paused", "ended", "failed") or type(offset) is not int:
                raise InvalidInput("播放状态无效。")
            job.offset = max(job.offset, min(offset, len(job.pcm) // 2))
            if state == "ended":
                if not job.done.is_set() or job.offset * 2 < len(job.pcm):
                    raise InvalidInput("当前语音尚未播放完毕。")
                job.play = ""
                if job.mode != "speak":
                    job.pcm.clear()
            elif state == "failed":
                self.cancel(job.id, error="网页播放失败，请检查音频设备。")
            else:
                job.play = state
            self.changed.notify_all()

    def cancel(self, task_id=None, *, owner=None, scope=None, error=""):
        with self.changed:
            stopped = False
            for job in self.jobs.values():
                if ((task_id is not None and job.id != task_id) or (owner is not None and job.owner != owner)
                        or (scope is not None and job.scope != scope) or not job.active):
                    continue
                stopped = True
                job.stop.set()
                job.play = ""
                job.pcm.clear()
                job.error = error
                if job in self.running.values():
                    job.state = "stopping"
                else:
                    job.state = "failed" if error else "stopped"
                    job.data.clear()
                    job.done.set()
            self.changed.notify_all()
            return stopped

    def _schedule(self):
        with self.changed:
            while not self.closed:
                if len(self.running) == 1:
                    self.budget.sample(next(iter(self.running.values())), resources.capacity())
                if self.enabled:
                    self._dispatch()
                if not self.running:
                    if not self.enabled and any(job.state == "queued" for job in self.jobs.values()):
                        self.changed.wait()
                        continue
                    self.scheduler = None
                    return
                self.changed.wait(.15)

    def _dispatch(self):
        for job in self.jobs.values():
            if job.state != "queued":
                continue
            if job.song in self.running:
                job.wait = "queue"
                continue
            running = next(iter(self.running.values()), None)
            if running:
                if not self.budget.allows(running, job, resources.capacity()):
                    job.wait = "memory"
                    break
            else:
                if job.song and drama.worker:
                    drama.release()
                self.budget.begin(job, resources.capacity())
            job.state, job.wait = "generating", ""
            self.running[job.song] = job
            threading.Thread(target=self._run, args=(job, running), daemon=True).start()
            self.changed.notify_all()

    def _emit(self, job, item):
        with self.changed:
            if job.stop.is_set():
                raise speech.Cancelled
            if isinstance(item, bytes):
                job.pcm.extend(item)
            elif "score" in item:
                job.score = item["score"]
                job.truncated = item.get("truncated", False)
                job.load, job.elapsed = item["load"], item["elapsed"]
            elif item:
                job.progress = item
            self.changed.notify_all()

    def _run(self, job, running):
        with self.changed:
            if running and self.running.get(not job.song) is running and not job.stop.is_set():
                if not self.budget.allows(running, job, resources.capacity()):
                    del self.running[job.song]
                    job.state, job.wait = "queued", "memory"
                    return
                self.budget.start = None
                job.peer, running.peer = running.model, job.model
        path = None
        try:
            if job.stop.is_set():
                raise speech.Cancelled
            def emit(item):
                self._emit(job, item)

            if job.song:
                path = self.results.create(job)
                job.progress = {"stage": "load"}
                music.generate({k: v for k, v in job.data.items() if k != "model"}, job.stop,
                               emit, destination=path)
            else:
                wav, job.load, job.elapsed = speech.synthesize(
                    job.data, emit if job.play else None, job.stop, want_wav=job.mode != "speak")
                if job.mode == "preview" and not job.stop.is_set():
                    path = self.results.create(job)
                    path.write_bytes(wav)
            with self.changed:
                if job.stop.is_set():
                    raise speech.Cancelled
                if job.mode in ("message", "both"):
                    job.save_agent(wav)
                else:
                    job.path = path
                if job.path:
                    job.stamp = job.path.stat()
                job.state = "finished"
        except speech.Cancelled:
            job.stop.set()
        except Exception as error:
            if isinstance(error, InvalidInput):
                job.error = str(error)
            elif isinstance(error, (OSError, prepare.InstallError)):
                job.error = "保存结果失败，请检查本机目录、可用磁盘空间和写入权限。"
            elif isinstance(error, MemoryError):
                job.error = "可用显存或内存不足，请释放资源后重试。"
                with self.changed:
                    if job.peer and not job.stop.is_set():
                        self.budget.block(job.model, job.peer)
            else:
                job.error = f"生成中断（{type(error).__name__}），请检查本机模型和运行环境。"
            if not job.song:
                speech.release()
        finally:
            with self.changed:
                del self.running[job.song]
                if job.stop.is_set() or job.error:
                    if path and not job.path:
                        self.results.remove(path)
                    job.state = "failed" if job.error else "stopped"
                    job.play = job.score = ""
                    job.pcm.clear()
                elif not self.running:
                    self.budget.finish(job)
                job.data.clear()
                job.done.set()
                self.changed.notify_all()

    def close(self):
        with self.changed:
            if self.closed:
                return
            self.closed = True
            self.enabled = False
            self.cancel(error="语音室已退出。")
            for job in self.running.values():
                job.done.set()
            self.changed.wait_for(lambda: not self.running)
            for job in self.jobs.values():
                job.pcm.clear()
        self.results.close()
