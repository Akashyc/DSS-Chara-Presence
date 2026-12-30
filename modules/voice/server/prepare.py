"""Install only explicitly requested models, using the same manifest for manual imports."""
import hashlib
import http.client
import importlib.util
import ipaddress
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import zipfile
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path

from ..config import CACHE, KITTEN_ENV, MODEL_ROOT, MODELS_DIR, MODULE, PORTABLE, PROJECT, SETTINGS, YUE_ENV
from .catalog import (ARCHIVE, CATALOG, DECODER, DECODER_REV, DRAMA, DRAMA_ENV, DRAMA_FILES,
                      DRAMA_PARTS, DRAMA_PYTHON, KITTEN_WHEELS, LIBRARY, MOSS_ENV, MOSS_VARIANTS, ONLINE, RELEASE, UV_WHEEL,
                      MOSS_ONLINE, SOULX_ENV, YUE_REV, YUE_SOURCE, YUE_TORCH)

PROXY_FILE = SETTINGS / "download-proxy.txt"
DIGEST_CACHE_FILE = CACHE / "sha256-cache.json"
UV_EXE_HASH = "36d6a6f3f23f538a97159440df12708d52759a2725080fba6799436688edb17e"
states = {}
pending = deque()
downloads = threading.Condition()
interrupted = threading.Event()
installing = {"queued", "downloading", "checking", "pausing", "cancelling"}
KITTEN_RUNTIME_MODELS = ("kitten", *MOSS_VARIANTS)
_digest_lock = threading.Lock()
_digest_cache = None
_digest_dirty = False


class InstallError(ValueError):
    pass


class Stopped(Exception):
    pass


def check_running():
    if interrupted.is_set():
        raise Stopped


def check_location(path, root=MODEL_ROOT):
    if not path.is_relative_to(root) or path.resolve() != path:
        raise InstallError("请直接使用本项目的数据目录，不要使用链接。")


def _load_digest_cache():
    global _digest_cache
    if _digest_cache is not None:
        return _digest_cache
    data = {}
    try:
        raw = json.loads(DIGEST_CACHE_FILE.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            data = raw
    except (OSError, ValueError):
        pass
    _digest_cache = data
    return _digest_cache


def _save_digest_cache():
    global _digest_dirty
    with _digest_lock:
        if not _digest_dirty or _digest_cache is None:
            return
        payload = json.dumps(_digest_cache, ensure_ascii=False)
        _digest_dirty = False
    try:
        DIGEST_CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
        temp = DIGEST_CACHE_FILE.with_suffix(".new")
        temp.write_text(payload, encoding="utf-8")
        temp.replace(DIGEST_CACHE_FILE)
    except OSError:
        pass


@lru_cache(maxsize=64)
def digest(path, signature):
    # Reuse a verified digest across restarts while file identity, timestamps and length match.
    global _digest_dirty
    key = str(path)
    sig_list = list(signature)
    with _digest_lock:
        cache = _load_digest_cache()
        entry = cache.get(key)
        if isinstance(entry, dict) and entry.get("sig") == sig_list and isinstance(entry.get("sha256"), str):
            return entry["sha256"]
    with path.open("rb") as stream:
        value = hashlib.file_digest(stream, "sha256").hexdigest()
    with _digest_lock:
        cache = _load_digest_cache()
        cache[key] = {"sig": sig_list, "sha256": value}
        _digest_dirty = True
    return value


def present(asset, root=MODEL_ROOT):
    path = asset.path
    check_location(path, root)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return False
    signature = stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size
    if stat.st_size != asset.size or digest(path, signature) != asset.sha256:
        raise InstallError(f"{path.name} 校验失败，请移走不匹配的文件后重新扫描。")
    return True


def ensure_decoder_index():
    # KittenML 0.9.9 resolves S3Gen via the local Hub cache even with a local model path.
    ref = DECODER / "refs" / "main"
    check_location(ref)
    if not ref.exists():
        ref.parent.mkdir(parents=True, exist_ok=True)
        with ref.open("x", encoding="ascii") as stream:
            stream.write(DECODER_REV)
    if ref.read_text(encoding="ascii") != DECODER_REV:
        raise InstallError("S3Gen 本地版本索引不匹配，请检查解码器目录。")


def partial_path(asset):
    return asset.path.with_name(asset.path.name + ".dss-part")


def ensure_drama_index():
    weight = DRAMA_FILES[0]
    path = DRAMA / "shared-model.json"
    check_location(path)
    entry = {"format": "drama3-packed-shared-v1", "model": weight.path.name,
             "size": weight.size, "sha256": weight.sha256, "quantization": "w4a8",
             "precision": "w4a8-codebook-experts/bf16"}
    if not path.exists():
        with path.open("x", encoding="utf-8") as stream:
            json.dump(entry, stream)
    try:
        actual = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        actual = None
    if not isinstance(actual, dict) or any(actual.get(k) != v for k, v in entry.items()):
        raise InstallError("Drama 3 的 shared-model.json 与 W4A8 文件不匹配，请检查模型目录。")


def drama_ready(root=DRAMA_ENV):
    check_location(root, PROJECT / ".runtime")
    if not root.exists():
        return False
    for name in (DRAMA_PYTHON.relative_to(DRAMA_ENV), "tools/windows_launcher.py",
                 "src/drama_low_vram/engine.py", "vendor/fish-speech/fish_speech/models/text2semantic/fish_omni/generate.py"):
        path = root / name
        check_location(path, root)
        if not path.is_file():
            raise InstallError("Drama 3 运行库不完整，请检查 .runtime 下的 drama3-v1.5.2 目录。")
    return True


def _moss_manifest(name, expected):
    manifest = MOSS_ENV / name
    check_location(manifest, PROJECT / ".runtime")
    if not manifest.is_file():
        return False
    try:
        hashes = json.loads(manifest.read_bytes())
    except ValueError:
        hashes = None
    if not isinstance(hashes, dict) or hashes.keys() != expected:
        raise InstallError("MOSS 运行库清单不完整，请重新构建。")
    for filename in expected:
        path = MOSS_ENV / filename
        check_location(path, MOSS_ENV)
        if not path.is_file():
            return False
        stat = path.stat()
        if digest(path, (stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size)) != hashes[filename]:
            raise InstallError(f"MOSS 运行库 {filename} 校验失败，请重新构建。")
    return True


def moss_ready(split=False):
    common = {"moss-stream.exe", "llama.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu.dll",
              "ggml-cuda.dll", "cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll"}
    return _moss_manifest("manifest.json", common) and (
        not split or _moss_manifest("backbone.json", {"moss-backbone.dll"}))


def needs_kitten_runtime():
    if not PORTABLE:
        return False
    check_location(KITTEN_ENV, PROJECT)
    return not (KITTEN_ENV / "kittenml/__init__.py").is_file()


def needs_yue_runtime():
    check_location(YUE_ENV, PROJECT / ".runtime")
    if not YUE_ENV.exists():
        return True
    for name in ("yue2/pipeline.py", "yue2/placement.py", "torch/lib/torch_cuda.dll",
                 "transformers/__init__.py", "tiktoken/__init__.py", "soundfile.py"):
        path = YUE_ENV / name
        check_location(path, YUE_ENV)
        if not path.is_file():
            raise InstallError("YuE2 运行库不完整，请检查 .runtime 下的 " + YUE_ENV.name + "。")
    return False


def needs_soulx_packages():
    check_location(SOULX_ENV, PROJECT / ".runtime")
    packages = ("scipy", "onnxruntime", "pyloudnorm")
    if not SOULX_ENV.exists():
        return any(importlib.util.find_spec(name) is None for name in packages)
    for name in packages:
        path = SOULX_ENV / name / "__init__.py"
        check_location(path, SOULX_ENV)
        if not path.is_file():
            raise InstallError("角色演唱依赖不完整，请检查 .runtime/soulx-python。")
    return False


def audio_ready(runtime, folder=None):
    folder = folder or runtime.folder
    check_location(folder, PROJECT / ".runtime")
    if not folder.exists():
        return False
    # Verify the complete set of executables and Vulkan/CPU libraries used by this release.
    manifest = hashlib.sha256()
    for file in sorted(folder.iterdir()):
        if file.suffix.lower() in (".exe", ".dll"):
            check_location(file, folder)
            stat = file.stat()
            sha = digest(file, (stat.st_ino, stat.st_ctime_ns, stat.st_mtime_ns, stat.st_size))
            manifest.update(f"{file.name}:{sha}".encode())
    if manifest.hexdigest() != runtime.manifest:
        raise InstallError("audio.cpp 运行库校验失败，请检查 .runtime 下的 " + runtime.folder.name + "。")
    return True


def removal_indices(key):
    # The GGUF is unique to a version. Its presence protects dependencies even during manual imports.
    shared = set()
    if key in MOSS_VARIANTS:
        for other in MOSS_VARIANTS:
            if other == key:
                continue
            files = CATALOG[other].files
            if (states.get(other, {}).get("status") in installing or files[0].path.exists()
                    or partial_path(files[0]).exists()):
                shared.update(asset.path for asset in files[1:])
    return [i for i, asset in enumerate(CATALOG[key].files) if asset.path not in shared]


def file_state(key):
    moss = key in MOSS_VARIANTS
    if moss and not moss_ready(key.startswith("moss-split-")):
        raise InstallError("缺少 MOSS CUDA 运行库，请先构建 .runtime/moss-native 或使用包含该运行库的版本。")
    files = CATALOG[key].files
    missing = [f for f in files if not present(f)]
    total = sum(f.size for f in files)
    if key.startswith("breeze-") and not present(LIBRARY):
        missing.append(ARCHIVE)
        total += ARCHIVE.size
    if not missing:
        runtime = CATALOG[key].audio_runtime
        if runtime and (not audio_ready(runtime) or needs_packages(key)):
            return {"status": "runtime", "runtimeOnly": True, "detail": f"模型文件已齐，还需安装 {CATALOG[key].name} 运行库。"}
        if key == "yue2" and needs_yue_runtime():
            return {"status": "runtime", "runtimeOnly": True, "detail": "歌曲模型文件已齐，安装独立运行库后即可使用。"}
        if key == "drama3-w4a8":
            ensure_drama_index()
            if not drama_ready():
                return {"status": "runtime", "runtimeOnly": True, "detail": "模型文件已齐，还需安装 Drama 3 运行库。"}
        if key == "kitten":
            ensure_decoder_index()
        state = {"status": "ready"}
        if key in KITTEN_RUNTIME_MODELS and needs_kitten_runtime():
            state = {"status": "runtime", "runtimeOnly": True, "detail": "模型文件已齐，安装语音依赖后即可使用。"}
        if moss:
            state["removeFiles"] = removal_indices(key)
        return state
    done = total - sum(f.size for f in missing)
    paused = False
    for asset in missing:
        if asset == ARCHIVE:
            continue  # Shared by all Breeze variants.
        part = partial_path(asset)
        check_location(part)
        if part.is_file():
            paused = True
            done += min(part.stat().st_size, asset.size)
    state = {}
    if moss:
        needed = set(missing)
        state["missingFiles"] = [i for i, asset in enumerate(files) if asset in needed]
        state["downloadSize"] = total - done
        if files[0] in needed and not partial_path(files[0]).is_file():
            return {**state, "status": "missing"}
    if done or paused:
        return {**state, "status": "paused" if paused else "partial", "done": done, "total": total}
    return {**state, "status": "missing"}


def scan(key):
    try:
        states[key] = file_state(key)
    except InstallError as error:
        states[key] = {"status": "invalid", "detail": str(error)}
    except (OSError, UnicodeError):
        states[key] = {"status": "invalid", "detail": "无法读取模型，请检查目录和文件权限。"}
    finally:
        _save_digest_cache()


def _refresh_related(key):
    if key in MOSS_VARIANTS:
        for other in MOSS_VARIANTS:
            status = states.get(other, {}).get("status")
            if other != key and status in ("missing", "partial", "paused", "ready", "runtime"):
                scan(other)
                if status == "paused" and states[other]["status"] == "missing":
                    states[other] = {**states[other], "status": "paused"}


def catalog_info():
    return {
        key: {"name": model.name, "family": model.family or model.name, "hardware": model.hardware, "advice": model.advice,
              "experimental": model.experimental, "music": model.music, "online": key in ONLINE,
              "provider": "moss" if key in MOSS_ONLINE else "breeze" if key in ONLINE else "",
              "supportsStreaming": key != "moss-tts-1.0-pro",
              "supportsPerformance": model.performance,
              "size": sum(f.size for f in model.files),
              "files": [{"folder": str(f.path.parent), "name": f.path.name, "url": f.url, "size": f.size}
                        for f in model.files]}
        for key, model in CATALOG.items()
    }


def proxy_address(value):
    if isinstance(value, str):
        value = value.strip()
        if not value:
            return ""
        match = re.fullmatch(r"(?:http://)?([a-z0-9.-]+|\[[0-9a-f:]+\]):([0-9]{1,5})/?", value, re.I | re.ASCII)
        if match and len(match[1]) <= 253 and 0 < int(match[2]) <= 65535:
            host = match[1]
            if host.startswith("["):
                try:
                    ipaddress.IPv6Address(host[1:-1])
                except ValueError as error:
                    raise InstallError("请检查 IPv6 代理地址。") from error
            elif any(not label or len(label) > 63 or label.startswith("-") or label.endswith("-")
                     for label in host.split(".")):
                raise InstallError("请检查代理服务器名称。")
            return f"http://{host}:{int(match[2])}"
    raise InstallError("请填写 HTTP 代理地址和端口，例如 http://127.0.0.1:7897。请勿填写账号或密码。")


def saved_proxy():
    check_location(PROXY_FILE, SETTINGS)
    try:
        return proxy_address(PROXY_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return ""


def save_proxy(address):
    with downloads:
        temp = PROXY_FILE.with_suffix(".new")
        check_location(temp, SETTINGS)
        temp.write_text(proxy_address(address), encoding="ascii")
        temp.replace(PROXY_FILE)


def download_client(address):
    if not address:
        return urllib.request.build_opener()
    return urllib.request.build_opener(urllib.request.ProxyHandler({"https": address, "http": address}))


def probe_proxy(address):
    client = download_client(proxy_address(address))
    asset = CATALOG["breeze-q4"].files[0]
    size = 1024 * 1024
    request = urllib.request.Request(asset.url, headers={"Range": f"bytes=0-{size - 1}"})
    started = time.monotonic()
    try:
        with client.open(request, timeout=15) as response:
            if response.status != 206 or response.headers.get("Content-Range") != f"bytes 0-{size - 1}/{asset.size}":
                raise InstallError("当前线路未返回所需的模型分段。")
            data = response.read(size)
            if len(data) != size or not data.startswith(b"GGUF"):
                raise InstallError("当前线路返回的模型分段不完整。")
    except (OSError, http.client.HTTPException) as error:
        raise InstallError("连接模型下载站失败，请检查代理地址、端口或更换线路。") from error
    return {"speed": round(size / (time.monotonic() - started))}


def read_chunk(client, asset, start, end):
    headers = {"Range": f"bytes={start}-{end - 1}"} if start or end != asset.size else {}
    for attempt in range(3):
        check_running()
        try:
            request = urllib.request.Request(asset.url, headers=headers)
            with client.open(request, timeout=45) as response:
                if headers and (response.status != 206 or
                                response.headers.get("Content-Range") != f"bytes {start}-{end - 1}/{asset.size}"):
                    raise InstallError("下载分段不匹配，请重试或手动安装。")
                block = bytearray()
                while len(block) < end - start:
                    check_running()
                    data = response.read1(min(128 * 1024, end - start - len(block)))
                    if not data:
                        raise ConnectionError("incomplete download")
                    block.extend(data)
                return block
        except (OSError, http.client.HTTPException) as error:
            if attempt == 2:
                raise InstallError("下载中断，请检查网络。重试会保留已下载的进度。") from error
            interrupted.wait(2 ** attempt)


def fetch(client, asset, progress, root=MODEL_ROOT):
    """Append verified ranges in order, so the file length is always the resume offset."""
    part = partial_path(asset)
    check_location(part, root)
    part.parent.mkdir(parents=True, exist_ok=True)
    start = part.stat().st_size if part.exists() else 0
    if start > asset.size:
        raise InstallError(f"请检查 {part.name} 的大小。")
    if shutil.disk_usage(part.parent).free < asset.size - start:
        raise InstallError("模型目录所在磁盘空间不足，请释放空间后重试。")
    progress(start)
    # Limit outstanding blocks rather than buffering the entire model in memory.
    # GitHub generates the pinned source ZIP on demand without byte ranges.
    chunk = asset.size if asset == YUE_SOURCE else 4 * 1024 * 1024
    with part.open("ab") as stream, ThreadPoolExecutor(max_workers=12) as pool:
        blocks = deque()
        for offset in range(start, asset.size, chunk):
            check_running()
            blocks.append(pool.submit(read_chunk, client, asset, offset, min(asset.size, offset + chunk)))
            if len(blocks) == 16:
                received = stream.write(blocks.popleft().result())
                progress(stream.tell(), received)
        for future in blocks:
            check_running()
            received = stream.write(future.result())
            progress(stream.tell(), received)
    progress(asset.size, checking=True)
    with part.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != asset.sha256:
            part.unlink()
            raise InstallError(f"{asset.path.name} 下载校验失败，请重试。")
    check_running()


def publish(asset):
    if asset.path.exists():
        raise InstallError("本地出现同名文件，已停止写入，请重新扫描。")
    partial_path(asset).rename(asset.path)


def install_runtime(client, progress):
    downloaded = not present(ARCHIVE)
    if downloaded:
        fetch(client, ARCHIVE, progress)
        publish(ARCHIVE)
    with zipfile.ZipFile(ARCHIVE.path) as bundle:
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.txt", "libbreeze.dll"):
            target = LIBRARY.path.parent / name
            check_location(target)
            if not target.exists():
                data = bundle.read(RELEASE + "/" + name)
                with target.open("xb") as stream:
                    stream.write(data)
    if downloaded:
        ARCHIVE.path.unlink()
    if not present(LIBRARY):
        raise InstallError("Breeze 运行库安装失败，请手动安装。")


def install_audio(runtime, client, progress):
    asset = runtime.archive
    if not present(asset, CACHE):
        fetch(client, asset, progress, CACHE)
        publish(asset)
    with tempfile.TemporaryDirectory(dir=runtime.folder.parent, prefix=".audio-") as temp:
        stage = Path(temp) / "audio"
        stage.mkdir()
        with zipfile.ZipFile(asset.path) as archive:
            for entry in archive.namelist():
                check_running()
                name = Path(entry).name
                if re.fullmatch(r"audiocpp_cli\.exe|[\w.-]+\.dll|LICENSE", name):
                    with (stage / name).open("xb") as stream:
                        stream.write(archive.read(entry))
        audio_ready(runtime, stage)
        check_running()
        stage.rename(runtime.folder)


def needs_packages(key):
    return ((key in KITTEN_RUNTIME_MODELS and needs_kitten_runtime()) or (key == "yue2" and needs_yue_runtime())
            or (key == "soulx-singer" and needs_soulx_packages()))


def install_packages(key, client, proxy):
    music = key == "yue2"
    if key in KITTEN_RUNTIME_MODELS:
        name, target = ("Kitten" if key == "kitten" else "MOSS"), KITTEN_ENV
    else:
        name, target = {"yue2": ("YuE2", YUE_ENV), "soulx-singer": ("SoulX-Singer", SOULX_ENV)}[key]

    def note(message):
        with downloads:
            check_running()
            states[key] = {**states[key], "detail": message}

    def progress(count, received=0, checking=False):
        action = "校验" if checking else "下载"
        note(f"正在{action} {name} 运行库 · {(done + count) / 1e6:.1f} / {total / 1e6:.1f} MB")

    check_location(CACHE / "uv", CACHE)
    if music:
        requirements = MODULE / "engines/yue2-requirements.txt"
        wheels = [YUE_TORCH]
        assets = [UV_WHEEL, YUE_SOURCE, *wheels]
    elif key == "soulx-singer":
        requirements = MODULE / "engines/soulx-requirements.txt"
        wheels = []
        assets = [UV_WHEEL]
    else:
        requirements = PROJECT / "tools/kitten-requirements.txt"
        pins = set(requirements.read_text(encoding="ascii").splitlines())
        wheels = []
        for asset in KITTEN_WHEELS:
            package, version, _ = asset.path.name.split("-", 2)
            if f"{package.replace('_', '-')}=={version}" in pins:
                wheels.append(asset)
        assets = [UV_WHEEL, *wheels]
    total = sum(asset.size for asset in assets)
    done = 0
    for asset in assets:
        check_running()
        if not present(asset, CACHE):
            fetch(client, asset, progress, CACHE)
            publish(asset)
        done += asset.size

    env = dict(os.environ, UV_CACHE_DIR=str(CACHE / "uv"), UV_HTTP_TIMEOUT="120", UV_NO_PROGRESS="1")
    if not proxy and not urllib.request.proxy_bypass("pypi.org"):
        proxy = urllib.request.getproxies().get("https")
    if proxy:
        env.update(HTTP_PROXY=proxy, HTTPS_PROXY=proxy)
    note(f"正在安装 {name} 依赖，完成后将校验模型文件。")
    # Only publish a complete install. On pause, keep the verified downloads for resumption.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=f".{key}-") as temp:
        exe = Path(temp) / "uv.exe"
        stage = Path(temp) / "packages"
        with zipfile.ZipFile(UV_WHEEL.path) as archive:
            exe.write_bytes(archive.read("uv-0.13.14.data/scripts/uv.exe"))
        if hashlib.sha256(exe.read_bytes()).hexdigest() != UV_EXE_HASH:
            raise InstallError(f"{name} 安装工具校验失败。")
        command = [exe, "pip", "install", "--no-config", "--no-python-downloads", "--no-deps",
                   "--only-binary", ":all:", "--python", sys.executable, "--target", stage,
                   "-r", requirements, *(asset.path for asset in wheels)]
        with subprocess.Popen(command, env=env, creationflags=subprocess.CREATE_NO_WINDOW,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as task:
            while task.poll() is None:
                if interrupted.wait(.3):
                    task.terminate()
                    raise Stopped
            if task.returncode:
                raise InstallError(f"{name} 依赖安装失败，请检查下载代理、磁盘空间和解压路径后重试。")
        if music:
            # Only the native Python inference package and its notices, no setup scripts.
            prefix = f"YuE-{YUE_REV}/"
            package = stage / "yue2"
            package.mkdir()
            with zipfile.ZipFile(YUE_SOURCE.path) as archive:
                for file in archive.namelist():
                    if re.fullmatch(prefix + r"src/yue2/\w+\.py", file):
                        (package / Path(file).name).write_bytes(archive.read(file))
                for file in ("LICENSE", "MODEL_LICENSE", "THIRD_PARTY_NOTICES.md",
                             "licenses/SnakeBeta-NVIDIA-MIT.txt", "licenses/stable-audio-tools-MIT.txt"):
                    (package / file).parent.mkdir(exist_ok=True)
                    (package / file).write_bytes(archive.read(prefix + file))
        check_running()
        stage.rename(target)


def install_drama(client, progress):
    # The Windows release is a single ZIP split into three consecutive byte ranges.
    done = 0
    for asset in DRAMA_PARTS:
        check_running()
        if not present(asset, CACHE):
            fetch(client, asset, lambda count, *args, **kw: progress(done + count, *args, **kw), CACHE)
            publish(asset)
        done += asset.size
        progress(done)
    progress(done, checking=True)
    with tempfile.TemporaryDirectory(dir=DRAMA_ENV.parent, prefix=".drama-") as temp:
        stage = Path(temp)
        with tempfile.TemporaryFile(dir=stage) as combined:
            for asset in DRAMA_PARTS:
                check_running()
                with asset.path.open("rb") as part:
                    shutil.copyfileobj(part, combined, 4 * 1024 * 1024)
            with zipfile.ZipFile(combined) as archive:
                for item in archive.infolist():
                    check_running()
                    archive.extract(item, stage)
        check_running()
        runtime = stage / "Drama3 Windows NVIDIA"
        if not drama_ready(runtime):
            raise InstallError("Drama 3 运行库安装未完成。")
        runtime.rename(DRAMA_ENV)


def install(key):
    proxy = saved_proxy()
    client = download_client(proxy)
    if needs_packages(key):
        install_packages(key, client, proxy)
        with downloads:
            check_running()
            if key in KITTEN_RUNTIME_MODELS:
                for other in KITTEN_RUNTIME_MODELS:
                    if states.get(other, {}).get("status") == "runtime":
                        scan(other)
            if states[key].get("runtimeOnly") and key != "soulx-singer":
                scan(key)
                _refresh_related(key)
                return
    started = time.monotonic()
    transferred = 0
    files = CATALOG[key].files
    total = sum(asset.size for asset in files)
    completed = 0
    staged = []

    def progress(count, received=0, checking=False):
        nonlocal transferred
        transferred += received
        with downloads:
            check_running()
            states[key] = {"status": "checking" if checking else "downloading",
                           "done": completed + count, "total": total,
                           "speed": round(transferred / max(.01, time.monotonic() - started))}

    runtime = CATALOG[key].audio_runtime
    if runtime and not audio_ready(runtime):
        total += runtime.archive.size
        progress(0)
        install_audio(runtime, client, progress)
        completed += runtime.archive.size
    if key == "drama3-w4a8" and not drama_ready():
        total += sum(part.size for part in DRAMA_PARTS)
        progress(0)
        install_drama(client, progress)
        completed += sum(part.size for part in DRAMA_PARTS)
    if key.startswith("breeze-") and not present(LIBRARY):
        total += ARCHIVE.size
        progress(0)
        install_runtime(client, progress)
        completed += ARCHIVE.size
    for asset in files:
        progress(0)
        if not present(asset):
            fetch(client, asset, progress)
            staged.append(asset)
        completed += asset.size
    with downloads:
        check_running()
        for asset in staged:
            publish(asset)
        scan(key)
        _refresh_related(key)


def stop_transfer(key, cancel):
    if cancel:
        files = [] if states[key].get("runtimeOnly") else [CATALOG[key].files[i] for i in removal_indices(key)]
        dependencies = []
        if PORTABLE and key in KITTEN_RUNTIME_MODELS and not any(
                other != key and states.get(other, {}).get("status") in installing | {"paused", "failed"}
                for other in KITTEN_RUNTIME_MODELS):
            dependencies = KITTEN_WHEELS
        if key == "drama3-w4a8":
            dependencies = DRAMA_PARTS
        if key == "yue2":
            dependencies = [YUE_TORCH, YUE_SOURCE]
        runtime = CATALOG[key].audio_runtime
        if runtime and not any(other != key and CATALOG[other].audio_runtime == runtime
                               and state["status"] in installing for other, state in states.items()):
            dependencies = [runtime.archive]
        for asset in files + dependencies:
            part = partial_path(asset)
            check_location(part, CACHE if asset in dependencies else MODEL_ROOT)
            part.unlink(missing_ok=True)
        scan(key)
    elif key in MOSS_VARIANTS and not states[key].get("runtimeOnly"):
        scan(key)
        if states[key]["status"] in ("missing", "partial"):
            states[key] = {**states[key], "status": "paused"}
    else:
        states[key] = {**states[key], "status": "paused", "detail": ""}
    _refresh_related(key)


def transfer(key, action):
    with downloads:
        status = states[key]["status"]
        if action == "download" and status in ("missing", "partial", "runtime", "paused", "failed"):
            if needs_packages(key):
                states[key] = {"status": "queued", "detail": f"正在排队安装 {CATALOG[key].name} 依赖…",
                               "runtimeOnly": states[key].get("runtimeOnly", False)}
            else:
                states[key] = {"status": "queued", "done": states[key].get("done", 0),
                               "runtimeOnly": states[key].get("runtimeOnly", False),
                               "total": sum(f.size for f in CATALOG[key].files)}
            pending.append(key)
            _refresh_related(key)
            downloads.notify()
            return
        if action in ("pause", "cancel"):
            cancel = action == "cancel"
            if status in ("downloading", "checking"):
                states[key] = {**states[key], "status": "cancelling" if cancel else "pausing"}
                interrupted.set()
                return
            if status == "queued":
                pending.remove(key)
                stop_transfer(key, cancel)
                return
            if cancel and status in ("paused", "failed"):
                stop_transfer(key, True)
                return
        raise InstallError("任务状态已变化，请检查模型当前的安装状态。")


def remove(key, confirmed=None):
    # Only verified model files. Never remove a directory, shared runtime or voice data.
    indices = removal_indices(key)
    if confirmed is not None and confirmed != indices:
        raise InstallError("共享文件使用情况已变化，请重新确认删除。")
    files = [CATALOG[key].files[i] for i in indices]
    if not all(present(asset) for asset in files):
        raise InstallError("模型文件已变化，请重新扫描。")
    try:
        for asset in files:
            asset.path.unlink()
    finally:
        scan(key)
        _refresh_related(key)


def worker():
    while True:
        with downloads:
            downloads.wait_for(lambda: pending)
            key = pending.popleft()
            interrupted.clear()
            states[key] = {**states[key], "status": "downloading"}
        try:
            install(key)
        except Exception as error:
            with downloads:
                if interrupted.is_set():
                    try:
                        stop_transfer(key, states[key]["status"] == "cancelling")
                        continue
                    except (OSError, InstallError) as cleanup:
                        error = cleanup
                message = str(error) if isinstance(error, InstallError) else "请检查网络、磁盘空间和目录权限。"
                states[key] = {"status": "failed", "detail": message,
                               "runtimeOnly": states[key].get("runtimeOnly", False)}
                _refresh_related(key)


def stop():
    with downloads:
        pending.clear()
        interrupted.set()


def start():
    for folder in (MODELS_DIR, SETTINGS):
        check_location(folder, folder)
        folder.mkdir(parents=True, exist_ok=True)
    local_keys = [key for key in CATALOG if key not in ONLINE]
    with ThreadPoolExecutor(max_workers=min(4, max(1, os.cpu_count() or 2))) as pool:
        # Avoid hashing the same multi-GB codec in several workers on first launch.
        list(pool.map(scan, (key for key in local_keys if key not in MOSS_VARIANTS)))
    for key in MOSS_VARIANTS:
        scan(key)
    _save_digest_cache()
    threading.Thread(target=worker, daemon=True).start()
