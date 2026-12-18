import atexit
import base64
import json
import sys
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import psutil
import pynvml as nv

import agent_audio
import prepare
import speech
import voices
from catalog import FOLDER, LIBRARY, MODELS, ROOT
from speech import SAMPLE, release_kitten, sample_path, synthesize
from voices import InvalidInput

ADDRESS = ("127.0.0.1", 8726)
HOST = "%s:%d" % ADDRESS
URL = "http://" + HOST
WEB = Path(__file__).with_name("web")
SAMPLES = {f"/sample/{voice}/{model}": (voice, model)
           for voice in voices.NAMES for model in MODELS}
for model in MODELS:
    SAMPLES["/sample/" + model] = SAMPLES["/sample/estella/" + model]
SAMPLES["/sample/estella"] = SAMPLES["/sample/kitten"]
FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/stream.js": ("stream.js", "text/javascript"),
         "/studio.css": ("studio.css", "text/css"), "/studio.js": ("studio.js", "text/javascript"),
         "/font.css": ("font.css", "text/css"), "/OFL.txt": ("OFL.txt", "text/plain")}
busy = threading.Lock()
agent = agent_audio.AgentAudio()
web_job = None
selection = ROOT / "active-model.txt"
active = None


def initialize():
    global active
    print("正在校验本机语音模型…", flush=True)
    prepare.start()
    try:
        saved = selection.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        saved = "breeze-q8" if sample_path("breeze-q8").with_suffix(".wav").is_file() else None
    if prepare.states.get(saved, {}).get("status") == "ready":
        active = saved


def snapshot():
    return {"active": active, "models": prepare.states.copy(), "busy": busy.locked(), "agent": agent.info()}


def select(key):
    global active
    if key != active:
        temp = selection.with_suffix(".new")
        prepare.check_location(temp)
        temp.write_text(key or "", encoding="ascii")
        temp.replace(selection)
        release_kitten()
        active = key


def scan(key):
    global active
    prepare.scan(key)
    if key == active and prepare.states[key]["status"] != "ready":
        release_kitten()
        active = None


def has_sample(key, voice):
    base = sample_path(key, voice)
    return (not base.parent.is_symlink() and not base.parent.is_junction()
            and all(p.is_file() and not p.is_symlink() for p in (base.with_suffix(".json"), base.with_suffix(".wav"))))


def example():
    items = voices.available()
    for item in items:
        key = item["id"]
        item["samples"] = [model for model in MODELS if key in voices.NAMES and has_sample(model, key)]
    default = items[0] if items else {}
    return {"text": SAMPLE, "voice": default.get("name"), "seconds": default.get("seconds"),
            "models": MODELS, "voices": items}


def library():
    catalog = prepare.catalog_info()
    for key, info in catalog.items():
        info["sample"] = has_sample(key, "estella")
    return {"catalog": catalog, "runtime": {"folder": str(FOLDER), "url": LIBRARY.url},
            "state": snapshot(), "mcp": {"command": sys.executable, "args": [
                "-B", "-X", "utf8", str(WEB.parent.resolve() / "agent_mcp.py")]}}


try:
    nv.nvmlInit()
    atexit.register(nv.nvmlShutdown)
    gpu = nv.nvmlDeviceGetHandleByIndex(0)
except (nv.NVMLError, OSError):
    gpu = None


def resources():
    # Each HTTP request has its own thread. Sample both CPU counters over the same interval.
    processes = [psutil.Process()]
    pid = speech.kitten_pid
    if pid:
        try:
            processes.append(psutil.Process(pid))
        except psutil.Error:
            pass
    threads = psutil.cpu_count() or 1
    for process in processes:
        try:
            process.cpu_percent()
        except psutil.Error:
            pass
    cpu = psutil.cpu_percent(interval=.5)
    load = resident = 0
    for process in processes:
        try:
            load += process.cpu_percent()
            resident += process.memory_info().rss
        except psutil.Error:
            pass  # The selected model can change during this sample.
    share = round(load / threads, 1)
    ram = psutil.virtual_memory()
    result = {"cpu": cpu, "threads": threads, "ram": {"used": ram.total - ram.available, "total": ram.total},
              "service": {"cpu": share, "ram": resident}, "gpu": None}
    if gpu is not None:
        try:
            # v2 reports driver reservations separately, matching nvidia-smi's memory.used.
            vram = nv.nvmlDeviceGetMemoryInfo(gpu, version=nv.nvmlMemory_v2)
            result["gpu"] = {"name": nv.nvmlDeviceGetName(gpu),
                             "usage": nv.nvmlDeviceGetUtilizationRates(gpu).gpu,
                             "used": vram.used, "total": vram.total}
        except nv.NVMLError:
            pass
    return result


class Studio(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def start_reply(self, code, mime, length=None, **headers):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        if length is not None:
            self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; font-src 'self' data:; "
                         "media-src 'self' blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        for key, value in headers.items():
            self.send_header(key, str(value))
        self.end_headers()

    def reply(self, code, data, mime="text/plain; charset=utf-8", **headers):
        if isinstance(data, str):
            data = data.encode()
        self.start_reply(code, mime, len(data), **headers)
        try:
            self.wfile.write(data)
        except ConnectionError:
            pass  # The page was closed while monitoring or generating.

    def send_json(self, data):
        self.reply(200, json.dumps(data, ensure_ascii=False), "application/json")

    def audio(self, wav, load_time, elapsed):
        self.reply(200, wav, "audio/wav", **{"X-Load": load_time, "X-Synthesis": elapsed})

    def stream_speech(self, data):
        global web_job
        request_id = data.get("id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 64:
            raise InvalidInput("缺少本次试听编号。")
        stop = threading.Event()
        web_job = request_id, stop
        started = False

        def send(item):
            nonlocal started
            if not started:
                # HTTP/1.0 closes the stream after the final record. No guessed WAV length.
                self.start_reply(200, "application/x-ndjson")
                started = True
            self.wfile.write(json.dumps(item).encode() + b"\n")
            self.wfile.flush()

        def emit(pcm):
            send({"pcm": base64.b64encode(pcm).decode("ascii")})

        try:
            wav, load, elapsed = synthesize(data, emit, stop)
            send({"header": base64.b64encode(wav[:44]).decode("ascii"), "load": load, "elapsed": elapsed})
        except (ConnectionError, speech.Cancelled):
            if not started:
                self.reply(409, "试听已停止。")
        except Exception:
            if not started:
                raise
            try:
                send({"error": "语音流中断，请重新生成。"})
            except ConnectionError:
                pass
        finally:
            web_job = None

    def mcp_call(self, data, owner):
        action = data.get("action")
        if action in ("status", "stop"):
            if action == "stop":
                agent.cancel(owner)
            return self.send_json({**agent.info(owner), "model": active, "busy": busy.locked()})
        if action not in ("speak", "message"):
            return self.reply(400, "不支持的语音操作。")
        if not busy.acquire(blocking=False):
            return self.reply(409, "本机正在合成、播放或切换模型，请稍后重试。")
        handed_off = False
        job = None
        try:
            if not active:
                return self.reply(409, "请先在试听室选择一个已安装的模型。")
            scan(active)
            if not active:
                return self.reply(409, "模型文件已更改，请重新选择。")
            job, request = agent.begin(owner, action, active, data.get("text"))
            if action == "speak":
                player = threading.Thread(target=agent_audio.speak, args=(job, request, busy), daemon=True)
                player.start()
                handed_off = True
                return self.send_json({"status": "accepted", "mode": "speak"})
            job.status = "generating"
            wav, _, _ = synthesize(request, stop=job.stop)
            path = agent.publish(job, wav)
            self.reply(200, wav, "audio/wav", **{"X-DSS-Message": path})
        except InvalidInput as error:
            if job:
                job.status = "failed"
            self.reply(400, str(error))
        except speech.Cancelled:
            job.status = "stopped"
            self.reply(409, "本次语音已停止。")
        except Exception:
            if job:
                job.status = "failed"
            self.reply(500, "生成失败，请检查试听室。")
        finally:
            if not handed_off:
                busy.release()

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.reply(403, "请从本机打开试听台。")
        if self.path in FILES:
            name, mime = FILES[self.path]
            return self.reply(200, (WEB / name).read_bytes(), mime)
        if self.path == "/api/resources":
            return self.send_json({**resources(), "state": snapshot()})
        if self.path == "/api/models":
            return self.send_json(library())
        if self.path == "/api/example":
            return self.send_json(example())
        if self.path == "/api/proxy":
            try:
                address = prepare.saved_proxy()
            except (OSError, ValueError):
                return self.reply(422, "下载配置读取失败，请重新保存。")
            detected = bool(urllib.request.getproxies().get("https") and not urllib.request.proxy_bypass("huggingface.co"))
            return self.send_json({"address": address, "detected": detected})
        if self.path.startswith("/message/"):
            with agent.lock:
                wav = agent.messages.get(self.path.removesuffix("voice.wav"))
            if not wav:
                return self.reply(404, "本机语音已过期或授权已关闭。")
            if self.path.endswith("/"):
                return self.reply(200, (WEB / "message.html").read_bytes(), "text/html; charset=utf-8",
                                  **{"Referrer-Policy": "no-referrer"})
            return self.reply(200, wav, "audio/wav")
        if self.path in SAMPLES:
            try:
                voice, key = SAMPLES[self.path]
                voices.reference(voice)
                if not has_sample(key, voice):
                    raise FileNotFoundError
                base = sample_path(key, voice)
                times = json.loads(base.with_suffix(".json").read_text())
                audio = base.with_suffix(".wav").read_bytes()
            except (OSError, ValueError):
                return self.reply(404, "没有可用的本机示例。")
            return self.audio(audio, *times)
        self.reply(404, "没有这个资源。")

    def do_POST(self):
        origin = self.headers.get("Origin")
        owner = self.headers.get("X-DSS-Bridge", "")
        bridge = self.path == "/api/mcp"
        if self.headers.get("Host") != HOST or origin != (None if bridge else URL):
            return self.reply(403, "请从本机打开试听台。")
        # A bridge ID scopes cancellation to one stdio client, not to a host conversation.
        if bridge and (len(owner) != 32 or any(ch not in "0123456789abcdef" for ch in owner)):
            return self.reply(403, "请从本机打开试听台。")
        if self.path not in ("/api/speech", "/api/select", "/api/download", "/api/rescan",
                             "/api/pause", "/api/cancel", "/api/delete", "/api/voices",
                             "/api/proxy", "/api/probe", "/api/stop", "/api/mcp", "/api/agent"):
            return self.reply(404, "没有这个接口。")
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, "请求格式有误。")
        size = self.headers.get("Content-Length", "")
        limit = voices.MAX_ENCODED + 8192 if self.path == "/api/voices" else 4096
        if not size.isascii() or not size.isdecimal() or len(size) > 8 or int(size) > limit:
            return self.reply(413, "请求过大，请检查录音大小或文本长度。")
        try:
            data = json.loads(self.rfile.read(int(size)))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.reply(400, "请求格式有误。")
        if bridge:
            return self.mcp_call(data, owner)
        if self.path == "/api/stop":
            job = web_job
            if job and data.get("id") == job[0]:
                job[1].set()
            return self.send_json({"stopped": bool(job and job[1].is_set())})
        if self.path == "/api/agent":
            try:
                if data.get("stop") is True:
                    agent.cancel()
                else:
                    agent.settings(data.get("voice"))
            except InvalidInput as error:
                return self.reply(400, str(error))
            return self.send_json(snapshot())
        if self.path == "/api/voices":
            try:
                return self.send_json(voices.create(data))
            except InvalidInput as error:
                return self.reply(400, str(error))
            except OSError:
                return self.reply(500, "音色保存失败，请检查文件夹名称和写入权限。")
        if self.path in ("/api/proxy", "/api/probe"):
            try:
                if self.path == "/api/probe":
                    return self.send_json(prepare.probe_proxy(data.get("address")))
                prepare.save_proxy(data.get("address"))
                return self.send_json({"saved": True})
            except prepare.InstallError as error:
                return self.reply(400, str(error))
            except OSError:
                return self.reply(500, "下载配置无法保存，请检查项目目录权限。")
        key = data.get("model")
        if self.path != "/api/rescan" and (not isinstance(key, str) or key not in MODELS):
            return self.reply(400, "请选择模型库中的模型。")
        if self.path in ("/api/delete", "/api/cancel") and data.get("confirm") is not True:
            return self.reply(400, "请先确认要清理的文件。")
        if self.path in ("/api/download", "/api/pause", "/api/cancel"):
            try:
                prepare.transfer(key, self.path.removeprefix("/api/"))
            except prepare.InstallError as error:
                return self.reply(409, str(error))
            except OSError:
                prepare.scan(key)
                return self.reply(500, "未能清理下载文件，请检查目录权限。")
            return self.send_json(snapshot())
        if not busy.acquire(blocking=False):
            return self.reply(409, "当前正在合成或切换模型，请稍后重试。")
        try:
            if self.path == "/api/rescan":
                with prepare.downloads:
                    for model in MODELS:
                        if prepare.states[model]["status"] not in prepare.installing:
                            scan(model)
            else:
                if self.path == "/api/speech" and key != active:
                    return self.reply(409, "当前模型已更改，请确认选择后再生成。")
                if prepare.states[key]["status"] != "ready":
                    return self.reply(409, "请先安装模型或重新扫描本地文件。")
                scan(key)
                if prepare.states[key]["status"] != "ready":
                    return self.reply(409, "模型文件已更改，请重新扫描。")
                if self.path == "/api/select":
                    select(key)
                elif self.path == "/api/delete":
                    if data.get("active") != active:
                        return self.reply(409, "当前模型已更改，请重新确认删除。")
                    if key == active:
                        select(None)
                    prepare.remove(key)
                elif data.get("stream") is True:
                    return self.stream_speech(data)
                else:
                    result = synthesize(data)
        except InvalidInput as error:
            return self.reply(400, str(error))
        except (OSError, prepare.InstallError) as error:
            return self.reply(500, f"无法访问项目内的模型文件（{type(error).__name__}），请检查文件和权限。")
        except Exception as error:
            print("合成失败", type(error).__name__, flush=True)
            return self.reply(500, f"模型未能生成音频（{type(error).__name__}）。可缩短台词或检查本地模型。")
        finally:
            busy.release()
        if self.path == "/api/speech":
            self.audio(*result)
        else:
            self.send_json(snapshot())


if __name__ == "__main__":
    try:
        server = ThreadingHTTPServer(ADDRESS, Studio)
    except OSError:
        if "--open" in sys.argv:
            try:
                with urllib.request.urlopen(URL + "/api/example", timeout=2) as response:
                    if json.loads(response.read(1024 * 1024)).get("models") == MODELS:
                        webbrowser.open(URL)
                        sys.exit(0)
            except (OSError, ValueError):
                pass
        print(f"端口 {ADDRESS[1]} 不可用。")
        sys.exit(1)
    with server:
        initialize()
        print(f"DSS 语音试听室  {URL}    Ctrl+C 退出", flush=True)
        if "--open" in sys.argv:
            webbrowser.open(URL)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            agent.cancel()
            prepare.stop()
            release_kitten()
