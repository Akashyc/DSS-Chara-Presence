"""Host voice selection across local, Breeze and MOSS models, without network access."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from modules.voice.mcp import agent_mcp
from modules.voice.server import agent_audio


LOCAL = "moss-split-q4km"
BREEZE = "breeze-tts-2"
MOSS = "moss-tts-2.0-flash-preview"
BREEZE_VOICE = "breeze:" + "a" * 24
MOSS_VOICE = "moss:" + "b" * 24


class MossAgentTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = self.root / "mcp-connections.json"
        self.profiles = self.root / "agent-profiles.json"
        self.enterContext(patch.object(agent_audio.TaskQueue, "_schedule", return_value=None))
        self.enterContext(patch.object(agent_audio.voices, "reference", return_value=None))
        self.enterContext(patch.object(agent_audio.voices, "usage"))
        self.breeze = self.enterContext(patch.object(agent_audio.online.account, "resolve"))
        self.remember = self.enterContext(patch.object(agent_audio.online.account, "remember"))
        self.moss = self.enterContext(patch.object(agent_audio.moss_cloud.account, "resolve"))

    def test_follow_model_keeps_three_voices_across_restart_and_older_client_saves(self):
        old = {**agent_audio.DEFAULTS, "voice": "demo", "onlineVoice": BREEZE_VOICE}
        del old["mossVoice"]
        agent_audio.save_settings(self.profiles, {"Codex": old})
        studio = agent_audio.AgentAudio(self.path)
        studio.upgrade_profiles()
        studio.connection("a", True, True, lambda: ("Codex", 101))
        self.assertIsNone(studio.begin("a", "auto", MOSS, "早安。", "chat"))
        with self.assertRaisesRegex(agent_audio.voices.InvalidInput, "在线音色"):
            studio.begin("a", "reply", MOSS, "早安。")
        studio.settings({"host": "Codex", "mossVoice": MOSS_VOICE}, MOSS)
        self.moss.assert_called_once_with(MOSS, MOSS_VOICE)
        studio.settings({"host": "Codex", **old, "voice": "other"}, LOCAL)
        self.breeze.assert_not_called()
        self.remember.assert_not_called()

        studio = agent_audio.AgentAudio(self.path)
        studio.connection("a", True, True, lambda: ("Codex", 101))
        studio.connection("b", True, True, lambda: ("DeepSeek Harness", 102))
        self.assertIsNone(studio.info("b", active=MOSS)["voice"])
        choices = {LOCAL: "other", BREEZE: BREEZE_VOICE, **dict.fromkeys(agent_audio.MOSS_ONLINE, MOSS_VOICE)}
        for model, choice in choices.items():
            with self.subTest(model=model):
                info = studio.info("a", active=model)
                self.assertEqual(info["voice"], choice)
                self.assertNotIn("onlineVoice", info)
                self.assertNotIn("mossVoice", info)
                job = studio.begin("a", "auto", model, "早安。", "chat")
                self.assertEqual((job.model, job.voice), (model, choice))
        self.breeze.assert_called_once_with(BREEZE, BREEZE_VOICE)
        studio.settings({"host": "Codex", "model": MOSS}, BREEZE)
        job = studio.begin("a", "reply", LOCAL, "早安。")
        self.assertEqual((job.model, job.voice), (MOSS, MOSS_VOICE))
        self.moss.assert_called_with(MOSS, MOSS_VOICE)
        self.remember.assert_not_called()

    def test_wrong_provider_and_unavailable_voice_cannot_replace_saved_choice(self):
        studio = agent_audio.AgentAudio(self.path)
        studio.settings({"host": "Codex", "voice": "demo"}, LOCAL)
        for slot, key in [("voice", MOSS_VOICE), ("onlineVoice", MOSS_VOICE), ("mossVoice", BREEZE_VOICE)]:
            with self.assertRaises(agent_audio.voices.InvalidInput):
                studio.settings({"host": "Codex", slot: key}, MOSS)
        self.moss.assert_not_called()
        self.moss.side_effect = agent_audio.voices.InvalidInput("不可用")
        with self.assertRaisesRegex(agent_audio.voices.InvalidInput, "不可用"):
            studio.settings({"host": "Codex", "model": MOSS, "mossVoice": MOSS_VOICE}, LOCAL)
        saved = agent_audio.AgentAudio(self.path).info()["profiles"]["Codex"]
        self.assertEqual(saved, {**agent_audio.DEFAULTS, "voice": "demo"})
        self.breeze.assert_not_called()
        self.remember.assert_not_called()

    def test_cold_start_never_uses_a_legacy_local_alias_for_moss(self):
        self.enterContext(patch.object(agent_mcp, "SETTINGS", self.root))
        self.enterContext(patch.object(agent_mcp, "bridge_host", return_value="Codex"))
        launch = self.enterContext(patch.object(agent_mcp.subprocess, "Popen"))
        tcp = Mock()
        profile = {**agent_audio.DEFAULTS, "voice": "demo", "replyMode": "message"}
        del profile["onlineVoice"], profile["mossVoice"]
        agent_audio.save_settings(self.profiles, {"Codex": profile})
        (self.root / "active-model.txt").write_text(MOSS, encoding="ascii")
        tcp.connect.side_effect = ConnectionRefusedError
        with self.assertRaises(ConnectionRefusedError):
            agent_mcp.connect(tcp, "file")
        launch.assert_not_called()
        profile.update(voice=None, onlineVoice=None, mossVoice=MOSS_VOICE)
        agent_audio.save_settings(self.profiles, {"Codex": profile})
        tcp.connect.side_effect = [ConnectionRefusedError, None]
        agent_mcp.connect(tcp, "file")
        launch.assert_called_once()
