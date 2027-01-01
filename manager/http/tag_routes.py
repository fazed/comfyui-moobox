"""Routes of the tag catalog: its status, the download and build, the removal, the search and the user's tag notes."""
from __future__ import annotations

from aiohttp import web

from .common import success
from .detail_routes import json_body, posts
from .library_routes import answers


def register_tags(routes: web.RouteTableDef, context) -> None:
    service = context.tags

    @routes.get("/lm/tag-catalog/status")
    @answers
    async def status(request: web.Request) -> web.Response:
        return success(**await service.status())

    @posts(routes, "/lm/tag-catalog/build")
    async def build(request: web.Request) -> web.Response:
        return success(**await service.build(request.query.get("download_id")))

    @posts(routes, "/lm/tag-catalog/remove")
    async def remove(request: web.Request) -> web.Response:
        return success(**await service.remove())

    @routes.get("/lm/tags/search")
    @answers
    async def search(request: web.Request) -> web.Response:
        return success(**await service.search(request.query))

    @routes.get("/lm/tags/suggest")
    @answers
    async def suggest(request: web.Request) -> web.Response:
        return success(**await service.suggest(request.query))

    @routes.get("/lm/tags/slots")
    @answers
    async def slots(request: web.Request) -> web.Response:
        return success(**await service.slots(request.query))

    @routes.get("/lm/tags/detail")
    @answers
    async def detail(request: web.Request) -> web.Response:
        return success(**await service.detail(request.query.get("name")))

    @posts(routes, "/lm/tags/notes")
    async def notes(request: web.Request) -> web.Response:
        return success(**await service.set_notes(await json_body(request)))

    @routes.get("/lm/tags/format")
    @answers
    async def tag_format(request: web.Request) -> web.Response:
        return success(**await service.format())
