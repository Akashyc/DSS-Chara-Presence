"""Route each Agent reply to the authorized studio player, WAV output, or both."""
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field

from ..engines import speech
from . import voices


@dataclass
class Job:
    owner: str
    mode: str
    player: queue.SimpleQueue | None
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    stop: threading.Event = field(default_factory=threading.Event)
    drained: threading.Event = field(default_factory=threading.Event)
    status: str = "accepted"

    def cancel(self, failed=False):
        if not self.stop.is_set() and self.status in ("accepted", "generating", "playing", "paused"):
            self.status = "failed" if failed else "stopping"
            self.stop.set()
            if self.player:
                self.player.put({"stop": self.id, "failed": failed})
            self.drained.set()


class AgentAudio:
    def __init__(self):
        self.lock = threading.Lock()
        self.voice = None
        self.reply_mode = "speak"
        self.job = None
        self.player = None
        self.clients = {}

    def connection(self, owner, active):
        with self.lock:
            if active:
                self.clients[owner] = time.monotonic()
            else:
                self.clients.pop(owner, None)

    def settings(self, data):
        voice = data.get("voice")
        if voice is not None:
            voices.reference(voice)
        with self.lock:
            mode = data.get("replyMode", self.reply_mode)
            if mode not in ("speak", "both", "message"):
                raise voices.InvalidInput("请选择有效的回复方式。")
            if "voice" not in data:
                if not self.voice:
                    raise voices.InvalidInput("请先在「Agent 连接」中允许本次使用。")
                voice = self.voice
            if self.voice != voice:
                if self.job:
                    self.job.cancel()
                if voice is None and self.player:
                    self.player.put(None)
                    self.player = None
                self.voice = voice
            self.reply_mode = mode if self.voice else "speak"

    def connect(self):
        with self.lock:
            if not self.voice:
                raise voices.InvalidInput("请先在「Agent 连接」中允许本次使用。")
            if self.player:
                if self.job and self.job.status in ("accepted", "generating", "playing", "paused"):
                    raise voices.InvalidInput("请先停止当前播放，再切换播放页面。")
                self.player.put(None)
            self.player = queue.SimpleQueue()
            return self.player

    def disconnect(self, player):
        with self.lock:
            if self.player is player:
                self.player = None
                if self.job and self.job.player is player:
                    self.job.cancel()

    def playback(self, job_id, state):
        with self.lock:
            job = self.job
            if not job or job.id != job_id or not job.player or job.stop.is_set() or job.drained.is_set():
                return
            if state in ("playing", "paused"):
                job.status = state
            elif state == "ended":
                job.drained.set()
            elif state == "failed":
                job.cancel(failed=True)

    def info(self, owner=None):
        with self.lock:
            cutoff = time.monotonic() - 12
            self.clients = {key: t for key, t in self.clients.items() if t >= cutoff}
            job = self.job
            if job and owner is not None and owner != job.owner:
                job = None
            return {"voice": self.voice, "replyMode": self.reply_mode, "connected": self.player is not None,
                    "clientCount": len(self.clients),
                    "status": job.status if job else "idle", "mode": job.mode if job else None}

    def cancel(self, owner=None):
        with self.lock:
            if self.job and (owner is None or self.job.owner == owner):
                self.job.cancel()

    def begin(self, owner, action, model, text):
        with self.lock:
            if not self.voice:
                raise voices.InvalidInput("请先在「Agent 连接」中允许本次使用。")
            if action == "speak" and self.reply_mode != "speak":
                raise voices.InvalidInput("请重新连接 DSS 语音 MCP 以使用新版回复方式。")
            if action == "file" and self.reply_mode == "speak":
                raise voices.InvalidInput("请先在「Agent 连接」中允许返回 WAV 文件。")
            mode = "message" if action == "file" else self.reply_mode
            if mode != "message" and not self.player:
                raise voices.InvalidInput("请打开众生绘卷语音页面，点「在此页播放」连接播放器。")
            data = {"model": model, "voice": self.voice, "text": text}
            speech.validate(data)
            self.job = Job(owner, mode, self.player if mode != "message" else None)
            if self.job.player:
                self.job.player.put({"begin": self.job.id, "model": model, "voice": self.voice})
            return self.job, data
