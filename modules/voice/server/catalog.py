"""Pinned files and hardware guidance for the local speech library."""
from pathlib import Path
from typing import NamedTuple

from ..config import CACHE, MODELS_DIR, PROJECT

FOLDER = MODELS_DIR / "breeze"
KITTEN = MODELS_DIR / "kitten-tts-2"
DRAMA = MODELS_DIR / "drama-3-w4a8"
DRAMA_ENV = PROJECT / ".runtime/drama3-v1.5.2"
DRAMA_PYTHON = DRAMA_ENV / "runtime/python/python.exe"
HUB = MODELS_DIR / "hf" / "hub"
DECODER = HUB / "models--ResembleAI--chatterbox-turbo"
DECODER_REV = "749d1c1a46eb10492095d68fbcf55691ccf137cd"
BREEZE_URL = "https://huggingface.co/HoppouAI/Breeze-TTS-2.cpp/resolve/e4fae6493ffb8bbeacc402d1b36f18dfa18fc8d5/"
KITTEN_URL = "https://huggingface.co/KittenML/kitten-tts-2/resolve/c93cb7c271baa51d9ae8204d5277988906f235a2/"


class Asset(NamedTuple):
    path: Path
    size: int
    sha256: str
    url: str


# Drama3 Studio v1.5.2, model-download-catalog.json and release-parts.json.
DRAMA_URL = "https://huggingface.co/fishaudio/drama-3/resolve/e0a9218aa48888270f06ef1ed9ea67622c0e17d2/"
DRAMA_RELEASE = "https://github.com/nkxx188/Drama3-Studio/releases/download/v1.5.2/"
DRAMA_FILES = [
    Asset(DRAMA / name, size, sha, url + name)
    for name, size, sha, url in (
        ("drama3_w4a8experts_bf16.safetensors", 24603565376,
         "18fea6b8194f03c639098c93db5e4fc886e190e6b08e6eb69f9501f9703d7274",
         "https://huggingface.co/PedroMarinhoDev/Drama-3-ComfyUI/resolve/9063c072019aa578895e51adb5489c6cd2c834b0/"),
        ("codec.pth", 1871099728, "74fc41c5a7151c6f350af8bd7e5d6e3accfcc7f3dfbfac23afd35af07052bb2f", DRAMA_URL),
        ("config.json", 5535, "4b13a31b504cf54181f52df5bbb27604f5cc4b77b6e90a12ab85d62e0d70b693", DRAMA_URL),
        ("tokenizer.json", 20791070, "0e9b9db76b2f0389b04b6ef057a2ac3b89100b7e96f2dd7034d19580a09654d6", DRAMA_URL),
        ("control-head.safetensors", 4240, "42f78f0f377f0e6d29f0a2efe2d2e7c1a6d72f7326bd4345921a672182d29f53",
         "https://raw.githubusercontent.com/nkxx188/Drama3-Studio/v1.5.2/src/drama_low_vram/data/"),
    )
]
DRAMA_PARTS = [
    Asset(CACHE / "drama3" / name, size, sha, DRAMA_RELEASE + name)
    for name, size, sha in (
        ("Drama3-Studio-v1.5.2-Windows-NVIDIA.zip.001", 1992294400,
         "5cc58c0c923952d4506fcead0d5eb0fe2ba4e9837b6622c3d26ed63bf9dab916"),
        ("Drama3-Studio-v1.5.2-Windows-NVIDIA.zip.002", 1992294400,
         "75ed67874a5955a1403f76d32e1464f6521e6be3741e0504c0feb6a27ea039ea"),
        ("Drama3-Studio-v1.5.2-Windows-NVIDIA.zip.003", 1576403424,
         "08bffed32369159d1f2d31f0a991a2e197e0e321e5498f31aaef02ccbbcd3959"),
    )
]


RELEASE = "breeze-tts-2-v0.1.7-windows-x64-vulkan"
ARCHIVE = Asset(FOLDER / (RELEASE + ".zip"), 72930161,
                "63fb117e5c6b04e33ac513d6ca80c621d01bdbdebcf7a8486f872d181ae3c88f",
                f"https://github.com/HoppouAI/Breeze-TTS-2.cpp/releases/download/v0.1.7/{RELEASE}.zip")
LIBRARY = Asset(FOLDER / "libbreeze.dll", 59491188,
                "e1f8e7441d902ae9fa0a9477477e1a14cc3a76da1920bc4a3b620f5e83cda412", ARCHIVE.url)

# Use the resumable model downloader for the installer and large Windows wheels.
KITTEN_WHEELS = [
    Asset(CACHE / "wheels" / name, size, sha, "https://files.pythonhosted.org/packages/" + folder + "/" + name)
    for name, size, sha, folder in (
        ("uv-0.13.14-py3-none-win_amd64.whl", 16153375,
         "b52376a09340fb7dd62a62bff6a506477b7fdedc43f93ddc95c746954844b0fc",
         "35/c4/717cd58b8dc78a4637d97f06f0f8327b41a0078b77875ac36e532765603b"),
        ("torch-2.16.0-cp312-cp312-win_amd64.whl", 132153894,
         "72066914976cd55cb3a56e4f82674f01683fcfb1e53d3403565ee5720b93d893",
         "42/8d/a341a018b7f9d8ec5b67ae629936ace318968cd58b7cd0687388ca8adec0"),
        ("llvmlite-0.50.0-cp312-cp312-win_amd64.whl", 41865553,
         "c20595cc3a76e3c85140fdafbf9246c732ddf8e0e646ba2f4e4881f87567300d",
         "64/70/f395702c20b514363061055b5bdebe3513e544139e6d412a5c86e8ea0b30"),
        ("scipy-1.18.1-cp312-cp312-win_amd64.whl", 36658278,
         "5e4d44984abc0020154ea81b247adeddcc3ac5527b975ff798bd1ba0adc513c2",
         "39/e7/979fd14e75008623df31ba70d6bb144700f68feadcea042021c06a05bf82"),
        ("resemble_perth-1.0.1-py3-none-any.whl", 34404578,
         "65e9c37531b1a128a4a56226b75dece4521683cf3611b0b2a5ffe234f00c9342",
         "77/cc/73226dd776f8e9c2975f64f4efc22988fb37e5b185ba5cccd6f2e7196954"),
    )
]

# Shared by the installer, manual download links and offline inference.
KITTEN_FILES = [
    Asset(KITTEN / name, size, sha, KITTEN_URL + name)
    for name, size, sha in (
        ("config.json", 2435, "1b9ec1e0fe936b6233c0f25a984af52b1860f1704a7ad725f1d6aaa114a52599"),
        ("LICENSE.md", 12462, "3be75a42ccf71515b18094f116a2f271ac599334fed980ede7021b4636d01212"),
        ("lm/added_tokens.json", 157239, "f757d3b2e5381b23765a7177bb76afd6f44f3ac8e9eb585fc39333e4769001f3"),
        ("lm/config.json", 1359, "91378d01ae13755f130e3b714abfe57e8a48d15a88fc0d3a1414f30af76d3f2b"),
        ("lm/generation_config.json", 214, "d3e057bbca66b92f33a8bdc6a1301014e0e4ab69b3b3fd2e442d9fe0c69f3431"),
        ("lm/merges.txt", 1671853, "8831e4f1a044471340f7c0a83d7bd71306a5b867e95fd870f74d0c5308a904d5"),
        ("lm/model-ternary.safetensors", 954467780, "ca8b3b79f405d809829691fce021d17ed8f80c48725ed58e3be619e2a5a2098e"),
        ("lm/special_tokens_map.json", 450, "a67cddf2259d77b5021cfa9a5608e60779f19c4828567b2ae46604f23fc0c569"),
        ("lm/tokenizer_config.json", 1166768, "ce07c343b7bb1d9b822475beb46e39b3883706bfb5bbc3d080142ccd321beea3"),
        ("lm/tokenizer.json", 12649770, "99644fcf19a9aff57b247b4e56fffe878c65d9c230d21a46caf9acf8f54d31d7"),
        ("lm/vocab.json", 2776833, "ca10d7e9fb3ed18575dd1e277a2579c16d108e32f27439684afa0e10b1440910"),
        ("speaker/LICENSE", 1061, "14d7016ad68e7394d6e6b78d96cc2ae431c905287b89674cfdf021e79e62b8ba"),
        ("speaker/model.safetensors", 17418240, "c435292860671aa96e94bd19fcea055241c8ef05548e1e441a659b2bfd79fad5"),
    )
]
KITTEN_FILES.append(Asset(
    DECODER / "snapshots" / DECODER_REV / "s3gen_meanflow.safetensors", 1064875036,
    "d65cb687a2ed581ee6cc297e919ffefa63386944f42364ae13b78a594945514f",
    f"https://huggingface.co/ResembleAI/chatterbox-turbo/resolve/{DECODER_REV}/s3gen_meanflow.safetensors"))


class Model(NamedTuple):
    name: str
    advice: str
    hardware: str
    files: list[Asset]
    experimental: bool = False


def breeze(variant, size, sha, free_vram, advice):
    name = f"breeze-tts-2-{variant.lower()}.gguf"
    return Model("Breeze " + variant, advice, f"8 线程 CPU · 16 GB 内存 · 空闲显存 {free_vram} GB",
                 [Asset(FOLDER / name, size, sha, BREEZE_URL + name)], "-dd" in variant)


# Free VRAM includes headroom over the upstream weight estimates. These are not hard limits.
CATALOG = {
    "breeze-q8": breeze("Q8_0", 3568844480, "a02bcc4b69b0601032727f8040c4942149b1b73aa0f69022fe5aaa6a8f0ef879",
                        5, "日常对白首选，兼顾音质和速度。"),
    "breeze-q6": breeze("Q6_K", 3069969664, "0eb51de6cbccd54b1c408198797254ac46b3cbd55ca1174c630eaac6d01064d3",
                        4, "适合同时运行桌面角色，给渲染留出显存。"),
    "breeze-q4": breeze("Q4_K", 2538909376, "483418fbbb438f5f1c08dbe2b017e42db0f1d126765cd3f772d8622a30a4915c",
                        3.5, "常规版中体积最小，适合显存紧张时使用。"),
    "breeze-f16": breeze("F16", 6279630784, "db740cd464d75f2635a891586f083c5b466fd63542bebd957fe7890324b04c35",
                         8, "高精度音质参照，适合细听音色和气息。"),
    "kitten": Model("KittenTTS 2", "适合没有独显或希望把显卡留给其他程序的电脑。",
                    "8 线程 CPU · 16 GB 内存 · 无需独显", KITTEN_FILES),
    "drama3-w4a8": Model("Drama 3 W4A8", "角色配音，可在台词中加入 [laughs] 或 [sighs]。首次另装 5.56 GB 运行库。",
                         "Windows x64 · 32 GB 内存 · NVIDIA RTX 8 GB 显存", DRAMA_FILES, True),
    "breeze-q8-dd4": breeze("Q8_0-dd4", 3401072320, "5248f348388cb7fd904a8bde3e65383a0fbc562d2fe48d7c375cf17372d3751b",
                            5, "使用 4 位深度解码器，适合对比 Q8_0 的短句速度。"),
    "breeze-q8-dd2": breeze("Q8_0-dd2", 3322429120, "c43155fdd783e459f84c78b88f6cd91e833cf8b54649f289de7825139ee2d1c9",
                            4.5, "使用 2 位深度解码器，适合测试短句的音色变化。"),
    "breeze-q4-dd2": breeze("Q4_K-dd2", 2460266176, "6d675f8c1ce43bdd368489e9c9f52a725e9ede23e3bbf338ec5c9c31d8169cf0",
                            3.5, "体积最小的实验版，适合低显存短对白测试。"),
}
MODELS = {key: model.name for key, model in CATALOG.items()}
