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
    "开启语音互动后，朗读、语音回复或发语音都调用一次 avatar_perform，由众生绘卷按用户设置交付。"
    "仅在本页播放也是完整的语音回复。accepted 表示已成功接收，不需要 WAV 附件，不要重发或报告发送失败。"
    "只有用户明确要单独发文件且已允许时，才改用 avatar_voice_message。"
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
        if action in ("reply", "file"):
            message = result.get("message") or data.decode()
            return CallToolResult(content=[TextContent(type="text", text=message)], structuredContent=result)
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
    """查看连接、模型、音色和最近任务。replyMode=speak 表示在页面朗读，无需 WAV。voice 为空时需先授权。"""
    return call("status")


@mcp.tool(structured_output=False)
async def avatar_perform(text: str) -> CallToolResult:
    """语音回复首选。按设置在页面流式播放、返回 WAV 或两者兼有。accepted 表示已接收，只有播放回执也算成功，请勿重发。"""
    return await asyncio.to_thread(call, "reply", text)


@mcp.tool(structured_output=False)
async def avatar_voice_message(text: str) -> CallToolResult:
    """仅用于单独发送 WAV。允许文件时只返回文件。仅播放模式下会按用户设置在本页朗读，收到回执后不要重发。"""
    return await asyncio.to_thread(call, "file", text)


@mcp.tool()
def avatar_stop() -> dict:
    """停止本连接发起的朗读或语音生成，不影响其他 Agent 或网页试听。"""
    return call("stop")


if __name__ == "__main__":
    mcp.run(transport="stdio")
