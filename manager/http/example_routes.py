"""Routes for example images: X1-X12 under /api/lm and the static route X13 on the application root."""
from __future__ import annotations

import asyncio
import functools
import os
import sqlite3

from aiohttp import web

from ..core.example_downloads import ExampleDownloads
from ..core.examples import EXTENSIONS, MAX_FILES, MAX_REQUEST, ExampleService, invalid, limit_of, sniff_kind, static_path
from ..core.sidecar import DetailError
from .common import failure
from .detail_routes import json_body
from .guard import guard_write

TEXT_PART = 8192


def answers(handler):
    """Like the library routes, plus `error_code`: one consumer of these routes reads that key."""
    @functools.wraps(handler)
    async def wrapper(request: web.Request) -> web.StreamResponse:
        try:
            return await handler(request)
        except DetailError as error:
            return failure(str(error), error.status, error.code, {"error_code": error.code, **(getattr(error, "extra", None) or {})}, getattr(error, "headers", None))
        except sqlite3.Error as error:
            return failure(f"The library cache failed: {error}", 500, "storage_error", {"error_code": "storage_error"})
    return wrapper


def too_large(message: str) -> DetailError:
    return DetailError("too_large", message, 413)


async def read_upload(request: web.Request, temp_path, temps: list[str], names: tuple[str, ...] = ("model_hash", "model_path")) -> tuple[dict, list[tuple[str, str]]]:
    """Stream the parts of the import: the text fields in `names` are read, file parts go to temp files while counted."""
    fields: dict[str, str] = {}
    uploads: list[tuple[str, str]] = []
    total = 0
    reader = await request.multipart()
    while True:
        part = await reader.next()
        if part is None:
            break
        if part.filename is None:
            if part.name in names:
                fields[part.name] = (await part.read_chunk(TEXT_PART)).decode("utf-8", "replace")
            continue
        if part.name != "files":
            continue
        if len(uploads) >= MAX_FILES:
            raise too_large(f"At most {MAX_FILES} files can be imported at once.")
        path = temp_path("example")
        temps.append(path)
        size, limit = 0, None
        with open(path, "wb") as file:
            while True:
                block = await part.read_chunk(1 << 20)
                if not block:
                    break
                size += len(block)
                total += len(block)
                if limit is None:
                    kind = sniff_kind(block[:16])
                    limit = limit_of(".mp4" if kind in ("mp4", "webm") else "")
                if size > limit or total > MAX_REQUEST:
                    raise too_large("The files are too large.")
                file.write(block)
        uploads.append((part.filename, path))
    return fields, uploads


def register_examples(routes: web.RouteTableDef, context) -> None:
    examples: ExampleService = context.examples
    downloads: ExampleDownloads = context.example_downloads

    def post(path: str):
        def decorate(handler):
            @answers
            async def wrapper(request: web.Request) -> web.StreamResponse:
                blocked = guard_write(request)
                return blocked if blocked is not None else await handler(request)
            wrapper.__name__ = handler.__name__
            return routes.post(path)(wrapper)
        return decorate

    @routes.get("/lm/example-image-files")
    @answers
    async def files(request: web.Request) -> web.Response:
        return web.json_response({"success": True, **await examples.files(request.query)})

    @routes.get("/lm/example-images-status")
    @answers
    async def status(request: web.Request) -> web.Response:
        return web.json_response({"success": True, **downloads.status()})

    @post("/lm/download-example-images")
    async def download(request: web.Request) -> web.Response:
        return web.json_response({"success": True, **await downloads.start(await json_body(request))})

    @post("/lm/pause-example-images")
    async def pause(request: web.Request) -> web.Response:
        await examples.configured()
        return web.json_response({"success": True, **downloads.control("pause")})

    @post("/lm/resume-example-images")
    async def resume(request: web.Request) -> web.Response:
        await examples.configured()
        return web.json_response({"success": True, **downloads.control("resume")})

    @post("/lm/stop-example-images")
    async def stop(request: web.Request) -> web.Response:
        await examples.configured()
        return web.json_response({"success": True, **downloads.control("stop")})

    @post("/lm/force-download-example-images")
    async def force(request: web.Request) -> web.Response:
        return web.json_response({"success": True, **await downloads.force(await json_body(request))})

    @post("/lm/import-example-images")
    async def import_images(request: web.Request) -> web.Response:
        await examples.configured()
        if not request.content_type.startswith("multipart/"):
            raise invalid("Send the images as multipart/form-data.")
        temps: list[str] = []
        try:
            fields, uploads = await read_upload(request, context.detail.temp_path, temps)
            return web.json_response({"success": True, **await examples.import_files(fields, uploads)})
        finally:
            for path in temps:
                try:
                    os.remove(path)
                except OSError:
                    pass

    @post("/lm/delete-example-image")
    async def delete(request: web.Request) -> web.Response:
        await examples.configured()
        return web.json_response({"success": True, **await examples.delete(await json_body(request))})

    @post("/lm/example-images/set-nsfw-level")
    async def rate(request: web.Request) -> web.Response:
        await examples.configured()
        return web.json_response({"success": True, **await examples.rate(await json_body(request))})

    @post("/lm/open-example-images-folder")
    async def open_folder(request: web.Request) -> web.Response:
        await examples.configured()
        return web.json_response({"success": True, **await examples.open_folder(await json_body(request), request)})

    @post("/lm/cleanup-example-image-folders")
    async def cleanup(request: web.Request) -> web.Response:
        result = await examples.cleanup()
        failures = result["move_failures"]
        if not failures:
            return web.json_response({"success": True, "partial_success": False, **result})
        text = f"{failures} folders could not be moved."
        if result["moved_total"]:
            return web.json_response({"success": False, "partial_success": True, "error": text, **result})
        return failure(text, 500, "io_error", {"partial_success": False, "error_code": "io_error", **result})

    @routes.get("/example_images_static/{hash}/{name}")
    async def static(request: web.Request) -> web.StreamResponse:
        root = ((await context.settings.get()).get("example_images_path") or "").strip()
        path = await asyncio.to_thread(static_path, root, request.match_info["hash"], request.match_info["name"])
        if path is None:
            return web.Response(status=404, text="Not found.")
        headers = {"Content-Type": EXTENSIONS[os.path.splitext(path)[1].lower()], "X-Content-Type-Options": "nosniff", "Cache-Control": "no-cache"}
        return web.FileResponse(path, headers=headers)
