"""Route each saved reply to the studio player, the requesting Agent, or both."""
import json
import random
import re
import threading
import time
from dataclasses import dataclass, field

from ..config import save_settings
from ..engines import speech
from . import moss_cloud, online, voices
from .catalog import BREEZE_ONLINE, MODELS, MOSS_ONLINE, ONLINE
from .tasks import Job, TaskQueue

FREQUENCIES = {"off": (0, 0), "interval": (1, 100), "probability": (0, 100), "content": (1, 3)}
SCENES = ("chat", "answer", "report")
CLIENT_TTL = 12
HOSTS = ("Codex", "DeepSeek Harness")
DEFAULTS = {"voice": None, "onlineVoice": None, "mossVoice": None, "model": None, "replyMode": "speak",
            "autoReply": {"mode": "content", "value": 2}}


def selected_voice(profile, active):
    model = profile["model"] or active
    if model in MOSS_ONLINE:
        return profile.get("mossVoice")
    if model in BREEZE_ONLINE:
        return profile.get("onlineVoice")
    return profile["voice"]


def validate_profile(profile):
    if not isinstance(profile, dict) or (profile.keys() | {"onlineVoice", "mossVoice"}) != DEFAULTS.keys():
        raise voices.InvalidInput("请检查宿主语音设置。")
    if profile["voice"] is not None and not voices.valid_name(profile["voice"]):
        raise voices.InvalidInput("请选择有效的本地音色。")
    if profile.get("onlineVoice") is not None and not online.valid_choice(profile["onlineVoice"]):
        raise voices.InvalidInput("请选择有效的在线音色。")
    if profile.get("mossVoice") is not None and not moss_cloud.valid_choice(profile["mossVoice"]):
        raise voices.InvalidInput("请选择有效的 MOSS 在线音色。")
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


@dataclass
class Client:
    seen: float
    supports_auto: bool
    host: str
    pid: int | None
    since: float = field(default_factory=time.time)
    sessions: int | None = None
    supports_performance: bool = False
    supports_singing: bool = False
    counts: dict = field(default_factory=dict)
    sources: dict = field(default_factory=dict)
    released: set = field(default_factory=set)


class AgentAudio:
    def __init__(self, restrictions_path=None, tasks=None):
        self.lock = threading.Lock()
        self.tasks = tasks or TaskQueue()
        self.sequences = {}
        self.profiles = {}
        self.profiles_path = restrictions_path and restrictions_path.with_name("agent-profiles.json")
        if self.profiles_path and self.profiles_path.exists():
            if self.profiles_path.resolve() != self.profiles_path:
                raise ValueError("请使用项目内的宿主语音设置文件。")
            profiles = json.loads(self.profiles_path.read_text(encoding="utf-8"))
            if not isinstance(profiles, dict):
                raise ValueError("请检查 data/settings/agent-profiles.json。")
            profiles.pop("*", None)  # Ignore the retired shared profile in older files.
            for host, profile in profiles.items():
                if not host or not host.isprintable():
                    raise ValueError("请检查宿主名称。")
                validate_profile(profile)
                profile.setdefault("mossVoice", None)
            self.profiles = profiles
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

    def upgrade_profiles(self):
        # Persist migrated choices before a later account save drops the old aliases.
        migrated = False
        for profile in self.profiles.values():
            if "onlineVoice" not in profile:
                profile["onlineVoice"] = online.account.legacy_choice(profile["voice"])
                migrated |= profile["onlineVoice"] is not None
        if migrated:
            save_settings(self.profiles_path, self.profiles)

    def connection(self, owner, active, supports_auto=False, identify=None, sessions=None, *,
                   supports_performance=False, supports_singing=False):
        with self.lock:
            if not active:
                self._revoke(owner)
                self.clients.pop(owner, None)
                return True
            if self.restrictions.get(owner) == "delete":
                return False
            now = time.monotonic()
            client = self.clients.get(owner)
            if client and client.seen >= now - CLIENT_TTL:
                client.seen = now
            else:
                if client:
                    self._revoke(owner)
                host, pid = identify() if identify else ("未知宿主", None)
                client = self.clients[owner] = Client(now, supports_auto, host, pid)
            client.sessions = sessions
            client.supports_performance = supports_performance
            client.supports_singing = supports_singing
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
            if action != "resume":
                self._revoke(owner)

    def _revoke(self, owner, scope=None):
        with self.tasks.changed:
            self.tasks.cancel(owner=owner, scope=scope)
            for job in self.tasks.jobs.values():
                if job.owner == owner and (scope is None or scope == job.scope):
                    job.revoked = True

    def _hosts(self):
        return list(dict.fromkeys([*HOSTS, *(c.host for c in self.clients.values()), *self.profiles]))

    def _profile(self, host):
        return self.profiles.get(host, DEFAULTS)

    def settings(self, data, active=None):
        with self.lock:
            host = data.get("host")
            if host == "*" or host not in self._hosts():
                raise voices.InvalidInput("请选择已识别的宿主。")
            old = self._profile(host)
            profile = {key: data.get(key, old.get(key)) for key in DEFAULTS}
            validate_profile(profile)
            model = profile["model"] or active
            if model in ONLINE:
                online.for_model(model).resolve(model, selected_voice(profile, active))
            else:
                voices.reference(profile["voice"])
            if profile["onlineVoice"] and (model in BREEZE_ONLINE or profile["onlineVoice"] != old.get("onlineVoice")):
                online.account.remember(profile["onlineVoice"])
            if self.profiles.get(host) != profile:
                updated = {**self.profiles, host: profile}
                save_settings(self.profiles_path, updated)
                self.profiles = updated

                if (selected_voice(old, active) != selected_voice(profile, active)
                        or old["autoReply"] != profile["autoReply"]):
                    for client in self.clients.values():
                        if client.host == host:
                            client.counts.clear()

    def info(self, owner=None, scope="", *, active=None):
        with self.lock, self.tasks.changed:
            cutoff = time.monotonic() - CLIENT_TTL
            for key, client in list(self.clients.items()):
                if client.seen < cutoff:
                    self._revoke(key)
                    del self.clients[key]
            connected = self.clients.keys() - self.restrictions.keys()
            jobs = [job for job in self.tasks.jobs.values() if job.owner and not job.revoked
                    and (owner is None or (owner, scope) == (job.owner, job.scope))]
            job = jobs[-1] if jobs else None
            result = {"connected": self.tasks.enabled and not self.tasks.closed,
                      "clientCount": len(connected),
                      "autoClientCount": sum(self.clients[key].supports_auto for key in connected),
                      "status": job.status if job else "idle", "mode": job.mode if job else None}
            if owner is not None:
                profile = self._profile(self.clients[owner].host) if owner in connected else DEFAULTS
                result.update(profile, voice=selected_voice(profile, active))
                result.pop("onlineVoice", None)
                result.pop("mossVoice", None)
            if owner is None:
                result.update(hosts=self._hosts(), profiles=self.profiles, jobHost=job.host if job else None)
                running = {j.owner for j in jobs if j.active}
                result["clients"] = [
                    {"id": key, "host": c.host, "pid": c.pid, "since": c.since, "sessions": c.sessions,
                     "disconnected": key not in connected, "supportsAuto": c.supports_auto,
                     "supportsPerformance": c.supports_performance, "supportsSinging": c.supports_singing,
                     "active": key in running}
                    for key, c in self.clients.items()]
            elif owner in connected:
                result["connection"] = {"host": self.clients[owner].host, "pid": self.clients[owner].pid,
                                        "id": owner[:8]}
                files = [j for j in jobs if j.returns_file and not j.legacy]
                result["fileTasks"] = [{"task_id": j.id, "status": j.status, "ready": bool(j.path)}
                                       for i, j in enumerate(files) if j.active or i >= len(files) - 20]
            return result

    def cancel(self, owner, scope="", release=False, task_id=None):
        with self.lock:
            if release:
                if owner in self.clients:
                    self.clients[owner].released.add(scope)
                    self.clients[owner].counts.pop(scope, None)
                    self.clients[owner].sources.pop(scope, None)
                self._revoke(owner, scope)
            else:
                return self.tasks.cancel(task_id, owner=owner, scope=scope)

    def result(self, owner, scope, task_id, legacy=False):
        with self.lock, self.tasks.changed:
            job = self.tasks.jobs.get(task_id)
            if (owner in self.clients and owner not in self.restrictions and job and not job.revoked
                    and (owner, scope) == (job.owner, job.scope) and job.returns_file
                    and job.legacy == legacy):
                return job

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

    def begin(self, owner, action, model, text, scene=None, scope="", *,
              performance=None, legacy=False, check_model=None, song=None):
        with self.lock:
            # The bridge or a single chat can be released while waiting for the model lock.
            client = self.clients.get(owner)
            if not client or owner in self.restrictions or scope in client.released:
                if action == "auto":
                    return None
                raise voices.InvalidInput("此 MCP 连接已停用或会话已结束，请在宿主重新连接。")
            profile = self._profile(client.host)
            voice, mode, auto = selected_voice(profile, model), profile["replyMode"], profile["autoReply"]
            model = profile["model"] or model
            if action == "auto" and (not voice or not model or auto["mode"] == "off" or not self.tasks.enabled):
                return None
            if not voice:
                source = "在线" if model in ONLINE else "本地"
                raise voices.InvalidInput(f"请在「Agent 连接」中选择并保存{source}音色。")
            if not model:
                raise voices.InvalidInput("请先在「Agent 连接」或模型库选择已安装的模型。")
            if action == "speak" and mode != "speak":
                raise voices.InvalidInput("请重新连接 DSS 语音 MCP 以使用新版回复方式。")
            # Some hosts use the voice-message tool for ordinary speech. Honor the configured delivery mode.
            if action == "file" and mode != "speak":
                mode = "message"
            if action == "sing":
                job = Job.from_song(song, voice, model, check_model, owner=owner, scope=scope,
                                    host=client.host, delivery=mode)
            else:
                data = {"model": model, "voice": voice, "text": text, "performance": performance}
                speech.validate(data)
                if check_model:
                    check_model(model)
            with self.tasks.changed:
                if action == "auto" and (not self.tasks.enabled or not self._should_speak(client, scope, scene, auto)):
                    return None
                if scope not in client.sources:
                    self.sequences[client.host] = self.sequences.get(client.host, 0) + 1
                    client.sources[scope] = self.sequences[client.host]
                if action != "sing":
                    job = Job(data, mode, owner, scope, client.host, legacy=legacy)
                job.source = client.sources[scope]
                return self.tasks.submit(job)
