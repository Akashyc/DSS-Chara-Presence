"""Check streaming and process ownership without loading a GPU or a private voice."""
import base64
import io
import json
from pathlib import Path
import queue
import threading
import unittest
from unittest.mock import Mock, patch
import wave

import numpy as np

from modules.voice.engines import moss, speech
from modules.voice.server import prepare


class MossTest(unittest.TestCase):
    def test_library_keeps_experimental_variants_in_their_family(self):
        catalog = prepare.catalog_info()
        local = [k for k, m in catalog.items() if not m["online"] and not m["music"]]
        self.assertEqual(local[0], "kitten")
        versions = [catalog[k] for k in local if catalog[k]["family"] == "MOSS-TTS"]
        self.assertEqual(len(versions), 7)
        self.assertEqual(len({m["name"] for m in versions}), 7)
        self.assertEqual(len({m["files"][0]["name"] for m in versions}), 7)
        self.assertEqual(catalog["moss-q4km"]["family"], "MOSS-TTS")
        self.assertTrue(catalog["moss-q4km"]["experimental"])
        self.assertEqual(catalog["breeze-q4"]["family"], catalog["breeze-q4-dd2"]["family"])
        self.assertNotEqual(catalog["breeze-q4"]["family"], catalog["breeze-tts-2"]["family"])
        self.assertEqual(catalog["ming-q8"]["family"], catalog["ming-bf16"]["family"])

    @patch.object(moss.subprocess, "Popen")
    def test_version_routes_to_its_own_gguf(self, spawn):
        from modules.voice.server.catalog import MOSS_VARIANTS
        with patch.object(moss.threading, "Thread"):
            for key, variant in MOSS_VARIANTS.items():
                with self.subTest(key=key):
                    moss._start(key)
                    args = spawn.call_args_list[-2].args[0]
                    self.assertIn(variant.files[0].path, args)
                    self.assertEqual(any(str(a).endswith("moss_backbone.py") for a in args),
                                     key.startswith("moss-split-"))
                    moss.release()

    @patch.object(prepare, "present", return_value=True)
    @patch.object(prepare, "moss_ready", return_value=False)
    def test_model_requires_native_worker_and_codec(self, native, present):
        key = "moss-q4km"
        with self.assertRaisesRegex(prepare.InstallError, "CUDA"):
            prepare.file_state(key)
        native.return_value = True
        with patch.object(prepare, "needs_kitten_runtime", return_value=True):
            self.assertTrue(prepare.file_state(key)["runtimeOnly"])
            self.assertTrue(prepare.needs_packages(key))
        with patch.object(prepare, "needs_kitten_runtime", return_value=False):
            self.assertEqual(prepare.file_state(key)["status"], "ready")

    def test_frames_and_tail(self):
        frame = b"FRAME" + b" 7" * 32 + b"\n"
        lines = iter([frame] * 6 + [b"AUDIO_READY\n", frame, b"AUDIO_READY\n"])
        self.assertEqual([len(block) for block in moss._chunks(lines)], [4, 2])
        self.assertEqual(list(moss._chunks(lines)), [[[7] * 32]])
        with self.assertRaises(EOFError):
            list(moss._chunks([frame]))
        with self.assertRaises(ValueError):
            list(moss._chunks([frame.replace(b"7", b"1024", 1)]))

    def test_modified_code_rejected_before_import(self):
        with patch.object(Path, "read_bytes", return_value=b"raise AssertionError"):
            with self.assertRaisesRegex(ValueError, "checksum"):
                moss._load(Path("."), {"configuration_moss_audio_tokenizer.py": "0" * 64})

    @patch.object(speech.voices, "reference")
    @patch.object(moss, "_start")
    def test_reuse_then_cancel(self, start, reference):
        native, cpu = Mock(), Mock()
        native.poll.return_value = cpu.poll.return_value = None
        self.addCleanup(moss.release)

        def launch(key):
            self.assertEqual(key, "moss-q4km")
            moss.worker, moss.codec, moss.events = native, cpu, queue.Queue()
            moss.events.put(b"READY")

        def send(data):
            if data.startswith(b"["):
                moss.events.put(b"PROMPT " + base64.b64encode(b"prompt"))
                moss.events.put(b"AUDIO_READY")
            else:
                self.assertEqual(data, b"AUDIO_READY\n")
                samples = np.full(7680, .2, dtype="<f4")
                moss.events.put(b"PART " + base64.b64encode(samples))
                moss.events.put(b"DONE")

        start.side_effect = launch
        cpu.stdin.write.side_effect = send
        reference.side_effect = [(Path(f"{name}.wav"), "参考。", 6) for name in ("a", "b")]
        request = {"model": "moss-q4km", "text": "今天好呀。"}
        chunks = []
        wav, _, _ = speech.synthesize(request, chunks.append)
        with wave.open(io.BytesIO(wav)) as audio:
            self.assertEqual((audio.getframerate(), audio.getnframes()), (24000, 7680))
            self.assertEqual(audio.readframes(7680), chunks[0])
        stop = threading.Event()
        with self.assertRaises(speech.Cancelled):
            speech.synthesize(request, lambda part: stop.set(), stop)
        self.assertEqual([json.loads(c.args[0])[1] for c in cpu.stdin.write.call_args_list[::2]],
                         ["a.wav", "b.wav"])
        start.assert_called_once_with("moss-q4km")
        for process in (native, cpu):
            process.terminate.assert_called_once()
            process.wait.assert_called_once()
