"""保持原始路径的 HTTP 反向代理，统一检查公网来源与截止时间。"""

import asyncio
from contextlib import asynccontextmanager
import time

import httpx

HOP_HEADERS = {b"connection", b"keep-alive", b"proxy-authenticate", b"proxy-authorization",
               b"te", b"trailer", b"transfer-encoding", b"upgrade"}


def end_to_end(headers):
    excluded = HOP_HEADERS.copy()
    for name, value in headers:
        if name.lower() == b"connection":
            excluded.update(item.strip().lower() for item in value.split(b","))
    return [(name, value) for name, value in headers if name.lower() not in excluded]


class Gateway:
    def __init__(self, port: int, path: str, state: dict):
        self.upstream = f"http://127.0.0.1:{port}"
        self.path = path
        self.state = state

    @asynccontextmanager
    async def lifespan(self):
        async with httpx.AsyncClient(trust_env=False, timeout=None) as self.client:
            yield

    async def reply(self, send, status, message):
        await send({"type": "http.response.start", "status": status,
                    "headers": [(b"content-type", b"text/plain; charset=utf-8"), (b"cache-control", b"no-store")]})
        await send({"type": "http.response.body", "body": message.encode("utf-8")})

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            async with self.lifespan():
                await receive()
                await send({"type": "lifespan.startup.complete"})
                await receive()
            await send({"type": "lifespan.shutdown.complete"})
            return
        if scope["type"] != "http":
            await send({"type": "websocket.close", "code": 1008})
            return
        headers = dict(scope["headers"])
        if headers.get(b"host", b"").decode() != self.state.get("host"):
            await self.reply(send, 400, "请求域名不匹配")
            return
        if self.state["status"] != "active" or time.time() >= self.state["expires_at"]:
            await self.reply(send, 410, "公网链接已失效")
            return
        origin = headers.get(b"origin")
        if origin and origin.decode() != self.state["origin"]:
            await self.reply(send, 403, "请求来源不匹配")
            return
        path = scope["path"]
        if self.path != "/" and path != self.path and not path.startswith(self.path + "/"):
            await self.reply(send, 404, "该路径未开放")
            return

        async def body():
            while True:
                event = await receive()
                if event["type"] == "http.disconnect":
                    raise asyncio.CancelledError
                yield event.get("body", b"")
                if not event.get("more_body", False):
                    return

        # 使用独立网关做来源校验，上游仍收到本机 Host 和同源 Origin。
        forwarded = [(name, value) for name, value in end_to_end(scope["headers"])
                     if name.lower() not in {b"host", b"origin", b"forwarded"}
                     and not name.lower().startswith(b"x-forwarded-")]
        forwarded.extend([(b"x-forwarded-host", self.state["host"].encode()),
                          (b"x-forwarded-proto", b"https")])
        if origin:
            forwarded.append((b"origin", self.upstream.encode()))
        raw_path = scope.get("raw_path", path.encode())
        query = scope["query_string"]
        url = httpx.URL(self.upstream).copy_with(raw_path=raw_path + (b"?" + query if query else b""))
        started = False
        try:
            # 截止时间覆盖上传、等待上游及响应传输，不为进行中的请求续期。
            async with asyncio.timeout(max(0, self.state["expires_at"] - time.time())):
                content = body() if b"content-length" in headers or b"transfer-encoding" in headers else None
                request = self.client.build_request(scope["method"], url, headers=forwarded, content=content)
                response = await self.client.send(request, stream=True)
                try:
                    response_headers = []
                    for name, value in end_to_end(response.headers.raw):
                        if name.lower() in {b"cache-control", b"expires"}:
                            continue
                        # 只调整重定向的本机域名，完整路径与查询参数保持不变。
                        if name.lower() == b"location" and (value == self.upstream.encode()
                                or value.startswith(self.upstream.encode() + b"/")):
                            value = self.state["origin"].encode() + value[len(self.upstream):]
                        response_headers.append((name.lower(), value))
                    # 避免 CDN 或浏览器在到期后继续使用缓存的公网响应。
                    response_headers.append((b"cache-control", b"no-store"))
                    await send({"type": "http.response.start", "status": response.status_code,
                                "headers": response_headers})
                    started = True
                    async for chunk in response.aiter_raw():
                        if time.time() >= self.state["expires_at"] or self.state["status"] != "active":
                            raise TimeoutError("公网链接已失效")
                        await send({"type": "http.response.body", "body": chunk, "more_body": True})
                    await send({"type": "http.response.body", "body": b""})
                finally:
                    await response.aclose()
        except (httpx.HTTPError, TimeoutError):
            if started:
                # 已发送响应头时中断连接，避免把截断响应标记为完整成功。
                raise
            expired = time.time() >= self.state["expires_at"]
            await self.reply(send, 410 if expired else 502, "公网链接已失效" if expired else "本地服务连接失败")
