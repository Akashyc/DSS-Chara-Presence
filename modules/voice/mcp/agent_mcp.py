"""stdio tools for the running DSS studio. Only explicit WAV replies reach disk."""
import asyncio
import http.client
import json
import sys
import uuid
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.utilities.types import Audio
from mcp.types import CallToolResult, InitializedNotification, TextContent

# The host launches this file by absolute path from its own working directory.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from modules.voice.config import OUTPUT, PORT

bridge = uuid.uuid4().hex
mcp = FastMCP("DSS 本地语音", log_level="WARNING", instructions=(
    "用户开启语音互动后，搭话时调用一次 avatar_perform。众生绘卷根据用户设置播放、返回 WAV 文件或同时执行。"
    "只有用户明确要单独发文件且已允许时，才改用 avatar_voice_message。同一句只调用一次。"
    "如果返回了本地 WAV 文件链接，原样保留在回复中。不要构造网页地址。"
    "禁止朗读内部推理、凭据、工具日志或未确认的草稿。每句最多 120 字。"
))


def audio_result(data):
    if (len(data) <= 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE"
            or int.from_bytes(data[40:44], "little") != len(data) - 44):
        raise ValueError("本机没有返回有效的 WAV 音频。")
    if OUTPUT.resolve() != OUTPUT:
        raise ValueError("请使用项目内的语音输出目录。")
    try:
        OUTPUT.mkdir(parents=True, exist_ok=True)
        path = OUTPUT / f"DSS-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:10]}.wav"
        with path.open("xb") as stream:
            stream.write(data)
    except OSError as error:
        raise RuntimeError("WAV 保存失败，请检查项目输出目录和剩余空间。") from error
    return CallToolResult(content=[
        Audio(data=data, format="wav").to_audio_content(),
        TextContent(type="text", text=f"[语音文件 WAV]({quote(path.as_posix(), safe='/:')})"),
    ])


def call(action, text=None):
    timeout = 1 if action in ("heartbeat", "disconnect") else 300 if text is not None else 10
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    try:
        body = json.dumps({"action": action, "text": text}, ensure_ascii=False).encode()
        connection.request("POST", "/api/mcp", body, {
            "Content-Type": "application/json", "X-DSS-Bridge": bridge,
        })
        response = connection.getresponse()
        data = response.read()
        if response.status != 200:
            raise ValueError(data[:512].decode("utf-8", errors="replace"))
        if action in ("reply", "file") and response.getheader("Content-Type") == "audio/wav":
            return audio_result(data)
        result = json.loads(data)
        if action == "reply":
            return CallToolResult(content=[TextContent(type="text", text=data.decode())], structuredContent=result)
        return result
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
        raise RuntimeError("请检查本机 DSS 语音服务是否已启动。") from error
    finally:
        connection.close()


async def connection_status(_):
    # The SDK cancels notification handlers on stdio EOF. A killed client expires server-side.
    try:
        while True:
            with suppress(RuntimeError, ValueError):
                await asyncio.to_thread(call, "heartbeat")
            await asyncio.sleep(4)
    finally:
        with suppress(RuntimeError, ValueError):
            call("disconnect")


# FastMCP 1.30 exposes the initialized notification on its low-level server.
mcp._mcp_server.notification_handlers[InitializedNotification] = connection_status


@mcp.tool()
def avatar_capabilities() -> dict:
    """查看 MCP 连接数、模型、授权音色、回复方式和最近任务。voice 为空时请用户在「Agent 连接」中授权。"""
    return call("status")


@mcp.tool(structured_output=False)
async def avatar_perform(text: str) -> CallToolResult:
    """常规对话用这个工具。按「Agent 连接」的设置边生成边播、返回 WAV 或两者兼有。accepted 表示已接收朗读。"""
    return await asyncio.to_thread(call, "reply", text)


@mcp.tool(structured_output=False)
async def avatar_voice_message(text: str) -> CallToolResult:
    """仅在用户明确要单独发语音文件时使用。需先允许返回 WAV，调用后不播放。"""
    return await asyncio.to_thread(call, "file", text)


@mcp.tool()
def avatar_stop() -> dict:
    """停止本连接发起的朗读或语音生成，不影响其他 Agent 或网页试听。"""
    return call("stop")


if __name__ == "__main__":
    mcp.run(transport="stdio")
