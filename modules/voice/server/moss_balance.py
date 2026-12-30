"""Read only the MOSS OAuth account's available points. Authorization stays in memory."""
import asyncio
import re
import threading
import webbrowser


def _available(report):
    match = re.search(r"(?im)^\s*(?:Available credits|可用积分)\s*[:：]\s*(-?\d+(?:,\d{3})*(?:\.\d+)?)(?=\s|$)", report)
    if not match:
        raise ValueError("Unknown MOSS balance report")
    return match[1]


async def _usage(store, interactive):
    import httpx2
    from mcp import ClientSession
    from mcp.client.oauth import BrowserAuth
    from mcp.client.streamable_http import streamable_http_client

    async def open_login(url):
        if not interactive or not webbrowser.open(url):
            raise RuntimeError("Browser authorization required")

    auth = BrowserAuth("DSS Voice Studio", store=store, open_url=open_login)
    async with (asyncio.timeout(180 if interactive else 20), httpx2.AsyncClient(auth=auth) as http,
                streamable_http_client("https://moss-mcp.moss.cn/mcp", http_client=http) as streams,
                ClientSession(streams[0], streams[1]) as client):
        await client.initialize()
        result = await client.call_tool("get_usage", {})
        if result.is_error:
            raise ValueError
        return _available("\n".join(c.text for c in result.content if c.type == "text"))


class Balance:
    def __init__(self):
        self._store = None
        self._pending = False
        self._error = ""
        self._points = None
        self._lock = threading.Lock()

    def snapshot(self):
        with self._lock:
            return {"balance": self._points, "balanceBusy": self._pending, "balanceError": self._error}

    def refresh(self, interactive=False):
        with self._lock:
            if self._pending or not interactive and self._points is None:
                return
            self._pending, self._error = True, ""
        threading.Thread(target=self._update, args=(interactive,), daemon=True).start()

    def _update(self, interactive):
        try:
            if self._store is None:
                from mcp.client.oauth import InMemoryOAuthStore
                self._store = InMemoryOAuthStore()
            points = asyncio.run(_usage(self._store, interactive))
            error = ""
        except Exception:
            # OAuth errors may contain the authorization URL or private account details.
            points, error = None, "积分暂未获取，请重新授权或刷新。"
        with self._lock:
            self._points, self._error, self._pending = points, error, False
