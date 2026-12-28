import base64
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.voice import config
from modules.voice.server import session, tasks


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.queue = tasks.TaskQueue()
        self.addCleanup(self.queue.close)
        self.page = session.PageSession(self.queue)
        self.a, self.b = "a" * 32, "b" * 32
        self.recovery = "d" * 32

    def test_one_page(self):
        self.assertFalse(self.page.expire())
        self.assertFalse(self.queue.enabled)
        self.assertTrue(self.page.attach(self.a, self.recovery))
        self.assertFalse(self.page.attach(self.b, "e" * 32))
        self.assertFalse(self.page.attach(self.b, self.recovery))
        self.assertFalse(self.page.owns(self.b))
        self.page.detach(self.b)
        self.assertTrue(self.page.owns(self.a))
        self.assertTrue(self.queue.enabled)

    def test_repeated_reload_before_first_response(self):
        recovery = "d" * 32
        self.assertTrue(self.page.attach(self.a, recovery))
        self.page.detach(self.a)
        self.assertFalse(self.page.attach(self.b, "e" * 32))
        self.assertTrue(self.page.attach(self.b, recovery))
        # This socket dropped before the browser processed the successful response.
        self.page.detach(self.b)
        self.assertTrue(self.page.attach("c" * 32, recovery))
        self.assertFalse(self.page.owns(self.a))
        self.assertFalse(self.page.owns(self.b))
        self.assertFalse(self.page.owns(recovery))

    @patch.object(session.time, "monotonic")
    def test_reload_grace(self, clock):
        clock.return_value = 10
        self.page.attach(self.a, self.recovery)
        job = tasks.Job({"model": "kitten"}, "speak")
        self.queue.jobs[job.id] = job
        job.pcm.extend(b"abcd")
        self.page.playback(self.a, {"id": job.id, "sequence": 2, "state": "paused", "offset": 1})
        self.page.playback(self.a, {"id": job.id, "sequence": 1, "state": "playing", "offset": 0})
        self.assertEqual(job.play, "paused")
        self.page.detach(self.a)
        self.assertFalse(self.queue.enabled)
        with self.assertRaises(tasks.InvalidInput):
            self.queue.submit(tasks.Job({"model": "kitten"}, "speak"))
        self.assertFalse(self.page.attach(self.b, self.a))
        clock.return_value = 14.99
        self.assertTrue(self.page.attach(self.b, self.recovery))
        packet = next(self.page.events(self.b))
        self.assertEqual(packet["offset"], 1)
        self.assertEqual(base64.b64decode(packet["pcm"]), b"abcd")
        self.page.playback(self.a, {"id": job.id, "sequence": 3, "state": "playing", "offset": 2})
        self.assertEqual(job.play, "paused")
        self.page.playback(self.b, {"id": job.id, "sequence": 1, "state": "playing", "offset": 2})
        self.assertEqual(job.play, "playing")
        self.page.detach(self.a)
        clock.return_value = 16
        self.assertFalse(self.page.expire())
        self.assertTrue(self.page.owns(self.b))
        job.done.set()
        self.page.detach(self.b)
        clock.return_value = 21
        self.assertFalse(self.page.attach(self.a, self.recovery))
        self.assertTrue(self.page.expire())
        self.assertFalse(self.page.expire())

    @patch.object(session.time, "monotonic", return_value=10)
    def test_long_disconnect_finishes_queue_without_autoplay(self, clock):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(config, "OUTPUT", folder))
        started, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def generate(data, emit, stop, *, want_wav):
            if emit:
                emit(b"abcd")
                started.set()
                release.wait(3)
                emit(b"ef")
            return b"audio", 1, 2

        synth = self.enterContext(patch.object(tasks.speech, "synthesize", side_effect=generate))
        self.page.attach(self.a, self.recovery)
        first = self.queue.submit(tasks.Job({"model": "kitten"}, "speak"))
        self.assertTrue(started.wait(2))
        second = self.queue.submit(tasks.Job({"model": "kitten"}, "speak"))
        self.page.playback(self.a, {"id": first.id, "sequence": 1, "state": "playing", "offset": 1})
        self.page.detach(self.a)
        clock.return_value = 16
        self.assertFalse(self.page.expire())
        self.assertIsNone(self.queue.head())
        self.assertFalse(first.pcm)
        release.set()
        self.assertTrue(second.done.wait(2))
        self.assertEqual(synth.call_count, 2)
        self.assertFalse(first.pcm)
        self.assertTrue(self.page.attach(self.b, self.recovery))
        self.assertFalse(self.page.attach(self.a, "other"))
        packet = next(self.page.events(self.b))
        self.assertNotIn("begin", packet)
        self.assertTrue(all(job["replayable"] for job in packet["tasks"]))
        self.assertEqual(packet["tasks"][0]["resume"], 1)
        self.assertEqual(second.path.read_bytes(), b"audio")

    def test_shutdown_preserves_finished_outputs(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(config, "OUTPUT", Path(tmp) / "voice"), \
                patch.object(config, "CACHE", Path(tmp) / "cache"), \
                patch.object(tasks.speech, "synthesize", return_value=(b"audio", 1, 2)):
            self.page.attach(self.a, self.recovery)
            data = {"model": "breeze-q4", "stream": True}
            work = self.queue.submit(tasks.Job(data, "preview"))
            saved = self.queue.submit(tasks.Job(data, "both"))
            self.assertTrue(saved.done.wait(2))
            self.page.detach(self.a)
            self.queue.close()
            self.assertEqual(work.path.read_bytes(), b"audio")
            self.assertEqual(work.path.parent, saved.path.parent)
            self.assertFalse((Path(tmp) / "cache").exists())
            self.assertEqual(saved.path.read_bytes(), b"audio")
            self.assertFalse(work.active)
            self.assertFalse(saved.active)
