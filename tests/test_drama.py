"""Exercise the 44.1 kHz worker boundary without model weights or personal recordings."""
import io
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

import numpy as np
import soundfile as sf

from modules.voice import config
from modules.voice.engines import drama, speech


class DramaTest(unittest.TestCase):
    @patch.object(speech.voices, "reference", return_value=(Path("voice.wav"), "参考。", 5))
    @patch.object(drama.subprocess, "Popen")
    def test_stream_matches_complete_wav(self, popen, _reference):
        def write_segments(line):
            text, path, transcript, folder = json.loads(line)
            self.assertEqual((text, path, transcript), ("[sighs] 早。", "voice.wav", "参考。"))
            for number in (1, 2):
                sf.write(Path(folder) / f"take.part-{number:04d}.wav", np.full(4410, .1 * number), 44100)

        child = popen.return_value
        child.stdin.write.side_effect = write_segments
        child.stdout = io.BytesIO(b"DSS:ready\nDSS:part\nDSS:part\nDSS:done\n")
        self.addCleanup(drama.release)
        chunks = []
        with tempfile.TemporaryDirectory() as folder, patch.object(config, "CACHE", Path(folder)):
            wav, _, _ = speech.synthesize({"model": "drama3-w4a8", "text": "[sighs] 早。"}, chunks.append)
            self.assertFalse(list(Path(folder).iterdir()))
        self.assertEqual(len(chunks), 2)
        with wave.open(io.BytesIO(wav)) as audio:
            self.assertEqual((audio.getframerate(), audio.getnframes()), (24000, 4800))
            self.assertEqual(audio.readframes(4800), b"".join(chunks))
