"""stdio tools for the running DSS studio. Only explicit WAV replies reach disk."""
import asyncio
import http.client
import json
import sys
import uuid
from contextlib import suppress
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.utilities.types import Audio
from mcp.types import CallToolResult, InitializedNotification, TextContent

# The host launches this file by absolute path from its own working directory.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from modules.voice.config import AUTO_RULE, OUTPUT, PORT

bridge = uuid.uuid4().hex
mcp = FastMCP("DSS 本地语音", log_level="WARNING", instructions=AUTO_RULE + (
    "仅在本页播放也是完整的语音回复。accepted 表示已成功接收，不需要 WAV 附件，不要重发或报告发送失败。"
    "如果返回了本地 WAV 文件链接，原样保留在回复中。不要构造网页地址。"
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


def call(action, text=None, scene=None):
    timeout = 1 if action in ("heartbeat", "disconnect") else 300 if text is not None else 10
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    try:
        body = json.dumps({"action": action, "text": text, "scene": scene, "supportsAuto": True},
                          ensure_ascii=False).encode()
        connection.request("POST", "/api/mcp", body, {
            "Content-Type": "application/json", "X-DSS-Bridge": bridge,
        })
        response = connection.getresponse()
        data = response.read()
        if response.status != 200:
            raise ValueError(data[:512].decode("utf-8", errors="replace"))
        if action in ("auto", "reply", "file") and response.getheader("Content-Type") == "audio/wav":
            return audio_result(data)
        result = json.loads(data)
        if action in ("auto", "reply", "file"):
            message = result.get("message") or data.decode()
            return CallToolResult(content=[TextContent(type="text", text=message)], structuredContent=result)
        return result
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
        if action == "auto" and isinstance(error, ConnectionRefusedError):
            message = "本机语音服务未启动，本轮只发文字，无需重试。"
            return CallToolResult(content=[TextContent(type="text", text=message)],
                                  structuredContent={"success": True, "status": "skipped", "message": message})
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
    """查看连接、模型、授权音色、回复方式、自动语音频率和最近任务。无需每轮查询。"""
    return call("status")


@mcp.tool(structured_output=False)
async def avatar_auto_reply(text: str, scene: Literal["chat", "answer", "report"]) -> CallToolResult:
    """普通对话每轮最终回复前调用一次，不等用户要求语音。传一句 120 字内的口语，标记闲聊 chat、简答 answer 或工作结论 report。要求静默时跳过。skipped 表示本轮只发文字，勿补发。"""
    return await asyncio.to_thread(call, "auto", text, scene)


@mcp.tool(structured_output=False)
async def avatar_perform(text: str) -> CallToolResult:
    """用户明确要求说话或朗读时调用一次，不受自动频率限制。普通对话用 avatar_auto_reply。accepted 表示已接收，勿重发。"""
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
