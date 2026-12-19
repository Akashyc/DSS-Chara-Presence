"""Exercise reply selection without loading a model or reading a real voice."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.voice.server import agent_audio


class AutoReplyTest(unittest.TestCase):
    def test_manage_one_bridge_across_heartbeats_and_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder).resolve() / "mcp-connections.json"
            studio = agent_audio.AgentAudio(path)
            first, other, fresh = "a" * 64, "b" * 64, "c" * 64
            studio.connection(first, True, True, lambda: ("Codex", 101))
            studio.connection(other, True, True, lambda: ("Codex", 102))
            self.assertEqual([c["pid"] for c in studio.info()["clients"]], [101, 102])
            self.assertNotIn("clients", studio.info(other))
            studio.voice = "demo"
            studio.reply_mode = "message"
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
