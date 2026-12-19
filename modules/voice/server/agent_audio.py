"""Route each Agent reply to the authorized studio player, WAV output, or both."""
import json
import queue
import random
import re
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
    host: str
    pid: int | None
    since: float = field(default_factory=time.time)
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
    def __init__(self, restrictions_path=None):
        self.lock = threading.Lock()
        self.voice = None
        self.reply_mode = "speak"
        self.auto_reply = {"mode": "off", "value": 0}
        self.job = None
        self.player = None
        self.clients = {}
        self.restrictions_path = restrictions_path
        self.restrictions = {}
        if restrictions_path and restrictions_path.exists():
            if restrictions_path.resolve() != restrictions_path:
                raise ValueError("请使用项目内的 MCP 连接设置文件。")
            rules = json.loads(restrictions_path.read_text(encoding="utf-8"))
            if not isinstance(rules, dict) or not all(
                    re.fullmatch("[0-9a-f]{64}", key) and state in ("disconnect", "delete")
                    for key, state in rules.items()):
                raise ValueError("请检查 MCP 连接设置文件。")
            self.restrictions = rules

    def connection(self, owner, active, supports_auto=False, identify=None):
        with self.lock:
            if not active:
                self.clients.pop(owner, None)
                return True
            if self.restrictions.get(owner) == "delete":
                return False
            now = time.monotonic()
            client = self.clients.get(owner)
            if client and client.seen >= now - CLIENT_TTL:
                client.seen = now
            else:
                host, pid = identify() if identify else ("未知宿主", None)
                self.clients[owner] = Client(now, supports_auto, host, pid)
            return owner not in self.restrictions

    def manage(self, data):
        owner, action = data.get("id"), data.get("action")
        with self.lock:
            client = self.clients.get(owner) if isinstance(owner, str) else None
            if not client or client.seen < time.monotonic() - CLIENT_TTL:
                raise voices.InvalidInput("该连接已离线，请查看最新列表。")
            rules = self.restrictions.copy()
            if action == "resume" and owner in rules:
                del rules[owner]
            elif action == "disconnect" and owner not in rules:
                rules[owner] = action
            elif action == "delete" and data.get("confirm") is True:
                rules[owner] = action
            else:
                raise voices.InvalidInput("请检查当前连接状态和操作。")
            # Persist only blocked bridge digests. A fresh stdio session has a different ID.
            path = self.restrictions_path
            if path:
                temp = path.with_suffix(".new")
                if path.resolve() != path or temp.resolve() != temp:
                    raise OSError("请使用项目内的 MCP 连接设置文件。")
                temp.write_text(json.dumps(rules), encoding="utf-8")
                temp.replace(path)
            self.restrictions = rules
            client.count = 0
            if action == "delete":
                del self.clients[owner]
            if action != "resume" and self.job and self.job.owner == owner:
                self.job.cancel()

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
            connected = self.clients.keys() - self.restrictions.keys()
            result = {"voice": self.voice, "replyMode": self.reply_mode, "autoReply": self.auto_reply,
                      "connected": self.player is not None, "clientCount": len(connected),
                      "autoClientCount": sum(self.clients[key].supports_auto for key in connected),
                      "status": job.status if job else "idle", "mode": job.mode if job else None}
            if owner is None:
                result["clients"] = [
                    {"id": key, "host": c.host, "pid": c.pid, "since": c.since,
                     "disconnected": key not in connected, "supportsAuto": c.supports_auto,
                     "active": bool(job and job.owner == key and job.status in ("accepted", "generating", "playing", "paused"))}
                    for key, c in self.clients.items()]
            elif owner in connected:
                result["connection"] = {"host": self.clients[owner].host, "pid": self.clients[owner].pid,
                                        "id": owner[:8]}
            return result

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
            # Management may have revoked this bridge while the model was being checked.
            if owner not in self.clients or owner in self.restrictions:
                if action == "auto":
                    return None, None
                raise voices.InvalidInput("此 MCP 连接已停用，请在「Agent 连接」中查看。")
            if action == "auto" and (not self.voice or self.auto_reply["mode"] == "off"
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
