"""Local reference voices. Each directory contains a recording and its matching text."""
import base64
import io
import tempfile
import wave
from pathlib import Path

from catalog import ROOT

STORE = ROOT.parent / "voices"
ESTELLA = ROOT.parents[1] / "DSS-Souls-Data" / "Customize" / "艾斯特拉·柴特基普塔" / "4. 音色"
DEFAULT = "si_siyin"
NAMES = {DEFAULT: "祀", "estella": "艾斯特拉"}
MAX_AUDIO = 16 * 1024 * 1024
MAX_ENCODED = 4 * ((MAX_AUDIO + 2) // 3)


class InvalidInput(ValueError):
    pass


def valid_name(name):
    return (isinstance(name, str) and 1 <= len(name) <= 32 and name.isprintable()
            and name == name.strip() and not name.startswith(".") and not name.endswith(".")
            and not set(name).intersection('<>:"/\\|?*') and not Path(name).is_reserved())


def check_text(text):
    if not isinstance(text, str) or not 1 <= len(text.strip()) <= 500 or "\x00" in text:
        raise InvalidInput("请填写对应录音的逐字稿，最多 500 字。")
    try:
        text.encode()
    except UnicodeError as error:
        raise InvalidInput("逐字稿包含无效字符。") from error
    return text.strip()


def reference(key):
    if not valid_name(key):
        raise InvalidInput("请选择音色库中的音色。")
    folder = STORE / key
    if key == "estella" and not folder.exists():
        folder = ESTELLA
    path, prompt = folder / "ref.wav", folder / "prompt.txt"
    try:
        if any(p.is_symlink() or p.is_junction() for p in (STORE, folder, path, prompt)):
            raise InvalidInput("音色目录中不能使用链接。")
        if path.stat().st_size > MAX_AUDIO or prompt.stat().st_size > 4096:
            raise InvalidInput("请使用不超过 16 MB 的录音和 500 字以内的逐字稿。")
        transcript = check_text(prompt.read_text(encoding="utf-8-sig"))
        with wave.open(str(path)) as wav:
            rate, frames = wav.getframerate(), wav.getnframes()
            if wav.getnchannels() > 2 or not 8000 <= rate <= 96000 or not 5 <= frames / rate <= 30:
                raise InvalidInput("请使用 5 至 30 秒、8 至 96 kHz 的单声道或双声道 PCM WAV。")
            if len(wav.readframes(frames)) != frames * wav.getnchannels() * wav.getsampwidth():
                raise InvalidInput("参考录音不完整，请检查音色目录。")
    except (OSError, wave.Error, EOFError, UnicodeError) as error:
        raise InvalidInput("无法读取音色，请检查音色文件夹内的 ref.wav 和 prompt.txt。") from error
    return path, transcript, frames / rate


def available():
    keys = list(NAMES)
    if STORE.is_dir() and not STORE.is_symlink() and not STORE.is_junction():
        keys += sorted(p.name for p in STORE.iterdir() if p.is_dir() and p.name not in NAMES and valid_name(p.name))
    result = []
    for key in keys:
        try:
            _, _, seconds = reference(key)
        except InvalidInput:
            continue
        result.append({"id": key, "name": NAMES.get(key, key), "seconds": seconds})
    return result


def decode(audio):
    import numpy as np
    import soundfile as sf
    import soxr

    if not isinstance(audio, str) or len(audio) > MAX_ENCODED:
        raise InvalidInput("请选择不超过 16 MB 的录音。")
    try:
        raw = base64.b64decode(audio, validate=True)
        if len(raw) > MAX_AUDIO:
            raise InvalidInput("参考录音不能超过 16 MB。")
        with sf.SoundFile(io.BytesIO(raw)) as stream:
            rate, frames = stream.samplerate, stream.frames
            if stream.format not in ("WAV", "WAVEX", "MP3", "FLAC"):
                raise InvalidInput("请使用 WAV、MP3 或 FLAC 录音。")
            if stream.channels not in (1, 2) or not 8000 <= rate <= 96000 or not 5 <= frames / rate <= 30:
                raise InvalidInput("请使用 5 至 30 秒、8 至 96 kHz 的单声道或双声道录音。")
            samples = stream.read(frames, dtype="float32", always_2d=True).mean(axis=1)
    except InvalidInput:
        raise
    except (sf.LibsndfileError, ValueError) as error:
        raise InvalidInput("录音无法解码，请检查文件是否完整。") from error
    if len(samples) != frames or not np.isfinite(samples).all() or np.max(np.abs(samples)) < .0001:
        raise InvalidInput("录音不完整或没有可用的声音，请换一段录音。")
    return samples if rate == 24000 else soxr.resample(samples, rate, 24000)


def create(data):
    import soundfile as sf

    if data.get("authorized") is not True:
        raise InvalidInput("请先确认录音可用于音色克隆。")
    name = data.get("name")
    if not valid_name(name):
        raise InvalidInput("音色名请用 1 至 32 个字，避免文件夹保留名和特殊符号。")
    text = check_text(data.get("text"))
    if STORE.is_symlink() or STORE.is_junction():
        raise InvalidInput("请使用项目内的 voices 文件夹。")
    STORE.mkdir(exist_ok=True)
    folder = STORE / name
    if name.casefold() in {s.casefold() for s in (*NAMES, *NAMES.values())} or folder.exists():
        raise InvalidInput("已有同名音色，请换个名字。")
    samples = decode(data.get("audio"))
    # Publish the pair together so a refresh never sees a half-written reference.
    with tempfile.TemporaryDirectory(dir=STORE, prefix=".import-") as temp:
        stage = Path(temp)
        sf.write(stage / "ref.wav", samples, 24000, subtype="PCM_16")
        (stage / "prompt.txt").write_text(text, encoding="utf-8")
        stage.rename(folder)
    return {"id": name, "name": name, "seconds": len(samples) / 24000}
