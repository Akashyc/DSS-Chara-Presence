import hashlib
import io
import json
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from modules.voice import config
from modules.voice.engines import speech
from modules.voice.mcp import agent_mcp
from modules.voice.server import agent_audio, app, session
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
        self.agent.settings({"host": "Codex", "voice": "demo", "model": "breeze-q4", "replyMode": "message"})

    def call(self, action="reply", owner="a", scope="b", modern=True, task_files=True, **args):
        handler = app.Studio.__new__(app.Studio)
        handler.identify_bridge = lambda: ("Codex", 123)
        handler.send_json = lambda data: (200, data, {})
        handler.reply = lambda code, data, *_, **headers: (code, data, headers)
        return handler.mcp_call({"action": action, "scope": scope * 32, "text": "早安。",
                                 "supportsResults": modern, "supportsTaskFiles": task_files, **args}, owner * 64)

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

    def test_only_authorized_explicit_requests_wake_a_stopped_studio(self):
        root = self.output.parent
        self.enterContext(patch.object(agent_mcp, "SETTINGS", root))
        self.enterContext(patch.object(agent_mcp, "bridge_host", return_value="Codex"))
        launch = self.enterContext(patch.object(agent_mcp.subprocess, "Popen"))
        tcp = self.enterContext(patch.object(agent_mcp.http.client, "HTTPConnection")).return_value
        tcp.connect.side_effect = ConnectionRefusedError
        for action in ("heartbeat", "status", "auto", "result", "file"):
            with self.assertRaises(ConnectionRefusedError):
                agent_mcp.connect(tcp, action)
        profile = self.agent.info()["profiles"]["Codex"]
        config.save_settings(root / "agent-profiles.json", {"*": profile, "DeepSeek Harness": profile})
        with self.assertRaises(ConnectionRefusedError):
            agent_mcp.connect(tcp, "file")
        config.save_settings(root / "agent-profiles.json", {"Codex": profile})
        owner = hashlib.sha256(agent_mcp.bridge.encode("ascii")).hexdigest()
        config.save_settings(root / "mcp-connections.json", {owner: "disconnect"})
        with self.assertRaises(ConnectionRefusedError):
            agent_mcp.connect(tcp, "file")
        launch.assert_not_called()
        config.save_settings(root / "mcp-connections.json", {})
        tcp.connect.side_effect = [ConnectionRefusedError, None]
        response = tcp.getresponse.return_value
        response.status = 200
        response.read.return_value = b'{"status":"accepted"}'
        agent_mcp.call("file", text="早安")
        launch.assert_called_once()
        self.assertEqual(launch.call_args.kwargs["cwd"], config.PROJECT)
        self.assertEqual(launch.call_args.args[0][-2:], ["modules.voice.server.app", "--file-task"])
        tcp.request.assert_called_once()
        self.assertEqual(json.loads(tcp.request.call_args.args[2])["action"], "file")
        tcp.connect.side_effect = None
        tcp.getresponse.side_effect = ConnectionResetError
        with self.assertRaises(RuntimeError):
            agent_mcp.call("file", text="早安")
        self.assertEqual(tcp.request.call_count, 2)
        launch.assert_called_once()

    def test_online_only_profile_wakes_only_when_following_an_online_model(self):
        root = self.output.parent
        self.enterContext(patch.object(agent_mcp, "SETTINGS", root))
        self.enterContext(patch.object(agent_mcp, "bridge_host", return_value="Codex"))
        launch = self.enterContext(patch.object(agent_mcp.subprocess, "Popen"))
        tcp = self.enterContext(patch.object(agent_mcp.http.client, "HTTPConnection")).return_value
        profile = {**agent_audio.DEFAULTS, "onlineVoice": "breeze:" + "a" * 24, "replyMode": "message"}
        config.save_settings(root / "agent-profiles.json", {"Codex": profile})
        selection = root / "active-model.txt"
        selection.write_text("breeze-q4", encoding="ascii")
        tcp.connect.side_effect = ConnectionRefusedError
        with self.assertRaises(ConnectionRefusedError):
            agent_mcp.connect(tcp, "file")
        launch.assert_not_called()
        selection.write_text("breeze-tts-2", encoding="ascii")
        tcp.connect.side_effect = [ConnectionRefusedError, None]
        agent_mcp.connect(tcp, "file")
        launch.assert_called_once()

    @patch.object(session.time, "monotonic", return_value=10)
    @patch.object(app, "FILE_WAIT", 0)
    def test_headless_file_pickup_and_idle_exit(self, clock):
        page = session.PageSession(self.tasks)
        self.agent.settings({"host": "Codex", "replyMode": "speak"})
        self.assertEqual(self.call("file")[0], 400)
        self.agent.settings({"host": "Codex", "replyMode": "both"})
        self.assertEqual(self.call("auto", scene="chat")[1]["status"], "skipped")
        _, pending, _ = self.call()
        key = pending["task_id"]
        self.assertTrue(self.tasks.jobs[key].done.wait(2))
        self.assertIsNone(self.tasks.head())
        clock.return_value = 16
        self.assertFalse(page.expire())
        self.assertEqual(self.call("result", task_id=key, scope="c")[0], 404)
        self.assertEqual(self.call("result", task_id=key, owner="d")[0], 404)
        self.assertFalse(page.expire())
        self.assertEqual(self.call("result", task_id=key)[1], self.wav)
        self.assertEqual(self.synth.call_count, 1)
        self.assertFalse(page.expire())
        clock.return_value = 21
        self.call("heartbeat")
        self.assertTrue(page.expire())
        self.assertTrue(self.tasks.closed)

    @patch.object(session.time, "monotonic", return_value=10)
    @patch.object(app, "FILE_WAIT", 0)
    def test_unclaimed_file_does_not_keep_studio_alive_forever(self, clock):
        page = session.PageSession(self.tasks)
        self.assertTrue(page.attach("page", "recovery"))
        _, pending, _ = self.call("file")
        page.detach("page")
        job = self.tasks.jobs[pending["task_id"]]
        self.assertTrue(job.done.wait(2))
        clock.return_value = 16
        self.assertFalse(page.expire())
        clock.return_value = job.pickup_until
        self.assertTrue(page.expire())
        self.assertEqual(job.path.read_bytes(), self.wav)

    def test_replay_uses_original_audio(self):
        handler = app.Studio.__new__(app.Studio)
        handler.reply = lambda code, data, *args: (code, data)
        _, _, headers = self.call("file")
        self.assertEqual(handler.replay(headers["X-DSS-Task"]), (200, b"ab"))
        self.agent.settings({"host": "Codex", "replyMode": "speak"})

        def speak(data, emit, stop, *, want_wav):
            self.assertTrue(want_wav)
            emit(b"cd")
            return self.wav[:-2] + b"cd", 1, 2

        self.synth.side_effect = speak
        _, response, _ = self.call()
        key = response["task_id"]
        self.assertEqual(response["status"], "accepted")
        self.assertNotIn("path", response)
        self.assertTrue(self.tasks.jobs[key].done.wait(2))
        self.assertEqual(handler.replay(key)[0], 404)
        self.tasks.playback(key, "ended", 1)
        self.assertFalse(self.tasks.jobs[key].pcm)
        self.assertEqual(config.task_file(key).read_bytes(), self.wav[:-2] + b"cd")
        self.assertEqual(handler.replay(key), (200, b"cd"))
        self.assertEqual(handler.replay(key), (200, b"cd"))
        self.assertEqual(self.call("result", task_id=key)[0], 404)
        self.assertNotIn(key, str(self.call("status")[1]["fileTasks"]))
        self.assertEqual(self.synth.call_count, 2)
        self.assertEqual(len(list(self.output.iterdir())), 2)

    @patch.object(app, "FILE_WAIT", 0)
    def test_player_failure_does_not_cancel_file(self):
        self.agent.settings({"host": "Codex", "replyMode": "both"})
        release = threading.Event()
        self.addCleanup(release.set)

        def generate(data, emit, stop, *, want_wav):
            emit(b"ab")
            release.wait(3)
            return self.wav, 1, 2

        self.synth.side_effect = generate
        key = self.call()[1]["task_id"]
        job = self.tasks.jobs[key]
        with self.tasks.changed:
            self.assertTrue(self.tasks.changed.wait_for(lambda: job.pcm, 2))
            self.tasks.playback(key, "failed", 0)
        self.assertIsNone(self.tasks.head())
        self.assertFalse(job.stop.is_set())
        release.set()
        self.assertTrue(job.done.wait(2))
        self.assertEqual(self.call("result", task_id=key), (200, self.wav, {"X-DSS-Task": key}))
        self.assertEqual(self.synth.call_count, 1)

    def test_performance_stays_with_one_request(self):
        inputs = []

        def capture(data, *args, **kwargs):
            inputs.append((data["text"], data.get("performance")))
            return self.wav, 1, 2

        self.synth.side_effect = capture
        self.assertFalse(self.call("status")[1]["supportsPerformance"])
        self.assertTrue(self.call("status", supportsPerformance=True)[1]["supportsPerformance"])
        self.assertTrue(self.agent.info()["clients"][0]["supportsPerformance"])
        self.agent.settings({"host": "Codex", "autoReply": {"mode": "interval", "value": 2}})
        self.assertEqual(self.call("auto", scene="chat", performance="跳过")[1]["status"], "skipped")
        self.call("auto", scene="chat", performance="轻声")
        self.call("file", scope="c", performance="惊喜")
        self.call()
        self.assertEqual(inputs, [("早安。", "轻声"), ("早安。", "惊喜"), ("早安。", None)])
        self.assertNotIn("轻声", str(self.tasks.snapshot()))
        self.assertNotIn("performance", self.agent.info()["profiles"]["Codex"])
        self.agent.settings({"host": "Codex", "model": "kitten"})
        self.assertFalse(self.call("status", supportsPerformance=True)[1]["supportsPerformance"])
        with patch.dict(app.prepare.states, {"kitten": {"status": "ready"}}):
            code, wav, headers = self.call(performance="惊喜")
        self.assertEqual((code, wav, headers["X-DSS-Performance"]), (200, self.wav, "unsupported"))
        self.assertEqual(inputs[-1], ("早安。", None))
        self.assertIn("不支持", self.tasks.snapshot()[-1]["notice"])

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
        self.agent.settings({"host": "Codex", "replyMode": "speak"})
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
        self.assertEqual((code, data["status"]), (200, "finished"))
        self.assertNotIn("X-DSS-Task", headers)
        job = next(iter(self.tasks.jobs.values()))
        self.assertIn(job.path.name, data["message"])
        self.assertEqual(job.path.read_bytes(), self.wav)
        self.assertEqual(self.call("result", task_id=job.id)[0], 404)
        _, older, _ = self.call(task_files=False)
        self.assertIn(config.task_file(older["task_id"]).name, older["message"])
        self.assertEqual(self.call("result", task_id=older["task_id"], task_files=False)[1], older)
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.synth.side_effect = lambda *a, **kw: (gate.wait(3) and self.wav, 1, 2)
        with patch.object(app, "FILE_WAIT", 0):
            _, pending, _ = self.call(modern=False)
        self.assertIn("保持连接", pending["message"])
        self.assertIn("本次记录", pending["message"])
        gate.set()
        self.assertTrue(self.tasks.jobs[pending["task_id"]].done.wait(2))
        self.assertEqual(len(list(self.output.iterdir())), 3)
