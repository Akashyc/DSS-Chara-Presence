"""Pinned local assets and supported online speech models."""
from pathlib import Path
from typing import NamedTuple

from ..config import CACHE, MODELS_DIR, MUSIC_DIR, PROJECT
from .moss_assets import BACKBONE_FILES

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


MOSS = MODELS_DIR / "moss-tts-q4km"
MOSS_ENV = PROJECT / ".runtime/moss-native"
MOSS_GGUF = "https://www.modelscope.cn/models/openmoss/MOSS-TTS-GGUF/resolve/96b9a2c8d986a14686c28695f5b472addc261800/"
MOSS_CODEC = "https://www.modelscope.cn/models/openmoss/MOSS-Audio-Tokenizer/resolve/255aa1aefa90aad938bceba364e78969e9e2573b/"
MOSS_PROCESSOR = ("https://raw.githubusercontent.com/OpenMOSS/MOSS-TTS/"
                  "6d24d68d3cb785c9ce8b627e18e1ae83c162c7f0/moss_tts_delay/llama_cpp/")
MOSS_SPLIT_SHARED = [Asset(MOSS / name, size, sha, url) for name, size, sha, url in BACKBONE_FILES]
MOSS_SHARED = [
    Asset(MOSS / folder / name, size, sha, url + name)
    for folder, name, size, sha, url in (
        ("", "tokenizer.json", 11422691,
         "cb3c8fa82993d515469c2800cc455bff4aaa3c4fed9da1f2b0c0668c304f335a", MOSS_GGUF + "tokenizer/"),
        ("", "config.json", 6601,
         "0f669e288d39c9c0ffae4e39babe5167b57e89d3132f0785655d1096a8da8e45", MOSS_CODEC),
        ("", "model-00001-of-00002.safetensors", 4998259168,
         "037f441ed30a0ab59f6049de83b824a1b3bd6feb7dbd46c3fbca41fc2f649f28", MOSS_CODEC),
        ("", "model-00002-of-00002.safetensors", 2100202560,
         "a187d73d2cda1c2d0676586d9d03c09c0a5813450266af32029c871493fc9582", MOSS_CODEC),
        ("", "model.safetensors.index.json", 148113,
         "e107e83fee64adc3ccdb993975290cecb00fcf7d72cdaa388011abad16bcc82d", MOSS_CODEC),
        ("", "configuration_moss_audio_tokenizer.py", 12933,
         "349b7ff7e1b3f160f9c80df9a0311672b326b8b73e90459122fb39e6878962bf", MOSS_CODEC),
        ("", "modeling_moss_audio_tokenizer.py", 70906,
         "65cae7744845f1b8ac65957e918cea508efe331a38e87b882b7530b6c8d7caa5", MOSS_CODEC),
        ("proc", "_constants.py", 2135,
         "ed9eb9a021c728fb793fc3d1192fca05ae5c91a0b06368a762fe60ec353de575", MOSS_PROCESSOR),
        ("proc", "delay_state.py", 9835,
         "6c45bb7903f13277b6db3652a93ca186aaf2d535b0121cc3a167be82ef333e63", MOSS_PROCESSOR),
        ("proc", "processor.py", 8628,
         "3eca2c3b86a6ad77efdcbbf40d3cb2deff1594081625c7e5c09690ba5edceef3", MOSS_PROCESSOR),
        ("proc", "sampling.py", 4687,
         "cd39e2b0011f575bb90d819c533ef984def350932f0bc0cf0eecfc2de9a796c3", MOSS_PROCESSOR),
    )
]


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
UV_WHEEL, *KITTEN_WHEELS = [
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

# The 0.1.6 release wheel predates the 8 GB low-memory path. Pin the tested revision.
YUE_REV = "1116bea76032bee5668e5f097294d082fa0b84f0"
YUE_SOURCE = Asset(CACHE / "yue2" / (YUE_REV + ".zip"), 5772049,
                   "0f56a66d74a0cd1372fd542f97d273aa5f4a09465ecc0937cbcde4841fd8d7d4",
                   "https://codeload.github.com/multimodal-art-projection/YuE/zip/" + YUE_REV)
YUE_TORCH = Asset(CACHE / "wheels/torch-2.10.0+cu128-cp312-cp312-win_amd64.whl", 2867409626,
                  "fbde8f6a9ec8c76979a0d14df21c10b9e5cab6f0d106a73ca73e2179bc597cae",
                  "https://download-r2.pytorch.org/whl/cu128/torch-2.10.0%2Bcu128-cp312-cp312-win_amd64.whl")

YUE_NOTICES = [
    ("LICENSE", 20309, "060985741d20e70613b4c189c7de106cabd3fb2109fbbfb6d705c9d619417dd0"),
    ("licenses/SnakeBeta-NVIDIA-MIT.txt", 1076, "da9858d516047d82096d01c112a61bd67f26d289039464d668a1d45f91738ecc"),
    ("licenses/stable-audio-tools-MIT.txt", 1069, "a1fac33b7bcd791b74fb33aeb439f825e7277e239fc119fb7d2ab6f084a0c101"),
    ("THIRD_PARTY_NOTICES.md", 793, "14d3fd9f6fee86b4260b69b0979735b99ffec8c6b4db254567047a4215cd9af3"),
]


def music_files(folder, revision, files):
    url = f"https://huggingface.co/m-a-p/{folder}/resolve/{revision}/"
    return [Asset(MUSIC_DIR / folder / name, size, digest, url + name)
            for name, size, digest in files + YUE_NOTICES]


YUE_FILES = music_files("YuE2-3B", "8f24312f187763b9854adeec87e437e2b03bbff1", [
    ("config.json", 959, "ad3477bbef890bf98ae196c1e4b44779494a6231c4ab66f32708eabadf265329"),
    ("generation_config.json", 204, "ccc842772f029049fadf9b288393bcdd9f79271b361c0f1875ec1218e4ba5170"),
    ("model.safetensors", 7261441640, "1d55c42c1a9875c34f5d736e15078449992b044e807ce2a138e6cf289a1e59e9"),
    ("qwen.tiktoken", 2561218, "b2b1b8dfb5cc5f024bafc373121c6aba3f66f9a5a0269e243470a1de16a33186"),
    ("weights_manifest.json", 179, "2296f82c29dcb11aeefde07e216403a32fc86c8f6da2ec15a70102abfd936a93"),
    ("yue2_generation_config.json", 466, "203830cebde6e3644eb291925362990d198e66c3b6006cd11f1aaa21904bcc61"),
]) + music_files("YuE2-Vae", "9a63959a7e34304bd31ef7bf9940ba03ee978c51", [
    ("config.json", 1378, "f0191bb9694009956de44e0c361a6f1334760be4c8f848e599bde242a54a0970"),
    ("model.safetensors", 530512720, "807ce9d5149fa27c5ad3e6582058469852e908f6c5acc8c8aa338e7ab7751346"),
    ("weights_manifest.json", 178, "017d64a4d288217a43fcac3866a0e1d55f796fa891d4dfb6de0bd170ab750026"),
])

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


class AudioRuntime(NamedTuple):
    folder: Path
    archive: Asset
    manifest: str


SOULX_ENV = PROJECT / ".runtime/soulx-python"
AUDIO_ENV = PROJECT / ".runtime/audio-cpp-v0.9.9"
AUDIO_ARCHIVE = Asset(CACHE / "audio-v0.9.9-bin-windows-x64-vulkan-portable.zip", 59411087,
                      "99e8a05111441e504b9c3df7a4f8c4a3d79abc3fd2c4ea14e50d09e11718295f",
                      "https://github.com/0xShug0/audio.cpp/releases/download/v0.9.9/"
                      "audio-v0.9.9-bin-windows-x64-vulkan-portable.zip")
SINGER_RUNTIME = AudioRuntime(AUDIO_ENV, AUDIO_ARCHIVE,
                              "1484a78e43a8c21a98555baf216b3b9e9d9ca3d15a8706f57aa655a5ef08592f")
MING_RUNTIME = AudioRuntime(
    PROJECT / ".runtime/audio-cpp-lib-v0.9.9",
    Asset(CACHE / "audio-v0.9.9-lib-windows-x64-vulkan-portable.zip", 37539093,
          "dc7f26aae76fb0bb75e70c136e607ad21b472e71d5abb80aa5266b2ce05d8935",
          "https://github.com/0xShug0/audio.cpp/releases/download/v0.9.9/"
          "audio-v0.9.9-lib-windows-x64-vulkan-portable.zip"),
    "432c1f65f1e972e3245c870dd407008e94b09c44102fc0a1c4fcd06d4dac2ec3")
SOULX_MODEL = Asset(MUSIC_DIR / "SoulX-Singer/soulx-singer-svc-q8_0.gguf", 1593903776,
                    "1ed47055d338ddaadd7951fd8e19057fb9c367725c91e21b1b3761515db39bbb",
                    "https://huggingface.co/audio-cpp/SoulX-Singer-GGUF/resolve/"
                    "ded36295f789661e590e4bf6ad49a25470cf830d/SoulX-Singer-SVC-GGUF/soulx-singer-svc-q8_0.gguf")
VOCAL_MODEL = Asset(MUSIC_DIR / "SoulX-Singer/Kim_Vocal_2.onnx", 66759214,
                    "ce74ef3b6a6024ce44211a07be9cf8bc6d87728cc852a68ab34eb8e58cde9c8b",
                    "https://huggingface.co/Derur/UVR-models/resolve/a2df4e32fcb464a9a11430d399e2753974bbc36c/"
                    "Kim_Vocal_2.onnx")


class Model(NamedTuple):
    name: str
    advice: str
    hardware: str
    files: list[Asset]
    experimental: bool = False
    music: bool = False
    gpu_gib: float = 0
    performance: bool = False
    audio_runtime: AudioRuntime | None = None
    family: str = ""


def breeze(variant, size, sha, free_vram, advice):
    name = f"breeze-tts-2-{variant.lower()}.gguf"
    return Model("Breeze " + variant, advice, f"8 线程 CPU · 16 GB 内存 · 空闲显存 {free_vram} GB",
                 [Asset(FOLDER / name, size, sha, BREEZE_URL + name)], "-dd" in variant,
                 gpu_gib=free_vram, performance=True, family="Breeze 本地")


def ming(variant, size, sha, free_vram, advice):
    url = "https://huggingface.co/audio-cpp/Ming-3.0-TTS-0.5B-GGUF/resolve/2eb8d37c7f10672e69c8aa33091baa04c461b66c/"
    folder = MODELS_DIR / "ming-3.0-tts-0.5b" / variant.lower()
    name = f"ming-3.0-tts-0.5b-{variant.lower()}.gguf"
    files = [Asset(folder / name, size, sha, url + name),
             Asset(folder / "LICENSE", 1068, "3a55f3df052c2a5f943704ef18aa499afe376fe92893828c5de4602e6dabb396",
                   url + "LICENSE")]
    return Model("Ming 3.0 · 0.5B " + variant, advice,
                 f"Windows x64 · Vulkan 显卡 · 建议空闲显存 {free_vram} GB", files,
                 gpu_gib=free_vram, performance=True, audio_runtime=MING_RUNTIME, family="Ming 3.0")


def moss(variant, size, sha, free_vram, *, split=False):
    name = "MOSS_TTS_" + ("" if split else "FIRST_CLASS_") + variant + ".gguf"
    url = MOSS_GGUF + ("" if split else "first_class/") + name
    files = [Asset(MOSS / name, size, sha, url), *MOSS_SHARED]
    if split:
        files.extend(MOSS_SPLIT_SHARED)
    edition = "分体版" if split else "整合版"
    advice = "分体版共用独立的输入和输出权重。" if split else "输入和输出权重已整合进 GGUF。"
    if variant == "F16":
        advice += "半精度，适合大显存设备。"
    elif not split:
        advice += "8 GB 显卡建议先试这个版本。"
    return Model(f"MOSS-TTS 8B {variant} · {edition}", advice,
                 f"Windows x64 · 32 GB 内存 · NVIDIA RTX 50 系列 · 建议空闲显存 {free_vram} GB",
                 files, experimental=True, gpu_gib=free_vram, family="MOSS-TTS")


MOSS_VARIANTS = {
    "moss-q4km": moss("Q4_K_M", 5200037152,
        "4576dbbe792a8fd36bb851dc245b2d3bc7be41649d510e20be25644b47a68fde", 6),
    "moss-split-q4km": moss("Q4_K_M", 5048889408,
        "619466ebbd7265f68d051a08901937bc7399efe088b1f0e810861fec67469315", 6, split=True),
    "moss-split-q5km": moss("Q5_K_M", 5874118720,
        "23b515119aec5494335e66bb32b6e96e617161c63c66e93c8bae71a2a6a239b5", 7, split=True),
    "moss-split-q6k": moss("Q6_K", 6750924864,
        "6aaf9e659d01ca1bb2832fffbb5e0efe0a63b0cb0c81e9a17d3508968c0b6123", 8, split=True),
    "moss-split-q8": moss("Q8_0", 8741908544,
        "5e3048a459575ccc9b09d3827a2bd3392bca6293360acaf3eea33c63ac47aee6", 10, split=True),
    "moss-f16": moss("F16", 16986342688,
        "977e8ea82a2784275fc5a955c2947e421afbcbc48f40d5048c6a19b49df25175", 18),
    "moss-split-f16": moss("F16", 16448942144,
        "1c4f07ce8d67f64a44877196cfed7b59047006f8054bb9feb1d08b52ef402bb4", 18, split=True),
}


# Free VRAM includes headroom over the upstream weight estimates. These are not hard limits.
BREEZE_ONLINE = {
    "breeze-tts-2": Model("Breeze 在线 · 中英", "中文、英语", "无需下载", [], performance=True),
    "breeze-tts-2-multilingual": Model("Breeze 在线 · 多语种", "按账户可用语言选择", "无需下载", [], performance=True),
}
MOSS_ONLINE = {
    "moss-tts-2.0-flash-preview": Model("MOSS 在线 · 2.0 Flash Preview", "支持流式朗读", "无需下载", []),
    "moss-tts-2.0-pro-preview": Model("MOSS 在线 · 2.0 Pro Preview", "支持流式朗读", "无需下载", []),
    "moss-tts-1.5-flash": Model("MOSS 在线 · 1.5 Flash", "支持流式朗读", "无需下载", []),
    "moss-tts-1.0-pro": Model("MOSS 在线 · 1.0 Pro", "生成完整语音后播放", "无需下载", []),
}
ONLINE = BREEZE_ONLINE | MOSS_ONLINE
CATALOG = {
    **ONLINE,
    "yue2": Model("YuE2 · 3B", "在音乐室用歌词和曲风生成歌曲。首次另下载约 2.94 GB 运行库，建议预留 22 GB 磁盘空间。",
                  "Windows x64 · 建议 32 GB 内存 · NVIDIA RTX 30 系或更新，8 GB 显存起", YUE_FILES, music=True, gpu_gib=8, family="YuE2"),
    "soulx-singer": Model("SoulX-Singer · Q8", "角色演唱。配合 YuE2 和当前语音模型使用，含 Kim Vocal 2 人声分离。",
                          "Windows x64 · Vulkan 显卡 · 另需 YuE2", [SOULX_MODEL, VOCAL_MODEL], music=True,
                          audio_runtime=SINGER_RUNTIME, family="SoulX-Singer"),
    "kitten": Model("KittenTTS 2", "适合没有独显或希望把显卡留给其他程序的电脑。",
                    "8 线程 CPU · 16 GB 内存 · 无需独显", KITTEN_FILES),
    "ming-q8": ming("Q8_0", 1742280896, "fcf2aa25e8e9cf2065a936e506581735c64d6255fb7869f09fbb61a2dde09aa1",
                    3, "轻量版，支持本机音色克隆。部分音色可能带有电流声。"),
    "ming-bf16": ming("BF16", 2998284288, "43f108a4e6bb54af13071d0cb345a094e0b011b3b8318d8fb2c61753733f5312",
                      4, "原始精度版，适合对比同一音色的语气和音质。"),
    "breeze-q8": breeze("Q8_0", 3568844480, "a02bcc4b69b0601032727f8040c4942149b1b73aa0f69022fe5aaa6a8f0ef879",
                        5, "日常对白首选，兼顾音质和速度。"),
    "breeze-q6": breeze("Q6_K", 3069969664, "0eb51de6cbccd54b1c408198797254ac46b3cbd55ca1174c630eaac6d01064d3",
                        4, "适合同时运行桌面角色，给渲染留出显存。"),
    "breeze-q4": breeze("Q4_K", 2538909376, "483418fbbb438f5f1c08dbe2b017e42db0f1d126765cd3f772d8622a30a4915c",
                        3.5, "Breeze 常规版中体积最小，适合显存紧张时使用。"),
    "breeze-f16": breeze("F16", 6279630784, "db740cd464d75f2635a891586f083c5b466fd63542bebd957fe7890324b04c35",
                         8, "高精度音质参照，适合细听音色和气息。"),
    **MOSS_VARIANTS,
    "drama3-w4a8": Model("Drama 3 W4A8", "角色配音，可在台词中加入 [laughs] 或 [sighs]。首次另装 5.56 GB 运行库。",
                         "Windows x64 · 32 GB 内存 · NVIDIA RTX 8 GB 显存", DRAMA_FILES, True, gpu_gib=8, family="Drama 3"),
    "breeze-q8-dd4": breeze("Q8_0-dd4", 3401072320, "5248f348388cb7fd904a8bde3e65383a0fbc562d2fe48d7c375cf17372d3751b",
                            5, "使用 4 位深度解码器，适合对比 Q8_0 的短句速度。"),
    "breeze-q8-dd2": breeze("Q8_0-dd2", 3322429120, "c43155fdd783e459f84c78b88f6cd91e833cf8b54649f289de7825139ee2d1c9",
                            4.5, "使用 2 位深度解码器，适合测试短句的音色变化。"),
    "breeze-q4-dd2": breeze("Q4_K-dd2", 2460266176, "6d675f8c1ce43bdd368489e9c9f52a725e9ede23e3bbf338ec5c9c31d8169cf0",
                            3.5, "体积最小的实验版，适合低显存短对白测试。"),
}
MODELS = {key: model.name for key, model in CATALOG.items() if not model.music}
