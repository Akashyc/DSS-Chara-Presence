"""Shared locations for the studio, inference workers and the stdio bridge."""
import json
import os
import re
import sys
from pathlib import Path

MODULE = Path(__file__).resolve().parent
PROJECT = MODULE.parents[1]
DATA = PROJECT / "data"
MODEL_ROOT = DATA / "models"
MODELS_DIR = MODEL_ROOT / "voice"
MUSIC_DIR = MODEL_ROOT / "music"
SETTINGS = DATA / "settings"
VOICES = DATA / "voices"
OUTPUT = DATA / "outputs"
CACHE = PROJECT / ".runtime" / "cache"
PORTABLE = Path(sys.executable) == PROJECT / "tools/python/python.exe"
KITTEN_ENV = PROJECT / ".runtime/kitten"
YUE_ENV = PROJECT / ".runtime/yue2-1116bea-cu128"


def bridge_host(pid):
    """Use the same launcher identity for cold-start permissions and live requests."""
    import psutil

    try:
        host = psutil.Process(pid).parent()
        if (host and sys.prefix != sys.base_prefix
                and os.path.normcase(host.exe()) == os.path.normcase(sys.executable)):
            host = host.parent()  # Windows venv launcher
        if host:
            name = host.name().removesuffix(".exe")
            return {"codex": "Codex", "deepseek harness": "DeepSeek Harness"}.get(name.lower(), name)
    except (OSError, psutil.Error):
        pass
    return "未知宿主"


def save_settings(path, values):
    if path:
        temp = path.with_suffix(".new")
        if path.resolve() != path or temp.resolve() != temp:
            raise OSError("请使用项目内的设置文件。")
        temp.write_text(json.dumps(values, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(path)


def task_file(task_id):
    if not isinstance(task_id, str) or not re.fullmatch("[0-9a-f]{32}", task_id):
        raise ValueError("语音任务编号无效。")
    return OUTPUT / f"DSS-{task_id}.wav"


PERFORMANCE_NOTICE = "当前模型不支持表演控制，沿用原读法。"

AUTO_RULE = (
    "仅在用户明确要求唱歌或生成歌曲时调用一次 avatar_sing(lyrics, style)，本轮跳过朗读。"
    "讨论音乐、写歌词或要求朗读歌词时不要唱。演唱沿用当前宿主音色与语音模型，在线模型会发送最多两行歌词用于朗读，可能消耗积分。"
    "普通对话准备给用户最终答复时，即使用户没提语音，也主动调用一次 avatar_auto_reply(text, scene)。"
    "text 用一句自然口语概括答复，最多 120 字。scene 选 chat（闲聊与关心）、answer（简短问答）或 report（工作结论）。"
    "按角色和当前语境判断这句话怎么说，优先遵从用户指定的读法。三个朗读工具都可选填 performance。"
    "用与台词相同的语言写一行简短读法（最多 120 字），只交代一两处语气、轻重、快慢或停顿。"
    "自然朗读时留空。text 只写要说出口的话。读法里不要写对话背景、角色卡、推理或隐私。"
    "由语音室决定这次是否开口，不要自己抽签。skipped 时正常发文字，无需解释或重试。"
    "用户明确要语音时直接用 avatar_perform，明确要单独文件时用 avatar_voice_message，每轮只选一个发声工具。"
    "已入队的语音和歌曲无需补发。允许返回文件时保留任务号，稍后在原会话用 avatar_voice_result 取件，禁止循环查询。"
    "用户要求安静或只要文字时跳过。中间进度、纯代码和敏感内容跳过，禁止传入推理、凭据、工具日志或草稿。"
)

profile = json.loads((MODULE / "profile.json").read_text(encoding="utf-8-sig"))
PORT = profile["port"]
MCP_NAME = profile["mcpName"]
if not isinstance(PORT, int) or not 1024 <= PORT <= 65535:
    raise ValueError("语音服务端口无效。")
if not isinstance(MCP_NAME, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", MCP_NAME):
    raise ValueError("MCP 服务名无效。")
