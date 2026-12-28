"""Keep stereo music out of the mono speech path, without loading CUDA or weights."""
import io
import json
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from modules.voice import config
from modules.voice.engines import music, singing, speech
from modules.voice.server import online, voices
from modules.voice.server.agent_audio import AgentAudio, DEFAULTS
from modules.voice.server.catalog import MODELS
from modules.voice.server.session import PageSession
from modules.voice.server.tasks import Job, TaskQueue


class MusicTest(unittest.TestCase):
    @patch.object(music.subprocess, "Popen")
    def test_song_stream_preserves_stereo(self, popen):
        self.assertNotIn("yue2", MODELS)
        pcm = b"\x01\x00\x02\x00" * 50000

        def write_song(line):
            self.assertEqual(json.loads(line), {"lyrics": "慢一点走", "style": "民谣"})
            with wave.open(str(popen.call_args.args[0][-1]), "wb") as wav:
                wav.setparams((2, 2, 48000, 0, "NONE", ""))
                wav.writeframes(pcm)

        child = popen.return_value
        child.stdin.write.side_effect = write_song
        child.stdout = io.BytesIO(b'DSS:{"stage":"song"}\nDSS:{"score":"C","load":1}\n')
        request = music.validate({"lyrics": " 慢一点走 ", "style": "民谣", "abc": "", "voice": "unused"})
        packets = []
        with tempfile.TemporaryDirectory() as folder, patch.object(config, "CACHE", Path(folder)):
            music.generate(request, threading.Event(), packets.append)
            self.assertFalse(list(Path(folder).iterdir()))
        self.assertEqual(packets[0]["stage"], "song")
        self.assertEqual(packets[-1]["score"], "C")
        with wave.open(io.BytesIO(b"".join(packets[1:-1]))) as song:
            self.assertEqual((song.getnchannels(), song.getframerate()), (2, 48000))
            self.assertEqual(song.readframes(song.getnframes()), pcm)

    def test_reference_is_lyrics_only(self):
        self.assertEqual(music.reference_text("[Verse]\n主歌\n[Chorus]\n慢一点走 再慢一点走\n月亮升起\n第三行"),
                         "慢一点走，再慢一点走。月亮升起。")
        self.assertEqual(music.reference_text("[Verse]\nCome home"), "Come home.")
        self.assertLessEqual(len(music.reference_text("唱" * 2000)), 120)
        with self.assertRaises(voices.InvalidInput):
            music.reference_text("[Intro]\n[Outro]")

    def test_host_and_delivery_are_snapshotted_before_waiting(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(config, "OUTPUT", Path(folder).resolve()):
            for mode in ("speak", "message", "both"):
                with self.subTest(mode=mode):
                    self.host_song(mode)
            self.host_song("both", page=False)

    def host_song(self, mode, page=True):
        queue = TaskQueue()
        session = PageSession(queue)
        if page:
            self.assertTrue(session.attach("page", "recovery"))
        agent = AgentAudio(tasks=queue)
        agent.connection("bridge", True, identify=lambda: ("Codex", 1))
        choice = online.choice_id("acct", "bound", "zh")
        agent.profiles["Codex"] = {**DEFAULTS, "voice": "role", "onlineVoice": choice, "model": "breeze-tts-2",
                                   "replyMode": mode, "autoReply": {"mode": "off", "value": 0}}
        gate = threading.Event()
        composing = threading.Event()

        def generate(request, stop, send, *, destination):
            self.assertEqual(request, {"lyrics": "唱一句", "style": "民谣"})
            composing.set()
            gate.wait(3)
            with wave.open(str(destination), "wb") as wav:
                wav.setparams((2, 2, 48000, 0, "NONE", ""))
                wav.writeframes(b"\0" * 16)
            send({"score": "C", "load": 0, "elapsed": 1})

        def sing(path, reference, stop, send):
            self.assertEqual(reference(), b"spoken")

        checked = []
        try:
            with (patch.object(online.account, "resolve", return_value=("acct", "bound", "zh")),
                  patch.object(music, "generate", generate), patch.object(singing, "render", sing),
                  patch.object(speech, "synthesize", return_value=(b"spoken", 0, 1)) as speak):
                job = agent.begin("bridge", "sing", "breeze-q4", None, scope="one",
                                  song={"lyrics": "唱一句", "style": "民谣", "voice": "spoof", "model": "kitten"},
                                  check_model=checked.append)
                self.assertTrue(composing.wait(2))
                self.assertIsNone(queue.head())
                self.assertEqual(checked, ["yue2", "soulx-singer", "breeze-tts-2"])
                self.assertTrue(all(queue.uses(key) for key in checked))
                self.assertNotIn("bound", str(queue.snapshot()))
                agent.profiles["Codex"].update(model="kitten", voice="other", replyMode="message")
                gate.set()
                self.assertTrue(job.done.wait(3))
                self.assertFalse(job.error)
                speak.assert_called_once_with({"model": "breeze-tts-2", "voice": choice, "text": "唱一句。",
                                               "onlineVoice": ("acct", "bound", "zh")}, stop=job.stop)
                self.assertEqual(job.path.with_suffix(".abc").read_text(), "C")
                self.assertIsNone(agent.result("bridge", "two", job.id))
                self.assertIs(agent.result("bridge", "one", job.id), job if mode != "speak" else None)
                if mode == "message" or not page:
                    self.assertIsNone(queue.head())
                else:
                    self.assertEqual(next(session.events("page"))["begin"], job.id)
                    queue.playback(job.id, "paused", 2)
                    self.assertEqual(next(session.events("page"))["offset"], 2)
                    with self.assertRaises(voices.InvalidInput):
                        queue.playback(job.id, "ended", 3)
                    queue.playback(job.id, "ended", 4)
                self.assertTrue(job.replayable)
        finally:
            gate.set()
            queue.close()

    def test_original_needs_no_speech_or_soulx(self):
        checked = []
        job = Job.from_song({"lyrics": "原唱", "style": "民谣"}, None, None, checked.append)
        self.assertEqual(checked, ["yue2"])
        self.assertIsNone(job.voice_model)
        self.assertNotIn("soulx-singer", MODELS)

    def test_cancel_before_reference_leaves_speech_alone(self):
        gate = threading.Event()
        composing = threading.Event()
        queue = TaskQueue()
        self.addCleanup(queue.close)
        self.addCleanup(gate.set)

        def generate(request, stop, send, *, destination):
            composing.set()
            gate.wait(3)

        def render(stream, reference, stop, send):
            reference()

        def talk(data, emit, stop, *, want_wav):
            emit(b"ab")
            stop.wait(3)
            raise speech.Cancelled

        with (tempfile.TemporaryDirectory() as folder, patch.object(config, "OUTPUT", Path(folder).resolve()),
              patch.object(queue.budget, "allows", return_value=True), patch.object(music, "generate", generate),
              patch.object(singing, "render", render), patch.object(speech, "synthesize", side_effect=talk) as spoken,
              patch.object(online.account, "resolve", return_value=("acct", "bound", "zh"))):
            choice = online.choice_id("acct", "bound", "zh")
            song = queue.submit(Job.from_song({"lyrics": "一首歌", "style": "流行"}, choice, "breeze-tts-2",
                                              lambda _: None, delivery="speak"))
            self.assertTrue(composing.wait(2))
            reply = queue.submit(Job({"model": "kitten", "voice": "role", "text": "先说话"}, "speak"))
            with queue.changed:
                self.assertTrue(queue.changed.wait_for(lambda: reply.pcm, 2))
                gate.set()
                self.assertTrue(queue.changed.wait_for(lambda: song.progress.get("stage") == "reference", 2))
            self.assertIs(queue.head(), reply)
            self.assertTrue(queue.cancel(song.id))
            self.assertTrue(song.done.wait(2))
            self.assertEqual(song.status, "stopped")
            self.assertFalse(reply.stop.is_set())
            self.assertFalse(list(Path(folder).iterdir()))
            self.assertTrue(queue.cancel(reply.id))
            self.assertTrue(reply.done.wait(2))
            spoken.assert_called_once()
