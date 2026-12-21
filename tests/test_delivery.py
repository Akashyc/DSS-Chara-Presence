import io
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from modules.voice import config
from modules.voice.engines import speech
from modules.voice.server import agent_audio, app
from modules.voice.server.tasks import TaskQueue


class DeliveryTest(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.output = Path(folder).resolve() / "agent"
        self.enterContext(patch.object(config, "OUTPUT", self.output))
        self.tasks = TaskQueue()
        self.addCleanup(self.tasks.close)
        self.agent = agent_audio.AgentAudio(tasks=self.tasks)
        self.enterContext(patch.object(app, "agent", self.agent))
        self.enterContext(patch.object(app, "tasks", self.tasks))
        self.enterContext(patch.object(app, "scan"))
        self.enterContext(patch.dict(app.prepare.states, {"breeze-q4": {"status": "ready"}}))
        self.enterContext(patch.object(speech.voices, "reference", return_value=None))
        audio = io.BytesIO()
        with wave.open(audio, "wb") as wav:
            wav.setparams((1, 2, 24000, 0, "NONE", ""))
            wav.writeframes(b"ab")
        self.wav = audio.getvalue()
        self.synth = self.enterContext(patch.object(speech, "synthesize", return_value=(self.wav, 1, 2)))
        self.agent.settings({"voice": "demo", "model": "breeze-q4", "replyMode": "message"})

    def call(self, action="reply", owner="a", scope="b", modern=True, **args):
        handler = app.Studio.__new__(app.Studio)
        handler.identify_bridge = lambda: ("Codex", 123)
        handler.send_json = lambda data: (200, data, {})
        handler.reply = lambda code, data, *_, **headers: (code, data, headers)
        return handler.mcp_call({"action": action, "scope": scope * 32, "text": "早安。",
                                 "supportsResults": modern, **args}, owner * 64)

    def test_owner_only_result(self):
        code, data, headers = self.call()
        self.assertEqual((code, data), (200, self.wav))
        key = headers["X-DSS-Task"]
        self.assertEqual(self.call("result", task_id=key), (code, data, headers))
        self.assertEqual(self.call("result", task_id=key, scope="c")[0], 404)
        self.assertEqual(self.call("result", task_id=key, owner="d")[0], 404)
        self.assertNotIn(key, str(self.call("status", scope="c")))
        self.assertIn(key, str(self.call("status")))
        self.assertEqual(len(list(self.output.iterdir())), 1)
        self.assertEqual(self.synth.call_count, 1)
        self.call("release")
        self.assertEqual(self.call("result", task_id=key)[0], 404)
        self.agent.manage({"id": "a" * 64, "action": "disconnect"})
        self.assertEqual(self.call("result", task_id=key)[0], 403)
        self.tasks.close()
        self.assertEqual(next(self.output.iterdir()).read_bytes(), self.wav)

    def test_owner_released_during_admission(self):
        # The bridge was identified, but the model lock was busy when this chat closed.
        with patch.object(app, "models_lock") as lock:
            lock.__enter__.side_effect = lambda: self.call("release")
            code, _, _ = self.call()
        self.assertEqual(code, 400)
        self.synth.assert_not_called()
        self.assertFalse(self.output.exists())
        self.assertEqual(self.call(scope="c")[1], self.wav)

    def test_timeout_boundary(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.synth.side_effect = lambda *args, **kwargs: (gate.wait(3) and self.wav, 1, 2)
        with patch.object(app, "FILE_WAIT", 0):
            _, pending, _ = self.call()
        key = pending["task_id"]
        self.assertEqual(self.call("result", task_id=key)[1]["task_id"], key)
        self.agent.settings({"replyMode": "speak"})
        _, queued, _ = self.call("file")
        self.assertEqual((queued["mode"], queued["status"]), ("speak", "accepted"))
        self.call("stop", task_id=queued["task_id"], scope="c")
        self.assertFalse(self.tasks.jobs[queued["task_id"]].stop.is_set())
        self.call("stop", task_id=queued["task_id"])
        self.assertTrue(self.tasks.jobs[queued["task_id"]].stop.is_set())
        gate.set()
        self.assertTrue(self.tasks.jobs[key].done.wait(2))
        self.assertEqual(self.call("result", task_id=key)[1], self.wav)
        self.assertEqual(self.synth.call_count, 1)
        self.assertEqual(len(list(self.output.iterdir())), 1)

    def test_legacy_single_writer(self):
        code, data, headers = self.call(modern=False)
        self.assertEqual((code, data), (200, self.wav))
        self.assertNotIn("X-DSS-Task", headers)
        self.assertFalse(self.output.exists())
        job = next(iter(self.tasks.jobs.values()))
        self.assertTrue(job.info()["unconfirmed"])
        self.assertEqual(job.audio().read(), data)
        self.assertEqual(self.call("result", task_id=job.id)[0], 404)
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.synth.side_effect = lambda *a, **kw: (gate.wait(3) and self.wav, 1, 2)
        with patch.object(app, "FILE_WAIT", 0):
            _, pending, _ = self.call(modern=False)
        self.assertIn("保持连接", pending["message"])
        self.assertIn("本次记录", pending["message"])
        gate.set()
        self.assertTrue(self.tasks.jobs[pending["task_id"]].done.wait(2))
        self.assertFalse(self.output.exists())
