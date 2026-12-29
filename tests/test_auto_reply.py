"""Exercise reply selection without loading a model or reading a real voice."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.voice.server import agent_audio


class AutoReplyTest(unittest.TestCase):
    def setUp(self):
        # Exercise profile routing and cancellation without starting inference workers.
        self.enterContext(patch.object(agent_audio.TaskQueue, "_schedule", return_value=None))

    @patch.object(agent_audio.voices, "reference", return_value=None)
    def test_manage_one_bridge_across_heartbeats_and_restart(self, _reference):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "mcp-connections.json"
            studio = agent_audio.AgentAudio(path)
            first, other, fresh = "a" * 64, "b" * 64, "c" * 64
            studio.connection(first, True, True, lambda: ("Codex", 101))
            studio.connection(other, True, True, lambda: ("Codex", 102))
            self.assertEqual([c["pid"] for c in studio.info()["clients"]], [101, 102])
            self.assertNotIn("clients", studio.info(other))
            studio.settings({"host": "Codex", "voice": "demo", "replyMode": "message"})
            job = studio.begin(other, "reply", "breeze-q4", "早安。")
            studio.manage({"id": first, "action": "disconnect"})
            self.assertFalse(job.stop.is_set())
            self.assertFalse(studio.connection(first, True))
            self.assertEqual(studio.info()["autoClientCount"], 1)
            self.assertTrue(studio.info()["clients"][0]["disconnected"])
            self.assertIsNone(studio.begin(first, "auto", "breeze-q4", "早安。", "chat"))
            with self.assertRaises(agent_audio.voices.InvalidInput):
                studio.begin(first, "reply", "breeze-q4", "早安。")
            studio.manage({"id": first, "action": "resume"})
            self.assertEqual(studio.info()["clientCount"], 2)
            self.assertEqual(studio.info(first)["voice"], "demo")
            with self.assertRaises(agent_audio.voices.InvalidInput):
                studio.manage({"id": other, "action": "delete"})
            studio.manage({"id": other, "action": "delete", "confirm": True})
            self.assertTrue(job.stop.is_set())
            self.assertFalse(studio.connection(other, True))
            self.assertEqual([c["id"] for c in studio.info()["clients"]], [first])
            self.assertNotIn("Codex", path.read_text())
            studio = agent_audio.AgentAudio(path)
            self.assertFalse(studio.connection(other, True))
            self.assertTrue(studio.connection(fresh, True))
            self.assertEqual(studio.info()["clientCount"], 1)

    @patch.object(agent_audio.voices, "reference", return_value=None)
    def test_saved_profiles_ready(self, _reference):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "mcp-connections.json"
            studio = agent_audio.AgentAudio(path)
            codex = {"host": "Codex", "voice": "one", "model": "breeze-q4", "replyMode": "message",
                     "autoReply": {"mode": "interval", "value": 2}}
            dsh = {"host": "DeepSeek Harness", "voice": "two", "model": "breeze-q6", "replyMode": "both",
                   "autoReply": {"mode": "probability", "value": 100}}
            studio.settings(codex)
            studio.settings(dsh)
            self.assertNotIn("authorized", studio.info())
            studio = agent_audio.AgentAudio(path)
            studio.connection("a", True, True, lambda: ("Codex", 101), 2)
            studio.connection("b", True, True, lambda: ("DeepSeek Harness", 102))
            self.assertEqual(studio.info("a")["voice"], "one")
            self.assertNotIn("profiles", studio.info("a"))
            for key in ("voice", "model", "replyMode", "autoReply"):
                self.assertEqual(studio.info("a")[key], codex[key])
                self.assertEqual(studio.info("b")[key], dsh[key])

            def auto(scope):
                return studio.begin("a", "auto", "kitten", "早安。", "chat", scope)

            self.assertIsNone(auto("first"))
            self.assertIsNone(auto("second"))
            job = auto("first")
            self.assertEqual((job.data["voice"], job.data["model"]), ("one", "breeze-q4"))
            studio.settings({**dsh, "voice": "three"})
            studio.cancel("a", "second", release=True)
            self.assertFalse(job.stop.is_set())
            self.assertEqual(studio.info("a", "second")["status"], "idle")
            studio.cancel("a", "first")
            self.assertTrue(job.stop.is_set())
            self.assertIsNone(auto("second"))
            job = studio.begin("b", "reply", None, "早安。")
            self.assertEqual((job.mode, job.data["model"], job.data["voice"]), ("both", "breeze-q6", "three"))
            studio.settings(dsh)
            self.assertFalse(job.stop.is_set())
            self.assertEqual(job.voice, "three")
            self.assertEqual(studio.info()["profiles"]["DeepSeek Harness"]["voice"], "two")

    @patch.object(agent_audio.voices, "reference", return_value=None)
    def test_legacy_shared_profile_cannot_speak_or_be_saved(self, _reference):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        saved = folder / "agent-profiles.json"
        agent_audio.save_settings(saved, {"*": {**agent_audio.DEFAULTS, "voice": "old", "model": "breeze-q6"}})
        studio = agent_audio.AgentAudio(folder / "mcp-connections.json")
        studio.connection("a", True, identify=lambda: ("Codex", 101))
        self.assertNotIn("*", studio.info()["hosts"])
        self.assertEqual(studio.info()["profiles"], {})
        self.assertIsNone(studio.info("a")["model"])
        self.assertIsNone(studio.begin("a", "auto", "breeze-q4", "早安。", "chat"))
        with self.assertRaisesRegex(agent_audio.voices.InvalidInput, "请.*保存本地音色"):
            studio.begin("a", "reply", "breeze-q4", "早安。")
        for data in ({"voice": "demo"}, {"host": "*", "voice": "demo"}):
            with self.assertRaisesRegex(agent_audio.voices.InvalidInput, "宿主"):
                studio.settings(data)
        studio.settings({"host": "Codex", "voice": "demo"})
        self.assertNotIn('"*"', saved.read_text(encoding="utf-8"))
        studio.connection("b", True, identify=lambda: ("Other", 102))
        self.assertIsNone(studio.info("b")["voice"])

    @patch.object(agent_audio.voices, "reference", return_value=None)
    def test_follow_model_keeps_separate_host_voices(self, reference):
        cloud, local = "breeze-tts-2", "breeze-q4"
        token = "breeze:" + "a" * 24
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        path = folder / "mcp-connections.json"
        legacy = {**agent_audio.DEFAULTS, "voice": "demo", "replyMode": "message"}
        del legacy["onlineVoice"]
        agent_audio.save_settings(folder / "agent-profiles.json", {"*": agent_audio.DEFAULTS, "Codex": legacy})
        studio = agent_audio.AgentAudio(path)
        account = agent_audio.online.account
        with patch.object(account, "legacy_choice", return_value=token) as migrate:
            studio.upgrade_profiles()
            migrate.assert_called_once_with("demo")
        studio.connection("a", True, True, lambda: ("Codex", 101))
        usage = self.enterContext(patch.object(agent_audio.voices, "usage"))
        with (patch.object(account, "resolve", return_value=("account", "personal-1", "zh")),
              patch.object(account, "remember") as remember):
            studio.settings({"host": "Codex", "onlineVoice": token}, cloud)
            remember.assert_called_once_with(token)
            job = studio.begin("a", "auto", cloud, "早安。", "chat")
            self.assertEqual(job.voice, token)
            self.assertEqual(studio.info("a", active=cloud)["voice"], token)
            reference.assert_not_called()
            usage.assert_not_called()
        studio.settings({"host": "Codex", "voice": "other"}, local)
        studio = agent_audio.AgentAudio(path)
        studio.connection("a", True, True, lambda: ("Codex", 101))
        self.assertEqual(studio.begin("a", "reply", local, "早安。").voice, "other")
        self.assertEqual(studio.info("a", active=cloud)["voice"], token)
        self.assertEqual(studio.info()["profiles"]["Codex"]["onlineVoice"], token)
        studio.settings({"host": "Codex", "onlineVoice": None}, local)
        self.assertIsNone(studio.begin("a", "auto", cloud, "早安。", "chat"))
        with self.assertRaisesRegex(agent_audio.voices.InvalidInput, "在线音色"):
            studio.begin("a", "reply", cloud, "早安。")

    @patch.object(agent_audio.voices, "reference", return_value=None)
    def test_frequency_and_explicit_requests(self, _reference):
        studio = agent_audio.AgentAudio()

        def configure(mode, value):
            studio.settings({"host": "Codex", "voice": "demo", "replyMode": "message",
                             "autoReply": {"mode": mode, "value": value}})

        def speaks(owner="a", scene="chat", action="auto"):
            studio.connection(owner, True, True, lambda: ("Codex", 101))
            job = studio.begin(owner, action, "breeze-q4", "早上好。", scene)
            return job is not None

        self.assertFalse(speaks())
        configure("interval", 2)

        def missing(_):
            raise agent_audio.voices.InvalidInput("模型已移除")

        with self.assertRaises(agent_audio.voices.InvalidInput):
            studio.begin("a", "auto", "breeze-q4", "早上好。", "chat", check_model=missing)
        self.assertFalse(speaks("a"))
        self.assertFalse(speaks("b"))
        self.assertTrue(speaks(action="reply"))
        self.assertTrue(speaks("a"))
        studio.connection("b", False)
        self.assertFalse(speaks("b"))
        configure("content", 2)
        self.assertTrue(speaks(scene="answer"))
        self.assertFalse(speaks(scene="report"))
        configure("probability", 50)
        with patch.object(agent_audio.random, "randrange", side_effect=[49, 50]):
            self.assertTrue(speaks())
            self.assertFalse(speaks())
        configure("off", 0)
        self.assertFalse(speaks())
        self.assertTrue(speaks(action="reply"))
        studio.connection("a", False)
        self.assertEqual(studio.info()["clientCount"], 1)
