import ctypes
import unittest
from unittest.mock import patch

import numpy as np

from modules.voice.engines import breeze, speech


class PerformanceTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.object(speech.voices, "reference", return_value=("ref.wav", "参考。", 5)))
        self.request = {"model": "breeze-q4", "text": "欢迎回来。", "voice": "test"}

    def test_instruction_and_neutral_default(self):
        dll = self.enterContext(patch.object(breeze, "library")).return_value
        dll.breeze_sample_rate.return_value = 24000
        self.enterContext(patch.object(breeze.sf, "read", return_value=(np.ones((10, 1), "f"), 24000)))
        received = []

        def generate(ctx, req, emit, user):
            value = ctypes.cast(req, ctypes.POINTER(breeze.Request)).contents
            received.append((value.text.decode(), value.instruction, value.cfg_scale, value.seed))
            return emit((ctypes.c_float * 1)(.2), 1, user)

        dll.breeze_generate.side_effect = generate
        for extra in ({}, {"performance": " 轻声 "}, {"performance": "  "}, {"performance": None}):
            speech.synthesize({**self.request, **extra}, want_wav=False)
        self.assertEqual(received, [("欢迎回来。", instruction, 1, 42)
                                    for instruction in (None, "轻声".encode(), None, None)])

    def test_one_line_only(self):
        speech.validate({**self.request, "performance": "轻" * 120})
        for invalid in [False, 1, [], {}, "慢" * 121, "轻声\n", "\r快", "先\t停", "a\x00b", "\u2028", "\ud800"]:
            with self.subTest(value=invalid), self.assertRaises(speech.InvalidInput):
                speech.validate({**self.request, "performance": invalid})
