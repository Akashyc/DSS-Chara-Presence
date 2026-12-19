"""Exercise reply selection without loading a model or reading a real voice."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.voice.server import agent_audio


class AutoReplyTest(unittest.TestCase):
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
            studio.settings({"voice": "demo", "replyMode": "message"})
            studio.job = agent_audio.Job(other, "message", None)
            studio.manage({"id": first, "action": "disconnect"})
            self.assertFalse(studio.job.stop.is_set())
            self.assertFalse(studio.connection(first, True))
            self.assertEqual(studio.info()["autoClientCount"], 1)
            self.assertTrue(studio.info()["clients"][0]["disconnected"])
            self.assertIsNone(studio.begin(first, "auto", "breeze-q4", "早安。", "chat")[0])
            with self.assertRaises(agent_audio.voices.InvalidInput):
                studio.begin(first, "reply", "breeze-q4", "早安。")
            studio.manage({"id": first, "action": "resume"})
            self.assertEqual(studio.info()["clientCount"], 2)
            self.assertEqual(studio.info()["voice"], "demo")
            with self.assertRaises(agent_audio.voices.InvalidInput):
                studio.manage({"id": other, "action": "delete"})
            studio.manage({"id": other, "action": "delete", "confirm": True})
            self.assertTrue(studio.job.stop.is_set())
            self.assertFalse(studio.connection(other, True))
            self.assertEqual([c["id"] for c in studio.info()["clients"]], [first])
            self.assertNotIn("Codex", path.read_text())
            studio = agent_audio.AgentAudio(path)
            self.assertFalse(studio.connection(other, True))
            self.assertTrue(studio.connection(fresh, True))
            self.assertEqual(studio.info()["clientCount"], 1)

    @patch.object(agent_audio.voices, "reference", return_value=None)
    def test_profiles_persist_without_authorization_and_isolate_shared_chats(self, _reference):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "mcp-connections.json"
            studio = agent_audio.AgentAudio(path)
            codex = {"host": "Codex", "voice": "one", "model": "breeze-q4", "replyMode": "message",
                     "autoReply": {"mode": "interval", "value": 2}}
            dsh = {"host": "DeepSeek Harness", "voice": "two", "model": "breeze-q6", "replyMode": "both",
                   "autoReply": {"mode": "probability", "value": 100}}
            studio.settings(codex)
            studio.settings({**dsh, "authorize": True})
            self.assertTrue(studio.info()["authorized"])
            studio = agent_audio.AgentAudio(path)
            studio.connection("a", True, True, lambda: ("Codex", 101), 2)
            studio.connection("b", True, True, lambda: ("DeepSeek Harness", 102))
            self.assertFalse(studio.info()["authorized"])
            self.assertIsNone(studio.info("a")["voice"])
            self.assertNotIn("profiles", studio.info("a"))
            self.assertIsNone(studio.begin("a", "auto", "kitten", "早安。", "chat")[0])
            studio.settings({**codex, "authorize": True})
            for key in ("voice", "model", "replyMode", "autoReply"):
                self.assertEqual(studio.info("a")[key], codex[key])
                self.assertEqual(studio.info("b")[key], dsh[key])

            def auto(scope):
                return studio.begin("a", "auto", "kitten", "早安。", "chat", scope)

            self.assertIsNone(auto("first")[0])
            self.assertIsNone(auto("second")[0])
            job, request = auto("first")
            self.assertEqual((request["voice"], request["model"]), ("one", "breeze-q4"))
            studio.settings({**dsh, "voice": "three"})
            studio.cancel("a", "second", release=True)
            self.assertFalse(job.stop.is_set())
            self.assertEqual(studio.info("a", "second")["status"], "idle")
            studio.cancel("a", "first")
            self.assertTrue(job.stop.is_set())
            self.assertIsNone(auto("second")[0])
            studio.connect()
            job, request = studio.begin("b", "reply", None, "早安。")
            self.assertEqual((job.mode, request["model"], request["voice"]), ("both", "breeze-q6", "three"))
            studio.settings({"voice": None})
            self.assertTrue(job.stop.is_set())
            self.assertEqual(studio.info()["profiles"]["DeepSeek Harness"]["voice"], "three")
            self.assertFalse(studio.info()["authorized"])

    @patch.object(agent_audio.voices, "reference", return_value=None)
    def test_frequency_and_explicit_requests(self, _reference):
        studio = agent_audio.AgentAudio()

        def configure(mode, value):
            studio.settings({"voice": "demo", "replyMode": "message",
                             "autoReply": {"mode": mode, "value": value}})

        def speaks(owner="a", scene="chat", action="auto"):
            studio.connection(owner, True, True)
            job, _ = studio.begin(owner, action, "breeze-q4", "早上好。", scene)
            return job is not None

        self.assertFalse(speaks())
        configure("interval", 2)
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
        studio.settings({"voice": None})
        self.assertFalse(speaks())
