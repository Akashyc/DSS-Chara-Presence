import hashlib
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.request
import wave
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import quote

import psutil

from ..config import AUTO_RULE, MCP_NAME, MODULE, PERFORMANCE_NOTICE, PORT, PROJECT, SETTINGS, bridge_host
from ..engines import drama, kitten, moss, music, speech
from ..engines.speech import SAMPLE
from . import agent_audio, moss_cloud, online, prepare, projects, resources, session, tracks, voices
from .tasks import FILE_WAIT, Job, TaskQueue
from .catalog import BREEZE_ONLINE, CATALOG, FOLDER, LIBRARY, MODELS, MOSS_ONLINE, ONLINE
from .voices import InvalidInput, sample_path

ADDRESS = ("127.0.0.1", PORT)
HOST = "%s:%d" % ADDRESS
URL = "http://" + HOST
WEB = MODULE / "web"
LOCAL_MODELS = tuple(model for model in MODELS if model not in ONLINE)
SAMPLES = {f"/sample/{quote(voice)}/{model}": (voice, model)
           for voice in voices.NAMES for model in LOCAL_MODELS}
if voices.LEGACY_SAMPLE:
    for model in LOCAL_MODELS:
        SAMPLES["/sample/" + model] = (voices.LEGACY_SAMPLE, model)
    SAMPLES["/sample/" + quote(voices.LEGACY_SAMPLE)] = (voices.LEGACY_SAMPLE, "kitten")
FILES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/studio.css": ("studio.css", "text/css"), "/font.css": ("font.css", "text/css"),
         "/OFL.txt": ("OFL.txt", "text/plain")}
for script in ("nexus.js", "app.js", "studio.js", "music.js", "library.js", "agent.js", "stream.js", "shared.js", "tasks.js",
               "online.js", "moss-online.js", "voice-sync.js", "projects.js"):
    FILES["/" + script] = (script, "text/javascript")

models_lock = threading.Lock()
tasks = TaskQueue()
page = session.PageSession(tasks)
agent = agent_audio.AgentAudio(SETTINGS / "mcp-connections.json", tasks)
selection = SETTINGS / "active-model.txt"
active = None


def valid_id(value):
    return isinstance(value, str) and len(value) == 32 and all(ch in "0123456789abcdef" for ch in value)


def initialize():
    global active
    print("正在校验本机语音模型…", flush=True)
    prepare.start()
    refreshes = (online.account.start(), moss_cloud.account.start())
    agent.upgrade_profiles()
    if "--file-task" in sys.argv:
        for refresh in refreshes:
            if refresh:
                refresh.join()
    try:
        saved = selection.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        saved = None
    if ((saved in ONLINE and online.for_model(saved).settings["enabled"])
            or (saved in LOCAL_MODELS and prepare.states[saved]["status"] == "ready")):
        active = saved


def snapshot():
    breeze = online.account.snapshot()
    moss = moss_cloud.account.snapshot()
    models = prepare.states.copy()
    for model in ONLINE:
        cloud = moss if model in MOSS_ONLINE else breeze
        available = cloud["connected"] and model in cloud["models"]
        models[model] = {"status": "ready" if available else "offline"}
    return {"active": active, "models": models, "online": breeze, "moss": moss, "agent": agent.info()}


def select(key):
    global active
    if key != active:
        temp = selection.with_suffix(".new")
        prepare.check_location(temp, SETTINGS)
        temp.write_text(key or "", encoding="ascii")
        temp.replace(selection)
        if not tasks.uses() and (key is not None or moss.loaded in (None, active)):
            speech.release()
        active = key


def scan(key):
    global active
    prepare.scan(key)
    if key == active and prepare.states[key]["status"] != "ready":
        if not tasks.uses():
            speech.release()
        active = None


def check_model(key):
    if key in ONLINE:
        cloud = online.for_model(key).snapshot()
        if not cloud["connected"] or key not in cloud["models"]:
            raise InvalidInput(cloud["error"] or f"请在模型库连接并确认账户可用的模型「{MODELS[key]}」。")
        return
    if prepare.states.get(key, {}).get("status") in prepare.installing:
        raise InvalidInput(f"{CATALOG[key].name} 正在安装，请稍后重试。")
    scan(key)
    if prepare.states[key]["status"] != "ready":
        raise InvalidInput(f"{CATALOG[key].name} 不可用，请到模型库安装或重新扫描。")


def has_sample(key, voice):
    base = sample_path(key, voice)
    return (base.resolve() == base
            and all(p.is_file() and not p.is_symlink() for p in (base.with_suffix(".json"), base.with_suffix(".wav"))))


def example():
    items = voices.available()
    for item in items:
        key = item["id"]
        item["samples"] = [model for model in LOCAL_MODELS if key in voices.NAMES and has_sample(model, key)]
    default = items[0] if items else {}
    return {"text": SAMPLE, "voice": default.get("name"), "seconds": default.get("seconds"),
            "models": MODELS, "voices": items}


def library():
    catalog = prepare.catalog_info()
    for key, info in catalog.items():
        info["sample"] = bool(key in LOCAL_MODELS and voices.LEGACY_SAMPLE and has_sample(key, voices.LEGACY_SAMPLE))
    catalog["yue2"]["warning"] = resources.music_warning()
    return {"catalog": catalog, "runtime": {"folder": str(FOLDER), "url": LIBRARY.url,
                                            "bundled": LIBRARY.path.is_file()},
            "state": snapshot(), "autoRule": AUTO_RULE, "mcpName": MCP_NAME, "doubleUnits": online.DOUBLE,
            "mcp": {"command": sys.executable, "cwd": str(PROJECT), "args": [
                "-B", "-X", "utf8", str(MODULE / "mcp" / "agent_mcp.py")]}}


class StudioServer(ThreadingHTTPServer):
    # Windows SO_REUSEADDR can send the player and MCP to different studio processes.
    allow_reuse_address = sys.platform != "win32"

    def service_actions(self):
        if page.expire():
            threading.Thread(target=self.shutdown, daemon=True).start()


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
            return False
        return True

    def send_json(self, data):
        return self.reply(200, json.dumps(data, ensure_ascii=False), "application/json")

    def audio(self, wav, load_time, elapsed):
        self.reply(200, wav, "audio/wav", **{"X-Load": load_time, "X-Synthesis": elapsed})

    def packet(self, item):
        self.wfile.write(json.dumps(item).encode() + b"\n")
        self.wfile.flush()

    def skip_auto(self):
        return self.send_json({"success": True, "status": "skipped",
                               "message": "本轮只发文字，无需说明或再次调用语音工具。"})

    def identify_bridge(self):
        # Resolve only the other end of this loopback request, once per stdio connection.
        pid = None
        try:
            pid = next(c.pid for c in psutil.net_connections("tcp4")
                       if c.laddr == self.client_address and c.raddr == ADDRESS and c.pid)
            return bridge_host(pid), pid
        except (StopIteration, OSError, psutil.Error):
            pass
        return "未知宿主", pid

    def mcp_call(self, data, owner):
        deadline = time.monotonic() + FILE_WAIT
        action = data.get("action")
        scope, sessions = data.get("scope", ""), data.get("sessions")
        task_id = data.get("task_id")
        if (not isinstance(scope, str) or (scope and not valid_id(scope))
                or (sessions is not None and (type(sessions) is not int or sessions < 0))
                or (action == "release" and not scope)
                or ((action == "result" or task_id is not None) and not valid_id(task_id))):
            return self.reply(400, "请检查 MCP 会话信息和任务编号。")
        if action == "message":
            return self.reply(409, "已改用本地 WAV 文件。请重新连接 DSS 语音 MCP。")
        if action not in ("heartbeat", "disconnect", "release", "status", "stop", "result",
                          "auto", "reply", "speak", "file", "sing"):
            return self.reply(400, "不支持的语音操作。")
        supports_performance = data.get("supportsPerformance") is True
        allowed = agent.connection(owner, action != "disconnect", data.get("supportsAuto") is True,
                                   self.identify_bridge, sessions, supports_performance=supports_performance,
                                   supports_singing=data.get("supportsSinging") is True)
        if not allowed:
            if action == "auto":
                return self.skip_auto()
            return self.reply(403, "此连接已停用。请在「Agent 连接」中恢复，已删除的连接需在宿主重连 MCP。")
        if action in ("heartbeat", "disconnect"):
            return self.send_json({"ok": True})
        if action in ("status", "stop", "release"):
            if action != "status":
                agent.cancel(owner, scope, release=action == "release", task_id=task_id)
            info = agent.info(owner, scope, active=active)
            model = info["model"] or active
            return self.send_json({**info, "model": model,
                                   "songModelsReady": all(prepare.states.get(k, {}).get("status") == "ready"
                                                          for k in ("yue2", "soulx-singer")),
                                   "supportsPerformance": supports_performance and model in MODELS
                                   and CATALOG[model].performance})
        # Cover model admission and the response write as well as the queued job.
        with tasks.changed:
            if tasks.closed:
                return self.reply(409, "语音室已退出，请重新启动。")
            tasks.exchanges += 1
        try:
            return self.exchange(data, owner, scope, deadline)
        finally:
            with tasks.changed:
                tasks.exchanges -= 1

    def exchange(self, data, owner, scope, deadline):
        action, task_id = data["action"], data.get("task_id")
        task_files = data.get("supportsTaskFiles") is True
        if action == "result":
            return self.file_reply(owner, scope, task_id, task_files=task_files)

        legacy = data.get("supportsResults") is not True
        try:
            with models_lock:
                job = agent.begin(owner, action, active, data.get("text"), data.get("scene"), scope,
                                  performance=data.get("performance"),
                                  song={k: data.get(k) for k in ("style", "lyrics")} if action == "sing" else None,
                                  legacy=legacy, check_model=check_model)
        except InvalidInput as error:
            return self.skip_auto() if action == "auto" else self.reply(400, str(error))
        if not job:
            return self.skip_auto()
        if job.song:
            how = "完成后在网页排队播放。" if job.play else ""
            how += ("稍后在原会话用 avatar_voice_result(task_id) 取回 WAV。" if job.returns_file
                    else "仅播放，不向会话返回文件。")
            return self.send_json({"success": True, "status": "accepted", "mode": job.delivery,
                                   "task_id": job.id, "voice": job.voice, "model": job.voice_model,
                                   "message": f"演唱任务 {job.id} 已入队，{how}请勿重发。"})
        if not job.returns_file:
            return self.send_json({"success": True, "status": "accepted", "mode": job.mode, "task_id": job.id,
                                   "message": "已加入本页播放队列，仅播放，不返回 WAV，无需重发。" + job.notice})
        job.done.wait(max(0, deadline - time.monotonic()))
        return self.file_reply(owner, scope, job.id, legacy, task_files=task_files)

    def file_reply(self, owner, scope, task_id, legacy=False, *, task_files):
        job = agent.result(owner, scope, task_id, legacy)
        if not job:
            return self.reply(404, "当前会话没有该文件任务。")
        if not job.done.is_set():
            how = ("请保持连接，生成完成后到语音室「本次记录」下载。本次无法用任务号取件，请勿重发。" if legacy else
                   "稍后在原会话用 avatar_voice_result(task_id) 取回，无需再次生成。")
            return self.send_json({"success": True, "status": job.status, "task_id": job.id,
                                   "message": f"语音任务 {job.id} 尚未完成。{how}" + job.notice})
        if not job.path:
            return self.reply(409, job.error or "本次语音已停止。")
        try:
            with job.audio() as stream:
                wav = stream.read() if task_files and not legacy else None
        except OSError:
            return self.reply(404, "这份 WAV 已被移动或修改，请检查语音输出目录。")
        if not agent.result(owner, scope, task_id, legacy):
            return self.reply(404, "当前会话没有该文件任务。")
        if wav is None:
            # Older bridges would write a second copy on audio/wav.
            link = quote(job.path.as_posix(), safe="/:")
            sent = self.send_json({"success": True, "status": "finished", "task_id": job.id,
                                   "message": f"[语音文件 WAV]({link})" + job.notice})
        else:
            headers = {"X-DSS-Task": job.id}
            if job.notice.startswith(PERFORMANCE_NOTICE):
                headers["X-DSS-Performance"] = "unsupported"
            sent = self.reply(200, wav, "audio/wav", **headers)
        if sent is not False:
            with tasks.changed:
                job.pickup_until = 0
                tasks.last_activity = time.monotonic()
        return sent

    def listen(self, key, recovery):
        if not valid_id(key) or not valid_id(recovery):
            return self.reply(400, "请重新打开语音室。")
        # A reload can reach us before the original stream observes the closed socket.
        with tasks.changed:
            if page.recovery == recovery:
                tasks.changed.wait_for(lambda: not tasks.enabled, timeout=1.5)
        if not page.attach(key, recovery):
            return self.reply(409, session.DUPLICATE)
        try:
            self.start_reply(200, "application/x-ndjson")
            for packet in page.events(key):
                self.packet(packet)
        except ConnectionError:
            pass
        finally:
            page.detach(key)

    def replay(self, task_id):
        with tasks.changed:
            job = tasks.jobs.get(task_id)
            if not job or not (job.replayable or (job.song and job.play and job.path)):
                return self.reply(404, "这条语音暂时无法重播。")
        try:
            with job.audio() as stream, wave.open(stream, "rb") as wav:
                pcm = wav.readframes(wav.getnframes())
        except (OSError, EOFError, wave.Error):
            return self.reply(404, "无法播放这份 WAV，文件可能已移动。")
        return self.reply(200, pcm, "application/octet-stream")

    def download(self, task_id, score):
        with tasks.changed:
            job = tasks.jobs.get(task_id)
            if not job or not job.done.is_set() or not job.downloadable:
                return self.reply(404, "未找到这份结果。")
        if score:
            if not job.score:
                return self.reply(404, "这项任务没有可用乐谱。")
            return self.reply(200, job.score)
        try:
            stream = job.audio()
        except OSError:
            return self.reply(404, "没有可用的 WAV，或文件已移动。")
        with stream:
            size = stream.seek(0, os.SEEK_END)
            stream.seek(0)
            elapsed = job.elapsed - job.load if job.song else job.elapsed
            self.start_reply(200, "audio/wav", size, **{"X-Load": job.load, "X-Synthesis": elapsed})
            try:
                shutil.copyfileobj(stream, self.wfile)
            except ConnectionError:
                pass

    def do_GET(self):
        if self.headers.get("Host") != HOST:
            return self.reply(403, "请从本机打开试听台。")
        if self.path in FILES:
            name, mime = FILES[self.path]
            return self.reply(200, (WEB / name).read_bytes(), mime)
        if self.path == "/favicon.ico":
            return self.reply(204, b"")
        if not page.owns(self.headers.get("X-DSS-Page")):
            return self.reply(403, session.DUPLICATE)
        if self.path == "/api/tasks":
            return self.send_json(tasks.snapshot())
        if self.path.startswith("/api/replay/"):
            return self.replay(self.path.removeprefix("/api/replay/"))
        if self.path.startswith(("/api/result/", "/api/score/")):
            return self.download(self.path.split("/", 3)[-1], self.path.startswith("/api/score/"))
        if self.path == "/api/resources":
            return self.send_json({**resources.usage(), "state": snapshot()})
        if self.path == "/api/models":
            return self.send_json(library())
        match = re.fullmatch(r"/api/online/voices(?:\?page=([1-9][0-9]{0,8})(?:&type=(personal|default))?)?", self.path)
        if match:
            try:
                result = online.account.voice_page(int(match[1] or 1), match[2] or "default")
            except InvalidInput as error:
                return self.reply(400, str(error))
            return self.send_json(result if match[1] else result["voices"])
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
                voices.usage(voice, purpose="local")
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
                             "/api/pause", "/api/cancel", "/api/delete", "/api/voices", "/api/project",
                             "/api/proxy", "/api/probe", "/api/stop", "/api/mcp", "/api/agent",
                             "/api/page", "/api/leave", "/api/playback", "/api/agent/connection", "/api/online", "/api/moss"):
            return self.reply(404, "没有这个接口。")
        if self.headers.get_content_type() != "application/json":
            return self.reply(415, "请求格式有误。")
        size = self.headers.get("Content-Length", "")
        limit = {"/api/voices": voices.MAX_ENCODED + 8192, "/api/music": 128 * 1024, "/api/moss": 8192,
                 "/api/mcp": 32 * 1024, "/api/project": 256 * 1024}.get(self.path, 4096)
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
        key = self.headers.get("X-DSS-Page", "")
        if self.path == "/api/page":
            return self.listen(key, data.get("recovery"))
        if not page.owns(key):
            return self.reply(403, session.DUPLICATE)
        if self.path == "/api/leave":
            page.detach(key)
            return self.send_json({"ok": True})
        if self.path == "/api/project":
            try:
                if data.get("action") == "track":
                    audio = tracks.output(projects.load(data.get("id")), data)
                    mime = "text/plain; charset=utf-8" if data.get("track") in ("srt", "score") else "audio/wav"
                    return self.reply(200, audio, mime)
                with models_lock:
                    result = projects.handle(data, tasks, active, check_model)
                return self.send_json(result)
            except InvalidInput as error:
                return self.reply(400, str(error))
            except (OSError, prepare.InstallError, KeyError, ValueError, TypeError, RecursionError):
                return self.reply(409, "无法读取或保存本机作品，请检查作品文件、磁盘空间和本机权限。")
        if self.path == "/api/playback":
            try:
                page.playback(key, data)
            except InvalidInput as error:
                return self.reply(400, str(error))
            return self.send_json({"ok": True})
        if self.path == "/api/stop":
            job_id = data.get("id")
            if not isinstance(job_id, str) or not valid_id(job_id):
                return self.reply(400, "请选择要停止的任务。")
            return self.send_json({"stopped": tasks.cancel(job_id)})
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
                model = data.get("model")
                if model is not None and (not isinstance(model, str) or model not in MODELS or
                                          model not in ONLINE and prepare.states.get(model, {}).get("status") != "ready"):
                    raise InvalidInput("请先在模型库安装这个模型。")
                with models_lock:
                    agent.settings(data, active)
            except InvalidInput as error:
                return self.reply(400, str(error))
            except OSError:
                return self.reply(500, "语音设置保存失败，请检查 data/settings 的写入权限。")
            return self.send_json(snapshot())
        if self.path in ("/api/online", "/api/moss"):
            try:
                action = data.get("action")
                is_moss = self.path == "/api/moss"
                if is_moss:
                    if action == "page":
                        return self.send_json(moss_cloud.account.voice_page(
                            data.get("source"), data.get("after"), data.get("keyword", "")))
                    if action == "choose":
                        choice = moss_cloud.account.choose(data.get("model"), data.get("voice"))
                        return self.send_json({"choice": choice, "state": snapshot()})
                    moss_cloud.account.configure(action)
                elif action == "source":
                    audio, digest = online.account.source(data.get("voice"))
                    return self.reply(200, audio, "audio/wav", **{"X-DSS-Sample": digest})
                elif action == "clone":
                    request = {k: data.get(k) for k in ("model", "voice", "language", "sample", "authorized")}
                    return self.send_json({"id": tasks.submit(Job(request, "clone")).id})
                elif action == "saveClone":
                    job_id = data.get("id")
                    with tasks.changed:
                        job = tasks.jobs.get(job_id) if valid_id(job_id) else None
                    try:
                        online.account.save_clone(job, data.get("confirmed"))
                    finally:
                        with tasks.changed:
                            tasks.changed.notify_all()
                else:
                    choice = online.account.configure(action, data)
                    if action == "choose":
                        return self.send_json({"choice": choice, "state": snapshot()})
                if action == "disable":
                    with models_lock:
                        if active in (MOSS_ONLINE if is_moss else BREEZE_ONLINE):
                            select(None)
                return self.send_json(snapshot())
            except InvalidInput as error:
                return self.reply(400, str(error))
            except OSError:
                return self.reply(500, "在线设置保存失败，请检查 data/settings 的写入权限。")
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
        if self.path != "/api/rescan" and key in ONLINE and self.path not in ("/api/select", "/api/speech"):
            return self.reply(400, "在线模型无需安装或删除，请在模型库管理连接。")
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
        try:
            with models_lock:
                return self.model_call(key, data)
        except InvalidInput as error:
            return self.reply(400, str(error))
        except (OSError, prepare.InstallError) as error:
            return self.reply(500, f"无法访问项目内的模型文件（{type(error).__name__}），请检查文件和权限。")

    def model_call(self, key, data):
        if self.path == "/api/rescan":
            with prepare.downloads:
                for model in prepare.states:
                    if prepare.states[model]["status"] not in prepare.installing:
                        scan(model)
        else:
            if self.path == "/api/speech" and key != active:
                return self.reply(409, "当前模型已更改，请确认选择后再生成。")
            if self.path == "/api/music":
                singer = data.get("singer")
                if singer is not None and (not active or data.get("voiceModel") != active):
                    return self.reply(409, "请确认语音室当前使用的模型后再生成。")
                job = Job.from_song(data, singer, active, check_model)
                return self.send_json({"id": tasks.submit(job).id})
            if key in ONLINE:
                check_model(key)
            else:
                allowed = ("ready", "runtime") if self.path == "/api/delete" else ("ready",)
                if prepare.states[key]["status"] not in allowed:
                    return self.reply(409, "请先安装模型或重新扫描本地文件。")
                scan(key)
                if prepare.states[key]["status"] not in allowed:
                    return self.reply(409, "模型文件已更改，请重新扫描。")
            if self.path == "/api/select":
                select(key)
            elif self.path == "/api/delete":
                if tasks.uses(key):
                    return self.reply(409, "有任务正在使用这个模型，请等待完成或先取消对应任务。")
                if data.get("active") != active:
                    return self.reply(409, "当前模型已更改，请重新确认删除。")
                with prepare.downloads:
                    if prepare.states[key]["status"] in prepare.installing:
                        return self.reply(409, "模型正在安装，请稍后再试。")
                    confirmed = None
                    if key in prepare.MOSS_VARIANTS:
                        confirmed = data.get("removeFiles")
                        if (confirmed != prepare.removal_indices(key) or
                                any(type(index) is not int for index in confirmed)):
                            return self.reply(409, "共享文件使用情况已变化，请重新确认删除。")
                    if key == active:
                        select(None)
                    elif key == "kitten":
                        kitten.release()
                    elif key == "drama3-w4a8":
                        drama.release()
                    if key in prepare.MOSS_VARIANTS and key == moss.loaded:
                        moss.release()
                    prepare.remove(key, confirmed)
            else:
                request = {"model": key, "voice": data.get("voice", None if key in ONLINE else voices.DEFAULT),
                           "text": data.get("text"), "performance": data.get("performance"),
                           "stream": data.get("stream") is True}
                speech.validate(request)
                return self.send_json({"id": tasks.submit(Job(request, "preview")).id})
        self.send_json(snapshot())


def main():
    os.chdir(PROJECT)
    try:
        server = StudioServer(ADDRESS, Studio)
    except OSError:
        print(f"端口 {ADDRESS[1]} 不可用。")
        sys.exit(1)
    with server:
        initialize()
        if "--file-task" in sys.argv:
            tasks.last_activity = time.monotonic()
        print(f"DSS 艺术工坊 · 声音制作  {URL}    Ctrl+C 退出", flush=True)
        if "--open" in sys.argv:
            webbrowser.open(URL)
        try:
            server.serve_forever(poll_interval=.1)
        except KeyboardInterrupt:
            pass
        finally:
            server.server_close()
            prepare.stop()
            tasks.close()
            music.release()
            speech.release()


if __name__ == "__main__":
    with session.single_instance() as first:
        if first:
            main()
        else:
            print(session.DUPLICATE, flush=True)
