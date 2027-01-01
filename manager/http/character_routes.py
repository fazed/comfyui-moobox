"""Routes of the characters and their images."""
from __future__ import annotations

import asyncio
from urllib.parse import quote

from aiohttp import web

from ..core import characterarchive, characterbuild
from ..core.examples import EXTENSIONS, IMAGE_LIMIT
from .backup_routes import read_part, send_archive
from .common import success
from .detail_routes import invalid, json_body, posts, remove
from .example_routes import read_upload
from .library_routes import answers


async def take(request: web.Request, context, part: str, limit: int, work) -> web.Response:
    """Answer `work(path)` for the one uploaded file in `part`, which is removed afterwards."""
    if not request.content_type.startswith("multipart/"):
        raise invalid(f"Send the file as multipart/form-data with the part {part}.")
    temp = context.detail.temp_path("character")
    try:
        if not await read_part(request, part, temp, limit, f"The file is larger than {limit // 1_000_000} MB."):
            raise invalid(f"{part} is required.")
        return success(**await work(temp))
    finally:
        await asyncio.to_thread(remove, temp)


def register_characters(routes: web.RouteTableDef, context) -> None:
    service = context.characters

    @routes.get("/lm/characters")
    @answers
    async def listing(request: web.Request) -> web.Response:
        return success(**await service.list())

    @posts(routes, "/lm/characters")
    async def create(request: web.Request) -> web.Response:
        return success(character=await service.create(await json_body(request)))

    @posts(routes, "/lm/characters/draft")
    async def draft(request: web.Request) -> web.Response:
        return success(**await service.draft(await json_body(request)))

    @posts(routes, "/lm/characters/draft-image")
    async def draft_image(request: web.Request) -> web.Response:
        return await take(request, context, "image", IMAGE_LIMIT, service.draft_image)

    @posts(routes, "/lm/characters/import")
    async def import_character(request: web.Request) -> web.Response:
        return await take(request, context, "file", characterarchive.MAX_UPLOAD, lambda path: characterarchive.import_archive(service, path))

    @routes.get("/lm/characters/build")
    @answers
    async def build(request: web.Request) -> web.Response:
        return success(**characterbuild.catalog())

    @routes.get("/lm/characters/by-lora")
    @answers
    async def by_lora(request: web.Request) -> web.Response:
        return success(**await service.by_lora(request.query.get("file_path")))

    @routes.get("/lm/characters/{id}/export")
    @answers
    async def export(request: web.Request) -> web.StreamResponse:
        path, name, skipped = await characterarchive.export(service, request.match_info["id"], request.query.get("metadata") == "1")
        plain = name.encode("ascii", "replace").decode().replace("?", "_")
        return await send_archive(request, path, f"attachment; filename=\"{plain}\"; filename*=UTF-8''{quote(name, safe='')}", {"X-MooBox-Skipped": str(skipped)})

    @routes.get("/lm/characters/{id}")
    @answers
    async def detail(request: web.Request) -> web.Response:
        return success(character=await service.detail(request.match_info["id"]))

    @routes.get("/lm/characters/{id}/syntax")
    @answers
    async def syntax(request: web.Request) -> web.Response:
        return success(**await service.syntax(request.match_info["id"]))

    @posts(routes, "/lm/characters/{id}/update")
    async def update(request: web.Request) -> web.Response:
        return success(character=await service.update(request.match_info["id"], await json_body(request)))

    @posts(routes, "/lm/characters/{id}/add")
    async def add(request: web.Request) -> web.Response:
        return success(**await service.add(request.match_info["id"], await json_body(request)))

    @posts(routes, "/lm/characters/{id}/duplicate")
    async def duplicate(request: web.Request) -> web.Response:
        return success(character=await service.duplicate(request.match_info["id"]))

    @posts(routes, "/lm/characters/{id}/delete")
    async def delete(request: web.Request) -> web.Response:
        return success(**await service.delete(request.match_info["id"]))

    @posts(routes, "/lm/characters/{id}/images")
    async def add_images(request: web.Request) -> web.Response:
        if not request.content_type.startswith("multipart/"):
            raise invalid("Send the images as multipart/form-data.")
        temps: list[str] = []
        try:
            fields, uploads = await read_upload(request, context.detail.temp_path, temps, ("revision", "role", "outfit"))
            return success(**await service.add_images(request.match_info["id"], fields, uploads))
        finally:
            for path in temps:
                await asyncio.to_thread(remove, path)

    @posts(routes, "/lm/characters/{id}/images/{image}/delete")
    async def delete_image(request: web.Request) -> web.Response:
        return success(character=await service.delete_image(request.match_info["id"], request.match_info["image"], await json_body(request)))

    @routes.get("/lm/characters/{id}/images/{image}")
    @answers
    async def image(request: web.Request) -> web.StreamResponse:
        path = await service.image_file(request.match_info["id"], request.match_info["image"], request.query.get("thumb") == "1")
        # The address holds the hash of the content, so what it answers never changes.
        return web.FileResponse(path, headers={"Content-Type": EXTENSIONS["." + path.rsplit(".", 1)[-1]], "X-Content-Type-Options": "nosniff",
                                               "Cache-Control": "private, max-age=31536000, immutable"})
