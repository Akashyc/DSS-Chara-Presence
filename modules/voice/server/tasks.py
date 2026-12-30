"""One local queue for speech and music. Generation and playback finish independently."""
import os
import threading
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .. import config
from ..engines import drama, moss, music, speech
from . import online, prepare, resources
from .catalog import CATALOG, MOSS_ONLINE, ONLINE
from .voices import InvalidInput

FILE_WAIT = 240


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
    sample_rate: int = 24000
    peer: str = ""
    source: int = 0
    legacy: bool = False
    revoked: bool = False
    stamp: os.stat_result | None = None
    truncated: bool = False
    submitted: float = 0
    delivery: str = ""
    pickup_until: float = 0
    project: object = None

    @classmethod
    def from_song(cls, data, voice, model, check_model, **options):
        request = music.validate(data)
        if not (options.get("project") and options["project"].original):
            check_model("yue2")
        if voice is not None:
            ref = {"voice": voice, "model": model, "text": music.reference_text(request["lyrics"])}
            speech.validate(ref)
            check_model("soulx-singer")
            check_model(model)
            request["reference"] = ref
        return cls({"model": "yue2", **request}, "song", **options)

    def __post_init__(self):
        if self.project and (self.owner or self.mode not in ("preview", "song")):
            raise InvalidInput("作品只能由本机创作页提交。")
        self.data = self.data.copy()
        self.model = self.data["model"]
        self.song = self.mode == "song"
        ref = self.data.get("reference", {}) if self.song else self.data
        self.voice = ref.get("voice")
        self.voice_model = ref.get("model")
        if self.mode == "clone":
            self.clone = online.account.clone_request(self.data)
            self.data = {"model": self.model, "clone": self.clone}
        elif self.voice_model in ONLINE:
            ref["onlineVoice"] = online.for_model(self.voice_model).resolve(self.voice_model, self.voice)
        self.notice = ""
        if (self.data.get("performance") or "").strip() and not CATALOG[self.model].performance:
            self.notice = config.PERFORMANCE_NOTICE
            del self.data["performance"]
        if (self.delivery or self.mode) in ("speak", "both") or (self.mode == "preview" and self.data.get("stream")):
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
    def returns_file(self):
        return (self.delivery or self.mode) in ("both", "message")

    @property
    def replayable(self):
        return self.downloadable and not self.active

    @property
    def downloadable(self):
        return self.path is not None and not self.project and not self.revoked

    def info(self):
        return {"id": self.id, "host": self.host, "mode": self.mode, "model": self.model,
                "sampleRate": 48000 if self.song else self.sample_rate,
                **({"project": self.project.id} if self.project else {}),
                **({"voiceModel": self.voice_model, "delivery": self.delivery} if self.song else {}),
                **({"clone": self.clone.info()} if self.mode == "clone" else {}),
                "voice": self.voice, "status": self.status, "generating": self.state == "generating",
                "active": self.active, "play": self.play, "wait": self.wait, "progress": self.progress,
                "error": self.error, "download": self.downloadable,
                "source": self.source, "notice": self.notice, "replayable": self.replayable,
                **({"resume": self.offset} if self.replayable and self.offset else {}),
                "score": self.downloadable and bool(self.score),
                "load": self.load, "elapsed": self.elapsed, "truncated": self.truncated}

    def audio(self):
        if not self.downloadable or self.path.resolve() != self.path or not self.stamp:
            raise FileNotFoundError
        stream = self.path.open("rb")
        current = os.fstat(stream.fileno())
        if (not os.path.samestat(current, self.stamp) or current.st_nlink != 1
                or current.st_size != self.stamp.st_size or current.st_mtime_ns != self.stamp.st_mtime_ns):
            stream.close()
            raise FileNotFoundError
        return stream


class TaskFiles:
    """Stage one task's files in the output directory, publishing the WAV last."""

    def __init__(self):
        self.owned = {}

    def stage(self, target, data=None):
        prepare.check_location(target, config.OUTPUT)
        config.OUTPUT.mkdir(parents=True, exist_ok=True)
        part = target.with_suffix(target.suffix + ".part")
        with part.open("xb") as stream:
            self.owned[part] = os.fstat(stream.fileno())
            if data is not None:
                stream.write(data)
        return part

    def check(self, path):
        current = path.lstat()
        if (path.resolve() != path or current.st_nlink != 1
                or not os.path.samestat(self.owned[path], current)):
            raise OSError("文件归属已变化")
        return current

    def publish(self):
        for part in reversed(list(self.owned)):
            target = part.with_suffix("")
            self.check(part)
            if target.exists() or target.is_symlink():
                raise FileExistsError
            part.rename(target)
            self.owned[target] = self.owned.pop(part)

    def discard(self):
        for path in self.owned:
            try:
                self.check(path)
                path.unlink()
            except OSError as error:
                print(f"已保留未完成的结果 {path.name}（{error}）。", flush=True)


class TaskQueue:
    def __init__(self):
        self.changed = threading.Condition()
        self.jobs = {}
        self.running = {}
        self.budget = resources.Budget()
        self.enabled = True  # Playback page only. Accepted work runs even when the page leaves.
        self.exchanges = 0
        self.last_activity = None
        self.closed = False
        self.scheduler = None

    def submit(self, job):
        with self.changed:
            if self.closed:
                raise InvalidInput("语音室已退出，请重新启动。")
            if not self.enabled and not (job.owner and job.returns_file):
                raise InvalidInput("语音室页面未连接，请先打开语音室。")
            if not self.enabled:
                job.play = ""
            if job.mode == "clone":
                for item in self.jobs.values():
                    if (item.mode == "clone" and item.clone.sample == job.clone.sample
                            and (item.active or (item.path and not item.clone.submitted))):
                        return item
            job.submitted = time.perf_counter()
            self.last_activity = time.monotonic()
            self.jobs[job.id] = job
            if self.scheduler is None:
                self.scheduler = threading.Thread(target=self._schedule, daemon=True)
                self.scheduler.start()
            self.changed.notify_all()
            return job

    def uses(self, model=None):
        with self.changed:
            pending = (job for job in self.jobs.values() if not job.done.is_set())
            if model is None:
                return any(job.voice_model for job in pending)
            return any(model in (job.model, job.voice_model) or (model == "soulx-singer" and job.song and job.voice)
                       for job in pending)

    def snapshot(self):
        with self.changed:
            return [job.info() for job in self.jobs.values()]

    def head(self):
        with self.changed:
            return min((job for job in self.jobs.values() if job.play and (not job.song or job.done.is_set())),
                       key=lambda job: job.submitted, default=None)

    def playback(self, job_id, state, offset):
        with self.changed:
            job = self.head()
            if not job or job.id != job_id:
                return
            if state not in ("playing", "paused", "ended", "failed") or type(offset) is not int:
                raise InvalidInput("播放状态无效。")
            frames = (job.stamp.st_size - 44) // 4 if job.song else len(job.pcm) // 2
            job.offset = max(job.offset, min(offset, frames))
            if state in ("ended", "failed"):
                if state == "ended" and (not job.done.is_set() or job.offset < frames):
                    raise InvalidInput("当前音频尚未播放完毕。")
                if state == "failed":
                    job.notice += "网页播放失败，请检查音频设备。"
                job.play = ""
                job.offset = 0
                job.pcm.clear()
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
                job.offset = 0
                job.pcm.clear()
                job.error = error
                if job in self.running.values():
                    job.state = "stopping"
                    if job.voice_model in ONLINE:
                        online.for_model(job.voice_model).interrupt(job.stop)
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
                self._dispatch()
                if not self.running:
                    self.scheduler = None
                    return
                self.changed.wait(.15)

    def _dispatch(self):
        for job in self.jobs.values():
            if job.state != "queued":
                continue
            song = self.running.get(True)
            if job.song in self.running or (song and song.progress.get("stage") == "reference"):
                job.wait = "queue"
                continue
            running = next(iter(self.running.values()), None)
            if running:
                if not self.budget.allows(running, job, resources.capacity()):
                    job.wait = "memory"
                    break
            else:
                if job.song:
                    drama.release()
                    moss.release()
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
                if job.play:
                    job.pcm.extend(item)
            elif "sampleRate" in item:
                job.sample_rate = item["sampleRate"]
            elif "score" in item:
                job.score = item["score"]
                job.truncated = item.get("truncated", False)
                job.load, job.elapsed = item["load"], item["elapsed"]
            elif item:
                job.progress = item
            self.changed.notify_all()

    def _reference(self, job):
        # Borrow the speech lane only for the two lines, after YuE2 has released the GPU.
        with self.changed:
            self._emit(job, {"stage": "reference"})
            self.changed.wait_for(lambda: False not in self.running or job.stop.is_set())
            if job.stop.is_set():
                raise speech.Cancelled
        try:
            return speech.synthesize(job.data["reference"], stop=job.stop)[0]
        finally:
            speech.release()

    def _run(self, job, running):
        with self.changed:
            if running and self.running.get(not job.song) is running and not job.stop.is_set():
                if not self.budget.allows(running, job, resources.capacity()):
                    del self.running[job.song]
                    job.state, job.wait = "queued", "memory"
                    return
                self.budget.start = None
                job.peer, running.peer = running.model, job.model
        files = TaskFiles()
        try:
            if job.stop.is_set():
                raise speech.Cancelled
            def emit(item):
                self._emit(job, item)

            path = config.task_file(job.id)
            if job.project:
                job.project.check_voice()
            if job.song and job.project:
                started = time.monotonic()
                job.project.song(job, files, path, lambda: self._reference(job), emit)
                job.elapsed = time.monotonic() - started
            elif job.song:
                started = time.monotonic()
                job.progress = {"stage": "load"}
                stage = files.stage(path)
                music.generate({k: v for k, v in job.data.items() if k in ("style", "lyrics", "abc")},
                               job.stop, emit, destination=stage)
                if job.voice:
                    from ..engines import singing
                    with stage.open("r+b") as stream:
                        if not os.path.samestat(files.check(stage), os.fstat(stream.fileno())):
                            raise OSError("文件归属已变化")
                        singing.render(stream, lambda: self._reference(job), job.stop, emit)
                    job.elapsed = time.monotonic() - started
                if job.score:
                    files.stage(path.with_suffix(".abc"), job.score.encode("utf-8"))
            else:
                wav, job.load, job.elapsed = speech.synthesize(
                    job.data, emit if job.play or job.model in MOSS_ONLINE else None, job.stop, want_wav=True)
                files.stage(path, wav)
            with self.changed:
                if job.stop.is_set():
                    raise speech.Cancelled
                files.publish()
                job.stamp = files.check(path)
                if job.project:
                    job.project.finish(job)
                job.path = path
                job.state = "finished"
                if job.song and job.play:
                    # Join at completion. Windows monotonic() can tie a new reply within 16 ms.
                    job.submitted = time.perf_counter()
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
            if not job.song and job.model not in ONLINE:
                speech.release()
        finally:
            with self.changed:
                del self.running[job.song]
                if job.stop.is_set() or job.error:
                    if not job.path:
                        files.discard()
                    job.state = "failed" if job.error else "stopped"
                    job.play = job.score = ""
                    job.pcm.clear()
                elif not self.running:
                    self.budget.finish(job)
                self.last_activity = time.monotonic()
                if job.owner and job.path and job.returns_file and not job.legacy:
                    job.pickup_until = self.last_activity + FILE_WAIT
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
