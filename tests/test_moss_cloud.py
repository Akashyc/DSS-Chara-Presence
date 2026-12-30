"""MOSS choices, queue and WAV output with a simulated account."""
import json
import tempfile
import threading
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from modules.voice import config
from modules.voice.engines import breeze_blue, moss_online, speech
from modules.voice.server import moss_cloud, online, prepare, tasks
from modules.voice.server.voices import InvalidInput

FLASH = "moss-tts-2.0-flash-preview"
PRO = "moss-tts-1.0-pro"


class MossCloudTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.object(config, "OUTPUT", root / "outputs"))
        self.account = moss_cloud.Account(root / "setting.json")
        self.enterContext(patch.object(moss_cloud, "account", self.account))
        self.key = self.enterContext(patch.object(breeze_blue, "credential", return_value=("fixture-only", 7)))
        self.api = self.enterContext(patch.object(moss_online, "Client")).return_value
        self.api.models.return_value = {FLASH, PRO, "unknown"}
        self.api.voice_page.side_effect = self.page
        self.queue = tasks.TaskQueue()
        self.addCleanup(self.queue.close)

    @staticmethod
    def page(source, after=None, keyword=""):
        name = keyword.removeprefix("id-") or after or source
        return ({"id-" + name: {"type": source, "name": name, "language": "zh-CN"}},
                "next" if source == "public" and not after else None)

    def enable(self):
        self.account.configure("test")
        self.account.configure("enable")
        first = self.account.voice_page("public")
        page = self.account.voice_page("public", first["next"])
        self.choice = self.account.choose(FLASH, next(iter(page["voices"])))
        self.data = {"model": FLASH, "voice": self.choice, "text": "这是一句试听。", "stream": True}

    def test_opt_in_and_restart(self):
        self.account.start()
        for action in ("enable", "refresh", "clone", "startup"):
            with self.assertRaises(InvalidInput):
                self.account.configure(action)
        self.key.assert_not_called()
        self.account.configure("test")
        self.key.assert_called_once_with("DSS-Voice-MOSS", with_version=True)
        self.api.voice_page.assert_not_called()
        self.assertFalse(self.account.snapshot()["connected"])
        self.account.configure("enable")
        snapshot = self.account.snapshot()
        self.assertEqual(snapshot["models"], [FLASH, PRO])
        self.assertEqual(len(snapshot["voices"]), 1)
        self.assertFalse(snapshot["hasMore"])
        self.api.voice_page.assert_called_once_with("private", None)
        self.assertNotIn("id-next", json.dumps(snapshot))
        self.assertEqual(json.loads(self.account.path.read_text()), {"enabled": True, "version": 7})
        choice = next(iter(snapshot["voices"]))
        restored = moss_cloud.Account(self.account.path)
        restored.start().join(2)
        self.assertEqual(restored.resolve(FLASH, choice), (7, "id-private"))
        self.key.return_value = ("another-fixture", 8)
        self.api.reset_mock()
        changed = moss_cloud.Account(self.account.path)
        changed.start().join(2)
        self.assertFalse(changed.connected)
        self.api.models.assert_not_called()
        changed.configure("test")
        self.assertFalse(changed.connected)
        changed.configure("enable")
        with self.assertRaises(InvalidInput):
            changed.resolve(FLASH, choice)
        self.api.generate.assert_not_called()

    def test_picked_voice_restored_by_exact_id_without_crawling(self):
        self.enable()
        self.api.voice_page.reset_mock()
        restored = moss_cloud.Account(self.account.path)
        restored.start().join(2)
        self.assertEqual(restored.resolve(FLASH, self.choice), (7, "id-next"))
        self.assertEqual(self.api.voice_page.call_count, 2)
        self.api.voice_page.assert_called_with("public", keyword="id-next")
        self.api.voice_page.side_effect = lambda source, after=None, keyword="": self.page(source)
        restored.configure("refresh")
        with self.assertRaises(InvalidInput):
            restored.resolve(FLASH, self.choice)
        self.api.generate.assert_not_called()

    def test_no_private_voices_does_not_auto_load_public_catalog(self):
        self.api.voice_page.side_effect = [({}, None), self.page("public")]
        self.account.configure("test")
        self.account.configure("enable")
        self.assertTrue(self.account.connected)
        self.assertEqual(self.account.snapshot()["voices"], {})
        self.api.voice_page.assert_called_once_with("private", None)
        page = self.account.voice_page("public")
        chosen = self.account.choose(FLASH, next(iter(page["voices"])))
        self.assertEqual(self.account.resolve(FLASH, chosen), (7, "id-public"))
        self.api.generate.assert_not_called()

    def test_one_bad_gateway_keeps_verified_voices_but_auth_failure_blocks_access(self):
        self.enable()
        failure = moss_online.ListUnavailable("公开音色列表 HTTP 502")
        self.api.voice_page.side_effect = [self.page("private"), failure]
        self.account.configure("refresh")
        state = self.account.snapshot()
        self.assertTrue(state["connected"])
        self.assertIn("502", state["warning"])
        self.assertFalse(state["error"])
        self.assertEqual(len(state["voices"]), 1)
        choice = next(iter(state["voices"]))
        self.assertEqual(self.account.resolve(FLASH, choice), (7, "id-private"))
        self.api.voice_page.side_effect = [self.page("private"), breeze_blue.CredentialError("无权限")]
        with self.assertRaises(breeze_blue.CredentialError):
            self.account.configure("refresh")
        self.assertFalse(self.account.connected)
        self.assertEqual(self.account.snapshot()["voices"], {})

    def test_no_usable_voice_on_gateway_failure_and_stale_pages_are_not_accepted(self):
        self.account.configure("test")
        self.api.voice_page.side_effect = [moss_online.ListUnavailable("HTTP 502")]
        with self.assertRaisesRegex(InvalidInput, "502"):
            self.account.configure("enable")
        self.assertFalse(self.account.connected)
        self.api.voice_page.side_effect = self.page
        self.enable()
        self.account.configure("refresh")
        with self.assertRaises(InvalidInput):
            self.account.choose(FLASH, self.choice)
        self.key.return_value = ("another-fixture", 8)
        self.api.voice_page.reset_mock()
        with self.assertRaises(breeze_blue.CredentialError):
            self.account.voice_page("private")
        self.api.voice_page.assert_not_called()
        self.assertFalse(self.account.connected)

    def test_late_page_cannot_replace_a_newer_selection(self):
        self.enable()
        latest = {}

        def load(source, after, keyword):
            if source == "public":
                latest.update(self.account.voice_page("private"))
            return self.page(source, after, keyword)

        self.api.voice_page.side_effect = load
        with self.assertRaises(InvalidInput):
            self.account.voice_page("public")
        choice = self.account.choose(FLASH, next(iter(latest["voices"])))
        self.assertEqual(self.account.resolve(FLASH, choice), (7, "id-private"))

    def test_no_cross_provider_fallback_or_recording_upload(self):
        self.enable()
        catalog = prepare.catalog_info()
        self.assertEqual(catalog[FLASH]["provider"], "moss")
        self.assertFalse(catalog[PRO]["supportsStreaming"])
        self.assertTrue(catalog[FLASH]["supportsStreaming"])
        self.assertFalse(catalog["moss-split-q4km"]["online"])
        for overrides in ({"voice": "demo"}, {"voice": "breeze:" + "0" * 24}, {"model": "breeze-tts-2"}):
            with self.assertRaises(InvalidInput):
                speech.validate({**self.data, **overrides})
        with patch.object(online.account, "source") as source, self.assertRaises(InvalidInput):
            tasks.Job({**self.data, "authorized": True}, "clone")
        source.assert_not_called()
        with self.assertRaises(InvalidInput):
            tasks.Job({**self.data, "model": "moss-tts-1.5-flash"}, "preview")
        self.api.generate.assert_not_called()

    def test_first_chunk_carries_rate_and_wav_keeps_it_for_stream_and_replay(self):
        self.enable()
        first, resume = threading.Event(), threading.Event()
        pcm = b"\x17\x02" * 15360

        def generate(model, voice, text, deliver, before_send):
            before_send()
            deliver(pcm, rate)
            first.set()
            resume.wait(3)
            deliver(pcm, rate)

        self.api.generate.side_effect = generate
        for rate, model in ((48000, FLASH), (24000, PRO)):
            first.clear()
            resume.clear()
            job = self.queue.submit(tasks.Job({**self.data, "model": model, "stream": model == FLASH}, "preview"))
            self.assertTrue(first.wait(3), job.error)
            self.assertFalse(job.done.is_set())
            self.assertEqual(job.info()["sampleRate"], rate)
            self.assertEqual(job.pcm, pcm if model == FLASH else b"")
            resume.set()
            self.assertTrue(job.done.wait(3))
            self.assertFalse(job.error, job.error)
            self.assertEqual(job.info()["sampleRate"], rate)
            self.assertEqual(self.api.generate.call_args.args[:3], (model, "id-next", self.data["text"]))
            with job.audio() as f, wave.open(f, "rb") as wav:
                self.assertEqual(wav.getframerate(), rate)
                self.assertEqual(wav.readframes(wav.getnframes()), pcm * 2)

    def test_disabled_or_changed_account_prevents_queued_speech(self):
        for reason in ("changed", "disabled"):
            self.enable()
            job = tasks.Job(self.data, "preview")
            if reason == "changed":
                self.key.return_value = ("another-fixture", 8)
            else:
                self.account.configure("disable")
            self.assertTrue(self.queue.submit(job).done.wait(3))
            self.assertTrue(job.error)
            self.assertFalse(self.account.connected)
            self.api.generate.assert_not_called()

    def test_interrupted_request_does_not_publish_partial_audio(self):
        self.enable()
        started, interrupted = threading.Event(), threading.Event()

        def generate(model, voice, text, deliver, before_send):
            before_send()
            deliver(b"\x10\x00", 48000)
            started.set()
            interrupted.wait(3)
            raise InvalidInput("已停止")

        self.api.generate.side_effect = generate
        self.api.interrupt.side_effect = interrupted.set
        job = self.queue.submit(tasks.Job(self.data, "preview"))
        self.assertTrue(started.wait(3))
        self.queue.cancel(job.id)
        self.assertTrue(interrupted.is_set())
        self.assertTrue(job.done.wait(3))
        self.assertEqual(job.state, "stopped")
        self.assertFalse(job.pcm)
        self.assertIsNone(job.path)
