"""Exercise the 44.1 kHz worker boundary without model weights or personal recordings."""
import io
import json
import tempfile
import unittest
import wave
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np

from modules.voice import config
from modules.voice.engines import drama, speech


class DramaTest(unittest.TestCase):
    @patch.object(speech.voices, "reference", return_value=(Path("voice.wav"), "参考。", 5))
    @patch.object(drama.subprocess, "Popen")
    def render(self, want_wav, popen, _reference):
        stream = io.StringIO()
        child = popen.return_value
        self.addCleanup(drama.release)
        chunks = []
        with tempfile.TemporaryDirectory() as folder, patch.object(config, "CACHE", Path(folder)):
            with redirect_stdout(stream):
                print("DSS:ready")
                for name in ("take.part-0001", "take.part-0002", "take"):
                    audio = Mock()
                    audio.detach().cpu().float().numpy.return_value = np.full((1, 4410), .1)
                    drama.stream_part(audio, Path(folder) / (name + ".wav"))
                print("DSS:done")
            child.stdout = io.BytesIO(stream.getvalue().encode())
            wav, _, _ = speech.synthesize({"model": "drama3-w4a8", "text": "[sighs] 早。"},
                                          chunks.append, want_wav=want_wav)
            self.assertEqual(json.loads(child.stdin.write.call_args.args[0])[:3],
                             ["[sighs] 早。", "voice.wav", "参考。"])
            self.assertFalse(list(Path(folder).iterdir()))
        self.assertEqual(len(chunks), 2)
        return wav, chunks

    def test_raw_engine_stream_without_wav(self):
        with patch.object(wave, "open", side_effect=AssertionError("unexpected WAV")):
            wav, chunks = self.render(False)
        self.assertIsNone(wav)
        self.assertEqual(len(b"".join(chunks)), 9600)

    def test_stream_matches_complete_wav(self):
        wav, chunks = self.render(True)
        with wave.open(io.BytesIO(wav)) as audio:
            self.assertEqual((audio.getframerate(), audio.getnframes()), (24000, 4800))
            self.assertEqual(audio.readframes(4800), b"".join(chunks))
