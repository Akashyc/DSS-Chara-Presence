"""One-time model downloads for the local demo."""
import os
from pathlib import Path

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
