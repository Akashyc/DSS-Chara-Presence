"""Route each Agent reply to the authorized studio player, WAV output, or both."""
import queue
import random
import threading
import time
import uuid
from dataclasses import dataclass, field

from ..engines import speech
from . import voices

FREQUENCIES = {"off": (0, 0), "interval": (1, 100), "probability": (0, 100), "content": (1, 3)}
SCENES = ("chat", "answer", "report")
CLIENT_TTL = 12


@dataclass
class Client:
    seen: float
    supports_auto: bool
    count: int = 0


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
        self.auto_reply = {"mode": "off", "value": 0}
        self.job = None
        self.player = None
        self.clients = {}

    def connection(self, owner, active, supports_auto=False):
        with self.lock:
            if active:
                now = time.monotonic()
                client = self.clients.get(owner)
                if client and client.seen >= now - CLIENT_TTL:
                    client.seen = now
                else:
                    self.clients[owner] = Client(now, supports_auto)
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
            auto = data.get("autoReply", self.auto_reply)
            if not isinstance(auto, dict) or set(auto) != {"mode", "value"}:
                raise voices.InvalidInput("请检查自动语音设置。")
            kind, value = auto["mode"], auto["value"]
            if not isinstance(kind, str) or kind not in FREQUENCIES:
                raise voices.InvalidInput("请选择自动语音方式。")
            low, high = FREQUENCIES[kind]
            if type(value) is not int or not low <= value <= high:
                raise voices.InvalidInput(f"请输入 {low} 到 {high} 之间的整数。")
            if self.voice != voice or self.auto_reply != auto:
                for client in self.clients.values():
                    client.count = 0
            self.auto_reply = auto if voice else {"mode": "off", "value": 0}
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
            cutoff = time.monotonic() - CLIENT_TTL
            self.clients = {key: client for key, client in self.clients.items() if client.seen >= cutoff}
            job = self.job
            if job and owner is not None and owner != job.owner:
                job = None
            return {"voice": self.voice, "replyMode": self.reply_mode, "autoReply": self.auto_reply,
                    "connected": self.player is not None,
                    "clientCount": len(self.clients),
                    "autoClientCount": sum(c.supports_auto for c in self.clients.values()),
                    "status": job.status if job else "idle", "mode": job.mode if job else None}

    def cancel(self, owner=None):
        with self.lock:
            if self.job and (owner is None or self.job.owner == owner):
                self.job.cancel()

    def _should_speak(self, owner, scene):
        if scene not in SCENES:
            raise voices.InvalidInput("请标明回复属于闲聊、简答或工作结论。")
        mode, value = self.auto_reply["mode"], self.auto_reply["value"]
        if mode == "content":
            return SCENES.index(scene) < value
        if mode == "probability":
            return random.randrange(100) < value
        if mode == "interval":
            client = self.clients[owner]
            client.count = (client.count + 1) % value
            return client.count == 0
        return False

    def begin(self, owner, action, model, text, scene=None):
        with self.lock:
            if action == "auto" and (not self.voice or owner not in self.clients or self.auto_reply["mode"] == "off"
                                     or (self.reply_mode != "message" and not self.player)):
                return None, None
            if not self.voice:
                raise voices.InvalidInput("请先在「Agent 连接」中允许本次使用。")
            if action == "speak" and self.reply_mode != "speak":
                raise voices.InvalidInput("请重新连接 DSS 语音 MCP 以使用新版回复方式。")
            # Some hosts use the voice-message tool for ordinary speech. Honor playback-only consent.
            mode = "message" if action == "file" and self.reply_mode != "speak" else self.reply_mode
            if mode != "message" and not self.player:
                raise voices.InvalidInput("请打开众生绘卷语音页面，点「在此页播放」连接播放器。")
            data = {"model": model, "voice": self.voice, "text": text}
            speech.validate(data)
            if action == "auto" and not self._should_speak(owner, scene):
                return None, None
            self.job = Job(owner, mode, self.player if mode != "message" else None)
            if self.job.player:
                self.job.player.put({"begin": self.job.id, "model": model, "voice": self.voice})
            return self.job, data
