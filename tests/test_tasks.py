import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.voice import config
from modules.voice.server import resources, tasks
from modules.voice.server.resources import GiB, Capacity, Budget
from modules.voice.server.tasks import Job, TaskQueue


def voice(text, mode="speak"):
    return Job({"model": "breeze-q4", "voice": "test", "text": text}, mode)


class TasksTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.output = Path(folder.name).resolve()
        self.enterContext(patch.object(config, "OUTPUT", self.output))
        self.queue = TaskQueue()
        self.addCleanup(self.queue.close)

    def test_fifo_and_playback(self):
        started = []
        gate = threading.Event()
        self.addCleanup(gate.set)

        def generate(data, emit, stop, *, want_wav):
            self.assertTrue(want_wav)
            started.append(data["text"])
            emit(b"ab")
            gate.wait(3)
            return b"audio", .1, .2

        self.enterContext(patch.object(tasks.speech, "synthesize", generate))
        first = self.queue.submit(voice("first"))
        second = self.queue.submit(voice("second"))
        self.assertTrue(self.queue.uses("breeze-q4"))
        with self.queue.changed:
            self.assertTrue(self.queue.changed.wait_for(lambda: first.pcm, 2))
        self.assertEqual(started, ["first"])
        self.queue.playback(first.id, "paused", 1)
        gate.set()
        self.assertTrue(second.done.wait(2))
        self.assertEqual(started, ["first", "second"])
        self.assertEqual(first.status, "paused")
        self.assertIs(self.queue.head(), first)
        self.assertNotIn("second", str(self.queue.snapshot()))
        self.assertFalse(first.replayable)
        self.queue.playback(first.id, "ended", 1)
        self.assertIs(self.queue.head(), second)
        self.assertTrue(first.info()["replayable"])
        self.assertTrue(first.info()["download"])
        self.assertFalse(first.pcm)
        self.assertEqual(set(self.output.iterdir()), {first.path, second.path})
        self.queue.close()
        self.assertFalse(second.pcm)
        self.assertEqual(first.path.read_bytes(), b"audio")

    @patch.object(resources, "resident", return_value=(0, 0))
    def test_vram_admission(self, resident):
        budget = Budget()
        song = Job({"model": "yue2"}, "song")
        other = voice("next")
        start = Capacity("gpu", 15 * GiB, 32 * GiB)
        low = Capacity("gpu", 10 * GiB, 24 * GiB)
        high = Capacity("gpu", 12 * GiB, 24 * GiB)
        budget.begin(song, start)
        self.assertFalse(budget.allows(song, other, high))
        budget.sample(song, Capacity("gpu", 6 * GiB, 21 * GiB))
        budget.finish(song)
        budget.begin(other, start)
        budget.sample(other, Capacity("gpu", 11 * GiB, 28 * GiB))
        budget.finish(other)
        budget.begin(song, Capacity("gpu", 12 * GiB, 28 * GiB))
        self.assertFalse(budget.allows(song, other, low))  # 7 GiB still to come during decode
        self.assertFalse(budget.allows(song, other, Capacity(None, 0, 32 * GiB)))
        self.assertFalse(budget.allows(song, other, Capacity("gpu2", 19 * GiB, 32 * GiB)))
        budget.begin(song, Capacity("gpu", 16 * GiB, 32 * GiB))
        # The desktop took most of the missing memory. The song still needs its decode budget.
        resident.return_value = (GiB // 2, GiB)
        self.assertFalse(budget.allows(song, other, Capacity("gpu", 9 * GiB, 24 * GiB)))
        self.assertFalse(budget.allows(song, other, Capacity("gpu", 16 * GiB, 10 * GiB)))
        resident.return_value = (None, 0)  # unavailable per-process VRAM
        self.assertFalse(budget.allows(song, other, high))
        self.assertTrue(budget.allows(song, other, start))
        resident.return_value = (4 * GiB, 8 * GiB)
        self.assertTrue(budget.allows(song, other, high))
        self.assertFalse(budget.allows(song, other, Capacity("gpu", 12 * GiB, GiB)))
        self.assertTrue(budget.allows(song, Job({"model": "kitten"}, "preview"), high))
        budget.block(song.model, other.model)
        self.assertFalse(budget.allows(song, other, high))
        budget.blocked.clear()
        self.queue.budget = budget
        gate = threading.Event()
        self.addCleanup(gate.set)

        def generate(request, stop, send, destination):
            gate.wait(3)
            destination.write_bytes(b"stereo")
            send({"score": "C", "load": 1, "elapsed": 2})

        self.enterContext(patch.object(resources, "capacity", return_value=start))
        self.enterContext(patch.object(tasks.music, "generate", generate))
        self.enterContext(patch.object(tasks.speech, "synthesize", return_value=(b"voice", .1, .2)))
        self.queue.submit(song)
        self.queue.submit(other)
        self.assertTrue(other.done.wait(2))
        self.assertFalse(song.done.is_set())
        gate.set()
        self.assertTrue(song.done.wait(2))
        self.assertEqual((song.path.read_bytes(), song.score), (b"stereo", "C"))
        self.queue.close()
        score = song.path.with_suffix(".abc")
        self.assertEqual(score.read_text(), "C")
        self.assertEqual(set(self.output.iterdir()), {song.path, score, other.path})

    def test_parallel_failure_only_blocks_on_memory_shortage(self):
        self.enterContext(patch.object(resources, "capacity", return_value=Capacity(None, 0, 32 * GiB)))
        self.enterContext(patch.object(tasks.speech, "synthesize", return_value=(b"voice", .1, .2)))
        for failure in (tasks.InvalidInput("请检查歌词"), MemoryError()):
            speech = Job({"model": "kitten"}, "speak")

            def generate(*args, **kwargs):
                if not speech.done.wait(2):
                    raise AssertionError("speech did not run alongside music")
                raise failure

            with patch.object(tasks.music, "generate", generate):
                song = self.queue.submit(Job({"model": "yue2"}, "song"))
                self.queue.submit(speech)
                self.assertTrue(song.done.wait(3))
            self.assertEqual((song.peer, speech.state), ("kitten", "finished"))
            self.assertEqual(bool(self.queue.budget.blocked), isinstance(failure, MemoryError))

    def test_cancel_one(self):
        gate = threading.Event()
        self.addCleanup(gate.set)
        self.enterContext(patch.object(resources, "capacity", return_value=Capacity(None, 0, 32 * GiB)))
        self.enterContext(patch.object(tasks.speech, "synthesize", return_value=(b"voice", .1, .2)))

        def generate(request, stop, send, **kwargs):
            gate.wait(3)
            raise tasks.InvalidInput("音乐失败")

        self.enterContext(patch.object(tasks.music, "generate", generate))
        music = self.queue.submit(Job({"model": "yue2"}, "song"))
        first = self.queue.submit(voice("first"))
        last = self.queue.submit(voice("last"))
        self.assertTrue(self.queue.cancel(first.id))
        self.assertTrue(first.done.wait(2))
        self.assertFalse(last.done.is_set())
        self.assertFalse(music.stop.is_set())
        gate.set()
        self.assertTrue(last.done.wait(2))
        self.assertEqual(music.status, "failed")
        self.assertFalse(last.stop.is_set())
        self.assertEqual(list(self.output.iterdir()), [last.path])

    def test_persistent_results(self):
        self.enterContext(patch.object(tasks.speech, "synthesize", side_effect=[(b"a", 1, 2), (b"b", 2, 3)]))
        first, second = [self.queue.submit(voice("same", "preview")) for _ in range(2)]
        self.assertTrue(second.done.wait(2))
        self.assertNotEqual(first.path, second.path)
        self.assertEqual(first.path.read_bytes(), b"a")
        self.assertEqual(second.path.read_bytes(), b"b")
        self.assertEqual(len(self.queue.snapshot()), 2)
        saved = self.output / "saved.wav"
        saved.write_bytes(b"saved")
        self.queue.close()
        self.assertEqual(set(self.output.iterdir()), {saved, first.path, second.path})
        self.assertEqual(TaskQueue().snapshot(), [])
        self.assertEqual(saved.read_bytes(), b"saved")

    def test_song_publish_does_not_overwrite_or_leave_orphans(self):
        def generate(request, stop, send, destination):
            destination.write_bytes(b"song")
            send({"score": "C", "load": 1, "elapsed": 2})

        song = Job({"model": "yue2"}, "song")
        existing = config.task_file(song.id)
        existing.write_bytes(b"saved")
        with patch.object(tasks.music, "generate", generate):
            self.assertTrue(self.queue.submit(song).done.wait(2))
        self.assertEqual(song.status, "failed")
        self.assertFalse(song.info()["download"])
        self.assertEqual(list(self.output.iterdir()), [existing])
        self.assertEqual(existing.read_bytes(), b"saved")
