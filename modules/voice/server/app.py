import atexit
import base64
import hashlib
import json
import os
import queue
import sys
import threading
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import psutil
import pynvml as nv

from ..config import AUTO_RULE, MCP_NAME, MODULE, PORT, PROJECT, SETTINGS
from ..engines import drama, kitten, music, speech
from ..engines.speech import SAMPLE, synthesize
from . import agent_audio, prepare, voices
from .catalog import CATALOG, FOLDER, LIBRARY, MODELS
from .voices import InvalidInput, sample_path

ADDRESS = ("127.0.0.1", PORT)
HOST = "%s:%d" % ADDRESS
URL = "http://" + HOST
WEB = MODULE / "web"
SAMPLES = {f"/sample/{quote(voice)}/{model}": (voice, model)
           for voice in voices.NAMES for model in MODELS}
if voices.LEGACY_SAMPLE:
    for model in MODELS:
        SAMPLES["/sample/" + model] = (voices.LEGACY_SAMPLE, model)
    SAMPLES["/sample/" + quote(voices.LEGACY_SAMPLE)] = (voices.LEGACY_SAMPLE, "kitten")
FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/studio.css": ("studio.css", "text/css"), "/font.css": ("font.css", "text/css"),
         "/OFL.txt": ("OFL.txt", "text/plain")}
for script in ("app.js", "studio.js", "music.js", "library.js", "agent.js", "stream.js", "shared.js"):
    FILES["/" + script] = (script, "text/javascript")

busy = threading.Lock()
agent = agent_audio.AgentAudio(SETTINGS / "mcp-connections.json")
web_job = None
selection = SETTINGS / "active-model.txt"
active = None


def valid_id(value):
    return len(value) == 32 and all(ch in "0123456789abcdef" for ch in value)


def initialize():
    global active
    print("正在校验本机语音模型…", flush=True)
    prepare.start()
    try:
        saved = selection.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        saved = None
    if saved in MODELS and prepare.states[saved]["status"] == "ready":
        active = saved


def snapshot():
    return {"active": active, "models": prepare.states.copy(), "busy": busy.locked(), "agent": agent.info()}


def select(key):
    global active
    if key != active:
        temp = selection.with_suffix(".new")
        prepare.check_location(temp, SETTINGS)
        temp.write_text(key or "", encoding="ascii")
        temp.replace(selection)
        speech.release()
        active = key


def scan(key):
    global active
    prepare.scan(key)
    if key == active and prepare.states[key]["status"] != "ready":
        speech.release()
        active = None


def has_sample(key, voice):
    base = sample_path(key, voice)
    return (base.resolve() == base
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
        info["sample"] = bool(key in MODELS and voices.LEGACY_SAMPLE and has_sample(key, voices.LEGACY_SAMPLE))
    catalog["yue2"]["warning"] = music_warning()
    return {"catalog": catalog, "runtime": {"folder": str(FOLDER), "url": LIBRARY.url,
                                            "bundled": LIBRARY.path.is_file()},
            "state": snapshot(), "autoRule": AUTO_RULE, "mcpName": MCP_NAME,
            "mcp": {"command": sys.executable, "cwd": str(PROJECT), "args": [
                "-B", "-X", "utf8", str(MODULE / "mcp" / "agent_mcp.py")]}}


try:
    nv.nvmlInit()
    atexit.register(nv.nvmlShutdown)
    gpu = nv.nvmlDeviceGetHandleByIndex(0)
except (nv.NVMLError, OSError):
    gpu = None


def music_warning():
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        return "此运行库仅支持 Windows x64。"
    if gpu is None:
        return "未检测到 NVIDIA 显卡，请先检查驱动。"
    try:
        if nv.nvmlDeviceGetCudaComputeCapability(gpu)[0] < 8:
            return "当前显卡不支持 YuE2 所需的原生 BF16。"
        if nv.nvmlDeviceGetMemoryInfo(gpu).total < 7.5 * 2**30:
            return "当前显存低于建议的 8 GB，生成可能中断。"
    except nv.NVMLError:
        return "无法读取显卡规格，请先确认显卡与驱动兼容。"
    return ""


def resources():
    # Each HTTP request has its own thread. Sample both CPU counters over the same interval.
    processes = [psutil.Process()]
    process = music.worker or drama.worker
    pid = process.pid if process and process.poll() is None else kitten.pid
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


class StudioServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR can send the player and MCP to different studio processes.
    allow_reuse_address = sys.platform != "win32"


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
                         "media-src blob:; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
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

    def packet(self, item):
        self.wfile.write(json.dumps(item).encode() + b"\n")
        self.wfile.flush()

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
            self.packet(item)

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

    def stream_music(self, data):
        global web_job
        request_id = data.get("id")
        if not isinstance(request_id, str) or not 1 <= len(request_id) <= 64:
            raise InvalidInput("缺少本次生成编号。")
        request = music.validate(data)
        stop = threading.Event()
        web_job = request_id, stop

        def send(item):
            self.packet({"wav": base64.b64encode(item).decode("ascii")} if isinstance(item, bytes) else item)

        try:
            self.start_reply(200, "application/x-ndjson")
            try:
                send({"stage": "load"})
                speech.release()
                music.generate(request, stop, send)
            except InvalidInput as error:
                send({"error": str(error)})
            except speech.Cancelled:
                send({"error": "已停止生成歌曲。"})
            except ConnectionError:
                return
            except Exception as error:
                send({"error": f"音乐生成中断（{type(error).__name__}），请检查运行库和磁盘空间。"})
        except ConnectionError:
            pass
        finally:
            web_job = None

    def listen_agent(self):
        try:
            player = agent.connect()
        except InvalidInput as error:
            return self.reply(409, str(error))
        try:
            self.start_reply(200, "application/x-ndjson")
            self.packet({"ready": True})
            while True:
                try:
                    item = player.get(timeout=2)
                except queue.Empty:
                    item = {}  # Detect a closed tab even while the Agent is idle.
                if item is None:
                    return
                self.packet({"pcm": base64.b64encode(item).decode("ascii")} if isinstance(item, bytes) else item)
        except ConnectionError:
            pass
        finally:
            agent.disconnect(player)

    def skip_auto(self):
        return self.send_json({"success": True, "status": "skipped",
                               "message": "本轮只发文字，无需说明或再次调用语音工具。"})

    def identify_bridge(self):
        # Resolve only the other end of this loopback request, once per stdio connection.
        pid = None
        try:
            pid = next(c.pid for c in psutil.net_connections("tcp4")
                       if c.laddr == self.client_address and c.raddr == ADDRESS and c.pid)
            host = psutil.Process(pid).parent()
            if (host and sys.prefix != sys.base_prefix
                    and os.path.normcase(host.exe()) == os.path.normcase(sys.executable)):
                host = host.parent()  # Windows venv launcher
            if host:
                name = host.name().removesuffix(".exe")
                return {"codex": "Codex", "deepseek harness": "DeepSeek Harness"}.get(name.lower(), name), pid
        except (StopIteration, OSError, psutil.Error):
            pass
        return "未知宿主", pid

    def mcp_call(self, data, owner):
        action = data.get("action")
        scope, sessions = data.get("scope", ""), data.get("sessions")
        if (not isinstance(scope, str) or (scope and not valid_id(scope))
                or (sessions is not None and (type(sessions) is not int or sessions < 0))
                or (action == "release" and not scope)):
            return self.reply(400, "请检查 MCP 会话信息。")
        # The first tool call can arrive before the initial heartbeat.
        if action in ("heartbeat", "disconnect", "release", "status", "stop", "auto", "reply", "speak", "file"):
            allowed = agent.connection(owner, action != "disconnect", data.get("supportsAuto") is True,
                                       self.identify_bridge, sessions)
            if not allowed:
                if action == "auto":
                    return self.skip_auto()
                return self.reply(403, "此连接已停用。请在「Agent 连接」中恢复，已删除的连接需在宿主重连 MCP。")
        if action in ("heartbeat", "disconnect"):
            return self.send_json({"ok": True})
        if action in ("status", "stop", "release"):
            if action != "status":
                agent.cancel(owner, scope, release=action == "release")
            info = agent.info(owner, scope)
            return self.send_json({**info, "model": info["model"] or active, "busy": busy.locked()})
        if action == "message":
            return self.reply(409, "已改用本地 WAV 文件。请重新连接 DSS 语音 MCP。")
        if action not in ("auto", "reply", "speak", "file"):
            return self.reply(400, "不支持的语音操作。")
        if not busy.acquire(blocking=False):
            if action == "auto":
                return self.skip_auto()
            return self.reply(409, "本机正在合成、播放或切换模型，请稍后重试。")
        sent = False
        job = None
        try:
            job, request = agent.begin(owner, action, active, data.get("text"), data.get("scene"), scope)
            if job is None:
                return self.skip_auto()
            model = request["model"]
            if prepare.states.get(model, {}).get("status") in prepare.installing:
                raise InvalidInput("宿主所选模型正在安装，请稍后重试。")
            scan(model)
            if prepare.states[model]["status"] != "ready":
                raise InvalidInput("宿主所选模型不可用，请在「Agent 连接」重新选择或到模型库安装。")
            if job.stop.is_set():
                raise speech.Cancelled
            if job.player:
                job.player.put({"begin": job.id, "model": model, "voice": request["voice"], "host": job.host})
            # The request thread keeps the lock until the browser drains its last buffer.
            if job.mode == "speak":
                self.send_json({"success": True, "status": "accepted", "mode": job.mode,
                                "message": "本页播放器已接收语音回复，将边生成边播放。当前仅在本页播放，无需返回 WAV 文件。"})
                sent = True
            job.status = "generating"
            wav, _, _ = synthesize(request, job.player.put if job.player else None, job.stop,
                                   want_wav=job.mode != "speak")
            if job.stop.is_set():
                raise speech.Cancelled
            if job.player:
                job.player.put({"end": job.id})
            if not sent:
                self.reply(200, wav, "audio/wav")
                sent = True
            if job.player and not job.drained.wait(300):
                job.cancel(failed=True)
            if job.status != "failed":
                job.status = "stopped" if job.stop.is_set() else "finished"
        except speech.Cancelled:
            if job.status != "failed":
                job.status = "stopped"
            if not sent:
                self.reply(409, "本次语音已停止。")
        except Exception as error:
            if job:
                job.cancel(failed=True)
            if not sent:
                if isinstance(error, InvalidInput):
                    if action == "auto":
                        return self.skip_auto()
                    return self.reply(400, str(error))
                return self.reply(500, "生成失败，请在「Agent 连接」检查状态。")
        finally:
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
        if bridge and not valid_id(owner):
            return self.reply(403, "请从本机打开试听台。")
        if self.path not in ("/api/speech", "/api/music", "/api/select", "/api/download", "/api/rescan",
                             "/api/pause", "/api/cancel", "/api/delete", "/api/voices",
                             "/api/proxy", "/api/probe", "/api/stop", "/api/mcp", "/api/agent",
                             "/api/agent/listen", "/api/agent/connection"):
            return self.reply(404, "没有这个接口。")
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, "请求格式有误。")
        size = self.headers.get("Content-Length", "")
        limit = {"/api/voices": voices.MAX_ENCODED + 8192, "/api/music": 128 * 1024}.get(self.path, 4096)
        if not size.isascii() or not size.isdecimal() or len(size) > 8 or int(size) > limit:
            return self.reply(413, "请求过大，请检查录音大小或文本长度。")
        try:
            data = json.loads(self.rfile.read(int(size)))
            if not isinstance(data, dict):
                raise ValueError
        except (ValueError, RecursionError):
            return self.reply(400, "请求格式有误。")
        if bridge:
            return self.mcp_call(data, hashlib.sha256(owner.encode("ascii")).hexdigest())
        if self.path == "/api/stop":
            job = web_job
            if job and data.get("id") == job[0]:
                job[1].set()
            return self.send_json({"stopped": bool(job and job[1].is_set())})
        if self.path == "/api/agent/listen":
            return self.listen_agent()
        if self.path == "/api/agent/connection":
            try:
                agent.manage(data)
            except InvalidInput as error:
                return self.reply(400, str(error))
            except OSError:
                return self.reply(500, "连接设置保存失败，请检查 data/settings 的写入权限。")
            return self.send_json(snapshot())
        if self.path == "/api/agent":
            try:
                if data.get("stop") is True:
                    agent.cancel()
                elif "playback" in data:
                    agent.playback(data.get("id"), data["playback"])
                    return self.send_json({"ok": True})
                else:
                    model = data.get("model")
                    if model is not None and (not isinstance(model, str) or model not in MODELS or
                                              prepare.states.get(model, {}).get("status") != "ready"):
                        raise InvalidInput("请先在模型库安装这个模型。")
                    agent.settings(data)
            except InvalidInput as error:
                return self.reply(400, str(error))
            except OSError:
                return self.reply(500, "语音设置保存失败，请检查 data/settings 的写入权限。")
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
        if self.path != "/api/rescan" and (not isinstance(key, str) or key not in CATALOG):
            return self.reply(400, "请选择模型库中的模型。")
        if self.path in ("/api/select", "/api/speech") and key not in MODELS:
            return self.reply(400, "请在音乐室使用歌曲模型。")
        if self.path == "/api/music" and key != "yue2":
            return self.reply(400, "请选择 YuE2 生成歌曲。")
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
                    for model in CATALOG:
                        if prepare.states[model]["status"] not in prepare.installing:
                            scan(model)
            else:
                if self.path == "/api/speech" and key != active:
                    return self.reply(409, "当前模型已更改，请确认选择后再生成。")
                allowed = ("ready", "runtime") if self.path == "/api/delete" else ("ready",)
                if prepare.states[key]["status"] not in allowed:
                    return self.reply(409, "请先安装模型或重新扫描本地文件。")
                scan(key)
                if prepare.states[key]["status"] not in allowed:
                    return self.reply(409, "模型文件已更改，请重新扫描。")
                if self.path == "/api/select":
                    select(key)
                elif self.path == "/api/delete":
                    if data.get("active") != active:
                        return self.reply(409, "当前模型已更改，请重新确认删除。")
                    if key == active:
                        select(None)
                    elif key == "kitten":
                        kitten.release()
                    elif key == "drama3-w4a8":
                        drama.release()
                    prepare.remove(key)
                elif self.path == "/api/music":
                    return self.stream_music(data)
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


def main():
    os.chdir(PROJECT)
    try:
        server = StudioServer(ADDRESS, Studio)
    except OSError:
        if "--open" in sys.argv:
            try:
                with urllib.request.urlopen(URL + "/api/models", timeout=2) as response:
                    if json.loads(response.read(1024 * 1024)).get("mcp") == library()["mcp"]:
                        webbrowser.open(URL)
                        sys.exit(0)
            except (OSError, ValueError):
                pass
        print(f"端口 {ADDRESS[1]} 不可用。")
        sys.exit(1)
    with server:
        initialize()
        print(f"DSS 众生绘卷 · 语音  {URL}    Ctrl+C 退出", flush=True)
        if "--open" in sys.argv:
            webbrowser.open(URL)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            agent.cancel()
            prepare.stop()
            music.release()
            speech.release()


if __name__ == "__main__":
    main()
