"""Build a Windows online installer from an explicit list of public files."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


HERE = Path(__file__).resolve().parent
PROJECT = HERE.parents[1]
MODULE = Path("modules/voice")
DIST = PROJECT / "dist"
NAME = "DSS-Voice-Windows-x64"
APP_FILES = (
    "config.py", "requirements.txt", "mcp/agent_mcp.py",
    "engines/breeze.py", "engines/kitten.py", "engines/speech.py",
    "server/agent_audio.py", "server/app.py", "server/catalog.py", "server/prepare.py", "server/voices.py",
    "web/index.html", "web/app.js", "web/agent.js", "web/library.js", "web/shared.js",
    "web/studio.js", "web/stream.js", "web/studio.css", "web/font.css", "web/OFL.txt",
)
DOWNLOADS = {
    "uv": (
        "https://files.pythonhosted.org/packages/35/c4/717cd58b8dc78a4637d97f06f0f8327b41a0078b77875ac36e532765603b/uv-0.13.14-py3-none-win_amd64.whl",
        "b52376a09340fb7dd62a62bff6a506477b7fdedc43f93ddc95c746954844b0fc",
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


def build():
    files = {(MODULE / name).as_posix(): public_file(PROJECT / MODULE / name) for name in APP_FILES}
    files[(MODULE / "profile.json").as_posix()] = public_file(HERE / "profile.json")
    files["启动语音室.cmd"] = public_file(PROJECT / "start.cmd").decode().replace("\r\n", "\n").replace("\n", "\r\n").encode()
    files["使用说明.txt"] = public_file(HERE / "使用说明.txt").decode("utf-8-sig").encode("utf-8-sig")
    files["NOTICE.txt"] = public_file(HERE / "NOTICE.txt")
    with ThreadPoolExecutor(max_workers=3) as pool:
        files.update(pool.map(fetch, DOWNLOADS))
    with ZipFile(BytesIO(files.pop("uv"))) as wheel:
        files["tools/uv.exe"] = wheel.read("uv-0.13.14.data/scripts/uv.exe")
        for source, name in (("MIT", "MIT"), ("APACHE", "Apache-2.0")):
            files[f"licenses/uv-{name}.txt"] = wheel.read(f"uv-0.13.14.dist-info/licenses/LICENSE-{source}")

    private = ("estella", "艾斯特拉", "si_siyin", "祀", "dss-souls-data", "8726", "dss_tts",
               "/workspace/", "/users/", "/application/众声", "data:audio/")
    output = BytesIO()
    with ZipFile(output, "w") as archive:
        for name, data in sorted(files.items()):
            if name != "tools/uv.exe":
                content = data.decode("utf-8").casefold().replace("\\", "/")
                if any(word in content for word in private):
                    raise ValueError(f"发布文件包含本机标识或嵌入音频：{name}")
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
    build()
