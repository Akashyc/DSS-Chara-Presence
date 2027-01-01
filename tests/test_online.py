import io
import json
import tempfile
import threading
import unittest
import wave
from email.message import Message
from pathlib import Path
from unittest.mock import MagicMock, patch
from urllib.parse import parse_qs, urlsplit

from modules.voice import config
from modules.voice.engines import breeze_blue
from modules.voice.server import agent_audio, online, tasks, voices

MODEL = "breeze-tts-2"
MULTI = "breeze-tts-2-multilingual"
PCM = b"\xff\x7f\x00\x80\x10\x00" * 8000


class Platform:
    """Exercise the actual request writer and audio reader without Windows credentials or network."""
    def __init__(self):
        self.balance = 30
        self.remaining = None
        self.identity = "key_fixture"
        self.status = 200
        self.lookup_errors = {}
        self.calls = []
        self.read = None
        self.slots = 3
        self.verification = False
        self.personal = {"voice_id": "mine-1", "name": "已保存", "language_code": "zh", "voice_type": "personal"}
        self.personal_page = [self.personal]
        self.socket = MagicMock()

    def connect(self, host, timeout):
        assert host == "api.breeze.blue"
        conn = MagicMock(sock=self.socket)
        conn.getresponse.side_effect = lambda: self.response(*conn.request.call_args.args)
        return conn

    def response(self, method, url, body, headers):
        assert headers["xi-api-key"] == "fixture-only"
        upload = url == "/v1/voice-previews/clone"
        self.calls.append((method, url, body if upload else json.loads(body) if body else None))
        reply = MagicMock()
        reply.__enter__.return_value = reply
        reply.headers = Message()
        reply.status = 200
        if method == "GET" and (error := self.lookup_errors.get(url.partition("?")[0])):
            if isinstance(error, Exception):
                raise error
            reply.status = error
            return reply
        if upload:
            assert "multipart/form-data; boundary=" in headers["Content-Type"]
            reply.read.return_value = json.dumps({"generated_voice_id": "gvi_preview", "usage": {"billable_units": 36},
                                                 "requires_verification": self.verification}).encode()
        elif url == "/v1/voice-previews/gvi_preview/save":
            reply.read.return_value = json.dumps({"name": "演示", "voice_id": "mine-2", "language_code": "zh"}).encode()
        elif method == "POST" or url == "/v1/voice-previews/gvi_preview/stream?output_format=pcm":
            reply.status = self.status
            reply.headers["Content-Type"] = "audio/pcm"
            reply.getheader.return_value = "15"
            reply.length = 0
            reply.read1.side_effect = self.read or [PCM[:1], PCM[1:119], PCM[119:], b""]
        else:
            query = parse_qs(urlsplit(url).query)
            page = int(query.get("page", query.get("next_page_token", ["1"]))[0])
            row = {"voice_id": "default-1", "name": "清风", "language_code": "zh", "voice_type": "default"}
            last = {**row, "voice_id": "default-last", "name": "海风"}
            data = {
                "/v1/api-keys/current": {"api_key": {"id": self.identity, "status": "active",
                                                     "credit_remaining": self.remaining}},
                "/v1/balance": {"balance": self.balance},
                "/v1/entitlements": {"commercial_use_allowed": False, "saved_voice_limit": self.slots},
                "/v1/models": [{"model_id": key, "languages": [{"language_id": lang} for lang in languages]}
                               for key, languages in [(MODEL, ["zh", "en"]), (MULTI, ["zh", "en", "ja"])]],
                "/v1/usage": {"summary": {"total_cost": 5.4}},
                "/v1/voices": {"voices": [last if page == 142 else row], "page": page, "total": 14148,
                               "page_size": 100, "has_more": page < 142, "next_page_token": str(page + 1)},
                "/v1/voices/default-last": last,
                "/v1/voices/default-1": row,
                "/v1/voices/mine-1": self.personal,
                "/v1/voices/mine-2": {**self.personal, "name": "演示", "voice_id": "mine-2"},
            }
            if query.get("voice_type") == ["personal"]:
                data["/v1/voices"] = {"voices": self.personal_page, "page": 1, "page_size": 100, "has_more": False,
                                      "total": len(self.personal_page)}
            reply.read.return_value = json.dumps(data[url.split("?")[0]]).encode()
        return reply

    @property
    def sent(self):
        return [pair[1:] for pair in self.calls if pair[0] == "POST"]


class OnlineTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(config, "OUTPUT", root / "outputs"))
        self.platform = Platform()
        self.enterContext(patch.object(breeze_blue.http.client, "HTTPSConnection", self.platform.connect))
        self.key = self.enterContext(patch.object(breeze_blue, "credential", return_value="fixture-only"))
        self.account = online.Account(root / "connection.json")
        self.enterContext(patch.object(online, "account", self.account))
        self.queue = tasks.TaskQueue()
        self.addCleanup(self.queue.close)
        self.request = {"voice": None, "model": MODEL, "text": "你好！", "performance": "轻声"}

    def enable(self):
        self.account.configure("test", {})
        self.account.configure("enable", {})
        self.assertEqual(self.account.snapshot()["error"], "")
        self.account.voice_page(1)
        self.request["voice"] = self.choose("default-1")

    def choose(self, voice, language="zh", model=MODEL):
        return self.account.configure("choose", {"voice": voice, "language": language, "model": model})

    def test_connection_does_not_scan_catalog_and_restores_late_choice(self):
        self.account.configure("test", {})
        self.account.configure("enable", {})
        self.assertTrue(self.account.snapshot()["connected"])
        self.assertFalse(any(url.startswith("/v1/voices") for _, url, _ in self.platform.calls))
        page = self.account.voice_page(142)
        self.assertEqual(page["pages"], 142)
        self.assertIn("default-last", page["voices"])
        key = self.choose("default-last")
        self.account.configure("refresh", {})
        self.assertEqual(self.account.snapshot()["voices"][key]["name"], "海风")
        self.assertEqual(sum(url.startswith("/v1/voices?") for _, url, _ in self.platform.calls), 1)
        self.assertFalse(self.platform.sent)

    def test_balance_only_updates_current_account_without_reloading_voices(self):
        with self.assertRaises(online.InvalidInput):
            self.account.configure("balance", {})
        self.enable()
        before = self.account.snapshot()["voices"]
        self.platform.calls.clear()
        self.platform.balance = 0
        self.platform.remaining = 4
        self.account.configure("balance", {})
        state = self.account.snapshot()
        self.assertEqual(state["balance"], 0)
        self.assertEqual(state["remaining"], 4)
        self.assertEqual(state["voices"], before)
        self.assertEqual([url for _, url, _ in self.platform.calls], ["/v1/api-keys/current", "/v1/balance"])
        self.platform.identity = "key_other"
        with self.assertRaises(breeze_blue.CredentialError):
            self.account.configure("balance", {})
        self.assertFalse(self.account.snapshot()["busy"])
        self.assertNotIn("balance", self.account.snapshot())

    def test_refresh_isolates_usage_without_bypassing_account_checks(self):
        self.enable()
        self.platform.lookup_errors["/v1/usage"] = ConnectionResetError("private response")
        with self.assertLogs(breeze_blue.__name__, "WARNING") as logs:
            self.account.configure("refresh", {})
        self.assertRegex(logs.records[0].getMessage(), r"^Breeze usage \d+ ms ConnectionResetError$")
        self.assertIsNone(self.account.snapshot()["usage"])
        self.assertEqual(self.account.resolve(MULTI, self.request["voice"])[1], "default-1")
        self.assertEqual(self.run_job().error, "")
        self.platform.lookup_errors["/v1/balance"] = TimeoutError()
        with self.assertLogs(breeze_blue.__name__, "WARNING"):
            self.assertIn("连接中断", self.run_job().error)
        self.assertEqual(len(self.platform.sent), 1)
        self.platform.lookup_errors = {"/v1/usage": 401}
        with self.assertLogs(breeze_blue.__name__, "WARNING"), self.assertRaises(breeze_blue.CredentialError):
            self.account.configure("refresh", {})
        self.assertFalse(self.account.connected)

    def test_refresh_preserves_unverified_choice_and_other_voices(self):
        self.local_role()
        self.account.voice_page(1, "personal")
        personal = self.choose("mine-1")
        self.enable()
        saved = self.account.path.read_bytes()
        agent = agent_audio.AgentAudio(tasks=self.queue)
        agent.connection("a", True, identify=lambda: ("Codex", 1))
        agent.settings({"host": "Codex", "onlineVoice": personal, "model": MULTI}, MODEL)
        queued = tasks.Job({**self.request, "voice": personal}, "preview")
        self.platform.lookup_errors["/v1/voices/mine-1"] = TimeoutError("private response")
        with self.assertLogs(breeze_blue.__name__, "WARNING") as logs:
            self.account.configure("refresh", {})
        self.assertRegex(logs.records[0].getMessage(), r"^Breeze voices \d+ ms TimeoutError$")
        state = self.account.snapshot()
        self.assertTrue(state["voices"][personal]["unverified"])
        self.assertEqual(state["usage"], 5.4)
        self.assertEqual(self.account.resolve(MULTI, self.request["voice"])[1], "default-1")
        with self.assertRaisesRegex(voices.InvalidInput, "暂未核验"):
            agent.begin("a", "reply", MULTI, "你好！")
        self.queue.submit(queued)
        self.assertTrue(queued.done.wait(3))
        self.assertIn("暂未核验", queued.error)
        with self.assertRaisesRegex(voices.InvalidInput, "暂未核验"):
            self.account.remember(personal)
        with self.assertRaisesRegex(voices.InvalidInput, "在线音色"):
            self.account.resolve(MODEL, "local-id")
        self.assertFalse(self.platform.sent)
        self.assertEqual(self.run_job().error, "")
        queued = tasks.Job(self.request, "preview")
        self.platform.lookup_errors = {"/v1/voices/default-1": 404}
        self.account.configure("refresh", {})
        self.assertEqual(self.account.resolve(MODEL, personal)[1], "mine-1")
        self.assertNotIn(self.request["voice"], self.account.snapshot()["voices"])
        self.queue.submit(queued)
        self.assertTrue(queued.done.wait(3))
        self.assertIn("已不可用", queued.error)
        self.assertEqual(len(self.platform.sent), 1)
        self.assertEqual(self.account.path.read_bytes(), saved)

    def run_job(self):
        job = self.queue.submit(tasks.Job(self.request, "preview"))
        self.assertTrue(job.done.wait(3))
        return job

    def local_role(self):
        folder = self.account.path.parent / "voices" / "local-id"
        self.enterContext(patch.object(voices, "STORE", folder.parent))
        self.enterContext(patch.object(voices, "NAMES", {"local-id": "演示"}))
        folder.mkdir(parents=True)
        (folder / "prompt.txt").write_text("private-transcript", encoding="utf8")
        with wave.open(str(folder / "ref.wav"), "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(PCM * 6)
        self.account.configure("test", {})
        self.account.configure("enable", {})
        return {"voice": "local-id", "language": "zh", "model": MODEL}

    def test_online_catalog_needs_no_local_recording_or_alias(self):
        self.account.configure("test", {})
        self.account.configure("enable", {})
        self.account.configure("catalog", {})
        personal, = self.account.snapshot()["voices"]
        self.assertTrue(online.valid_choice(personal))
        self.assertEqual(self.account.snapshot()["voices"][personal]["name"], "已保存")
        self.account.configure("catalog", {})
        self.assertEqual(sum(url.startswith("/v1/voices?") for _, url, _ in self.platform.calls), 1)
        with patch.object(voices, "reference", side_effect=AssertionError), patch.object(voices, "usage", side_effect=AssertionError):
            agent = agent_audio.AgentAudio(tasks=self.queue)
            agent.settings({"host": "Codex", "onlineVoice": personal, "model": MULTI})
            agent.connection("a", True, identify=lambda: ("Codex", 1))
            self.assertEqual(agent.info("a")["voice"], personal)
        self.account.configure("refresh", {})
        self.assertEqual(self.account.resolve(MODEL, personal)[1], "mine-1")
        self.platform.identity = "other_fixture"
        with self.assertRaises(breeze_blue.CredentialError):
            self.account.voice_page(1, "personal")
        self.assertFalse(self.account.connected)
        self.assertFalse(self.platform.sent)

    def test_empty_personal_catalog_offers_official_voices_without_saving_or_using_them(self):
        self.account.configure("test", {})
        self.account.configure("enable", {})
        self.platform.personal_page.clear()
        self.account.configure("catalog", {})
        key, = self.account.snapshot()["voices"]
        self.assertEqual(self.account.resolve(MODEL, key)[1:], ("default-1", "zh"))
        self.assertFalse(self.account.settings["voices"])
        self.assertEqual(sum(url.startswith("/v1/voices?") for _, url, _ in self.platform.calls), 2)
        self.assertFalse(self.platform.sent)

    def test_confirmed_clone_keeps_recording_local_until_queued_and_requires_save(self):
        data = self.local_role()
        audio, proof = self.account.source(data["voice"])
        self.assertFalse(self.platform.sent)
        with self.assertRaises(voices.InvalidInput):
            tasks.Job({**data, "sample": proof}, "clone")
        job = self.queue.submit(tasks.Job({**data, "sample": proof, "authorized": True}, "clone"))
        self.assertTrue(job.done.wait(5))
        self.assertEqual(job.error, "")
        self.assertTrue(job.replayable)
        duplicate = tasks.Job({**data, "sample": proof, "authorized": True}, "clone")
        self.assertIs(self.queue.submit(duplicate), job)
        self.assertEqual(job.info()["clone"]["units"], 36)
        self.assertNotIn("gvi_preview", json.dumps(job.info()))
        with wave.open(str(job.path)) as preview:
            self.assertEqual(preview.readframes(preview.getnframes()), PCM)
        self.assertEqual(len(self.platform.sent), 1)
        url, body = self.platform.sent[0]
        self.assertEqual(url, "/v1/voice-previews/clone")
        self.assertIn(audio, body)
        self.assertIn(b'name="reference_language_code"\r\n\r\nzh', body)
        self.assertEqual(body.count(b'name="files"'), 1)
        for private in (b"local-id", b"private-transcript", "演示".encode()):
            self.assertNotIn(private, body)
        self.assertFalse(self.account.snapshot()["voices"])
        with self.assertRaises(voices.InvalidInput):
            self.account.save_clone(job, False)
        self.account.save_clone(job, True)
        self.assertEqual(self.platform.sent[1], ("/v1/voice-previews/gvi_preview/save",
                                                {"voice_name": "演示", "language_code": "zh"}))
        with self.assertRaises(voices.InvalidInput):
            self.account.save_clone(job, True)
        self.account.configure("refresh", {})
        personal, = self.account.snapshot()["voices"]
        self.assertEqual(self.account.resolve(MODEL, personal)[1], "mine-2")
        self.assertIsNone(self.account.legacy_choice("local-id"))
        self.assertEqual(len(self.platform.sent), 2)
        self.assertEqual(voices.reference("local-id")[1], "private-transcript")

    def test_clone_rejects_changed_sample_full_account_and_unverified_preview(self):
        data = self.local_role()
        data.update(sample=self.account.source("local-id")[1], authorized=True)
        with self.assertRaises(voices.InvalidInput):
            tasks.Job({**data, "sample": "different"}, "clone")
        self.platform.slots = 1
        job = self.queue.submit(tasks.Job(data, "clone"))
        self.assertTrue(job.done.wait(5))
        self.assertIn("名额", job.error)
        self.assertFalse(self.platform.sent)
        self.platform.slots = 3
        self.platform.verification = True
        job = self.queue.submit(tasks.Job(data, "clone"))
        self.assertTrue(job.done.wait(5))
        self.assertTrue(job.info()["clone"]["verification"])
        with self.assertRaises(voices.InvalidInput):
            self.account.save_clone(job, True)
        self.assertFalse(self.account.snapshot()["voices"])
        self.assertEqual(len(self.platform.sent), 1)

    def test_offline_and_one_stream_for_play_and_file(self):
        self.account.start()
        self.key.assert_not_called()
        with self.assertRaises(voices.InvalidInput):
            tasks.Job(self.request, "preview")
        self.enable()
        self.assertFalse(self.platform.sent)
        self.assertNotIn("fixture-only", self.account.path.read_text("utf-8") + str(self.account.snapshot()))
        self.assertEqual(online.estimate("欢迎回来。窗边那本书，还翻在昨天那一页呢。"), 3.9)
        agent = agent_audio.AgentAudio(tasks=self.queue)
        agent.connection("a", True, identify=lambda: ("Codex", 1))
        with patch.object(voices, "reference", side_effect=AssertionError):
            agent.settings({"host": "Codex", "onlineVoice": self.request["voice"], "model": None, "replyMode": "both"}, MODEL)
            agent.settings({"host": "Codex", "autoReply": {"mode": "off", "value": 0}}, MODEL)
            self.assertIsNone(agent.begin("a", "auto", MODEL, "你好！", "answer"))
            job = agent.begin("a", "reply", MODEL, "你好！", performance="轻声")
        self.assertTrue(job.done.wait(3))
        self.assertEqual(job.error, "")
        self.assertEqual(job.pcm, PCM)
        with wave.open(io.BytesIO(job.path.read_bytes())) as wav:
            self.assertEqual(wav.readframes(wav.getnframes()), PCM)
        self.assertEqual(self.platform.sent, [("/v1/text-to-speech/default-1/stream?output_format=pcm",
                                             {"model_id": MODEL, "language_code": "zh", "text": "你好！",
                                              "instructions": "轻声", "voice_settings": {
                                                  "use_speaker_boost": True, "guidance_scale": 1.0}})])
        self.account.configure("disable", {})
        self.assertFalse(self.account.snapshot()["connected"])

    def test_platform_credit_language_and_account_mismatch(self):
        self.enable()
        self.platform.balance = .4
        self.assertIn("账户可用积分不足", self.run_job().error)
        self.platform.balance, self.platform.remaining = 30, 0
        self.assertIn("密钥剩余额度不足", self.run_job().error)
        self.request["voice"] = self.choose("default-1", "ja", MULTI)
        with self.assertRaises(voices.InvalidInput):
            tasks.Job(self.request, "preview")
        self.request["model"] = MULTI
        self.platform.remaining, self.platform.identity = None, "key_other"
        self.assertIn("凭据已更换", self.run_job().error)
        self.assertFalse(self.platform.sent)
        self.assertFalse(self.account.snapshot()["connected"])
        self.account.configure("test", {})
        self.account.configure("enable", {})
        self.assertEqual(self.account.snapshot()["voices"], {})

    def test_old_alias_restores_a_separate_online_choice_and_ignores_local_permissions(self):
        old = {"enabled": True, "id": self.platform.identity,
               "bindings": {"demo": {"voice": "mine-1", "language": "zh"}}}
        config.save_settings(self.account.path, old)
        self.account.start().join(3)
        key = self.account.legacy_choice("demo")
        self.assertEqual(self.account.resolve(MODEL, key)[1], "mine-1")
        self.assertNotIn("demo", self.account.snapshot()["voices"])
        self.assertEqual(json.loads(self.account.path.read_text("utf8")), old)
        agent = agent_audio.AgentAudio(tasks=self.queue)
        agent.profiles["Codex"] = {k: "demo" if k == "voice" else v for k, v in agent_audio.DEFAULTS.items()
                                   if k != "onlineVoice"}
        agent.upgrade_profiles()
        agent.connection("a", True, identify=lambda: ("Codex", 1))
        with patch.object(voices, "usage", side_effect=AssertionError), patch.object(voices, "reference", side_effect=AssertionError):
            job = agent.begin("a", "reply", MULTI, "语音测试")
            self.assertTrue(job.done.wait(3))
            self.assertEqual(job.error, "")
            self.assertEqual(job.voice, key)
        self.assertIn("/mine-1/", self.platform.sent[0][0])
        self.account.voice_page(1)
        other = self.choose("default-1")
        self.assertEqual(set(json.loads(self.account.path.read_text("utf8"))), {"enabled", "id", "voices"})
        restored = online.Account(self.account.path)
        restored.start().join(3)
        self.assertEqual(restored.resolve(MODEL, other)[1], "default-1")
        self.assertEqual(restored.resolve(MULTI, key)[1], "mine-1")
        with self.assertRaises(voices.InvalidInput):
            tasks.Job({**self.request, "voice": "demo"}, "preview")

    def test_stop_and_rate_limit_do_not_resend(self):
        self.enable()
        started, interrupted = threading.Event(), threading.Event()
        self.platform.socket.shutdown.side_effect = lambda _: interrupted.set()

        def blocked(_):
            started.set()
            interrupted.wait(3)
            raise OSError

        self.platform.read = blocked
        job = self.queue.submit(tasks.Job(self.request, "speak"))
        self.assertTrue(started.wait(3))
        self.queue.cancel(job.id)
        self.assertTrue(job.done.wait(2))
        self.assertTrue(interrupted.is_set())
        self.assertEqual(job.state, "stopped")
        self.platform.read = [b"\x10\x01\x01", b""]
        self.assertIn("不完整", self.run_job().error)
        self.platform.status = 429
        self.assertIn("15 秒", self.run_job().error)
        with self.assertRaises(breeze_blue.Limited):
            tasks.Job(self.request, "preview")
        self.assertEqual(len(self.platform.sent), 3)
        self.assertFalse(config.OUTPUT.exists())
