"""Layer B: two loopback listeners that play civitai.com and the signed-URL host, driven per request by scripted behaviours. 127.0.0.1 only."""
import asyncio
import re
import secrets
from collections import deque

from aiohttp import web

from download_support import CONTENTS, PROVIDER
from manager.core.provider import ConnectionFailure, Response


def flipped(data: bytes, at: int = 99) -> bytes:
    return data[:at] + bytes([data[at] ^ 0xFF]) + data[at + 1:]


class Server:
    def __init__(self):
        self.requests = []
        self.api_steps: deque = deque()
        self.file_steps: deque = deque()
        self.tokens: dict[str, tuple[str, str]] = {}
        self.names = {int(version): {int(file): name for file, name in files.items()} for version, files in PROVIDER["downloads"].items() if not version.startswith("_")}
        self.release = asyncio.Event()
        self.files_port = self.api_port = 0
        self.closed = asyncio.Event()
        self.runners: list[web.AppRunner] = []
        self.connections = 0

    async def start(self):
        api, files = web.Application(), web.Application()
        api.router.add_get("/api/v1/{tail:.*}", self.lookup)
        api.router.add_get("/api/download/models/{version}", self.download)
        api.router.add_get("/api/download/hop2", self.hop2)
        api.router.add_get("/login", self.login)
        files.router.add_get("/signed/{token}", self.signed)
        for app, attribute in ((api, "api_port"), (files, "files_port")):
            runner = web.AppRunner(app, access_log=None)
            await runner.setup()
            site = web.TCPSite(runner, "127.0.0.1", 0, shutdown_timeout=0.1)
            await site.start()
            setattr(self, attribute, site._server.sockets[0].getsockname()[1])
            self.runners.append(runner)

    async def stop(self):
        self.release.set()
        for runner in self.runners:
            await runner.cleanup()

    def record(self, listener, request):
        self.requests.append({"listener": listener, "method": request.method, "path": request.path, "query": request.query_string, "headers": dict(request.headers)})

    @property
    def api(self):
        return f"http://127.0.0.1:{self.api_port}"

    # ------------------------------------------------------------------ api listener

    async def lookup(self, request):
        self.record("api", request)
        item = PROVIDER["lookups"].get(f"GET /{request.match_info['tail']}")
        if item is None:
            return web.json_response({"error": "Model not found"}, status=404)
        return web.json_response(item["body"], status=item["status"])

    async def download(self, request):
        self.record("api", request)
        step = self.api_steps.popleft() if self.api_steps else None
        version, file_id = int(request.match_info["version"]), int(request.query.get("fileId", "0"))
        if step and step.get("status"):
            return web.Response(status=step["status"], headers=step.get("headers", {}), body=step.get("body", b""), content_type=step.get("type", "application/json"))
        if step and step.get("redirect"):
            return web.Response(status=step.get("code", 302), headers={"Location": step["redirect"].replace("{api}", self.api)})
        name = self.names.get(version, {}).get(file_id)
        if name is None:
            return web.json_response({"error": "Model not found"}, status=404)
        token = secrets.token_hex(8)
        record = PROVIDER["lookups"].get(f"GET /model-versions/{version}")
        file_name = next((f["name"] for f in (record["body"]["files"] if record else []) if f["id"] == file_id), "file.safetensors")
        self.tokens[token] = (name, file_name)
        target = f"http://127.0.0.1:{self.files_port}/signed/{token}?sig={secrets.token_hex(8)}"
        if step and step.get("chain"):
            return web.Response(status=302, headers={"Location": f"{self.api}/api/download/hop2?next={target}"})
        return web.Response(status=307, headers={"Location": target})

    async def hop2(self, request):
        self.record("api", request)
        return web.Response(status=301, headers={"Location": request.query["next"]})

    async def login(self, request):
        self.record("api", request)
        return web.Response(status=200, text="login")

    # ------------------------------------------------------------------ files listener

    async def signed(self, request):
        self.record("files", request)
        step = self.file_steps.popleft() if self.file_steps else {}
        name, file_name = self.tokens.get(request.match_info["token"], (None, None))
        if step.get("status"):
            return web.Response(status=step["status"], body=step.get("body", b"<Error>expired</Error>"), headers=step.get("headers", {}), content_type=step.get("type", "application/xml"))
        content = CONTENTS[step.get("content", name)]
        label = step.get("content", name)
        if step.get("html"):
            return web.Response(status=200, body=b"<html>login please</html>", content_type="text/html")
        if step.get("flip"):
            content = flipped(content)
        etag = f'"{label}-v1"'
        size = len(content)
        headers = {"ETag": etag, "Accept-Ranges": "bytes", "Content-Type": "application/octet-stream", "Content-Disposition": step.get("disposition", f'attachment; filename="{file_name}"')}
        match = re.match(r"bytes=(\d+)-", request.headers.get("Range", ""))
        status, start = 200, 0
        if match and not step.get("ignore_range") and request.headers.get("If-Range", etag) == etag:
            start = int(match.group(1))
            if start >= size:
                return web.Response(status=416, headers={"Content-Range": f"bytes */{size}", "ETag": etag})
            status = 206
            headers["Content-Range"] = f"bytes {start}-{size - 1}/{size}"
        if step.get("bad_range"):
            status, start = 206, 0
            headers["Content-Range"] = f"bytes 0-{size - 1}/{size}"
        body = content[start:]
        headers["Content-Length"] = str(len(body))
        response = web.StreamResponse(status=status, headers=headers)
        await response.prepare(request)
        sent, block = 0, 262144
        for offset in range(0, len(body), block):
            if step.get("cut") is not None and sent >= step["cut"]:
                await asyncio.sleep(0.3)  # the client reads what was sent before the cut; a reset drops its unread buffer
                request.transport.close()
                return response
            if step.get("hold") is not None and sent >= step["hold"]:
                try:
                    await self.release.wait()
                except asyncio.CancelledError:
                    return response
            if step.get("stall") is not None and sent >= step["stall"]:
                await asyncio.sleep(3600)
            chunk = body[offset:offset + block]
            if step.get("cut") is not None:
                chunk = chunk[: max(step["cut"] - sent, 0)]
            if step.get("hold") is not None and sent < step["hold"]:
                chunk = chunk[: step["hold"] - sent]
            if step.get("stall") is not None and sent < step["stall"]:
                chunk = chunk[: step["stall"] - sent]
            try:
                await response.write(chunk)
            except (ConnectionResetError, asyncio.CancelledError):
                return response
            sent += len(chunk)
        return response


class Gate:
    """The transport under test: the real one for 127.0.0.1, a fixed answer for the preview host, a failure for any other host."""

    def __init__(self, real):
        self.real = real
        self.foreign: list[str] = []

    def check(self, url):
        host = re.match(r"https?://([^/:]+)", url).group(1)
        if host != "127.0.0.1":
            self.foreign.append(url)
        return host == "127.0.0.1"

    async def __call__(self, method, url, headers, json_body, timeout, proxy, max_bytes=None):
        if self.check(url):
            return await self.real(method, url, headers, json_body, timeout, proxy, max_bytes)
        if "image.civitai.com" in url:
            return Response(200, {"content-type": "image/jpeg"}, b"\xff\xd8\xff\xe0jpeg")
        raise ConnectionFailure("foreign host")

    async def stream(self, method, url, headers, proxy, header_timeout=30):
        if not self.check(url):
            raise ConnectionFailure("foreign host")
        return await self.real.stream(method, url, headers, proxy, header_timeout)
