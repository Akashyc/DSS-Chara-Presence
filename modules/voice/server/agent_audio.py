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
from .catalog import MODELS

FREQUENCIES = {"off": (0, 0), "interval": (1, 100), "probability": (0, 100), "content": (1, 3)}
SCENES = ("chat", "answer", "report")
CLIENT_TTL = 12
HOSTS = ("Codex", "DeepSeek Harness")
DEFAULTS = {"voice": voices.DEFAULT, "model": None, "replyMode": "speak",
            "autoReply": {"mode": "content", "value": 2}}


def validate_profile(profile):
    if not isinstance(profile, dict) or profile.keys() != DEFAULTS.keys():
        raise voices.InvalidInput("请检查宿主语音设置。")
    if profile["voice"] is not None and not voices.valid_name(profile["voice"]):
        raise voices.InvalidInput("请选择有效音色。")
    model = profile["model"]
    if model is not None and (not isinstance(model, str) or model not in MODELS):
        raise voices.InvalidInput("请选择有效模型。")
    if profile["replyMode"] not in ("speak", "both", "message"):
        raise voices.InvalidInput("请选择有效的回复方式。")
    auto = profile["autoReply"]
    if not isinstance(auto, dict) or set(auto) != {"mode", "value"}:
        raise voices.InvalidInput("请检查自动语音设置。")
    kind, value = auto["mode"], auto["value"]
    if not isinstance(kind, str) or kind not in FREQUENCIES:
        raise voices.InvalidInput("请选择自动语音方式。")
    low, high = FREQUENCIES[kind]
    if type(value) is not int or not low <= value <= high:
        raise voices.InvalidInput(f"请输入 {low} 到 {high} 之间的整数。")


def save_settings(path, values):
    if path:
        temp = path.with_suffix(".new")
        if path.resolve() != path or temp.resolve() != temp:
            raise OSError("请使用项目内的 MCP 设置文件。")
        temp.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)


@dataclass
class Client:
    seen: float
    supports_auto: bool
    host: str
    pid: int | None
    since: float = field(default_factory=time.time)
    sessions: int | None = None
    counts: dict = field(default_factory=dict)


@dataclass
class Job:
    owner: str
    mode: str
    player: queue.SimpleQueue | None
    host: str = ""
    scope: str = ""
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
        self.authorized = False
        self.profiles = {"*": DEFAULTS}
        self.profiles_path = restrictions_path and restrictions_path.with_name("agent-profiles.json")
        if self.profiles_path and self.profiles_path.exists():
            if self.profiles_path.resolve() != self.profiles_path:
                raise ValueError("请使用项目内的宿主语音设置文件。")
            profiles = json.loads(self.profiles_path.read_text(encoding="utf-8"))
            if not isinstance(profiles, dict) or "*" not in profiles:
                raise ValueError("请检查 data/settings/agent-profiles.json。")
            for host, profile in profiles.items():
                if not host or not host.isprintable():
                    raise ValueError("请检查宿主名称。")
                validate_profile(profile)
            self.profiles = profiles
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

    def connection(self, owner, active, supports_auto=False, identify=None, sessions=None):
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
                client = self.clients[owner] = Client(now, supports_auto, host, pid)
            client.sessions = sessions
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
            save_settings(self.restrictions_path, rules)
            self.restrictions = rules
            client.counts.clear()
            if action == "delete":
                del self.clients[owner]
            if action != "resume" and self.job and self.job.owner == owner:
                self.job.cancel()

    def _hosts(self):
        return list(dict.fromkeys([*HOSTS, *(c.host for c in self.clients.values()), *self.profiles]))

    def _profile(self, host):
        return self.profiles.get(host, self.profiles["*"])

    def settings(self, data):
        with self.lock:
            if "voice" in data and data["voice"] is None:
                self.authorized = False
                if self.job:
                    self.job.cancel()
                if self.player:
                    self.player.put(None)
                    self.player = None
                for client in self.clients.values():
                    client.counts.clear()
                return
            if not data:
                return
            host = data.get("host", "*")
            if host not in self._hosts():
                raise voices.InvalidInput("请选择已识别的宿主。")
            old = self._profile(host)
            profile = {key: data.get(key, old[key]) for key in DEFAULTS}
            validate_profile(profile)
            voices.reference(profile["voice"])
            if self.profiles.get(host) != profile:
                updated = {**self.profiles, host: profile}
                if not updated["*"]["voice"]:
                    updated["*"] = {**updated["*"], "voice": profile["voice"]}
                save_settings(self.profiles_path, updated)
                self.profiles = updated

                def affected(name):
                    return host == (name if name in updated else "*")

                if old["voice"] != profile["voice"] or old["autoReply"] != profile["autoReply"]:
                    for client in self.clients.values():
                        if affected(client.host):
                            client.counts.clear()
                if self.job and affected(self.job.host) and any(old[k] != profile[k] for k in ("voice", "model")):
                    self.job.cancel()
            # Old pages grant with a voice alone. A host-specific save never implies consent.
            if data.get("authorize") is True or ("host" not in data and "voice" in data):
                self.authorized = True

    def connect(self):
        with self.lock:
            if not self.authorized:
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

    def info(self, owner=None, scope=""):
        with self.lock:
            cutoff = time.monotonic() - CLIENT_TTL
            self.clients = {key: client for key, client in self.clients.items() if client.seen >= cutoff}
            job = self.job
            if job and owner is not None and (owner, scope) != (job.owner, job.scope):
                job = None
            connected = self.clients.keys() - self.restrictions.keys()
            profile = self._profile(self.clients[owner].host if owner in connected else "*")
            result = {**profile, "authorized": self.authorized, "voice": profile["voice"] if self.authorized else None,
                      "connected": self.player is not None, "clientCount": len(connected),
                      "autoClientCount": sum(self.clients[key].supports_auto for key in connected),
                      "status": job.status if job else "idle", "mode": job.mode if job else None}
            if owner is None:
                result.update(hosts=self._hosts(), profiles=self.profiles, jobHost=job.host if job else None)
                result["clients"] = [
                    {"id": key, "host": c.host, "pid": c.pid, "since": c.since, "sessions": c.sessions,
                     "disconnected": key not in connected, "supportsAuto": c.supports_auto,
                     "active": bool(job and job.owner == key and job.status in ("accepted", "generating", "playing", "paused"))}
                    for key, c in self.clients.items()]
            elif owner in connected:
                result["connection"] = {"host": self.clients[owner].host, "pid": self.clients[owner].pid,
                                        "id": owner[:8]}
            return result

    def cancel(self, owner=None, scope="", release=False):
        with self.lock:
            if release and owner in self.clients:
                self.clients[owner].counts.pop(scope, None)
            if self.job and (owner is None or (self.job.owner, self.job.scope) == (owner, scope)):
                self.job.cancel()

    def _should_speak(self, client, scope, scene, auto):
        if scene not in SCENES:
            raise voices.InvalidInput("请标明回复属于闲聊、简答或工作结论。")
        mode, value = auto["mode"], auto["value"]
        if mode == "content":
            return SCENES.index(scene) < value
        if mode == "probability":
            return random.randrange(100) < value
        if mode == "interval":
            client.counts[scope] = (client.counts.get(scope, 0) + 1) % value
            return client.counts[scope] == 0
        return False

    def begin(self, owner, action, model, text, scene=None, scope=""):
        with self.lock:
            # Management may have revoked this bridge since the HTTP request arrived.
            if owner not in self.clients or owner in self.restrictions:
                if action == "auto":
                    return None, None
                raise voices.InvalidInput("此 MCP 连接已停用，请在「Agent 连接」中查看。")
            client = self.clients[owner]
            profile = self._profile(client.host)
            voice, mode, auto = profile["voice"], profile["replyMode"], profile["autoReply"]
            model = profile["model"] or model
            if action == "auto" and (not self.authorized or not voice or not model or auto["mode"] == "off"
                                     or (mode != "message" and not self.player)):
                return None, None
            if not self.authorized:
                raise voices.InvalidInput("请先在「Agent 连接」中允许本次使用。")
            if not model:
                raise voices.InvalidInput("请先在「Agent 连接」或模型库选择已安装的模型。")
            if action == "speak" and mode != "speak":
                raise voices.InvalidInput("请重新连接 DSS 语音 MCP 以使用新版回复方式。")
            # Some hosts use the voice-message tool for ordinary speech. Honor playback-only consent.
            if action == "file" and mode != "speak":
                mode = "message"
            if mode != "message" and not self.player:
                raise voices.InvalidInput("请打开众生绘卷语音页面，点「在此页播放」连接播放器。")
            data = {"model": model, "voice": voice, "text": text}
            speech.validate(data)
            if action == "auto" and not self._should_speak(client, scope, scene, auto):
                return None, None
            self.job = Job(owner, mode, self.player if mode != "message" else None, client.host, scope)
            return self.job, data
