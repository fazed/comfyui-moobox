"""Routes: the backup status, download now, restore from an uploaded file and showing the backup folder."""
from __future__ import annotations

import asyncio
import os

from aiohttp import web

from ..core.backups import MAX_UPLOAD
from ..core.sidecar import DetailError
from .common import success
from .detail_routes import CHUNK, invalid, posts, remove
from .library_routes import answers


async def read_archive(request: web.Request, temp: str) -> bool:
    """Stream the part `archive` to `temp`, stopped with 413 beyond the upload limit; other parts are skipped. Answers whether it was sent."""
    reader = await request.multipart()
    found = False
    while (part := await reader.next()) is not None:
        if part.name != "archive" or found:
            await part.release()
            continue
        found, total = True, 0
        with open(temp, "wb") as file:
            while block := await part.read_chunk(CHUNK):
                total += len(block)
                if total > MAX_UPLOAD:
                    raise DetailError("too_large", "The backup file is larger than 2 GiB.", 413)
                await asyncio.to_thread(file.write, block)
    return found


def register_backups(routes: web.RouteTableDef, context) -> None:
    service = context.backups

    @routes.get("/lm/backup/status")
    @answers
    async def status(request: web.Request) -> web.Response:
        return success(**await service.status())

    @posts(routes, "/lm/backup/export")
    async def export(request: web.Request) -> web.StreamResponse:
        path = await service.export()
        try:
            response = web.StreamResponse(headers={"Content-Type": "application/zip", "Content-Disposition": f'attachment; filename="{os.path.basename(path)}"',
                                                   "Cache-Control": "no-store"})
            response.content_length = await asyncio.to_thread(os.path.getsize, path)
            await response.prepare(request)
            with open(path, "rb") as file:
                while block := await asyncio.to_thread(file.read, CHUNK):
                    await response.write(block)
            await response.write_eof()
            return response
        finally:
            await asyncio.to_thread(remove, path)

    @posts(routes, "/lm/backup/import")
    async def import_backup(request: web.Request) -> web.Response:
        if not request.content_type.startswith("multipart/"):
            raise invalid("Send the backup as multipart/form-data with the part archive.")
        with service.claim():
            temp = context.detail.temp_path("backup")
            try:
                if not await read_archive(request, temp):
                    raise invalid("archive is required.")
                return success(**await service.restore(temp))
            finally:
                await asyncio.to_thread(remove, temp)

    @posts(routes, "/lm/backup/open-location")
    async def open_location(request: web.Request) -> web.Response:
        return success(**await service.open_location(request))
