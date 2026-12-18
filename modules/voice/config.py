"""Shared locations for the studio, inference workers and the stdio bridge."""
import json
import re
import sys
from pathlib import Path

MODULE = Path(__file__).resolve().parent
PROJECT = MODULE.parents[1]
DATA = PROJECT / "data"
MODELS_DIR = DATA / "models" / "voice"
SETTINGS = DATA / "settings"
VOICES = DATA / "voices"
OUTPUT = DATA / "outputs" / "agent-voice"
CACHE = PROJECT / ".runtime" / "cache"
PORTABLE = Path(sys.executable) == PROJECT / "tools/python/python.exe"
KITTEN_ENV = PROJECT / ".runtime/kitten"

profile = json.loads((MODULE / "profile.json").read_text(encoding="utf-8-sig"))
PORT = profile["port"]
MCP_NAME = profile["mcpName"]
if not isinstance(PORT, int) or not 1024 <= PORT <= 65535:
    raise ValueError("语音服务端口无效。")
if not isinstance(MCP_NAME, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", MCP_NAME):
    raise ValueError("MCP 服务名无效。")
