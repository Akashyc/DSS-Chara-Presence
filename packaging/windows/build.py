"""Build the standalone Windows studio from an explicit file list."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from portable import ASSETS, runtime_files


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
MODULE = Path("modules/voice")
DIST = PROJECT / "dist"
NAME = "DSS-Voice-Windows-x64"
APP_FILES = (
    "config.py", "requirements.txt", "mcp/agent_mcp.py",
    "engines/breeze.py", "engines/breeze_blue.py", "engines/drama.py", "engines/kitten.py", "engines/ming.py",
    "engines/moss.py", "engines/moss_backbone.py", "engines/moss_modules.py", "engines/moss_online.py", "engines/speech.py",
    "engines/music.py", "engines/yue2-requirements.txt", "engines/singing.py", "engines/soulx-requirements.txt",
    "server/agent_audio.py", "server/app.py", "server/catalog.py", "server/prepare.py", "server/voices.py",
    "server/resources.py", "server/tasks.py", "server/session.py", "server/online.py",
    "server/projects.py", "server/tracks.py", "server/moss_assets.py", "server/moss_cloud.py", "server/moss_balance.py",
    "web/index.html", "web/nexus.js", "web/app.js", "web/agent.js", "web/library.js", "web/shared.js", "web/tasks.js",
    "web/studio.js", "web/music.js", "web/online.js", "web/moss-online.js", "web/voice-sync.js", "web/stream.js", "web/projects.js",
    "web/studio.css", "web/font.css", "web/OFL.txt",
)
MOSS_BIN = {
    "moss-stream.exe", "llama.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu.dll", "ggml-cuda.dll",
    "cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll",
}
BREEZE = {
    "data/models/voice/breeze/libbreeze.dll": "e1f8e7441d902ae9fa0a9477477e1a14cc3a76da1920bc4a3b620f5e83cda412",
    "data/models/voice/breeze/LICENSE": "df89273eb9affbff74ec83e30a0ce317a23d10bb598306f2e02b1b265139ef8b",
    "data/models/voice/breeze/THIRD_PARTY_NOTICES.txt": "77828aa08b324806c13eab3f5ade54e5702ea829ebc097fcebaa239f93d1e0a4",
}
DAFEIYU = {
    "data/voices/大肥鱼/ref.wav": "0612d100901e1240b5d30ac8bda3503e562f5680d51caa503eb5f6e54658440f",
    "data/voices/大肥鱼/prompt.txt": "7238a3b60b0726b1555e5c2952ccb581f5eaa1558f039ae6e3f89a8a912270b4",
}
# The four-voice release uses a newer 大肥鱼 recording than the single-voice edition.
FOUR_VOICES = {
    "data/voices/克劳德/ref.wav": "624e4a18a3c8c1caa81e3ccef198a139fa94b6e0ebf873fb5768bec0319ba141",
    "data/voices/克劳德/prompt.txt": "1251b52a3a800a30bae4b8b0544a752e6b63f3f82d29257eebb28cf1fc7204c7",
    "data/voices/哈基米/ref.wav": "3198af0cb047f9d56f077fd9ebe03c036262b431ddeb71e528368eb9475b2de7",
    "data/voices/哈基米/prompt.txt": "c517c3fb776c6919dab25f8acd664cdc4e20e35d0e882f3aefadb08305ed3641",
    "data/voices/大肥鱼/ref.wav": "5ec7ad08878588fec03cabc804ac603ec6d79b26d279e7627f17d5bef75c08a4",
    "data/voices/大肥鱼/prompt.txt": "d177b7776735e0d20e99a493da7e62f696de4ab9d5033d40f3b8fc255bd5aab4",
    "data/voices/龙娘/ref.wav": "7839674230bd4ff07c2c9a1c3a722c61e9c20c7bed558a2fe619f8040a7a2eee",
    "data/voices/龙娘/prompt.txt": "5f564874066541c36f5a28eeca2a8000f37aa8cf75f005964c00c143179d1938",
}
DOWNLOADS = {
    "licenses/antlr4.txt": (
        "https://raw.githubusercontent.com/antlr/antlr4/4.9.3/LICENSE.txt",
        "b1b379fcaf3219593a4c433feb1b35c780bed23fafaae440b1ae2771a9521e3a",
    ),
    "licenses/Breeze-TTS-2.txt": (
        "https://huggingface.co/BreezeBlue/Breeze-TTS-2/raw/3e28c5151381a722f1d8661b4118c298caa77aa4/LICENSE",
        "f158b88cd51473925e1ce8c39f4c7c9e419304ad71371896c4ff18fa1351dca2",
    ),
    "licenses/Kitten-TTS-2.txt": (
        "https://huggingface.co/KittenML/kitten-tts-2/raw/c93cb7c271baa51d9ae8204d5277988906f235a2/LICENSE.md",
        "3be75a42ccf71515b18094f116a2f271ac599334fed980ede7021b4636d01212",
    ),
}


def fetch(name):
    url, digest = DOWNLOADS[name]
    with urlopen(url, timeout=90) as response:
        data = response.read(20 * 1024 * 1024)
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"文件校验失败：{name}")
    return name, data


def public_file(path):
    if path.resolve() != path:
        raise ValueError(f"发布文件不能使用链接：{path.name}")
    data = path.read_bytes()
    if path.suffix == ".py":
        compile(data, path.name, "exec")
    return data


def moss_files():
    folder = ASSETS / ".runtime/moss-native"
    if not folder.exists():
        return
    manifest = json.loads(public_file(folder / "manifest.json"))
    if not isinstance(manifest, dict) or manifest.keys() != MOSS_BIN:
        raise ValueError("MOSS 运行库清单不匹配")
    yield ".runtime/moss-native/manifest.json", json.dumps(manifest, sort_keys=True).encode()
    bridge = json.loads(public_file(folder / "backbone.json"))
    if not isinstance(bridge, dict) or bridge.keys() != {"moss-backbone.dll"}:
        raise ValueError("MOSS 分体版运行库清单不匹配")
    yield ".runtime/moss-native/backbone.json", json.dumps(bridge).encode()
    manifest.update(bridge)
    for name, digest in manifest.items():
        data = public_file(folder / name)
        if sha256(data).hexdigest() != digest:
            raise ValueError(f"MOSS 运行库校验失败：{name}")
        # Locally compiled DLLs may embed the source directory in assertion messages.
        if not name.startswith("cu"):
            binary = data.lower().replace(b"\\", b"/")
            for path in {ASSETS, PROJECT, Path.home()}:
                if any(path.as_posix().encode(enc).lower() in binary for enc in ("utf-8", "utf-16le")):
                    raise ValueError(f"MOSS 运行库含构建机路径：{name}")
        yield f".runtime/moss-native/{name}", data
    for name in ("LICENSE-CUDA.txt", "LICENSE-llama.cpp.txt", "LICENSE-jsonhpp.txt"):
        yield f".runtime/moss-native/{name}", public_file(folder / name)


def build(voices):
    files = {(MODULE / name).as_posix(): public_file(PROJECT / MODULE / name) for name in APP_FILES}
    files[(MODULE / "profile.json").as_posix()] = public_file(HERE / "profile.json")
    files["启动语音室.cmd"] = public_file(PROJECT / "start.cmd").decode().replace("\r\n", "\n").replace("\n", "\r\n").encode()
    files["使用说明.txt"] = public_file(HERE / "使用说明.txt").decode("utf-8-sig").encode("utf-8-sig")
    files["NOTICE.txt"] = public_file(HERE / "NOTICE.txt")
    files.update(moss_files())
    with ThreadPoolExecutor(max_workers=3) as pool:
        files.update(pool.map(fetch, DOWNLOADS))
    if voices:
        files["data/settings/voices.json"] = '{"default":"大肥鱼"}\n'.encode()
    for name, digest in (BREEZE | (voices or {})).items():
        files[name] = public_file(ASSETS / name)
        if sha256(files[name]).hexdigest() != digest:
            raise ValueError(f"分发文件校验失败：{name}")

    private = ("estella", "艾斯特拉", "si_siyin", "祀", "dss-souls-data", "8726", "dss_tts",
               "/workspace/", "/users/", "/application/众声", "data:audio/")
    for name, data in files.items():
        if name.endswith((".dll", ".exe", ".wav")) or name == ".runtime/moss-native/manifest.json":
            continue
        content = data.decode("utf-8").casefold().replace("\\", "/")
        if any(word in content for word in private):
            raise ValueError(f"发布文件包含本机标识或嵌入音频：{name}")
    for name, blob in runtime_files():
        if name in files or not name.startswith(("licenses/", "tools/")):
            raise ValueError(f"运行环境文件冲突：{name}")
        files[name] = blob
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, data in sorted(files.items()):
            archive.writestr(ZipInfo(f"{NAME}/{name}"), data, compress_type=ZIP_DEFLATED, compresslevel=9)
    with ZipFile(output) as archive:
        if archive.testzip() or len(archive.namelist()) != len(files):
            raise ValueError("压缩包校验失败")
    DIST.mkdir(exist_ok=True)
    target = DIST / (NAME + ".zip")
    if target.resolve() != target:
        raise ValueError("请勿使用链接作为输出路径")
    data = output.getvalue()
    # Leave the last complete ZIP intact until the new one is fully written.
    with NamedTemporaryFile(dir=DIST, delete_on_close=False) as staged:
        staged.write(data)
        staged.close()
        Path(staged.name).replace(target)
    print(target, len(data), sha256(data).hexdigest(), sep="\n")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    edition = parser.add_mutually_exclusive_group()
    edition.add_argument("--dafeiyu", dest="voices", action="store_const", const=DAFEIYU,
                         help="仅带原版大肥鱼的参考音和逐字稿")
    edition.add_argument("--four-voices", dest="voices", action="store_const", const=FOUR_VOICES,
                         help="带克劳德、哈基米、大肥鱼、龙娘的参考音和逐字稿，默认大肥鱼")
    build(parser.parse_args().voices)
