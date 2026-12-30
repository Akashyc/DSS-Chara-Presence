"""stdio tools for the DSS studio. Only explicit file work can wake the studio."""
import asyncio
import hashlib
import http.client
import json
import os
import subprocess
import sys
import time
import uuid
from contextlib import asynccontextmanager, suppress
from datetime import datetime
from pathlib import Path
from typing import Literal
from urllib.parse import quote

from mcp.server.mcpserver import Audio, Context, Extension, MCPServer, MethodBinding
from mcp.server.mcpserver.exceptions import ToolError
from mcp_types import CallToolResult, EmptyResult, RequestParams, TextContent

# The host launches this file by absolute path from its own working directory.
if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from modules.voice.config import AUTO_RULE, OUTPUT, PERFORMANCE_NOTICE, PORT, PROJECT, SETTINGS, bridge_host, task_file

bridge = uuid.uuid4().hex
leases = set()


def audio_result(data, task_id=None):
    if (len(data) <= 44 or data[:4] != b"RIFF" or data[8:12] != b"WAVE"
            or int.from_bytes(data[40:44], "little") != len(data) - 44):
        raise ValueError("本机没有返回有效的 WAV 音频。")
    if OUTPUT.resolve() != OUTPUT:
        raise ValueError("请使用项目内的语音输出目录。")
    try:
        if task_id is not None:
            path = task_file(task_id)
            if not path.exists():  # A running older studio still uses the previous directory.
                path = OUTPUT / "agent-voice" / path.name
            if path.resolve() != path or not path.is_file():
                raise ValueError("语音文件已经移动，请检查语音室输出目录。")
        else:
            # A previous studio version sends raw audio and leaves saving to the bridge.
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


def connect(connection, action):
    # Retry only a refused TCP connection, never a submitted synthesis request.
    try:
        connection.connect()
        return
    except ConnectionRefusedError:
        if action not in ("file", "reply", "sing"):
            raise
        from modules.voice.server.agent_audio import AgentAudio, selected_voice
        from modules.voice.server.catalog import BREEZE_ONLINE
        settings = AgentAudio(SETTINGS / "mcp-connections.json")
        owner = hashlib.sha256(bridge.encode("ascii")).hexdigest()
        host = bridge_host(os.getpid())
        profile = settings._profile(host)
        if host == "未知宿主" or owner in settings.restrictions or profile["replyMode"] not in ("both", "message"):
            raise
        model = profile["model"]
        if not model:
            try:
                model = (SETTINGS / "active-model.txt").read_text(encoding="ascii").strip()
            except (OSError, UnicodeError):
                model = None
        voice = selected_voice(profile, model)
        # Only Breeze had legacy aliases shared with local recordings.
        if model in BREEZE_ONLINE and "onlineVoice" not in profile:
            voice = profile["voice"]
        if not model or not voice:
            raise
    worker = subprocess.Popen(
        [sys.executable, "-B", "-E", "-s", "-X", "utf8", "-m", "modules.voice.server.app", "--file-task"],
        cwd=PROJECT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    deadline = time.monotonic() + 10
    while True:
        try:
            connection.connect()
            return
        except ConnectionRefusedError:
            if worker.poll() not in (None, 0) or time.monotonic() >= deadline:
                raise
            time.sleep(.1)


def call(action, scope="", text=None, scene=None, task_id=None, *, performance=None, lyrics=None, style=None):
    timeout = 1 if action in ("heartbeat", "disconnect", "release") else 10
    if text is not None or action == "sing":
        timeout = 300
    connection = http.client.HTTPConnection("127.0.0.1", PORT, timeout=timeout)
    try:
        connect(connection, action)
        if scope and action != "release" and uuid.UUID(scope) not in leases:
            raise ToolError("会话已结束，未发送请求。")
        body = json.dumps({"action": action, "text": text, "scene": scene, "supportsAuto": True,
                           "supportsResults": True, "supportsTaskFiles": True, "supportsPerformance": True,
                           "supportsSinging": True, "task_id": task_id,
                           "performance": performance, "lyrics": lyrics, "style": style,
                           "scope": scope, "sessions": len(leases)},
                          ensure_ascii=False).encode()
        connection.request("POST", "/api/mcp", body, {
            "Content-Type": "application/json", "X-DSS-Bridge": bridge,
        })
        response = connection.getresponse()
        data = response.read()
        if 400 <= response.status < 500 and response.getheader("Content-Type", "").startswith("text/plain"):
            raise ToolError(data[:512].decode("utf-8", errors="replace"))
        if response.status != 200:
            raise ToolError("本机语音室没有完成请求，请检查启动窗口。")
        if action in ("auto", "reply", "file", "result") and response.getheader("Content-Type") == "audio/wav":
            result = audio_result(data, response.getheader("X-DSS-Task"))
            if response.getheader("X-DSS-Performance") == "unsupported":
                result.content.append(TextContent(type="text", text=PERFORMANCE_NOTICE))
            return result
        result = json.loads(data)
        if action in ("auto", "reply", "file", "result", "sing"):
            message = result.get("message") or data.decode()
            return CallToolResult(content=[TextContent(type="text", text=message)], structured_content=result)
        return result
    except (OSError, http.client.HTTPException, json.JSONDecodeError) as error:
        if action == "auto" and isinstance(error, ConnectionRefusedError):
            message = "本机语音服务未启动，本轮只发文字，无需重试。"
            return CallToolResult(content=[TextContent(type="text", text=message)],
                                  structured_content={"success": True, "status": "skipped", "message": message})
        raise RuntimeError("请检查本机 DSS 语音服务是否已启动。") from error
    finally:
        connection.close()


class Lease(RequestParams):
    leaseId: uuid.UUID


class CodexLeases(Extension):
    identifier = "codex/connection-lease"

    def methods(self):
        return [MethodBinding("codex/connection/open", Lease, self.open),
                MethodBinding("codex/connection/release", Lease, self.release)]

    async def open(self, ctx, params):
        leases.add(params.leaseId)
        return EmptyResult()

    async def release(self, ctx, params):
        leases.discard(params.leaseId)
        with suppress(RuntimeError, ValueError, ToolError):
            await asyncio.to_thread(call, "release", params.leaseId.hex)
        return EmptyResult()


def session(ctx):
    # Only host metadata can identify a chat. Legacy stdio clients own their entire connection.
    key = (ctx.request_context.meta or {}).get("codex/connectionLease")
    if not leases and key is None:
        return ""
    if not isinstance(key, str) or (lease := uuid.UUID(key)) not in leases:
        raise ValueError("会话已结束，请在 Codex 重新连接 MCP。")
    return lease.hex


async def heartbeat():
    while True:
        with suppress(RuntimeError, ValueError, ToolError):
            await asyncio.to_thread(call, "heartbeat")
        await asyncio.sleep(4)


@asynccontextmanager
async def lifespan(_):
    task = asyncio.create_task(heartbeat())
    try:
        yield
    finally:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        with suppress(RuntimeError, ValueError, ToolError):
            call("disconnect")


mcp = MCPServer("DSS 本地语音", log_level="WARNING", lifespan=lifespan, extensions=[CodexLeases()],
                instructions=AUTO_RULE + (
    "仅在本页播放也是完整的语音回复。accepted 表示已成功接收，不需要 WAV 附件，不要重发或报告发送失败。"
    "如果返回了本地 WAV 文件链接，原样保留在回复中。不要构造网页地址。"
))


@mcp.tool()
async def avatar_capabilities(ctx: Context) -> dict:
    """查看连接、音色、语音模型、演唱模型安装情况、表演控制、回复方式、自动频率及本会话文件任务号。无需每轮查询。"""
    return await asyncio.to_thread(call, "status", session(ctx))


@mcp.tool(structured_output=False)
async def avatar_auto_reply(ctx: Context, text: str, scene: Literal["chat", "answer", "report"],
                            performance: str | None = None) -> CallToolResult:
    """普通对话每轮最终回复前调用一次，不等用户要求语音。传一句 120 字内的口语，标记闲聊 chat、简答 answer 或工作结论 report。按语境自选 performance，场景不固定语气。要求静默时跳过。skipped 表示本轮只发文字，勿补发。"""
    return await asyncio.to_thread(call, "auto", session(ctx), text, scene, performance=performance)


@mcp.tool(structured_output=False)
async def avatar_perform(ctx: Context, text: str, performance: str | None = None) -> CallToolResult:
    """明确要求朗读时调用一次，按要求或语境选填 performance，text 只写台词。不受自动频率限制。普通对话用 avatar_auto_reply。accepted 表示已接收，勿重发。"""
    return await asyncio.to_thread(call, "reply", session(ctx), text, performance=performance)


@mcp.tool(structured_output=False)
async def avatar_voice_message(ctx: Context, text: str, performance: str | None = None) -> CallToolResult:
    """仅用于单独发送 WAV。按要求或语境选填 performance，text 只写台词。仅播放模式下按用户设置在本页朗读。已入队不要重发。"""
    return await asyncio.to_thread(call, "file", session(ctx), text, performance=performance)


@mcp.tool(structured_output=False)
async def avatar_sing(ctx: Context, lyrics: str, style: str) -> CallToolResult:
    """仅在明确要求唱歌或生成歌曲时提交一次。歌词最多 2000 字，曲风最多 500 字。用宿主音色和模型朗读最多两行作参考，在线朗读可能扣积分。接收任务号后勿重发，仅允许返回文件时由本会话取件。"""
    return await asyncio.to_thread(call, "sing", session(ctx), lyrics=lyrics, style=style)


@mcp.tool(structured_output=False)
async def avatar_voice_result(ctx: Context, task_id: str) -> CallToolResult:
    """按任务号取回本会话的语音或歌曲 WAV 和本机链接。不会再次合成，请勿循环调用。"""
    return await asyncio.to_thread(call, "result", session(ctx), task_id=task_id)


@mcp.tool()
async def avatar_stop(ctx: Context, task_id: str | None = None) -> dict:
    """停止本会话语音或歌曲，可指定任务号只停一项。未区分会话的宿主按连接停止。"""
    return await asyncio.to_thread(call, "stop", session(ctx), task_id=task_id)


if __name__ == "__main__":
    mcp.run(transport="stdio")
