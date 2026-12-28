"""Local reference voices. Each directory contains a recording and its matching text."""
import base64
import hashlib
import io
import json
import os
import tempfile
import threading
import wave
from pathlib import Path

from ..config import SETTINGS, VOICES as STORE

MAX_AUDIO = 16 * 1024 * 1024
MAX_ENCODED = 4 * ((MAX_AUDIO + 2) // 3)
PURPOSES = ("local", "export", "public", "qq")
usage_lock = threading.RLock()


class InvalidInput(ValueError):
    pass


def valid_name(name):
    return (isinstance(name, str) and 1 <= len(name) <= 32 and name.isprintable()
            and name == name.strip() and not name.startswith(".") and not name.endswith(".")
            and not set(name).intersection('<>:"/\\|?*') and not Path(name).is_reserved())


def voice_settings():
    path = SETTINGS / "voices.json"
    if path.resolve() != path:
        raise InvalidInput("音色配置不能使用链接。")
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return {}, None, None
    except ValueError as error:
        raise InvalidInput("请检查 data/settings/voices.json 的格式。") from error
    if not isinstance(data, dict):
        raise InvalidInput("音色配置必须是 JSON 对象。")
    names = data.get("names", {})
    default, legacy = data.get("default"), data.get("legacySample")
    if (not isinstance(names, dict)
            or any(not valid_name(key) or not valid_name(name) for key, name in names.items())
            or any(key is not None and not valid_name(key) for key in (default, legacy))):
        raise InvalidInput("请检查 data/settings/voices.json 中的音色名称。")
    return names, default, legacy


NAMES, DEFAULT, LEGACY_SAMPLE = voice_settings()


def sample_path(key, voice):
    return STORE / voice / "samples" / key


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
    path, prompt = folder / "ref.wav", folder / "prompt.txt"
    try:
        if path.resolve() != path or prompt.resolve() != prompt:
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


def revision(key):
    path, text, _ = reference(key)
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        if stat.st_nlink != 1 or stat.st_size > MAX_AUDIO:
            raise InvalidInput("请使用独立的音色录音。")
        return hashlib.sha256(text.encode() + b"\0" + stream.read(MAX_AUDIO)).hexdigest()


def _permissions():
    path = SETTINGS / "voice-usage.json"
    if path.resolve() != path:
        raise InvalidInput("音色用途文件不能使用链接。")
    try:
        with path.open("rb") as stream:
            stat = os.fstat(stream.fileno())
            if stat.st_nlink != 1 or stat.st_size > 1024 * 1024:
                raise InvalidInput("请检查音色用途文件。")
            records = json.load(stream)
        if not isinstance(records, dict):
            raise ValueError
        return records
    except FileNotFoundError:
        return {}
    except (ValueError, RecursionError) as error:
        raise InvalidInput("音色用途无法核实，请检查 voice-usage.json。") from error


def usage(key, version=None, *, purpose=None):
    """Explicit grants belong to one reference. Existing voices keep private use only."""
    if not valid_name(key):
        raise InvalidInput("请选择有效音色。")
    with usage_lock:
        saved = _permissions().get(key.casefold())
        if saved is not None and (not isinstance(saved, dict) or
                                  any(type(saved.get(p)) is not bool for p in PURPOSES)):
            raise InvalidInput("请重新核实音色用途。")
        if purpose == "local" and version is None:
            if saved and not saved["local"]:
                raise InvalidInput("此音色已停用，请重新核实用途。")
            return
        current = revision(key)
        if version is not None and version != current:
            raise InvalidInput("音色版本已变化，请核实录音并重新生成。")
        grants = dict.fromkeys(PURPOSES, False)
        grants["local"] = not saved or saved["local"]
        if saved and saved.get("version") == current:
            grants.update({p: saved[p] for p in PURPOSES})
        if purpose and (not grants["local"] or not grants.get(purpose)):
            raise InvalidInput(f"请先核实「{key}」的音色用途，当前操作尚未获准。")
        return {"voice": key, "version": current, **grants}


def set_usage(data):
    key = data.get("voice")
    if (not isinstance(data.get("version"), str) or data.get("confirmed") is not True
            or any(type(data.get(p)) is not bool for p in PURPOSES)):
        raise InvalidInput("请逐项核实此版本的音色用途。")
    with usage_lock:
        result = usage(key, data["version"])
        records = _permissions()
        result.update({p: data["local"] and data[p] for p in PURPOSES})
        records[key.casefold()] = result
        SETTINGS.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=SETTINGS, delete=False, mode="w", encoding="utf-8") as stream:
            json.dump(records, stream, ensure_ascii=False)
        Path(stream.name).replace(SETTINGS / "voice-usage.json")
        return result


def available():
    keys = list(NAMES)
    if STORE.is_dir() and STORE.resolve() == STORE:
        keys += sorted(p.name for p in STORE.iterdir() if p.is_dir() and p.name not in NAMES and valid_name(p.name))
    if DEFAULT in keys:
        keys.remove(DEFAULT)
        keys.insert(0, DEFAULT)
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
    if STORE.resolve() != STORE:
        raise InvalidInput("请使用项目内的 data/voices 文件夹。")
    STORE.mkdir(parents=True, exist_ok=True)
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
