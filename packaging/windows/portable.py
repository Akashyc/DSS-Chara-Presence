"""Assemble a relocatable CPython runtime from the project's verified Windows install."""
import base64
from hashlib import sha256
from importlib import metadata
from pathlib import Path
import subprocess
import sys

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name


ROOT = Path(__file__).resolve().parents[2]
ASSETS = ROOT
# Linked development checkouts share only the project's verified runtime and release inputs.
if (ROOT / ".git").is_file() and ROOT.parent.name == "worktrees":
    common = Path(subprocess.check_output(
        ["git", "rev-parse", "--path-format=absolute", "--git-common-dir"], cwd=ROOT, text=True).strip())
    if ROOT.parent == common.parent / ".runtime/worktrees" and common.name == ".git":
        ASSETS = common.parent
PYTHON = Path(sys.base_prefix).resolve()
SITE = Path(sys.prefix).resolve() / "Lib/site-packages"
EXCLUDE = {"__pycache__", "tests", "test", "benchmarks"}
INSTALL_METADATA = {"direct_url.json", "INSTALLER", "REQUESTED", "RECORD", "uv_cache.json", "uv_build.json"}


def dependencies(requirements):
    installed = {canonicalize_name(d.name): d for d in metadata.distributions(path=[str(SITE)])}
    queue = list(requirements)
    packages = {}
    seen = set()
    while queue:
        req = queue.pop()
        name = canonicalize_name(req.name)
        dist = installed.get(name)
        if not dist or req.url or not req.specifier.contains(dist.version, prereleases=True):
            raise ValueError(f"请先在项目环境安装 {req}")
        packages[name] = dist
        for extra in req.extras | {""}:
            if (name, extra) in seen:
                continue
            seen.add((name, extra))
            for dep in map(Requirement, dist.requires or ()):
                if not dep.marker or dep.marker.evaluate({"extra": extra}):
                    queue.append(dep)
    return packages


def interpreter_files():
    for name in ("python.exe", "python312.dll", "python3.dll", "vcruntime140.dll",
                 "vcruntime140_1.dll", "LICENSE.txt", "BUILD"):
        yield PYTHON / name
    for path in sorted((PYTHON / "DLLs").iterdir()):
        if path.suffix in (".pyd", ".dll") and not path.name.startswith(("_test", "_tkinter", "tcl86", "tk86")):
            yield path
    for path in sorted((PYTHON / "Lib").rglob("*")):
        if path.suffix in (".py", ".txt", ".css") and not (
            {"site-packages", "idlelib", "turtledemo", "tkinter", "ensurepip"} | EXCLUDE
        ).intersection(path.relative_to(PYTHON).parts):
            yield path


def ship(entry):
    if entry.is_absolute() or ".." in entry.parts:
        return False  # Console scripts point to the original virtual environment.
    if entry.parts[0].endswith(".dist-info"):
        return entry.name not in INSTALL_METADATA
    if EXCLUDE.intersection(entry.parts):
        return False
    return entry.suffix.lower() not in {
        ".pyc", ".pyo", ".lib", ".pdb", ".exe", ".bat", ".cmd", ".ps1",
        ".wav", ".flac", ".mp3", ".ogg", ".onnx",
    }


def runtime_files():
    if (sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32
            or SITE != ASSETS / ".runtime/venv/Lib/site-packages"
            or PYTHON.parent != ASSETS / ".runtime/python"):
        raise ValueError("便携版请用项目内的 Windows x64 Python 3.12 和 .runtime/venv 构建。")

    spec = (ROOT / "modules/voice/requirements.txt").read_text(encoding="utf-8")
    roots = [Requirement(line) for line in spec.splitlines() if line.strip()]
    base = dependencies(r for r in roots if canonicalize_name(r.name) != "kittenml")
    full = dependencies(roots)
    # These two releases are source-only. Recipients do not need a build environment.
    for name in ("docopt", "antlr4-python3-runtime"):
        base[name] = full[name]
    if "kittenml" not in full or {"kittenml", "torch"} & base.keys():
        raise ValueError("请检查 Kitten 依赖拆分。")
    packages = [base[name] for name in sorted(base)]
    yield "tools/kitten-requirements.txt", "".join(
        f"{name}=={full[name].version}\n" for name in sorted(full.keys() - base.keys())
    ).encode("ascii")
    yield "licenses/python-packages.txt", "".join(
        f"{d.name}=={d.version}   https://pypi.org/project/{d.name}/{d.version}/\n" for d in packages
    ).encode()
    prefix = "tools/python/"
    # Isolate the server, its spawned workers and MCP from the host's Python installation.
    yield prefix + "python312._pth", b".\nDLLs\nLib\nLib\\site-packages\n..\\..\nimport site\n"
    for path in interpreter_files():
        if path.resolve() != path:
            raise ValueError(f"解释器目录包含链接：{path}")
        yield prefix + path.relative_to(PYTHON).as_posix(), path.read_bytes()
    for dist in packages:
        if not dist.files:
            raise ValueError(f"缺少 {dist.name} 的安装清单")
        for entry in sorted(dist.files):
            if not ship(entry):
                continue
            path = SITE / entry
            if path.resolve() != path or not entry.hash or entry.hash.mode != "sha256":
                raise ValueError(f"不能验证依赖文件：{entry}")
            blob = path.read_bytes()
            digest = base64.urlsafe_b64encode(sha256(blob).digest()).rstrip(b"=").decode()
            if digest != entry.hash.value:
                raise ValueError(f"依赖文件与安装清单不符：{entry}")
            yield prefix + "Lib/site-packages/" + str(entry), blob
