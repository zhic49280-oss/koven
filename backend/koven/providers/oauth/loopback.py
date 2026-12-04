"""本地回环 HTTP 监听器：授权码 + PKCE 的浏览器回调入口。

为什么要自己监听：``loopback_pkce`` 的 ``redirect_uri`` 必须指向本机随机端口，
浏览器授权后跳回来带 ``code`` / ``state``。这个模块只做「收一个 GET」：

- ``127.0.0.1`` + 端口 ``0``（内核分配随机端口），不监听外网；
- 只接受配置的 path，其余一律 404；
- ``state`` 用 ``compare_digest`` 校验，不匹配时**丢弃 code** 并回 400；
- 页面是静态文案，不回显任何 query 参数（防反射 XSS / token 泄漏）；
- ``poll()`` 非阻塞取结果，``wait()`` 有界等待，供 service 的轮询状态机使用。

本模块**不换 token、不碰 vault、不写日志**；``code`` 只活在内存队列里。
"""

from __future__ import annotations

import asyncio
import secrets
from dataclasses import dataclass
from urllib.parse import parse_qs, urlsplit

__all__ = [
    "DEFAULT_CALLBACK_PATH",
    "LoopbackCallback",
    "LoopbackServer",
]

DEFAULT_CALLBACK_PATH = "/oauth/callback"
_MAX_REQUEST_BYTES = 16 * 1024
_READ_TIMEOUT_S = 10.0

_OK_PAGE = (
    "<!doctype html><html><head><meta charset=\"utf-8\"><title>Authorization complete</title>"
    "</head><body><h1>Authorization complete</h1>"
    "<p>You can close this window and return to the app.</p></body></html>"
)
_FAIL_PAGE = (
    "<!doctype html><html><head><meta charset=\"utf-8\"><title>Authorization failed</title>"
    "</head><body><h1>Authorization failed</h1>"
    "<p>Return to the app and start the login again.</p></body></html>"
)
_NOT_FOUND_PAGE = (
    "<!doctype html><html><head><meta charset=\"utf-8\"><title>Not found</title>"
    "</head><body><h1>Not found</h1></body></html>"
)


@dataclass
class LoopbackCallback:
    """浏览器回调里的结果；``error="invalid_state"`` 表示 CSRF 校验失败。"""

    code: str = ""
    state: str = ""
    error: str = ""
    error_description: str = ""


class LoopbackServer:
    """一次登录一个监听器；端口随机，用完即关。"""

    def __init__(
        self,
        *,
        host: str = "127.0.0.1",
        path: str = DEFAULT_CALLBACK_PATH,
        expected_state: str = "",
        require_state: bool = False,
    ) -> None:
        self.host = host
        self.path = path if path.startswith("/") else f"/{path}"
        self.expected_state = expected_state
        #: 供应商是否**必须**回显 state；OpenRouter 在拒绝授权时不回显。
        self.require_state = require_state
        self.port = 0
        self.redirect_uri = ""
        self._server: asyncio.AbstractServer | None = None
        self._received: asyncio.Queue[LoopbackCallback] = asyncio.Queue(maxsize=1)

    # ---- 生命周期 -----------------------------------------------------
    async def start(self) -> str:
        """绑定 ``127.0.0.1:0`` 并返回 ``redirect_uri``。"""
        if self._server is not None:
            return self.redirect_uri
        self._server = await asyncio.start_server(self._handle_client, self.host, 0)
        sockets = self._server.sockets or ()
        if not sockets:
            raise RuntimeError("loopback listener did not expose a socket")
        self.port = int(sockets[0].getsockname()[1])
        self.redirect_uri = f"http://{self.host}:{self.port}{self.path}"
        return self.redirect_uri

    def expect_state(self, state: str) -> None:
        """授权 URL 生成后回填 CSRF nonce。"""
        self.expected_state = state

    @property
    def is_closed(self) -> bool:
        return self._server is None

    def close(self) -> None:
        """停止监听；同步调用，避免状态机里再 await。

        fixture 收尾时事件循环可能已经关闭，``Server.close()`` 在 Windows 上会
        抛 ``AttributeError``；监听器此时已随 loop 释放，忽略即可。
        """
        server, self._server = self._server, None
        if server is not None:
            try:
                server.close()
            except (RuntimeError, AttributeError):
                pass

    async def aclose(self) -> None:
        server, self._server = self._server, None
        if server is not None:
            try:
                server.close()
                await server.wait_closed()
            except (RuntimeError, AttributeError):
                pass

    # ---- 结果消费 -----------------------------------------------------
    def poll(self) -> LoopbackCallback | None:
        """非阻塞取一次结果；没有回调返回 ``None``。"""
        try:
            return self._received.get_nowait()
        except asyncio.QueueEmpty:
            return None

    async def wait(self, timeout: float | None = None) -> LoopbackCallback:
        """有界等待浏览器回调。"""
        return await asyncio.wait_for(self._received.get(), timeout=timeout)

    # ---- HTTP ---------------------------------------------------------
    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            try:
                raw = await asyncio.wait_for(
                    reader.readuntil(b"\r\n\r\n"), timeout=_READ_TIMEOUT_S
                )
            except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError):
                await _respond(writer, 400, _FAIL_PAGE)
                return
            if len(raw) > _MAX_REQUEST_BYTES:
                await _respond(writer, 431, _FAIL_PAGE)
                return

            request_line = raw.split(b"\r\n", 1)[0].decode("latin-1", errors="replace")
            parts = request_line.split(" ")
            target = parts[1] if len(parts) >= 2 else ""
            parsed = urlsplit(target)
            if parsed.path != self.path:
                await _respond(writer, 404, _NOT_FOUND_PAGE)
                return

            query = parse_qs(parsed.query, keep_blank_values=True)
            state = (query.get("state") or [""])[0]
            oauth_error = (query.get("error") or [""])[0]
            if oauth_error:
                # 拒绝授权时部分供应商不回显 state（OpenRouter 明确如此）；
                # 没有 code 可换，直接按错误处理。
                self._deliver(
                    LoopbackCallback(
                        state=state,
                        error=oauth_error,
                        error_description=(query.get("error_description") or [""])[0],
                    )
                )
                await _respond(writer, 400, _FAIL_PAGE)
                return

            if self.expected_state:
                state_matches = bool(state) and secrets.compare_digest(
                    state.encode("utf-8"), self.expected_state.encode("utf-8")
                )
                if (not state and self.require_state) or (state and not state_matches):
                    # 不把 code 交给上层；state 缺失/不匹配等同 CSRF。
                    self._deliver(LoopbackCallback(state=state, error="invalid_state"))
                    await _respond(writer, 400, _FAIL_PAGE)
                    return

            code = (query.get("code") or [""])[0]
            if not code:
                self._deliver(LoopbackCallback(state=state, error="missing_code"))
                await _respond(writer, 400, _FAIL_PAGE)
                return

            self._deliver(LoopbackCallback(code=code, state=state))
            await _respond(writer, 200, _OK_PAGE)
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except (OSError, ConnectionError):  # pragma: no cover - 浏览器提前断开
                pass

    def _deliver(self, callback: LoopbackCallback) -> None:
        """只保留第一个回调；重复请求不覆盖已到结果。"""
        try:
            self._received.put_nowait(callback)
        except asyncio.QueueFull:
            pass


async def _respond(writer: asyncio.StreamWriter, status: int, body: str) -> None:
    reason = {
        200: "OK",
        400: "Bad Request",
        404: "Not Found",
        431: "Request Header Fields Too Large",
    }.get(status, "Error")
    payload = body.encode("utf-8")
    headers = (
        f"HTTP/1.1 {status} {reason}\r\n"
        "Content-Type: text/html; charset=utf-8\r\n"
        f"Content-Length: {len(payload)}\r\n"
        "Cache-Control: no-store\r\n"
        "Referrer-Policy: no-referrer\r\n"
        "Content-Security-Policy: default-src 'none'\r\n"
        "Connection: close\r\n\r\n"
    )
    writer.write(headers.encode("latin-1") + payload)
    await writer.drain()
