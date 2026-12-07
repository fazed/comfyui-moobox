"""Routes of the preset stacks."""
from __future__ import annotations

from aiohttp import web

from .common import success
from .detail_routes import json_body, posts
from .library_routes import answers


def register_stacks(routes: web.RouteTableDef, context) -> None:
    service = context.stacks

    @routes.get("/lm/stacks")
    @answers
    async def listing(request: web.Request) -> web.Response:
        return success(stacks=await service.list())

    @posts(routes, "/lm/stacks")
    async def create(request: web.Request) -> web.Response:
        return success(stack=await service.create(await json_body(request)))

    @routes.get("/lm/stacks/{id}")
    @answers
    async def detail(request: web.Request) -> web.Response:
        return success(stack=await service.detail(request.match_info["id"]))

    @routes.get("/lm/stacks/{id}/syntax")
    @answers
    async def syntax(request: web.Request) -> web.Response:
        return success(**await service.syntax(request.match_info["id"]))

    @posts(routes, "/lm/stacks/{id}/update")
    async def update(request: web.Request) -> web.Response:
        return success(stack=await service.update(request.match_info["id"], await json_body(request)))

    @posts(routes, "/lm/stacks/{id}/used")
    async def used(request: web.Request) -> web.Response:
        return success(**await service.used(request.match_info["id"]))

    @posts(routes, "/lm/stacks/{id}/add")
    async def add(request: web.Request) -> web.Response:
        return success(**await service.add(request.match_info["id"], await json_body(request)))

    @posts(routes, "/lm/stacks/{id}/duplicate")
    async def duplicate(request: web.Request) -> web.Response:
        return success(stack=await service.duplicate(request.match_info["id"]))

    @posts(routes, "/lm/stacks/{id}/delete")
    async def delete(request: web.Request) -> web.Response:
        return success(stack=await service.delete(request.match_info["id"]))
