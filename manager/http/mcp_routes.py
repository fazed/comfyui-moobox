"""Routes: the MCP endpoint for agents, and making and revoking its access token."""
from __future__ import annotations

from aiohttp import web

from ..core import mcp
from .common import failure, success
from .guard import guard_write

MAX_BODY = 1024 * 1024
REALM = 'Bearer realm="MooBox LM"'


async def read_body(request: web.Request) -> bytes | None:
    """The body, or None when it is larger than MAX_BODY; ComfyUI itself allows much larger ones."""
    body = b""
    async for chunk in request.content.iter_chunked(65536):
        body += chunk
        if len(body) > MAX_BODY:
            return None
    return body


def register_mcp(routes: web.RouteTableDef, context) -> None:
    def switched_off() -> web.Response:
        return failure("The MCP server is switched off in the settings of MooBox LM.", 404, "not_found")

    @routes.post("/lm/mcp")
    async def message(request: web.Request) -> web.Response:
        settings = await context.settings.get()
        if not settings["mcp_enabled"]:
            return switched_off()
        blocked = guard_write(request)
        if blocked:
            return blocked
        if not mcp.authorized(request.headers.get("Authorization"), settings["mcp_token_hash"]):
            return failure("Send the access token from the settings of MooBox LM as 'Authorization: Bearer <token>'.", 401, "unauthorized", headers={"WWW-Authenticate": REALM})
        body = await read_body(request)
        if body is None:
            return failure("The request body is larger than 1 MB.", 413, "too_large")
        status, answer = await context.mcp.handle(body, request.headers)
        return web.Response(status=status) if answer is None else web.json_response(answer, status=status)

    # No streams and no sessions, so there is nothing to GET or DELETE.
    @routes.get("/lm/mcp")
    @routes.delete("/lm/mcp")
    async def post_only(request: web.Request) -> web.Response:
        if not (await context.settings.get())["mcp_enabled"]:
            return switched_off()
        return failure("This route only accepts POST.", 405, "method_not_allowed", headers={"Allow": "POST"})

    async def store(request: web.Request, token_hash: str) -> web.Response | None:
        """Save the hash of the one valid token; the refusal or failure answer, if any."""
        blocked = guard_write(request)
        if blocked:
            return blocked
        try:
            await context.settings.store({"mcp_token_hash": token_hash})
        except OSError:
            return failure("The settings file could not be written.", 500, "storage_error")
        return None

    @routes.post("/lm/mcp/token")
    async def create_token(request: web.Request) -> web.Response:
        token, token_hash = mcp.new_token()
        refused = await store(request, token_hash)
        if refused:
            return refused
        answer = success(token=token)
        answer.headers["Cache-Control"] = "no-store"
        return answer

    @routes.post("/lm/mcp/token/delete")
    async def delete_token(request: web.Request) -> web.Response:
        return await store(request, "") or success()
