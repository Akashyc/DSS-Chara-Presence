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
from modules.voice.engines import music
from modules.voice.server.catalog import MODELS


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
