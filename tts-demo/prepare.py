"""One-time model downloads for the local demo."""
import hashlib
import os
import shutil
import tarfile
import urllib.request
from pathlib import Path

root = Path(__file__).resolve().parents[1] / ".runtime"
os.environ.update(HF_HOME=str(root / "hf"), HF_HUB_DISABLE_TELEMETRY="1",
                  HF_HUB_DISABLE_XET="1", HF_HUB_DOWNLOAD_TIMEOUT="120",
                  HF_HUB_OFFLINE="0", HF_HUB_DISABLE_SYMLINKS_WARNING="1")
from huggingface_hub import hf_hub_download, snapshot_download

kokoro = "kokoro-int8-multi-lang-v1_1"
if not all((root / kokoro / name).exists() for name in
           ("model.int8.onnx", "tokens.txt", "voices.bin", "lexicon-zh.txt", "lexicon-us-en.txt",
            "date-zh.fst", "number-zh.fst", "phone-zh.fst")):
    archive = root / "kokoro.tar.bz2"
    url = f"https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/{kokoro}.tar.bz2"
    with urllib.request.urlopen(url, timeout=120) as response, archive.open("wb") as out:
        shutil.copyfileobj(response, out)
    with archive.open("rb") as file:
        if hashlib.file_digest(file, "sha256").hexdigest() != "259c9c8bc906d6078e4e0570421885dabb68b539c2f970fcbb890a58eeaf3e9c":
            raise RuntimeError("Kokoro 校验失败，请重新运行。")
    with tarfile.open(archive) as tar:
        tar.extractall(root, filter="data")
    archive.unlink()

kitten = root / "kitten-tts-2"
files = ["config.json", "LICENSE.md", "lm/config.json", "lm/tokenizer.json",
         "lm/tokenizer_config.json", "lm/added_tokens.json", "lm/generation_config.json",
         "lm/merges.txt", "lm/special_tokens_map.json", "lm/vocab.json", "lm/model-ternary.safetensors",
         "speaker/model.safetensors", "speaker/LICENSE", "voices/voices.json",
         "voices/zh_chinese.wav", "voices/zh_chinese.npz"]
if not all((kitten / name).is_file() for name in files):
    snapshot_download("KittenML/kitten-tts-2", local_dir=kitten, allow_patterns=files,
                      revision="c93cb7c271baa51d9ae8204d5277988906f235a2")
decoder = ("ResembleAI/chatterbox-turbo", "s3gen_meanflow.safetensors")
try:
    hf_hub_download(*decoder, local_files_only=True)
except FileNotFoundError:
    hf_hub_download(*decoder)
