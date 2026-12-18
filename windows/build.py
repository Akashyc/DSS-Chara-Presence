"""Build a Windows online installer from an explicit list of public files."""
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from urllib.request import urlopen
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo


HERE = Path(__file__).resolve().parent
APP = HERE.parent / "tts-demo"
DIST = HERE.parent / "dist"
NAME = "DSS-Voice-Windows-x64"
APP_FILES = (
    "agent_audio.py", "agent_mcp.py", "breeze.py", "catalog.py", "prepare.py",
    "server.py", "speech.py", "voices.py", "requirements.txt",
    "web/index.html", "web/studio.css", "web/studio.js", "web/stream.js", "web/font.css", "web/OFL.txt",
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


def section(text, start, end, replacement=""):
    """Limit edits to the release copy. Changed source boundaries must fail the build."""
    if text.count(start) != 1:
        raise ValueError(f"请核对发布边界：{start}")
    left = text.index(start)
    right = text.index(end, left + len(start))
    return text[:left] + replacement + text[right:]


def public_source(name):
    path = APP / name
    if path.resolve() != path:
        raise ValueError(f"跳过链接文件：{name}")
    text = path.read_text(encoding="utf-8")
    if name == "voices.py":
        text = section(text, "ESTELLA =", "MAX_AUDIO =", "NAMES = {}\n")
        text = section(text, '    if key == "estella"', "    path, prompt =")
    elif name == "speech.py":
        text = text[:text.index("\n\ndef sample_path(")]
        text = text.replace('data.get("voice", voices.DEFAULT)', 'data.get("voice")')
    elif name == "server.py":
        text = text.replace("release_kitten, sample_path, synthesize", "release_kitten, synthesize")
        text = section(text, "SAMPLES = ", "FILES = ")
        text = section(text, '        saved = "breeze-q8"', "\n", "        saved = None")
        text = section(text, "def has_sample(", "    default = items",
                       "def example():\n    items = voices.available()\n")
        text = section(text, "    for key, info in catalog.items():", '    return {"catalog"')
        text = section(text, "        if self.path in SAMPLES:", '        self.reply(404, "没有这个资源。")')
        # A second launch may only open the service belonging to this extracted folder.
        text = text.replace('URL + "/api/example"', 'URL + "/api/models"')
        text = text.replace('.get("models") == MODELS', '.get("mcp") == library()["mcp"]')
    elif name == "catalog.py":
        text = text.replace(' / ".runtime"', ' / "data"')
    elif name == "breeze.py":
        # The Windows DLL fails on UTF-8 absolute paths. The launcher sets cwd to the unpacked folder.
        text = section(text, "str(CATALOG[model].files[0].path)", ".encode()",
                       "os.path.relpath(CATALOG[model].files[0].path)")
    elif name == "web/index.html":
        text = text.replace("tts-demo / start.cmd", "启动语音室.cmd")
    elif name == "web/studio.js":
        text = text.replace("dss_tts", "dss_voice_demo")
    if name in ("server.py", "agent_mcp.py", "web/index.html"):
        text = text.replace("8726", "8727")
    if name.endswith(".py"):
        compile(text, name, "exec")
    return text.encode("utf-8")


def build():
    files = {"app/" + name: public_source(name) for name in APP_FILES}
    files["启动语音室.cmd"] = (HERE / "start.cmd").read_text(encoding="utf-8").replace("\n", "\r\n").encode()
    files["使用说明.txt"] = (HERE / "使用说明.txt").read_text(encoding="utf-8").encode("utf-8-sig")
    files["NOTICE.txt"] = (HERE / "NOTICE.txt").read_text(encoding="utf-8").encode()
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
    target.write_bytes(data)
    print(target, len(data), sha256(data).hexdigest(), sep="\n")


if __name__ == "__main__":
    build()
