"""Build the standalone Windows studio from an explicit file list."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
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
    "engines/speech.py",
    "engines/music.py", "engines/yue2-requirements.txt", "engines/singing.py", "engines/soulx-requirements.txt",
    "server/agent_audio.py", "server/app.py", "server/catalog.py", "server/prepare.py", "server/voices.py",
    "server/resources.py", "server/tasks.py", "server/session.py", "server/online.py",
    "web/index.html", "web/app.js", "web/agent.js", "web/library.js", "web/shared.js", "web/tasks.js",
    "web/studio.js", "web/music.js", "web/online.js", "web/voice-sync.js", "web/stream.js",
    "web/studio.css", "web/font.css", "web/OFL.txt",
)
BREEZE = {
    "data/models/voice/breeze/libbreeze.dll": "e1f8e7441d902ae9fa0a9477477e1a14cc3a76da1920bc4a3b620f5e83cda412",
    "data/models/voice/breeze/LICENSE": "df89273eb9affbff74ec83e30a0ce317a23d10bb598306f2e02b1b265139ef8b",
    "data/models/voice/breeze/THIRD_PARTY_NOTICES.txt": "77828aa08b324806c13eab3f5ade54e5702ea829ebc097fcebaa239f93d1e0a4",
}
DAFEIYU = {
    "data/voices/大肥鱼/ref.wav": "0612d100901e1240b5d30ac8bda3503e562f5680d51caa503eb5f6e54658440f",
    "data/voices/大肥鱼/prompt.txt": "7238a3b60b0726b1555e5c2952ccb581f5eaa1558f039ae6e3f89a8a912270b4",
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


def build(dafeiyu):
    files = {(MODULE / name).as_posix(): public_file(PROJECT / MODULE / name) for name in APP_FILES}
    files[(MODULE / "profile.json").as_posix()] = public_file(HERE / "profile.json")
    files["启动语音室.cmd"] = public_file(PROJECT / "start.cmd").decode().replace("\r\n", "\n").replace("\n", "\r\n").encode()
    files["使用说明.txt"] = public_file(HERE / "使用说明.txt").decode("utf-8-sig").encode("utf-8-sig")
    files["NOTICE.txt"] = public_file(HERE / "NOTICE.txt")
    with ThreadPoolExecutor(max_workers=3) as pool:
        files.update(pool.map(fetch, DOWNLOADS))
    if dafeiyu:
        files["data/settings/voices.json"] = '{"default":"大肥鱼"}\n'.encode()
    for name, digest in (BREEZE | DAFEIYU if dafeiyu else BREEZE).items():
        files[name] = public_file(ASSETS / name)
        if sha256(files[name]).hexdigest() != digest:
            raise ValueError(f"分发文件校验失败：{name}")

    private = ("estella", "艾斯特拉", "si_siyin", "祀", "dss-souls-data", "8726", "dss_tts",
               "/workspace/", "/users/", "/application/众声", "data:audio/")
    for name, data in files.items():
        if name.endswith((".dll", ".wav")):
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
    parser.add_argument("--dafeiyu", action="store_true", help="仅带经校验的大肥鱼参考音和逐字稿，设为默认音色")
    build(parser.parse_args().dafeiyu)
