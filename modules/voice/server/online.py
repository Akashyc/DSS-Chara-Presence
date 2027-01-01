"""Opt-in Breeze Blue connection and account-scoped online voice choices."""
import hashlib
import io
import json
import math
import re
import threading
import time
import wave
from contextlib import contextmanager
from dataclasses import dataclass

from ..config import SETTINGS, save_settings
from ..engines import breeze_blue
from . import moss_cloud, voices
from .catalog import BREEZE_ONLINE, MOSS_ONLINE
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


def choice_id(identity, voice, language):
    # Provider IDs can be long. A colon keeps online choices distinct from local folder names.
    key = "\0".join((identity, voice, language)).encode()
    return "breeze:" + hashlib.sha256(key).hexdigest()[:24]


def valid_choice(key):
    return isinstance(key, str) and bool(re.fullmatch(r"breeze:[0-9a-f]{24}", key))


def for_model(model):
    if model in MOSS_ONLINE:
        return moss_cloud.account
    if model in BREEZE_ONLINE:
        return account
    raise InvalidInput("请选择支持的在线模型。")


@dataclass
class Clone:
    identity: str
    role: str
    language: str
    sample: str
    preview: str = ""
    units: int | None = None
    verification: bool = False
    submitted: bool = False

    def info(self):
        return {"account": self.identity[-6:], "language": self.language, "units": self.units,
                "verification": self.verification, "submitted": self.submitted}


class Account:
    def __init__(self, path):
        self.path = path
        self.lock = threading.RLock()
        self.settings = {"enabled": False, "id": "", "voices": {}}
        self.legacy = {}
        self.info = {}
        self.voices = {}
        self.suggestions = {}
        self.catalog_loaded = False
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
            if (not isinstance(saved, dict) or saved.keys() not in (self.settings.keys(), {"enabled", "id", "bindings"})
                    or type(saved["enabled"]) is not bool or not isinstance(saved["id"], str)
                    or (saved["enabled"] and not saved["id"])):
                raise ValueError
            # Only pre-upgrade profiles and browser preferences need the old alias lookup.
            old = "bindings" in saved
            records = saved.pop("bindings" if old else "voices")
            legacy = {}
            if not isinstance(records, dict):
                raise ValueError
            saved["voices"] = {}
            for role, pair in records.items():
                if (not isinstance(pair, dict) or pair.keys() != {"voice", "language"}
                        or any(not isinstance(v, str) for v in pair.values())
                        or not re.fullmatch("[a-z]{2}", pair["language"])):
                    raise ValueError
                key = choice_id(saved["id"], pair["voice"], pair["language"])
                if old:
                    validate_role(role)
                    legacy[role] = key
                elif key != role:
                    raise ValueError
                saved["voices"][key] = pair
            self.legacy = legacy
            self.settings = saved
        except (OSError, ValueError, RecursionError):
            self.error = "无法读取 Breeze 在线设置，保留本地合成。请检查 data/settings/breeze-online.json。"
            return
        if saved["enabled"]:
            self.busy = True
            refresh = threading.Thread(target=self._refresh, args=("startup",), daemon=True)
            refresh.start()
            return refresh

    def _save(self, **changes):
        updated = {**self.settings, **changes}
        save_settings(self.path, updated)
        self.settings = updated

    def legacy_choice(self, role):
        return self.legacy.get(role)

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

    def _check_voice(self, key):
        if key not in self.voices:
            raise InvalidInput("该在线音色已不可用，请重新选择。")
        if self.voices[key] is None:
            raise InvalidInput("该音色暂未核验，请在模型库刷新用量和音色。")

    def snapshot(self):
        with self.lock:
            info = self.info
            options = {}
            if self.connected:
                for token, pair in (self.settings["voices"] | self.suggestions).items():
                    key = pair["voice"]
                    if key not in self.voices:
                        continue
                    item = self.voices[key]
                    if item is None:
                        options[token] = {"language": pair["language"], "unverified": True}
                    else:
                        options[token] = {"voice": key, "language": pair["language"], "name": item["name"],
                                          "sourceLanguage": item["language"], "type": item["type"]}
            return {"enabled": self.settings["enabled"], "connected": self.connected, "busy": self.busy,
                    "error": self.error, "voices": options, "account": info.get("id", "")[-6:],
                    "catalogLoaded": self.catalog_loaded, "legacy": self.legacy if self.connected else {},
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
        if action == "catalog":
            return self.load_catalog()
        with self.lock:
            if self.busy:
                raise InvalidInput("正在核对 Breeze 账户，请稍后再试。")
            if action == "disable":
                self._save(enabled=False)
                self.info, self.voices, self.error = {}, {}, ""
                return
            if action == "choose":
                self._ready()
                voice, lang = data.get("voice"), data.get("language")
                model = data.get("model")
                if not isinstance(voice, str) or not self.voices.get(voice):
                    raise InvalidInput("请选择当前账户可用的音色。")
                if not isinstance(model, str) or lang not in self.info["models"].get(model, []):
                    raise InvalidInput("请选择当前在线模型支持的语言。")
                return self._choose(voice, lang)
            if action not in ("test", "enable", "refresh", "balance"):
                raise InvalidInput("未知的在线设置。")
            if action == "balance":
                self._ready()
            if action == "refresh" and not self.settings["enabled"]:
                raise InvalidInput("请先启用 Breeze 在线。")
            if action == "enable" and not self.info:
                raise InvalidInput("请先测试 Breeze 在线连接。")
            self.busy = True
        if action == "balance":
            return self._refresh_balance()
        self._refresh(action)

    def _refresh_balance(self):
        """仅更新已连接账户的积分和密钥额度，不重新载入模型、音色或切换账户。"""
        try:
            with self._client() as api:
                current = api.balance()
                with self.lock:
                    self._ready()
                    if current["id"] != self.info["id"]:
                        raise breeze_blue.CredentialError("Windows 凭据已更换，请重新测试连接并选择音色。")
                    self.info.update(current)
        finally:
            with self.lock:
                self.busy = False

    def _choose(self, voice, language):
        key = choice_id(self.info["id"], voice, language)
        if key not in self.settings["voices"]:
            pair = {"voice": voice, "language": language}
            self._save(voices={**self.settings["voices"], key: pair})
        return key

    def remember(self, key):
        with self.lock:
            self._ready()
            pair = self._pair(key)
            self._check_voice(pair["voice"])
            self._choose(**pair)

    def load_catalog(self):
        """Load personal voices on demand, with one page of official voices for empty accounts."""
        with self.lock:
            self._ready()
            if self.catalog_loaded:
                return
            info = self.info
        page = self.voice_page(1, "personal")
        if not page["voices"]:
            page = self.voice_page(1, "default")
        with self.lock:
            if not self.connected or self.info is not info:
                raise InvalidInput("Breeze 连接已更改，请重新选择在线音色。")
            for voice, item in page["voices"].items():
                language = item["language"]
                key = choice_id(info["id"], voice, language)
                self.suggestions[key] = {"voice": voice, "language": language}
            self.catalog_loaded = True

    def voice_page(self, number, source="default"):
        with self.lock:
            self._ready()
            identity = self.info["id"]
        with self._client() as api:
            if source == "personal" and api.key_info()["id"] != identity:
                raise breeze_blue.CredentialError("Windows 凭据已更换，请重新连接后查看个人音色。")
            page = api.voice_page(number, source)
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
                        catalog = api.saved_voices(self.settings["voices"])
            with self.lock:
                if action == "enable":
                    self._save(id=identity, enabled=True, voices=self.settings["voices"] if same else {})
                    if not same:
                        self.legacy = {}
                self.info, self.voices = info, catalog
                self.suggestions, self.catalog_loaded = {}, False
                changed = self.settings["id"] and identity != self.settings["id"]
                self.error = "账户凭据已更换，需重新启用并选择在线音色。" if changed else ""
        except (InvalidInput, OSError) as error:
            with self.lock:
                self.info, self.voices = {}, {}
                self.error = str(error) if isinstance(error, InvalidInput) else "Breeze 在线设置保存失败。"
            if action != "startup":
                raise
        finally:
            with self.lock:
                self.busy = False

    def _pair(self, key):
        if valid_choice(key):
            pair = self.settings["voices"].get(key) or self.suggestions.get(key)
            if pair:
                return pair
        raise InvalidInput("请选择当前 Breeze 账户的在线音色。")

    def resolve(self, model, key):
        with self.lock:
            self._ready()
            self._check_limit()
            pair = self._pair(key)
            self._check_voice(pair["voice"])
            if pair["language"] not in self.info["models"].get(model, []):
                raise InvalidInput("该在线模型不支持所选朗读语言，请更改语言或模型。")
            return (self.info["id"], pair["voice"], pair["language"])

    def source(self, role):
        validate_role(role)
        voices.usage(role, purpose="local")
        with self.lock:
            self._ready()
            identity = self.info["id"]
        path, _, _ = voices.reference(role)
        if path.stat().st_nlink != 1:
            raise InvalidInput("同步需要独立的本机录音。")
        # Send only the PCM recording, without file metadata, paths or the local transcript.
        buf = io.BytesIO()
        with wave.open(str(path)) as src, wave.open(buf, "wb") as out:
            out.setparams(src.getparams())
            out.writeframes(src.readframes(src.getnframes()))
        audio = buf.getvalue()
        if len(audio) > 5 * 1024 * 1024:
            raise InvalidInput("Breeze 要求参考录音不超过 5 MB。")
        digest = hashlib.sha256((identity + "\0" + role + "\0").encode() + audio).hexdigest()
        return audio, digest

    def clone_request(self, data):
        if data.get("authorized") is not True:
            raise InvalidInput("请先确认录音授权、上传内容和预览费用。")
        role, model, language = data.get("voice"), data.get("model"), data.get("language")
        if not isinstance(model, str) or model not in BREEZE_ONLINE:
            raise InvalidInput("同步录音需要选择 Breeze 在线模型。")
        _, digest = self.source(role)
        with self.lock:
            self._ready()
            if digest != data.get("sample"):
                raise InvalidInput("录音或账户已更改，请重新试听后确认。")
            if not isinstance(model, str) or language not in self.info["models"].get(model, ()):
                raise InvalidInput("请选择当前模型支持的录音语言。")
            return Clone(self.info["id"], role, language, digest)

    def save_clone(self, job, confirmed):
        if (confirmed is not True or not job or job.mode != "clone" or not job.done.is_set()
                or job.state != "finished" or not job.path or not job.clone.preview):
            raise InvalidInput("请先试听已完成的预览，再确认保存。")
        clone = job.clone
        with self.lock:
            self._ready()
            if self.busy or clone.submitted or clone.identity != self.info["id"]:
                raise InvalidInput("账户已更换或保存已提交，请先核对个人音色。")
            if clone.verification:
                raise InvalidInput("Breeze 要求先验证声音，请在平台完成验证后选择个人音色。")
            self.busy = True
        try:
            with self._client() as api:
                if api.key_info()["id"] != clone.identity:
                    raise breeze_blue.CredentialError("Windows 凭据已更换，未保存预览。")
                api.check_slot()

                def confirm():
                    if self.source(clone.role)[1] != clone.sample:
                        raise InvalidInput("本机录音或账户已变化，未保存该预览。")
                    clone.submitted = True

                name = voices.NAMES.get(clone.role, clone.role)
                key, item = api.save_preview(clone.preview, name, clone.language, confirm)
            with self.lock:
                self.voices[key] = item
                try:
                    self._choose(key, clone.language)
                except OSError:
                    raise InvalidInput("音色已保存到 Breeze，本机记录失败。请从个人音色重新选择。") from None
        finally:
            with self.lock:
                self.busy = False

    def interrupt(self, stop):
        with self.lock:
            client = self.running.get(stop)
            if client:
                client.interrupt()

    def generate(self, data, text, direction, deliver, stop, check):
        clone = data.get("clone")
        if clone:
            identity = clone.identity
        else:
            identity, voice, lang = data["onlineVoice"]

        def before_send():
            check()
            with self.lock:
                self._ready()
                self._check_limit()
                if self.info["id"] != identity:
                    raise InvalidInput("Breeze 账户已变更，原任务未发送。")
                if not clone:
                    self._check_voice(voice)

        before_send()
        with self._client() as api:
            with self.lock:
                self.running[stop] = api
            try:
                current = api.balance()
                before_send()
                with self.lock:
                    if current["id"] != identity:
                        raise breeze_blue.CredentialError("Windows 凭据已更换，请重新测试连接并选择音色。")
                    self.info.update(current)
                needed = estimate(text)
                if not current["balance"] or current["balance"] < needed:
                    raise InvalidInput("Breeze 账户可用积分不足，未提交本次合成。")
                if current["remaining"] is not None and (not current["remaining"] or current["remaining"] < needed):
                    raise InvalidInput("Breeze 密钥剩余额度不足，未提交本次合成。")
                if clone:
                    api.check_slot()
                    audio, digest = self.source(clone.role)
                    if digest != clone.sample:
                        raise InvalidInput("录音或账户已更改，请重新试听后确认。")
                    result = api.clone(audio, clone.language, before_send)
                    clone.preview = result["generated_voice_id"]
                    clone.verification = result.get("requires_verification") is True
                    units = (result.get("usage") or {}).get("billable_units")
                    clone.units = units if type(units) is int and units >= 0 else None
                    before_send()
                    api.preview_audio(clone.preview, deliver)
                else:
                    api.generate(data["model"], voice, lang, text, direction, deliver, before_send)
            finally:
                with self.lock:
                    self.running.pop(stop, None)


account = Account(SETTINGS / "breeze-online.json")
