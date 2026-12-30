"""Run the MOSS client against in-memory HTTP responses, never a live account."""
import http.client
import io
import json
import socket
import struct
import unittest
import wave
from unittest.mock import Mock, patch

from modules.voice.engines import breeze_blue, moss_online
from modules.voice.server.voices import InvalidInput

FLASH = "moss-tts-2.0-flash-preview"
PRO = "moss-tts-1.0-pro"


class MossApiTests(unittest.TestCase):
    def setUp(self):
        https = self.enterContext(patch.object(http.client, "HTTPSConnection"))
        self.conn = https.return_value
        self.client = moss_online.Client("fixture-only")
        self.before = Mock()
        self.received = []

    def reply(self, body, content_type="application/json", status=200, **headers):
        if isinstance(body, list):
            headers["Transfer-Encoding"] = "chunked"
            body = b"".join(b"%x\r\n%s\r\n" % (len(part), part) for part in body) + b"0\r\n\r\n"
        else:
            if isinstance(body, dict):
                body = json.dumps(body).encode()
            headers.setdefault("Content-Length", len(body))
        head = f"HTTP/1.1 {status} Fixture\r\nContent-Type: {content_type}\r\n"
        head += "".join(f"{key}: {value}\r\n" for key, value in headers.items())
        self.conn.sock.makefile.return_value = io.BytesIO(head.encode() + b"\r\n" + body)
        response = http.client.HTTPResponse(self.conn.sock)
        response.begin()
        self.conn.getresponse.return_value = response
        return response

    def generate(self, model=FLASH, deliver=None):
        self.client.generate(model, "voice_1", "今天晴。", deliver or self.receive, self.before)

    def receive(self, pcm, rate):
        self.received.append((pcm, rate))

    def test_authorized_models_and_separate_voice_pages(self):
        self.reply({"data": [{"id": FLASH}, {"id": PRO}, {"id": "other"}]})
        self.assertEqual(self.client.models(), {FLASH, PRO})
        self.conn.request.assert_called_once_with("GET", "/v1/models", None, {"Authorization": "Bearer fixture-only"})
        row = {"id": "voice_1", "name": "测试", "language": "zh-CN", "preview_audio_url": "private URL"}
        self.reply({"data": [row], "has_more": True, "next_cursor": "demo+/page=2"})
        voices, cursor = self.client.voice_page()
        self.assertEqual(voices, {"voice_1": {"name": "测试", "language": "zh-CN", "type": "public"}})
        self.assertEqual(self.conn.request.call_args.args[1], "/v1/audio/voices/public?limit=50")
        self.reply({"data": [], "has_more": False, "next_cursor": "unused"})
        self.assertEqual(self.client.voice_page("public", cursor), ({}, None))
        self.assertEqual(self.conn.request.call_args.args[1],
                         "/v1/audio/voices/public?limit=50&after=demo%2B%2Fpage%3D2")
        self.reply({"data": [{"id": "mine", "name": "我的", "status": "ACTIVE"}], "has_more": False})
        self.assertEqual(self.client.voice_page("private"),
                         ({"mine": {"name": "我的", "language": "", "type": "private"}}, None))
        self.assertEqual(self.conn.request.call_args.args[1], "/v1/audio/voices/private?limit=50")

    def test_filtered_cursor_is_encoded_once_and_invalid_parameters_stay_local(self):
        self.reply({"data": [], "has_more": False})
        self.client.voice_page("public", "a+b", " 风 & ")
        self.assertEqual(self.conn.request.call_args.args[1],
                         "/v1/audio/voices/public?limit=50&after=a%2Bb&keyword=%E9%A3%8E+%26")
        for args in (("other",), ("public", 1), ("private", "x" * 4097), ("public", None, "\x00")):
            with self.assertRaises(InvalidInput):
                self.client.voice_page(*args)
        self.conn.request.assert_called_once()

    def test_incomplete_and_looping_pages_rejected(self):
        for page in ({"data": []}, {"data": [], "has_more": True},
                     {"data": [], "has_more": True, "next_cursor": "previous"}, {"data": [None], "has_more": False}):
            with self.subTest(page=page), self.assertRaises(InvalidInput):
                self.reply(page)
                self.client.voice_page("public", "previous")

    def test_stream_preserves_rate_and_stereo_frame_boundaries(self):
        pcm = struct.pack("<8h", 32767, 32767, -32768, -32768, 3000, -2000, 64, 128)
        for model in (FLASH, "moss-tts-2.0-pro-preview", "moss-tts-1.5-flash"):
            with self.subTest(model=model):
                self.reply([pcm[:3], pcm[3:11], pcm[11:]], "audio/pcm",
                           **{"X-Sample-Rate": 24000, "X-Channels": 2, "X-Bit-Depth": 16})
                self.received.clear()
                self.generate(model)
                self.assertEqual(self.received, [(struct.pack("<2h", 32767, -32768), 24000),
                                                 (struct.pack("<2h", 500, 96), 24000)])
                method, path, payload, headers = self.conn.request.call_args.args
                self.assertEqual((method, path, headers["Accept"]), ("POST", "/v1/audio/speech", "audio/pcm"))
                self.assertEqual(json.loads(payload), {"model": model, "voice_id": "voice_1", "input": "今天晴。",
                                 "stream": True, "stream_format": "audio", "response_format": "pcm"})
        self.assertEqual(self.before.call_count, 3)
        self.assertEqual(self.conn.request.call_count, 3)

    def test_pcm_default_and_explicit_48khz(self):
        for params in ({}, {"X-Sample-Rate": 48000, "X-Bit-Depth": 16, "X-Channels": 1}):
            self.reply([b"\x20", b"\x10\x02", b"\x01"], "audio/x-pcm", **params)
            self.generate()
        self.assertEqual(self.received, [(b"\x20\x10", 48000), (b"\x02\x01", 48000)] * 2)

    def test_legacy_model_uses_direct_wav_header(self):
        raw = io.BytesIO()
        with wave.open(raw, "wb") as wav:
            wav.setparams((1, 2, 44100, 0, "NONE", ""))
            wav.writeframes(b"\x01\x02\x03\x04")
        self.reply(raw.getvalue(), "audio/wav")
        self.generate(PRO)
        self.assertEqual(self.received, [(b"\x01\x02\x03\x04", 44100)])
        self.assertEqual(json.loads(self.conn.request.call_args.args[2]), {
            "model": PRO, "voice_id": "voice_1", "input": "今天晴。", "response_format": "wav"})
        self.reply(raw.getvalue()[:-2], "audio/wav")
        with self.assertRaises(InvalidInput):
            self.generate(PRO)
        self.assertEqual(len(self.received), 1)

    def test_malformed_and_oversized_data(self):
        for body, params in [(b"", {}), (b"\0", {}), (b"\0\0", {"Content-Length": 4}),
                             (b"\0\0", {"X-Sample-Rate": "invalid"}), (b"\0\0", {"X-Channels": 3}),
                             (b"\0\0", {"X-Bit-Depth": 24}), (b"\0\0", {"X-Sample-Rate": 0})]:
            with self.subTest(params=params), self.assertRaises(InvalidInput):
                self.reply(body, "audio/pcm", **params)
                self.generate()
        self.reply({"message": "unexpected"})
        with self.assertRaises(InvalidInput):
            self.generate()
        self.reply([b"\x00\x01", b"\x00\x02"], "audio/pcm")
        with patch.object(moss_online, "MAX_AUDIO", 3), self.assertRaises(InvalidInput):
            self.generate()
        self.reply({"data": []})
        with patch.object(moss_online, "MAX_JSON", 3), self.assertRaises(InvalidInput):
            self.client.models()

    def test_cancel_before_post(self):
        self.before.side_effect = self.client.interrupt
        with self.assertRaises(InvalidInput):
            self.generate()
        self.conn.request.assert_not_called()
        self.conn.sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)

    def test_cancel_midstream(self):
        def stop(pcm, rate):
            self.receive(pcm, rate)
            self.client.interrupt()

        self.reply([b"\x00\x01", b"\x00\x02"], "audio/pcm")
        with self.assertRaises(InvalidInput):
            self.generate(deliver=stop)
        self.assertEqual(self.received, [(b"\x00\x01", 48000)])
        self.conn.sock.shutdown.assert_called_once_with(socket.SHUT_RDWR)
        self.conn.close.assert_called_once()

    @patch.object(moss_online.time, "sleep")
    def test_gateway_retry_is_bounded_and_repeats_only_the_same_list_page(self, sleep):
        self.conn.getresponse.side_effect = [
            self.reply({}, status=502), self.reply({"data": [{"id": FLASH}]}),
            self.reply({}, status=503), self.reply({}, status=504),
        ]
        self.assertEqual(self.client.models(), {FLASH})
        with self.assertRaisesRegex(InvalidInput, "音色列表.*504"):
            self.client.voice_page("private", "next")
        self.assertEqual([c.args[:2] for c in self.conn.request.call_args_list],
                         [("GET", "/v1/models")] * 2 + [("GET", "/v1/audio/voices/private?limit=50&after=next")] * 2)
        self.assertEqual(sleep.call_count, 2)

    def test_list_does_not_retry_auth_rate_limits_or_explicit_retry_after(self):
        for status in (401, 403, 429, 503):
            self.conn.request.reset_mock()
            headers = {"Retry-After": "30"} if status == 503 else {}
            self.reply({}, status=status, **headers)
            with self.subTest(status=status), self.assertRaises(InvalidInput):
                self.client.models()
            self.conn.request.assert_called_once()

    def test_errors_do_not_echo_data_or_retry(self):
        for status in (302, 400, 401, 402, 403, 404, 429, 500, 502, 503, 504):
            self.reply({"error": "private response"}, status=status)
            self.conn.request.reset_mock()
            kind = breeze_blue.CredentialError if status in (401, 403) else InvalidInput
            with self.subTest(status=status), self.assertRaises(kind) as error:
                self.generate()
            self.assertNotIn("private response", str(error.exception))
            self.conn.request.assert_called_once()
        self.conn.request.reset_mock()
        self.conn.getresponse.side_effect = TimeoutError("fixture-only")
        with self.assertRaises(InvalidInput) as error:
            self.generate()
        self.assertNotIn("fixture-only", str(error.exception))
        self.conn.request.assert_called_once()
