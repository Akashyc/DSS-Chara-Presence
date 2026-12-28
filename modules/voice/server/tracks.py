"""Read only registered output WAVs. Assemble the audition, export and captions on one clock."""
import hashlib
import io
import math
import os
import wave

from .. import config
from . import voices
from .voices import InvalidInput

SPEECH = 24000
MUSIC = 48000
LIMIT = 20 * 60  # maximum duration of an in-memory timeline, seconds


def wav(pcm, *, stereo=False):
    result = io.BytesIO()
    with wave.open(result, "wb") as stream:
        stream.setparams((2 if stereo else 1, 2, MUSIC if stereo else SPEECH, 0, "NONE", ""))
        stream.writeframes(pcm)
    return result.getvalue()


def stereo(samples):
    import numpy as np

    if not np.isfinite(samples).all():
        raise InvalidInput("分轨包含无效采样。")
    return wav((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes(), stereo=True)


def _read(task_id):
    path = config.task_file(task_id)
    if path.resolve() != path:
        raise InvalidInput("作品不支持链接文件。")
    with path.open("rb") as stream:
        stat = os.fstat(stream.fileno())
        if stat.st_nlink != 1 or not 44 < stat.st_size <= MUSIC * 4 * LIMIT + 4096:
            raise InvalidInput("作品文件大小或归属异常。")
        data = stream.read(stat.st_size)
        if len(data) != stat.st_size:
            raise InvalidInput("作品文件不完整。")
        return data


def _pcm(raw, stereo):
    channels, rate = (2, MUSIC) if stereo else (1, SPEECH)
    try:
        with wave.open(io.BytesIO(raw), "rb") as stream:
            frames = stream.getnframes()
            if (stream.getnchannels(), stream.getframerate(), stream.getsampwidth()) != (channels, rate, 2):
                raise InvalidInput("作品音频格式不匹配。")
            if not 0 < frames <= LIMIT * rate:
                raise InvalidInput("请使用 20 分钟以内的音轨。")
            pcm = stream.readframes(frames)
            if len(pcm) != frames * channels * 2:
                raise InvalidInput("作品音轨不完整。")
            return pcm
    except (wave.Error, EOFError) as error:
        raise InvalidInput("作品音轨无法读取。") from error


def describe(task_id, stereo):
    raw = _read(task_id)
    frames = len(_pcm(raw, stereo)) // (4 if stereo else 2)
    return {"id": task_id, "frames": frames, "sha256": hashlib.sha256(raw).hexdigest()}


def read(item):
    raw = _read(item["id"])
    if hashlib.sha256(raw).hexdigest() != item["sha256"]:
        raise InvalidInput("音轨文件已变化，请检查作品目录。")
    return raw


def _matched(pcm):
    """Match active 20 ms RMS levels without raising silence or clipping the loudest peak."""
    import numpy as np

    samples = np.frombuffer(pcm, dtype="<i2").astype("f")
    n = SPEECH // 50
    power = np.mean(np.pad(samples, (0, -len(samples) % n)).reshape(-1, n) ** 2, axis=1)
    active = power[power > max(power.max() * .001, 1)]
    if not active.size:
        return pcm
    gain = min(32768 * .1 / math.sqrt(active.mean()), 31000 / np.abs(samples).max())
    return (samples * gain).astype("<i2").tobytes()


def _time(frames):
    minutes, ms = divmod(round(frames * 1000 / SPEECH), 60000)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{ms // 1000:02},{ms % 1000:03}"


def _take(project, take_id):
    for take in project["takes"]:
        if take["id"] == take_id:
            return take
    raise InvalidInput("请先为每句台词选择已完成的版本。")


def _script(project, data, check):
    track = data.get("track")
    if track == "take":
        take = _take(project, data.get("take"))
        check(take)
        raw = read(take["audio"])
        if data.get("match") is True and data.get("export") is not True:
            return wav(_matched(_pcm(raw, False)))
        return raw
    role = data.get("role") if track == "role" else None
    if track not in ("all", "role", "srt") or (track == "role" and not any(
            line["role"] == role for line in project["lines"])):
        raise InvalidInput("请选择当前台本中的音轨。")
    output, cues, position = bytearray(), [], 0
    for index, line in enumerate(project["lines"], 1):
        take = _take(project, line["selected"])
        if take["line"] != line["id"]:
            raise InvalidInput("台词与配音版本不符。")
        length = take["audio"]["frames"]
        end = position + length
        pause = line["pause"] * (SPEECH // 1000)
        if end + pause > SPEECH * LIMIT:
            raise InvalidInput("台本超过 20 分钟，请分段制作。")
        if role is None or role == line["role"]:
            check(take)
            pcm = _pcm(read(take["audio"]), False)
            if len(pcm) != length * 2:
                raise InvalidInput("音轨时长已变化。")
            if track == "srt":
                text = f"{line['role']}：{line['text']}".replace("<", "＜").replace(">", "＞")
                cues.append(f"{index}\n{_time(position)} --> {_time(end)}\n{text}\n\n")
            else:
                output.extend(pcm)
        else:
            output.extend(bytes(length * 2))
        if track != "srt":
            output.extend(bytes(pause * 2))
        position = end + pause
    return "".join(cues).encode("utf-8") if track == "srt" else wav(output)


def _song(project, data, check):
    track = data.get("track")
    if track in ("original", "backing") and project.get(track):
        return read(project[track])
    if track == "score" and project.get("score"):
        return project["score"].encode("utf-8")
    if track not in ("lead", "mix", "balance"):
        raise InvalidInput("此分轨尚未生成。")
    take = _take(project, data.get("take"))
    check(take)
    if track != "balance":
        return read(take["audio" if track == "mix" else "lead"])
    import numpy as np

    levels = [data.get(k) for k in ("backing", "lead")]
    if any(type(level) is not int or not 0 <= level <= 100 for level in levels):
        raise InvalidInput("请将分轨音量设在 0 到 100 之间。")
    a, b = (np.frombuffer(_pcm(read(item), True), dtype="<i2").astype("f")
            for item in (project["backing"], take["lead"]))
    if a.shape != b.shape:
        raise InvalidInput("伴奏与清唱不同步。")
    combined = (a * levels[0] + b * levels[1]) * (take["gain"] / (32768 * 100))
    return stereo(combined / max(1, float(np.max(np.abs(combined)))))


def permissions(project, data):
    """The workbench can check intended uses. It has no public or messaging transport."""
    track = data.get("track")
    if project["kind"] == "script" and track in ("all", "role"):
        takes = [_take(project, line["selected"]) for line in project["lines"]
                 if track == "all" or line["role"] == data.get("role")]
    elif project["kind"] == "song" and track in ("original", "backing"):
        return {"voices": 0}
    else:
        takes = [_take(project, data.get("take"))]
    used = {(take["voice"], take["version"]) for take in takes}
    blocked = {key: [] for key in voices.PURPOSES}
    for voice, version in sorted(used):
        grants = voices.usage(voice, version)
        for key in blocked:
            if not grants["local"] or not grants[key]:
                blocked[key].append(voice)
    return {"voices": len(used), "blocked": blocked}


def output(project, data):
    purpose = "export" if data.get("export") is True else "local"
    checked = set()

    def check(take):
        key = take["voice"], take["version"]
        if key not in checked:
            voices.usage(*key, purpose=purpose)
            checked.add(key)

    render = _script if project["kind"] == "script" else _song
    raw = render(project, data, check)
    # A local permission may change while reading or mixing a longer timeline.
    for key in checked:
        voices.usage(*key, purpose=purpose)
    return raw
