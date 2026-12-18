"""stdio tools for the running DSS audition service. No model or private files here."""
import asyncio
import http.client
import json
import re
import uuid

from mcp.server.fastmcp import FastMCP
from mcp.server.fastmcp.utilities.types import Audio
from mcp.types import CallToolResult, TextContent

PORT = 8726
bridge = uuid.uuid4().hex
mcp = FastMCP("DSS 本地语音", log_level="WARNING", instructions=(
    "用户开启语音互动后，在用户搭话时主动用所选方式回答。想直接开口时用 avatar_perform，需要可点播的语音消息时用 "
    "avatar_voice_message。同一句只选一种。禁止朗读内部推理、凭据、工具日志或未确认的草稿。"
    "每句最多 120 字。使用前可用 avatar_capabilities 检查本机授权与状态。返回语音消息时保留音频或附带的点播链接。"
))


def call(action, text=None):
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=300 if action == "message" else 10)
    try:
        body = json.dumps({"action": action, "text": text}, ensure_ascii=False).encode()
        connection.request("POST", "/api/mcp", body, {
            "Content-Type": "application/json", "X-DSS-Bridge": bridge,
        })
        response = connection.getresponse()
        data = response.read()
        if response.status != 200:
            raise ValueError(data[:512].decode("utf-8", errors="replace"))
        if action == "message":
            if response.getheader("Content-Type") != "audio/wav" or not data.startswith(b"RIFF"):
                raise ValueError("本机没有返回有效的语音消息。")
            path = response.getheader("X-DSS-Message", "")
            if not re.fullmatch(r"/message/[0-9a-f]{32}/", path):
                raise ValueError("本机语音链接无效。")
            link = f"[播放语音消息](http://127.0.0.1:{PORT}{path})"
            return CallToolResult(content=[
                Audio(data=data, format="wav").to_audio_content(),
                TextContent(type="text", text=link),
            ])
        return json.loads(data)
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
        raise RuntimeError("请检查本机 DSS 试听室是否已启动。") from error
    finally:
        connection.close()


@mcp.tool()
def avatar_capabilities() -> dict:
    """查询模型、用户已允许的音色及本连接最近的状态。voice 为空时请用户在试听室开启 Agent 语音。"""
    return call("status")


@mcp.tool()
def avatar_perform(text: str) -> dict:
    """直接在本机扬声器朗读一条已获允许的短回复。accepted 表示已接收，可查状态或停止。不要再发同一句语音消息。"""
    return call("speak", text)


@mcp.tool(structured_output=False)
async def avatar_voice_message(text: str) -> CallToolResult:
    """向当前会话回复 WAV 音频和本机点播链接。不会自动播放。仅在用户需要语音消息时使用。"""
    return await asyncio.to_thread(call, "message", text)


@mcp.tool()
def avatar_stop() -> dict:
    """停止本连接发起的朗读或语音生成，不影响其他 Agent 或网页试听。"""
    return call("stop")


if __name__ == "__main__":
    mcp.run(transport="stdio")
