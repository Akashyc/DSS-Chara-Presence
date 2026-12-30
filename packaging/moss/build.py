"""Run with Python 3.12 in an x64 VS 2022 developer shell with CMake, Ninja and CUDA_PATH (12.9)."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
RUNTIME = HERE.parents[1] / ".runtime"
WORK = RUNTIME / "moss-build"
DEST = RUNTIME / "moss-native"
REV = "019bda336bfa5d0546fffdde24d8b24546da82c8"
SOURCE = WORK / f"llama.cpp-{REV}"
ARCHIVE = WORK / "llama.zip"
SHA256 = "5dbdc9cd2553d55164daf81579983b21616bac91a70c31f1cd584fc5b39faf7a"
BRIDGE_URL = ("https://raw.githubusercontent.com/OpenMOSS/MOSS-TTS/"
              "6d24d68d3cb785c9ce8b627e18e1ae83c162c7f0/moss_tts_delay/llama_cpp/backbone_bridge.c")
BRIDGE_SHA256 = "c68b089e2fdd821264e1aa57407a76db01913b3e3ac9fc3af6765f3283bd50e6"


def sha256(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def prepare():
    WORK.mkdir(parents=True, exist_ok=True)
    if not ARCHIVE.exists():
        subprocess.run(["curl.exe", "-fsSL", "--retry", "2", "-o", ARCHIVE,
                        f"https://codeload.github.com/OpenMOSS/llama.cpp/zip/{REV}"], check=True)
    if sha256(ARCHIVE) != SHA256:
        raise ValueError("OpenMOSS source archive checksum mismatch")
    with ZipFile(ARCHIVE) as archive:
        if not SOURCE.exists():
            archive.extractall(WORK)
        # Keep assertions without embedding the build machine's absolute paths in DLLs.
        for name in ("ggml/include/ggml.h", "ggml/src/ggml-cuda/common.cuh"):
            header = SOURCE / name
            data = archive.read(f"{SOURCE.name}/{name}").replace(b"__FILE__", b"__func__")
            if header.read_bytes() != data:
                header.write_bytes(data)
        tools = SOURCE / "tools/tts"
        if (tools / "moss-tts.cpp").read_bytes() != archive.read(f"{SOURCE.name}/tools/tts/moss-tts.cpp"):
            raise ValueError("Expected unmodified upstream MOSS sampler")
    shutil.copyfile(HERE / "worker.cpp", tools / "worker.cpp")
    (tools / "CMakeLists.txt").write_text(
        "add_executable(moss-stream worker.cpp)\n"
        "target_link_libraries(moss-stream PRIVATE llama common)\n"
        "target_compile_features(moss-stream PRIVATE cxx_std_17)\n", encoding="ascii")


def build_bridge():
    source = WORK / "backbone_bridge.c"
    if not source.exists():
        subprocess.run(["curl.exe", "-fsSL", "--retry", "2", "-o", source, BRIDGE_URL], check=True)
    if sha256(source) != BRIDGE_SHA256:
        raise ValueError("OpenMOSS bridge source checksum mismatch")
    exports = ("create", "decode_embd", "decode_embd_batch", "get_embeddings", "get_logits",
               "n_embd", "n_vocab", "clear_kv", "free")
    name = "moss-backbone.dll"
    subprocess.run(["cl.exe", "/O2", "/LD", "/MD", "/utf-8", "/std:c17", f"/I{SOURCE / 'include'}",
                    f"/I{SOURCE / 'ggml/include'}", source.name, "build/src/llama.lib", "/link",
                    f"/OUT:{name}", *(f"/EXPORT:bridge_{item}" for item in exports)], cwd=WORK, check=True)
    shutil.copyfile(WORK / name, DEST / name)
    (DEST / "backbone.json").write_text(json.dumps({name: sha256(DEST / name)}), encoding="ascii")


def build():
    cuda = Path(os.environ["CUDA_PATH"]).resolve()
    os.environ["PATH"] = str(cuda / "bin") + os.pathsep + os.environ["PATH"]
    prepare()
    subprocess.run(["cmake", "-S", SOURCE.name, "-B", "build", "-G", "Ninja",
                    "-DGGML_CUDA=ON", "-DCMAKE_CUDA_ARCHITECTURES=120-real", "-DCMAKE_BUILD_TYPE=Release",
                    "-DLLAMA_CURL=OFF", "-DLLAMA_OPENSSL=OFF", "-DGGML_NATIVE=OFF", "-DLLAMA_BUILD_TESTS=OFF",
                    "-DLLAMA_BUILD_EXAMPLES=OFF", "-DLLAMA_BUILD_SERVER=OFF"], cwd=WORK, check=True)
    subprocess.run(["cmake", "--build", "build", "--target", "moss-stream", "-j", "8"], cwd=WORK, check=True)
    DEST.mkdir(exist_ok=True)
    manifest = {}
    for folder, names in (
        (WORK / "build/bin", ("moss-stream.exe", "llama.dll", "ggml.dll", "ggml-base.dll", "ggml-cpu.dll", "ggml-cuda.dll")),
        (cuda / "bin", ("cublas64_12.dll", "cublasLt64_12.dll", "cudart64_12.dll")),
    ):
        for name in names:
            shutil.copyfile(folder / name, DEST / name)
            manifest[name] = sha256(DEST / name)
    shutil.copyfile(SOURCE / "LICENSE", DEST / "LICENSE-llama.cpp.txt")
    shutil.copyfile(SOURCE / "licenses/LICENSE-jsonhpp", DEST / "LICENSE-jsonhpp.txt")
    shutil.copyfile(cuda / "LICENSE", DEST / "LICENSE-CUDA.txt")
    (DEST / "manifest.json").write_text(json.dumps(manifest, sort_keys=True, indent=2), encoding="ascii")
    build_bridge()


if __name__ == "__main__":
    build()
