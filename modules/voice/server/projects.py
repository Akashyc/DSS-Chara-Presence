"""Opt-in, local studio projects. A take can be added only by its own queued job."""
import io
import json
import os
import re
import tempfile
import uuid

from .. import config
from ..engines import music, speech
from . import prepare, tracks, voices
from .catalog import MODELS, ONLINE
from .tasks import Job, TaskFiles
from .voices import InvalidInput


def _id():
    return uuid.uuid4().hex


def _valid(value):
    return isinstance(value, str) and re.fullmatch("[0-9a-f]{32}", value)


def _path(key):
    if not _valid(key):
        raise InvalidInput("请选择本机作品。")
    path = config.OUTPUT / f"DSS-project-{key}.json"
    prepare.check_location(path, config.OUTPUT)
    return path


def load(key):
    with _path(key).open("rb") as stream:
        stat = os.fstat(stream.fileno())
        if stat.st_nlink != 1 or stat.st_size > 8 * 1024 * 1024:
            raise InvalidInput("作品记录不完整或已移动。")
        project = json.load(stream)
    if not isinstance(project, dict) or project.get("id") != key or project.get("kind") not in ("script", "song"):
        raise InvalidInput("作品记录有误。")
    return project


def _save(project):
    path = _path(project["id"])
    raw = json.dumps(project, ensure_ascii=False).encode()
    if len(raw) > 8 * 1024 * 1024:
        raise InvalidInput("此作品版本过多，请另建作品。")
    config.OUTPUT.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=config.OUTPUT, delete=False) as stream:
        stream.write(raw)
    os.replace(stream.name, path)


def _list(kind):
    prepare.check_location(config.OUTPUT, config.OUTPUT)
    choices = []
    for path in config.OUTPUT.glob("DSS-project-*.json"):
        try:
            project = load(path.stem.removeprefix("DSS-project-"))
            if project["kind"] == kind:
                choices.append({"id": project["id"], "title": project["title"], "time": path.stat().st_mtime})
        except (ValueError, OSError, KeyError, prepare.InstallError, RecursionError):
            continue
    return sorted(choices, key=lambda entry: -entry["time"])


def _text(value, label, limit, optional=False):
    if (not isinstance(value, str) or not value.isprintable() or len(value) > limit
            or not optional and not value.strip()):
        raise InvalidInput(f"{label}请写在一行内，最多 {limit} 字。")
    return value.strip()


def _dictionary(text):
    if not isinstance(text, str) or len(text) > 4096:
        raise InvalidInput("请将读音词典控制在 4096 字以内。")
    words = {}
    for item in text.splitlines():
        if item.strip():
            word, _, reading = item.partition("=")
            word = _text(word, "原词", 40)
            if word in words:
                raise InvalidInput(f"词典中「{word}」重复。")
            words[word] = _text(reading, "读音", 60)
    if not words:
        return lambda phrase: phrase
    pattern = re.compile("|".join(re.escape(word) for word in sorted(words, key=len, reverse=True)))
    return lambda phrase: pattern.sub(lambda m: words[m[0]], phrase)


def _script(project, data):
    items = data.get("lines")
    if not isinstance(items, list) or not 1 <= len(items) <= 100:
        raise InvalidInput("每份台本请填写 1 至 100 句。")
    dictionary = data.get("dictionary", "")
    pronounce = _dictionary(dictionary)
    lines = []
    versions = {}
    for row in items:
        if (not isinstance(row, dict) or not _valid(row.get("id"))
                or any(line["id"] == row["id"] for line in lines)):
            raise InvalidInput("台词编号有误，请重新打开作品。")
        pause, voice = row.get("pause"), row.get("voice")
        if type(pause) is not int or not 0 <= pause <= 30000:
            raise InvalidInput("每句停顿请填写 0 到 30000 毫秒的整数。")
        if not voices.valid_name(voice):
            raise InvalidInput("请逐句选择本机音色。")
        if voice not in versions:
            versions[voice] = voices.revision(voice)
        text = _text(row.get("text"), "台词", 120)
        override = _text(row.get("override", ""), "朗读文字", 120, True)
        line = {"id": row["id"], "role": _text(row.get("role"), "角色", 32), "voice": voice,
                "pause": pause, "text": text, "override": override,
                "reading": override or _text(pronounce(text), "替换后的台词", 120),
                "performance": _text(row.get("performance", ""), "读法", 120, True)}
        matches = [take["id"] for take in project["takes"]
                   if take["line"] == line["id"] and take["version"] == versions[voice]
                   and all(take[k] == line[k] for k in ("voice", "reading", "performance"))]
        selected = row.get("selected")
        line["selected"] = selected if selected in matches else matches[-1] if matches else None
        lines.append(line)
    project.update(lines=lines, dictionary=dictionary)


class Render:
    """Short-lived job metadata. Only completed steps are made available for reuse."""

    def __init__(self, project, voice, line=None):
        self.id = project["id"]
        self.original = bool(project.get("original"))
        self.voice = voice
        self.version = voices.revision(voice) if voice else None
        self.line = line
        self.vocal = None

    def check_voice(self):
        if self.voice:
            voices.usage(self.voice, self.version, purpose="local")

    def _store(self, **audio):
        files, items = TaskFiles(), {}
        try:
            for key, raw in audio.items():
                task_id = _id()
                files.stage(config.task_file(task_id), raw)
                items[key] = task_id
            files.publish()
            project = load(self.id)
            for key, task_id in items.items():
                project[key] = tracks.describe(task_id, True)
            if "original" in items:
                project.update(score=self.score, truncated=self.truncated)
            _save(project)
        except Exception:
            files.discard()
            raise

    def split(self, track, vocal):
        self._store(vocal=tracks.stereo(vocal), backing=tracks.stereo(track - vocal))

    def sung(self, lead, gain):
        self.lead = _id()
        self.gain = gain
        self.files.stage(config.task_file(self.lead), tracks.stereo(lead))

    def song(self, job, files, path, reference, emit):
        from ..engines import singing

        self.files = files
        stage = files.stage(path)
        project = load(self.id)
        emit({"stage": "load"})
        if self.original:
            with stage.open("r+b") as stream:
                self._check_stage(stage, stream)
                stream.write(tracks.read(project["original"]))
        else:
            music.generate(project["source"], job.stop, emit, destination=stage)
            if self.voice:
                self.score, self.truncated = job.score, job.truncated
                with stage.open("rb") as stream:
                    self._check_stage(stage, stream)
                    self._store(original=stream.read())
        if not self.voice:
            return
        if project.get("vocal"):
            self.vocal = io.BytesIO(tracks.read(project["vocal"]))
        try:
            with stage.open("r+b") as stream:
                self._check_stage(stage, stream)
                singing.render(stream, reference, job.stop, emit, stems=self)
        finally:
            self.vocal = self.files = None

    def _check_stage(self, stage, stream):
        if not os.path.samestat(self.files.check(stage), os.fstat(stream.fileno())):
            raise OSError("文件归属已变化")

    def finish(self, job):
        self.check_voice()
        project = load(self.id)
        audio = tracks.describe(job.id, job.song)
        if not self.voice:
            project.update(original=audio, score=job.score, truncated=job.truncated)
        else:
            take = {"id": job.id, "voice": self.voice, "model": job.voice_model, "version": self.version,
                    "audio": audio}
            if job.song:
                take.update(lead=tracks.describe(self.lead, True), gain=self.gain)
                if any(item["frames"] != project["original"]["frames"]
                       for item in (audio, take["lead"], project["backing"])):
                    raise InvalidInput("角色演唱与原曲不同步，已保留之前的版本。")
            else:
                line = next(line for line in project["lines"] if line["id"] == self.line)
                take.update(line=self.line, text=line["text"], reading=line["reading"], performance=line["performance"])
                line["selected"] = take["id"]
            project["takes"].append(take)
        _save(project)


def _busy(queue, key):
    with queue.changed:
        return [job.id for job in queue.jobs.values() if job.project and job.project.id == key and job.active]


def _view(project, queue):
    result = {**project, "busy": _busy(queue, project["id"])}
    result.pop("vocal", None)
    for key in ("original", "backing", "score"):
        if key in result:
            result[key] = bool(result[key])
    result["takes"] = [{**{k: v for k, v in take.items() if k not in ("audio", "lead", "gain")},
                        "frames": take["audio"]["frames"]} for take in project["takes"]]
    return result


def _model(data, active):
    if active not in MODELS or active in ONLINE or active != data.get("model"):
        raise InvalidInput("作品使用本机音色，请在语音室选择并确认本机模型。")


def _record(project, data, active, check_model):
    if project["kind"] != "script":
        raise InvalidInput("请选择配音台本。")
    target = data.get("line")
    rows = [line for line in project["lines"] if (line["id"] == target if target is not None else not line["selected"])]
    if not rows:
        if target is not None:
            raise InvalidInput("请选择台本中的一句。")
        return []
    _model(data, active)
    check_model(active)
    jobs = []
    for line in rows:
        request = {"model": active, "voice": line["voice"], "text": line["reading"],
                   "performance": line["performance"], "stream": False}
        speech.validate(request)
        jobs.append(Job(request, "preview", project=Render(project, line["voice"], line["id"])))
    return jobs


def _song(project, data, active, check_model):
    if project["kind"] != "song":
        raise InvalidInput("请选择分轨作品。")
    voice = data.get("voice")
    if voice is not None:
        _model(data, active)
        if not voices.valid_name(voice):
            raise InvalidInput("请确认演唱音色。")
    elif project.get("original"):
        raise InvalidInput("已经保留原唱，请选择要换用的演唱音色。")
    render = Render(project, voice)
    return Job.from_song(project["source"], voice, active, check_model, project=render)


def handle(data, queue, active, check_model):
    action, key = data.get("action"), data.get("id")
    if action == "list":
        return {"items": _list(data.get("kind"))}
    if action == "usage":
        return voices.usage(data.get("voice"))
    if action == "permissions":
        return tracks.permissions(load(key), data)
    if action == "setUsage":
        result = voices.set_usage(data)
        if not result["local"]:
            with queue.changed:
                for job in queue.jobs.values():
                    if job.voice and job.voice.casefold() == result["voice"].casefold():
                        job.revoked = True
                        job.pickup_until = 0
                        queue.cancel(job.id, error="此音色已停用。")
                queue.changed.notify_all()
        return result
    if action == "open":
        with queue.changed:
            return _view(load(key), queue)
    if key is not None:
        if _busy(queue, key):
            raise InvalidInput("作品仍在生成，请等待完成或先停止任务。")
        project = load(key)
    else:
        if action not in ("save", "song"):
            raise InvalidInput("请选择已有作品。")
        project = {"id": _id(), "title": _text(data.get("title"), "标题", 60),
                   "kind": "script" if action == "save" else "song", "takes": []}
        if action == "song":
            project["source"] = music.validate(data)
    jobs = []
    if action == "save" and project["kind"] == "script":
        project["title"] = _text(data.get("title"), "标题", 60)
        _script(project, data)
        _save(project)
    elif action == "render":
        jobs = _record(project, data, active, check_model)
    elif action == "song":
        jobs = [_song(project, data, active, check_model)]
        if key is None:
            project["initialVoice"] = jobs[0].voice
            _save(project)
    else:
        raise InvalidInput("未知的作品操作。")
    with queue.changed:
        for job in jobs:
            queue.submit(job)
        return _view(project, queue)
