import json
import sys
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from speech import DEFAULTS, ROOT, SAMPLE, InvalidInput, synthesize

ADDRESS = ("127.0.0.1", 8726)
HOST = "%s:%d" % ADDRESS
URL = "http://" + HOST
WEB = Path(__file__).with_name("web")
EXAMPLE = {"text": SAMPLE, "voices": DEFAULTS}
FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/studio.css": ("studio.css", "text/css"), "/studio.js": ("studio.js", "text/javascript"),
         "/font.css": ("font.css", "text/css"), "/OFL.txt": ("OFL.txt", "text/plain")}
busy = threading.Lock()


class Studio(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, code, data, mime="text/plain; charset=utf-8", **headers):
        if isinstance(data, str):
            data = data.encode()
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; font-src 'self' data:; "
                         "media-src blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        for key, value in headers.items():
            self.send_header(key, str(value))
        self.end_headers()
        self.wfile.write(data)

    def audio(self, wav, load_time, elapsed):
        self.reply(200, wav, "audio/wav", **{"X-Load": load_time, "X-Synthesis": elapsed})

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.reply(403, "请从本机打开试听台。")
        if self.path in FILES:
            name, mime = FILES[self.path]
            return self.reply(200, (WEB / name).read_bytes(), mime)
        if self.path == "/api/example":
            return self.reply(200, json.dumps(EXAMPLE), "application/json")
        for key in DEFAULTS:
            if self.path == "/sample/" + key:
                base = ROOT / key
                if base.with_suffix(".json").is_file() and base.with_suffix(".wav").is_file():
                    times = json.loads(base.with_suffix(".json").read_text())
                    return self.audio(base.with_suffix(".wav").read_bytes(), *times)
        self.reply(404, "没有这个资源。")

    def do_POST(self):
        if self.headers.get("Host") != HOST or self.headers.get("Origin") != URL:
            return self.reply(403, "请从本机打开试听台。")
        if self.path != "/api/speech":
            return self.reply(404, "没有这个接口。")
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, "请求格式有误。")
        size = self.headers.get("Content-Length", "")
        if not size.isascii() or not size.isdecimal() or len(size) > 8 or int(size) > 23 * 1024 * 1024:
            return self.reply(413, "参考录音不能超过 16 MB。")
        try:
            data = json.loads(self.rfile.read(int(size)))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.reply(400, "请求格式有误。")
        if not busy.acquire(blocking=False):
            return self.reply(409, "上一段仍在合成，请稍后重试。")
        try:
            result = synthesize(data)
        except InvalidInput as error:
            return self.reply(400, str(error))
        except Exception as error:
            print("合成失败", type(error).__name__, flush=True)
            return self.reply(500, f"模型未能生成音频（{type(error).__name__}）。可缩短台词或检查本地模型。")
        finally:
            busy.release()
        self.audio(*result)


if __name__ == "__main__":
    try:
        server = ThreadingHTTPServer(ADDRESS, Studio)
    except OSError:
        if "--open" in sys.argv:
            try:
                with urllib.request.urlopen(URL + "/api/example", timeout=2) as response:
                    if json.loads(response.read(2048)) == EXAMPLE:
                        webbrowser.open(URL)
                        sys.exit(0)
            except (OSError, ValueError):
                pass
        print(f"端口 {ADDRESS[1]} 不可用。")
        sys.exit(1)
    with server:
        print(f"DSS 语音试听室  {URL}    Ctrl+C 退出", flush=True)
        if "--open" in sys.argv:
            webbrowser.open(URL)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
