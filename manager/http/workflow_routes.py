"""Routes of the workflows library that need no ComfyUI tab: K2 content and K5 restore."""
from __future__ import annotations

from aiohttp import web

from ..core.bridge import invalid
from .common import success
from .detail_routes import json_body, posts
from .library_routes import answers


def register_workflows(routes: web.RouteTableDef, context) -> None:
    service, bridge = context.workflows, context.bridge

    @routes.get("/lm/workflows/content")
    @answers
    async def content(request: web.Request) -> web.Response:
        item = await service.resolve(request.query.get("file_path"))
        return success(workflow=(await service.read(item))["document"])

    @routes.get("/lm/workflows/comfyui-state")
    @answers
    async def comfyui_state(request: web.Request) -> web.Response:
        enabled = (await context.settings.get())["enable_workflows"]
        return success(states=context.bridge.states() if enabled else [])

    @posts(routes, "/lm/workflows/send-to-comfy")
    async def send_to_comfy(request: web.Request) -> web.Response:
        bridge.require()
        body = await json_body(request)
        discard = body.get("discard", False)
        if not isinstance(discard, bool):
            raise invalid("discard must be true or false.")
        item = await service.resolve(body.get("file_path"))
        data = await service.read(item)
        await bridge.open_workflow(data["document"], data["format"], data["name"], item["file_path"], data["sha256"], discard)
        return success(sent=True)

    @posts(routes, "/lm/workflows/update-from-comfy")
    async def update_from_comfy(request: web.Request) -> web.Response:
        bridge.require()
        item = await service.resolve((await json_body(request)).get("file_path"))
        with service.claim(item) as key:
            async with bridge.capture(item["file_path"]) as captured:
                sha = await service.update_from_document(item, captured.workflow, claim=key)
                captured.finish({"saved": True, "sha256": sha})
        return success(sha256=sha)

    @posts(routes, "/lm/workflows/restore")
    async def restore(request: web.Request) -> web.Response:
        return success(sha256=await service.restore((await json_body(request)).get("file_path")))
