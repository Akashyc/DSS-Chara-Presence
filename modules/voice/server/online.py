"""Opt-in Breeze Blue connection and role bindings, independent of the local model store."""
import json
import math
import re
import threading
import time
from contextlib import contextmanager

from ..config import SETTINGS, save_settings
from ..engines import breeze_blue
from . import voices
from .voices import InvalidInput

# Use the same character ranges for the editor estimate and the final balance check.
DOUBLE = ("[\u3400-\u4DBF\u4E00-\u9FFF\uF900-\uFAFF\U00020000-\U0002FA1F\U00030000-\U000323AF"
          "\u3041-\u3096\u309D-\u309F\u30A1-\u30FA\u30FD-\u30FF\u31F0-\u31FF\uFF66-\uFF9D"
          "\u1100-\u11FF\u3131-\u318E\uA960-\uA97F\uAC00-\uD7AF\uD7B0-\uD7FF]")


def estimate(text):
    return (len(text) + len(re.findall(DOUBLE, text))) / 10


def validate_role(role):
    if not voices.valid_name(role):
        raise InvalidInput("请填写有效的音色名称，最多 32 个字。")
    if role.casefold() in {s.casefold() for s in (*voices.NAMES, *voices.NAMES.values())}:
        raise InvalidInput("这个角色仅限本地使用，请另选名称。")


class Account:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.settings = {"enabled": False, "id": "", "bindings": {}}
        self.info = {}
        self.voices = {}
        self.error = ""
        self.busy = False
        self.cooldown = 0
        self.running = {}

    def start(self):
        if not self.path.exists():
            return
        try:
            if self.path.resolve() != self.path:
                raise ValueError
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            if (not isinstance(saved, dict) or saved.keys() != self.settings.keys()
                    or type(saved["enabled"]) is not bool or not isinstance(saved["id"], str)
                    or (saved["enabled"] and not saved["id"])
                    or not isinstance(saved["bindings"], dict)):
                raise ValueError
            for role, pair in saved["bindings"].items():
                validate_role(role)
                if (not isinstance(pair, dict) or pair.keys() != {"voice", "language"}
                        or any(not isinstance(v, str) for v in pair.values())):
                    raise ValueError
            self.settings = saved
        except (OSError, ValueError, RecursionError):
            self.error = "无法读取 Breeze 在线设置，保留本地合成。请检查 data/settings/breeze-online.json。"
            return
        if saved["enabled"]:
            self.busy = True
            threading.Thread(target=self._refresh, args=("startup",), daemon=True).start()

    def _save(self, **changes):
        updated = {**self.settings, **changes}
        save_settings(self.path, updated)
        self.settings = updated

    @property
    def connected(self):
        return self.settings["enabled"] and self.info.get("id") == self.settings["id"]

    def _check_limit(self):
        remaining = self.cooldown - time.monotonic()
        if remaining > 0:
            raise breeze_blue.Limited(math.ceil(remaining))

    def _ready(self):
        if not self.connected:
            raise InvalidInput(self.error or "请先在模型库连接并启用 Breeze 在线。")

    def snapshot(self):
        with self.lock:
            info = self.info
            bindings = {}
            if self.connected:
                for role, pair in self.settings["bindings"].items():
                    item = self.voices.get(pair["voice"])
                    if item:
                        bindings[role] = {**pair, "name": item["name"], "sourceLanguage": item["language"]}
            return {"enabled": self.settings["enabled"], "connected": self.connected, "busy": self.busy,
                    "error": self.error, "bindings": bindings, "account": info.get("id", "")[-6:],
                    **{k: v for k, v in info.items() if k != "id"}}

    @contextmanager
    def _client(self):
        self._check_limit()
        try:
            yield breeze_blue.Client()
        except breeze_blue.CredentialError as error:
            with self.lock:
                self.info, self.voices, self.error = {}, {}, str(error)
            raise
        except breeze_blue.Limited as error:
            self.cooldown = time.monotonic() + error.seconds
            raise
        except (KeyError, TypeError, AttributeError, OverflowError):
            raise InvalidInput(breeze_blue.INVALID_REPLY) from None

    def configure(self, action, data):
        with self.lock:
            if self.busy:
                raise InvalidInput("正在核对 Breeze 账户，请稍后再试。")
            if action == "disable":
                self._save(enabled=False)
                self.info, self.voices, self.error = {}, {}, ""
                return
            if action in ("bind", "unbind"):
                self._ready()
                role = data.get("role")
                validate_role(role)
                bindings = self.settings["bindings"].copy()
                if action == "unbind":
                    bindings.pop(role, None)
                else:
                    voice, lang = data.get("voice"), data.get("language")
                    model = data.get("model")
                    if not isinstance(voice, str) or voice not in self.voices:
                        raise InvalidInput("请选择当前账户可用的官方音色。")
                    if not isinstance(model, str) or lang not in self.info["models"].get(model, []):
                        raise InvalidInput("请选择当前在线模型支持的语言。")
                    bindings[role] = {"voice": voice, "language": lang}
                self._save(bindings=bindings)
                return
            if action not in ("test", "enable", "refresh"):
                raise InvalidInput("未知的在线设置。")
            if action == "refresh" and not self.settings["enabled"]:
                raise InvalidInput("请先启用 Breeze 在线。")
            if action == "enable" and not self.info:
                raise InvalidInput("请先测试 Breeze 在线连接。")
            self.busy = True
        self._refresh(action)

    def voice_page(self, number):
        with self.lock:
            self._ready()
            identity = self.info["id"]
        with self._client() as api:
            page = api.voice_page(number)
        with self.lock:
            if not self.connected or self.info["id"] != identity:
                raise InvalidInput("Breeze 连接已更改，请重新打开音色列表。")
            self.voices.update(page["voices"])
        return page

    def _refresh(self, action):
        try:
            with self._client() as api:
                info = api.inspect()
                identity = info["id"]
                if action == "enable" and identity != self.info.get("id"):
                    raise InvalidInput("Windows 凭据已变更，请重新测试连接并核对音色。")
                same = identity == self.settings["id"]
                enabled = action == "enable" or self.settings["enabled"] and same
                catalog = {}
                if enabled and action == "test":
                    catalog = self.voices
                    info["usage"] = self.info.get("usage")
                elif enabled:
                    info["usage"] = api.usage(identity)
                    if same:
                        catalog = api.bound_voices(self.settings["bindings"])
            with self.lock:
                if action == "enable":
                    self._save(id=identity, enabled=True, bindings=self.settings["bindings"] if same else {})
                self.info, self.voices = info, catalog
                changed = self.settings["id"] and identity != self.settings["id"]
                self.error = "账户凭据已更换，需重新启用并绑定音色。" if changed else ""
        except (InvalidInput, OSError) as error:
            with self.lock:
                self.info, self.voices = {}, {}
                self.error = str(error) if isinstance(error, InvalidInput) else "Breeze 在线设置保存失败。"
            if action != "startup":
                raise
        finally:
            with self.lock:
                self.busy = False

    def binding(self, model, role):
        with self.lock:
            self._ready()
            self._check_limit()
            validate_role(role)
            pair = self.settings["bindings"].get(role)
            if not pair or pair["voice"] not in self.voices:
                raise InvalidInput("请在语音室为这个角色绑定当前账户的在线音色。")
            if pair["language"] not in self.info["models"].get(model, []):
                raise InvalidInput("该在线模型不支持音色绑定的朗读语言，请更改语言或模型。")
            return (self.info["id"], pair["voice"], pair["language"])

    def interrupt(self, stop):
        with self.lock:
            client = self.running.get(stop)
            if client:
                client.interrupt()

    def generate(self, data, text, direction, deliver, stop, check):
        identity, voice, lang = data["binding"]

        def before_send():
            check()
            with self.lock:
                self._ready()
                self._check_limit()
                if self.info["id"] != identity:
                    raise InvalidInput("Breeze 账户已变更，原任务未发送。")

        before_send()
        with self._client() as api:
            with self.lock:
                self.running[stop] = api
            try:
                current = api.balance()
                before_send()
                with self.lock:
                    if current["id"] != identity:
                        raise breeze_blue.CredentialError("Windows 凭据已更换，请重新测试连接并绑定音色。")
                    self.info.update(current)
                needed = estimate(text)
                if current["balance"] < needed:
                    raise InvalidInput("Breeze 账户可用积分不足，未提交本次合成。")
                if current["remaining"] is not None and current["remaining"] < needed:
                    raise InvalidInput("Breeze 密钥剩余额度不足，未提交本次合成。")
                api.generate(data["model"], voice, lang, text, direction, deliver, before_send)
            finally:
                with self.lock:
                    self.running.pop(stop, None)


account = Account(SETTINGS / "breeze-online.json")
