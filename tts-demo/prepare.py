"""One-time model downloads for the local demo."""
import hashlib
import io
import os
import urllib.request
import zipfile
from pathlib import Path

from breeze import FOLDER, WEIGHTS

root = Path(__file__).resolve().parents[1] / ".runtime"
os.environ.update(HF_HOME=str(root / "hf"), HF_HUB_DISABLE_TELEMETRY="1",
                  HF_HUB_DISABLE_XET="1", HF_HUB_DOWNLOAD_TIMEOUT="120",
                  HF_HUB_OFFLINE="0", HF_HUB_DISABLE_SYMLINKS_WARNING="1")
from huggingface_hub import hf_hub_download, snapshot_download

kitten = root / "kitten-tts-2"
files = ["config.json", "LICENSE.md", "lm/config.json", "lm/tokenizer.json",
         "lm/tokenizer_config.json", "lm/added_tokens.json", "lm/generation_config.json",
         "lm/merges.txt", "lm/special_tokens_map.json", "lm/vocab.json", "lm/model-ternary.safetensors",
         "speaker/model.safetensors", "speaker/LICENSE"]
if not all((kitten / name).is_file() for name in files):
    snapshot_download("KittenML/kitten-tts-2", local_dir=kitten, allow_patterns=files,
                      revision="c93cb7c271baa51d9ae8204d5277988906f235a2")
decoder = ("ResembleAI/chatterbox-turbo", "s3gen_meanflow.safetensors")
try:
    hf_hub_download(*decoder, local_files_only=True)
except FileNotFoundError:
    hf_hub_download(*decoder)

FOLDER.mkdir(exist_ok=True)
release = "breeze-tts-2-v0.1.7-windows-x64-vulkan"
if not (FOLDER / "libbreeze.dll").is_file():
    url = "https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/download/v0.1.7/"
    with urllib.request.urlopen(url + release + ".zip", timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != "63fb117e5c6b04e33ac513d6ca80c621d01bdbdebcf7a8486f872d181ae3c88f":
        raise RuntimeError("Breeze 推理库校验失败。")
    with zipfile.ZipFile(io.BytesIO(data)) as bundle:
        for name in ("LICENSE", "THIRD_PARTY_NOTICES.txt", "libbreeze.dll"):
            (FOLDER / name).write_bytes(bundle.read(release + "/" + name))

digests = {
    "breeze-q8": "a02bcc4b69b0601032727f8040c4942149b1b73aa0f69022fe5aaa6a8f0ef879",
    "breeze-q6": "0eb51de6cbccd54b1c408198797254ac46b3cbd55ca1174c630eaac6d01064d3",
}
for key, filename in WEIGHTS.items():
    path = FOLDER / filename
    if not path.is_file():
        hf_hub_download("HoppouAI/Breeze-TTS-2.cpp", filename, local_dir=FOLDER,
                        revision="e4fae6493ffb8bbeacc402d1b36f18dfa18fc8d5")
    with path.open("rb") as model:
        if hashlib.file_digest(model, "sha256").hexdigest() != digests[key]:
            raise RuntimeError(f"{filename} 校验失败。")
