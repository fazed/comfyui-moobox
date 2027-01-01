"""Routes of the Studio: the designs with their pictures, and the built-in workflows filled in. Nothing here queues a job in ComfyUI: the page puts a
workflow in the queue itself, and uploads the picture it gets. **Open in ComfyUI** shows a workflow in the ComfyUI tab through the bridge, as the library does."""
from __future__ import annotations

import asyncio

from aiohttp import web

from ..core import studioflow
from ..core.examples import EXTENSIONS
from ..core.sidecar import DetailError
from .common import success
from .detail_routes import invalid, json_body, posts, remove
from .example_routes import read_upload
from .library_routes import answers


def register_studio(routes: web.RouteTableDef, context) -> None:
    service = context.studio

    @routes.get("/lm/studio/engines")
    @answers
    async def engines(request: web.Request) -> web.Response:
        return success(**studioflow.catalog(context.sampling and context.sampling()))

    def filled(body: dict) -> dict:
        try:
            return studioflow.prompt_of(body)
        except studioflow.Refused as error:
            raise DetailError(error.code, str(error), 400) from None
        except ValueError as error:
            raise invalid(str(error)) from None

    @posts(routes, "/lm/studio/prompt")
    async def prompt(request: web.Request) -> web.Response:
        return success(**filled(await json_body(request)))

    @posts(routes, "/lm/studio/open")
    async def open_workflow(request: web.Request) -> web.Response:
        """**Open in ComfyUI**: the filled-in workflow as a new workflow in the ComfyUI tab. Nothing is queued."""
        context.bridge.require()
        body = await json_body(request)
        name = body.get("name")
        await context.bridge.open_workflow(filled(body)["prompt"], "api", name.strip()[:120] if isinstance(name, str) and name.strip() else "Studio", None, None)
        return success(sent=True)

    @routes.get("/lm/studio/styles")
    @answers
    async def styles(request: web.Request) -> web.Response:
        return success(**await service.list_styles())

    @posts(routes, "/lm/studio/styles")
    async def create_style(request: web.Request) -> web.Response:
        return success(style=await service.save_style(None, await json_body(request)))

    @posts(routes, "/lm/studio/styles/{id}/update")
    async def update_style(request: web.Request) -> web.Response:
        return success(style=await service.save_style(request.match_info["id"], await json_body(request)))

    @posts(routes, "/lm/studio/styles/{id}/delete")
    async def delete_style(request: web.Request) -> web.Response:
        return success(**await service.delete_style(request.match_info["id"]))

    @routes.get("/lm/studio/designs")
    @answers
    async def listing(request: web.Request) -> web.Response:
        return success(**await service.list())

    @posts(routes, "/lm/studio/designs")
    async def create(request: web.Request) -> web.Response:
        return success(design=await service.create(await json_body(request)))

    @routes.get("/lm/studio/designs/{id}")
    @answers
    async def detail(request: web.Request) -> web.Response:
        return success(design=await service.detail(request.match_info["id"]))

    @posts(routes, "/lm/studio/designs/{id}/update")
    async def update(request: web.Request) -> web.Response:
        return success(design=await service.update(request.match_info["id"], await json_body(request)))

    @posts(routes, "/lm/studio/designs/{id}/delete")
    async def delete(request: web.Request) -> web.Response:
        return success(**await service.delete(request.match_info["id"]))

    @posts(routes, "/lm/studio/designs/{id}/pictures")
    async def add_picture(request: web.Request) -> web.Response:
        if not request.content_type.startswith("multipart/"):
            raise invalid("Send the picture as multipart/form-data.")
        temps: list[str] = []
        try:
            fields, uploads = await read_upload(request, context.detail.temp_path, temps, ("kind", "note"))
            if len(uploads) != 1:
                raise invalid("Send one picture in the part files.")
            return success(**await service.add_picture(request.match_info["id"], fields, uploads[0][1]))
        finally:
            for path in temps:
                await asyncio.to_thread(remove, path)

    @posts(routes, "/lm/studio/designs/{id}/pictures/delete")
    async def delete_pictures(request: web.Request) -> web.Response:
        return success(**await service.delete_pictures(request.match_info["id"], await json_body(request)))

    @routes.get("/lm/studio/designs/{id}/pictures/{picture}")
    @answers
    async def picture(request: web.Request) -> web.StreamResponse:
        path = await service.picture_file(request.match_info["id"], request.match_info["picture"], request.query.get("thumb") == "1")
        # The address holds the hash of the content, so what it answers never changes.
        return web.FileResponse(path, headers={"Content-Type": EXTENSIONS["." + path.rsplit(".", 1)[-1]], "X-Content-Type-Options": "nosniff",
                                               "Cache-Control": "private, max-age=31536000, immutable"})
