"""Only synthetic PCM and isolated project files. No models, microphone or account access."""
import io
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np

from modules.voice import config
from modules.voice.engines import music, singing, speech
from modules.voice.server import projects, tasks, tracks, voices


def signal(frames, volume):
    return tracks.wav(np.resize(np.array([-volume, volume], "<i2"), frames).tobytes())


def samples(raw):
    with wave.open(io.BytesIO(raw), "rb") as wav:
        return np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2").reshape(-1, wav.getnchannels())


class ProjectTest(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(temp).resolve()
        for owner, key in ((config, "OUTPUT"), (voices, "SETTINGS"), (voices, "STORE"), (singing, "CACHE")):
            self.enterContext(patch.object(owner, key, root / key))
        for i, voice in enumerate(("one", "two"), 1):
            folder = voices.STORE / voice
            folder.mkdir(parents=True)
            (folder / "ref.wav").write_bytes(signal(120000, i * 400))
            (folder / "prompt.txt").write_text("fixture", encoding="utf-8")
        self.queue = tasks.TaskQueue()
        self.addCleanup(self.queue.close)
        self.checked, self.spoken = [], []
        self.enterContext(patch.object(speech, "synthesize", self.synthesize))
        self.lines = [{"id": str(i) * 32, "role": label, "voice": key, "text": text, "pause": pause}
                      for i, label, key, text, pause in ((1, "甲", "one", "重阳", 245), (2, "乙", "two", "重", 0))]

    def synthesize(self, data, emit=None, stop=None, *, want_wav=True):
        self.assertIsNone(emit)
        self.spoken.append(data["text"])
        first = data["voice"] == "one"
        return signal(2400 if first else 5400, 180 * len(self.spoken)), .01, .1

    def call(self, action, **data):
        return projects.handle({"action": action, "model": "breeze-q4", **data},
                               self.queue, "breeze-q4", self.checked.append)

    def finish(self, state, expected="finished"):
        for key in state["busy"]:
            job = self.queue.jobs[key]
            self.assertTrue(job.done.wait(10))
            self.assertEqual(job.status, expected, job.error)
            self.assertFalse(job.info()["download"])
            self.assertFalse(job.info()["replayable"])
            self.assertRaises(FileNotFoundError, job.audio)
        return projects.load(state["id"])

    def allow(self, key, local=True):
        return self.call("setUsage", voice=key, confirmed=True, version=voices.revision(key),
                         local=local, export=True, public=False, qq=False)

    def test_timeline_versions_reuse_and_revoke(self):
        dictionary = "重=虫\n重阳=崇阳\n崇=从"
        key = self.call("save", lines=self.lines, title="对话", dictionary=dictionary)["id"]
        first = self.finish(self.call("render", id=key))
        self.assertEqual(self.spoken, ["崇阳", "虫"])
        self.assertNotIn("崇阳", str(self.queue.snapshot()))
        self.assertFalse(self.queue.head())
        self.assertEqual(self.call("render", id=key)["busy"], [])
        self.assertEqual(self.call("list", kind="script")["items"][0]["id"], key)
        self.assertEqual(len(self.call("open", id=key)["takes"]), 2)
        self.assertRaises(voices.InvalidInput, tracks.output, first, {"track": "all", "export": True})
        self.assertFalse(self.allow("one")["qq"])
        blocked = self.call("permissions", id=key, track="all")["blocked"]
        self.assertEqual(blocked, {"local": [], "export": ["two"], "public": ["one", "two"], "qq": ["one", "two"]})
        self.assertRaises(voices.InvalidInput, tracks.output, first, {"track": "all", "export": True})
        self.allow("two")
        srt = tracks.output(first, {"track": "srt", "export": True}).decode()
        self.assertEqual(srt, "1\n00:00:00,000 --> 00:00:00,100\n甲：重阳\n\n"
                         "2\n00:00:00,345 --> 00:00:00,570\n乙：重\n\n")
        mix = samples(tracks.output(first, {"track": "all", "export": True}))
        role = samples(tracks.output(first, {"track": "role", "role": "乙", "export": True}))
        self.assertEqual(len(mix), 13680)
        self.assertFalse(np.any(mix[2400:8280]))
        self.assertFalse(np.any(role[:8280]))
        np.testing.assert_array_equal(mix[8280:], role[8280:])
        old_id = first["takes"][0]["id"]
        first["lines"][0].update(pause=800, role="甲方")
        self.call("save", id=key, title="对话", lines=first["lines"], dictionary=dictionary)
        self.assertFalse(self.call("render", id=key)["busy"])
        second = self.finish(self.call("render", id=key, line=self.lines[0]["id"]))
        self.assertEqual(len(self.spoken), 3)
        self.assertEqual(len(second["takes"]), 3)
        matched = [samples(tracks.output(second, {"track": "take", "take": take["id"], "match": True}))
                   for take in (second["takes"][0], second["takes"][-1])]
        np.testing.assert_allclose(matched[0], matched[1], atol=1)
        raw = tracks.output(second, {"track": "take", "take": old_id, "match": True, "export": True})
        self.assertEqual(raw, signal(2400, 180))
        second["lines"][0].update(selected=old_id)
        second["lines"][1].update(text="新台词")
        edited = self.call("save", id=key, lines=second["lines"], dictionary=dictionary, title="对话")
        self.assertEqual(edited["lines"][0]["selected"], old_id)
        self.assertIsNone(edited["lines"][1]["selected"])
        third = self.finish(self.call("render", id=key))
        self.assertEqual(self.spoken, ["崇阳", "虫", "崇阳", "新台词"])
        self.assertEqual(third["lines"][0]["selected"], old_id)
        self.allow("one", False)
        self.assertRaises(voices.InvalidInput, tracks.output, third, {"track": "take", "take": old_id})
        self.assertRaises(voices.InvalidInput, self.call, "render", id=key, line=self.lines[0]["id"])
        self.assertRaises(voices.InvalidInput, speech.validate, {"voice": "one", "model": "breeze-q4", "text": "a"})
        self.allow("one")
        (voices.STORE / "one" / "prompt.txt").write_text("changed", encoding="utf-8")
        self.assertFalse(self.call("usage", voice="one")["export"])
        self.assertRaises(voices.InvalidInput, tracks.output, third, {"track": "all", "export": True})

    def test_denies_unregistered_files_and_does_not_collect_manual_jobs(self):
        job = self.queue.submit(tasks.Job({"model": "breeze-q4", "voice": "one", "text": "private"}, "preview"))
        self.assertTrue(job.done.wait(3))
        self.assertTrue(job.info()["download"])
        self.assertFalse(self.call("list", kind="script")["items"])
        key = self.call("save", lines=self.lines[:1], title="台本")["id"]
        project = self.finish(self.call("render", id=key))
        self.assertRaises(voices.InvalidInput, tracks.output, project, {"track": "take", "take": job.id})
        self.assertRaises(voices.InvalidInput, self.call, "open", id="../outside")
        self.assertRaises(voices.InvalidInput, self.call, "render", id=key, line="x", model="breeze-tts-2")
        self.assertRaises(voices.InvalidInput, self.call, "render", id=key,
                          line=self.lines[0]["id"], model="breeze-tts-2")
        track = config.task_file(project["takes"][0]["id"])
        track.write_bytes(signal(2400, 901))
        self.assertRaises(voices.InvalidInput, tracks.output, project, {"track": "all"})
        self.allow("one", False)
        self.assertFalse(job.info()["download"])
        self.assertTrue(job.path.exists())

    def test_local_revocation_stops_queued_and_running_takes(self):
        gate = threading.Event()
        def synthesize(data, emit=None, stop=None, *, want_wav=True):
            gate.set()
            self.assertTrue(stop.wait(4))
            raise speech.Cancelled
        self.enterContext(patch.object(speech, "synthesize", synthesize))
        self.lines[1]["voice"] = "one"
        key = self.call("save", lines=self.lines, title="停用")["id"]
        state = self.call("render", id=key)
        self.assertTrue(gate.wait(3))
        self.allow("one", False)
        self.assertFalse(self.finish(state, "failed")["takes"])
        self.assertFalse(self.queue.head())
        self.assertFalse(list(config.OUTPUT.glob("*.wav")))

    def test_original_only_reopens_and_retries_failed_separation_without_composing(self):
        rng = np.random.default_rng(1)
        raw = tracks.stereo(rng.normal(0, .025, (96000, 2)).astype("f"))
        def compose(source, stop, emit, *, destination):
            destination.write_bytes(raw)
            emit({"score": "fixture score", "load": .01, "elapsed": 1})
        composer = self.enterContext(patch.object(music, "generate", side_effect=compose))
        split = self.enterContext(patch.object(singing, "separate", side_effect=lambda data, send: data * .6))
        self.enterContext(patch.object(singing, "vocal_range", side_effect=[
            voices.InvalidInput("no signal"), (0, 100, [])]))
        self.enterContext(patch.object(singing, "sing", side_effect=voices.InvalidInput("fixture failure")))
        original = self.finish(self.call("song", title="只做原唱", style="fixture", lyrics="人工信号"))
        self.assertEqual(self.checked, ["yue2"])
        self.assertFalse(split.called)
        key = original["id"]
        self.queue.close()
        self.queue = tasks.TaskQueue()
        self.addCleanup(self.queue.close)
        self.assertTrue(self.call("open", id=key)["original"])
        self.assertEqual(tracks.output(original, {"track": "original", "export": True}), raw)
        invalid = self.finish(self.call("song", id=key, voice="two"), "failed")
        self.assertNotIn("vocal", invalid)
        self.assertNotIn("backing", invalid)
        valid = self.finish(self.call("song", id=key, voice="two"), "failed")
        self.assertIn("backing", valid)
        self.assertEqual(composer.call_count, 1)
        self.assertEqual(split.call_count, 2)
        self.assertEqual(tracks.output(valid, {"track": "original"}), raw)

    def test_song_reuses_composition_and_separation_on_failure_cancel_and_singer_change(self):
        rng = np.random.default_rng(34)
        raw = tracks.stereo(rng.normal(0, .025, (96000, 2)).astype("f"))

        def compose(source, stop, emit, *, destination):
            destination.write_bytes(raw)
            emit({"score": "fixture score", "load": .01, "elapsed": 1})

        stage = threading.Event()
        def fake_sing(folder, dry, start, end, runs, send, stop):
            if len(self.spoken) == 1:
                raise voices.InvalidInput("fixture failure")
            if len(self.spoken) == 4:
                stage.set()
                stop.wait(5)
                raise speech.Cancelled
            return rng.normal(0, .012, (end - start) * 960).astype("f")

        def mix(track, vocal, lead, start, *, stems):
            self.assertTrue(stems)
            clean = np.repeat(lead[:, None], 2, axis=1)
            track += clean - vocal
            return clean, 1.0

        composer = self.enterContext(patch.object(music, "generate", side_effect=compose))
        split = self.enterContext(patch.object(singing, "separate", side_effect=lambda data, send: data * .4))
        self.enterContext(patch.object(singing, "vocal_range", return_value=(0, 100, [])))
        self.enterContext(patch.object(singing, "sing", side_effect=fake_sing))
        self.enterContext(patch.object(singing, "mix", side_effect=mix))
        created = self.call("song", title="分轨", style="fixture", lyrics="合成信号", voice="one")
        key = created["id"]
        partial = self.finish(created, "failed")
        self.assertEqual(tracks.output(partial, {"track": "original"}), raw)
        self.assertEqual(tracks.output(partial, {"track": "score"}), b"fixture score")
        self.assertIn("backing", partial)
        self.assertFalse(partial["takes"])
        first = self.finish(self.call("song", id=key, voice="one"))
        one = first["takes"][0]["id"]
        self.allow("one")
        first_mix = tracks.output(first, {"track": "mix", "take": one, "export": True})
        self.assertEqual(len(samples(first_mix)), 96000)
        second = self.finish(self.call("song", id=key, voice="two"))
        self.assertEqual([item["voice"] for item in second["takes"]], ["one", "two"])
        self.assertEqual(tracks.output(second, {"track": "mix", "take": one}), first_mix)
        lead = samples(tracks.output(second, {"track": "lead", "take": one}))
        balance = samples(tracks.output(second, {"track": "balance", "take": one, "lead": 100, "backing": 0}))
        np.testing.assert_allclose(balance, lead, atol=1)
        cancel = self.call("song", id=key, voice="two")
        self.assertTrue(stage.wait(5))
        self.queue.cancel(cancel["busy"][0])
        self.assertEqual(self.finish(cancel, "stopped"), second)
        self.assertEqual(self.checked.count("yue2"), 1)
        self.assertEqual(composer.call_count, 1)
        self.assertEqual(split.call_count, 1)
        self.allow("one", False)
        self.assertRaises(voices.InvalidInput, tracks.output, second, {"track": "mix", "take": one})
        self.assertEqual(tracks.output(second, {"track": "original", "export": True}), raw)
