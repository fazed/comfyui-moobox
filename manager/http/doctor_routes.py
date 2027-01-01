"""Routes: the diagnostics report, rebuilding the cache, renaming duplicate file names, moving misplaced models and the support bundle."""
from __future__ import annotations

import json

from aiohttp import web

from ..core.doctor import BODY_LIMIT
from ..core.sidecar import DetailError
from .common import success
from .detail_routes import CHUNK, invalid, posts
from .library_routes import answers

CLIENT_VERSION_LENGTH = 64


async def bundle_body(request: web.Request) -> dict:
    """The JSON object of the request, refused with 413 beyond BODY_LIMIT bytes before it is parsed."""
    if (request.content_length or 0) > BODY_LIMIT:
        raise DetailError("too_large", "The request body is larger than 1 MiB.", 413)
    data = bytearray()
    while block := await request.content.read(CHUNK):
        data += block
        if len(data) > BODY_LIMIT:
            raise DetailError("too_large", "The request body is larger than 1 MiB.", 413)
    try:
        body = json.loads(data.decode("utf-8")) if data else {}
    except (UnicodeDecodeError, ValueError):
        body = None
    if not isinstance(body, dict):
        raise invalid("The request body must be a JSON object.")
    return body


def register_doctor(routes: web.RouteTableDef, context) -> None:
    service = context.doctor

    @routes.get("/lm/doctor/diagnostics")
    @answers
    async def diagnostics(request: web.Request) -> web.Response:
        return success(**await service.diagnostics(request.query.get("clientVersion", "")[:CLIENT_VERSION_LENGTH]))

    @posts(routes, "/lm/doctor/repair-cache")
    async def repair_cache(request: web.Request) -> web.Response:
        return success(**await service.repair())

    @posts(routes, "/lm/doctor/resolve-filename-conflicts")
    async def resolve_conflicts(request: web.Request) -> web.Response:
        return success(**await service.resolve_conflicts())

    @posts(routes, "/lm/doctor/move-misplaced-models")
    async def move_misplaced(request: web.Request) -> web.Response:
        return success(**await service.move_misplaced())

    @posts(routes, "/lm/doctor/export-bundle")
    async def export_bundle(request: web.Request) -> web.Response:
        name, data = await service.bundle(await bundle_body(request))
        return web.Response(body=data, headers={"Content-Type": "application/zip", "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})
