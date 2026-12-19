"""Exercise reply selection without loading a model or reading a real voice."""
import unittest
from unittest.mock import patch

from modules.voice.server import agent_audio


class AutoReplyTest(unittest.TestCase):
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
