"""Opt-in MOSS speech with cloud voice IDs bound to the tested Windows credential."""
import hashlib
import json
import re
import threading

from ..config import SETTINGS, save_settings
from ..engines import breeze_blue, moss_online
from .catalog import MOSS_ONLINE
from .voices import InvalidInput


def valid_choice(key):
    return isinstance(key, str) and bool(re.fullmatch(r"moss:[0-9a-f]{24}", key))


def _voices(api, version):
    choices = {}
    for source in ("private", "public"):
        cursor = None
        seen = set()
        while True:
            entries, cursor = api.voice_page(source, cursor)
            for voice, item in entries.items():
                key = hashlib.sha256(f"{version}\0{voice}".encode()).hexdigest()[:24]
                choices["moss:" + key] = (voice, item)
            if not cursor:
                break
            if cursor in seen or len(seen) >= 99:
                raise InvalidInput("MOSS 音色列表分页异常，请稍后刷新。")
            seen.add(cursor)
    return choices


class Account:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.settings = {"enabled": False, "version": 0}
        self.running = {}
        self.busy = False
        self._clear()

    def _clear(self, error=""):
        self.version = 0
        self.models = []
        self.voices = {}
        self.error = error

    @property
    def connected(self):
        return self.settings["enabled"] and self.version == self.settings["version"]

    def start(self):
        if not self.path.exists():
            return
        try:
            if self.path.resolve() != self.path:
                raise ValueError
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if (not isinstance(saved, dict) or saved.keys() != self.settings.keys()
                    or type(saved["enabled"]) is not bool or type(saved["version"]) is not int
                    or saved["enabled"] and saved["version"] <= 0):
                raise ValueError
        except (OSError, ValueError, RecursionError):
            self.error = "无法读取 MOSS 在线设置，请检查 data/settings/moss-online.json。"
            return
        self.settings = saved
        if saved["enabled"]:
            self.busy = True
            refresh = threading.Thread(target=self._refresh, args=("startup",), daemon=True)
            refresh.start()
            return refresh

    def snapshot(self):
        with self.lock:
            return {"enabled": self.settings["enabled"], "connected": self.connected,
                    "tested": bool(self.version), "busy": self.busy, "error": self.error,
                    "models": self.models,
                    "voices": {k: v for k, (_, v) in self.voices.items()} if self.connected else {}}

    def _save(self, version):
        # Windows last-write time detects a changed credential without saving the key.
        settings = {"enabled": bool(version), "version": version}
        save_settings(self.path, settings)
        self.settings = settings

    def configure(self, action):
        with self.lock:
            if self.busy:
                raise InvalidInput("正在核对 MOSS 在线账户，请稍后再试。")
            if action == "disable":
                self._save(0)
                self._clear()
                for api in self.running.values():
                    api.interrupt()
                return
            if action not in ("test", "enable", "refresh"):
                raise InvalidInput("未知的 MOSS 在线设置。")
            if action == "refresh" and not self.settings["enabled"]:
                raise InvalidInput("请先启用 MOSS 在线。")
            if action == "enable" and not self.version:
                raise InvalidInput("请先测试 MOSS 在线连接。")
            self.busy = True
        self._refresh(action)

    def _refresh(self, action):
        try:
            key, version = breeze_blue.credential(moss_online.TARGET, with_version=True)
            expected = self.version if action == "enable" else self.settings["version"]
            if action != "test" and version != expected:
                raise InvalidInput("MOSS 凭据已更换，请重新测试连接并启用。")
            api = moss_online.Client(key)
            available = api.models()
            models = [m for m in MOSS_ONLINE if m in available]
            if not models:
                raise InvalidInput("该账户未开放语音室支持的 MOSS 语音模型。")
            enabled = action == "enable" or self.settings["enabled"] and version == self.settings["version"]
            voices = _voices(api, version) if enabled else {}
            with self.lock:
                if action == "enable":
                    self._save(version)
                elif action == "test" and self.settings["enabled"] and not enabled:
                    self._save(0)
                self.version, self.models, self.voices, self.error = version, models, voices, ""
        except (InvalidInput, OSError) as error:
            with self.lock:
                self._clear(str(error) if isinstance(error, InvalidInput) else "MOSS 在线设置保存失败。")
            if action != "startup":
                raise
        finally:
            with self.lock:
                self.busy = False

    def resolve(self, model, key):
        with self.lock:
            if not self.connected:
                raise InvalidInput(self.error or "请先在模型库连接并启用 MOSS 在线。")
            if model not in self.models:
                raise InvalidInput("该 MOSS 模型不可用，请刷新并重新选择。")
            if not valid_choice(key) or key not in self.voices:
                raise InvalidInput("请选择当前账户可用的 MOSS 在线音色。")
            return self.version, self.voices[key][0]

    def interrupt(self, stop):
        with self.lock:
            if stop in self.running:
                self.running[stop].interrupt()

    def generate(self, data, text, direction, deliver, stop, check):
        version, voice = data["onlineVoice"]

        def before_send():
            check()
            if self.resolve(data["model"], data["voice"]) != (version, voice):
                raise InvalidInput("MOSS 账户或音色已变更，原任务未发送。")

        before_send()
        try:
            key, current = breeze_blue.credential(moss_online.TARGET, with_version=True)
            if current != version:
                raise breeze_blue.CredentialError("MOSS 凭据已更换，原任务未发送。请重新测试连接并启用。")
            api = moss_online.Client(key)
            with self.lock:
                self.running[stop] = api
            api.generate(data["model"], voice, text, deliver, before_send)
        except breeze_blue.CredentialError as error:
            with self.lock:
                if self.version == version:
                    self._clear(str(error))
            raise
        finally:
            with self.lock:
                self.running.pop(stop, None)


account = Account(SETTINGS / "moss-online.json")
