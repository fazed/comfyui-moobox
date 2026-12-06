"""Routes: delete, undo, rename, move, exclude and folder operations. Every route is POST-only."""
from __future__ import annotations

from aiohttp import web

from .common import success
from .guard import guard
from .detail_routes import json_body, posts
from ..core.fsops import error
from .library_routes import LIBRARY_PREFIX, PREFIX, answers


def register_fileops(routes: web.RouteTableDef, context) -> None:
    service = context.fileops

    def library(request: web.Request) -> str:
        return request.match_info["prefix"]

    def answer(fields: dict) -> web.Response:
        """A dry run answers with success true; a failed bulk delete carries its own success false."""
        return web.json_response({"success": True, **fields})

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/delete")
    async def delete(request: web.Request) -> web.Response:
        return answer(await service.delete(library(request), await json_body(request)))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/bulk-delete")
    async def bulk_delete(request: web.Request) -> web.Response:
        return answer(await service.bulk_delete(library(request), await json_body(request)))

    @posts(routes, f"/lm/{PREFIX}/rename")
    async def rename(request: web.Request) -> web.Response:
        return answer(await service.rename(library(request), await json_body(request)))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/move_model")
    async def move_model(request: web.Request) -> web.Response:
        return answer(await service.move(library(request), await json_body(request), False))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/move_models_bulk")
    async def move_models_bulk(request: web.Request) -> web.Response:
        return answer(await service.move(library(request), await json_body(request), True))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/exclude")
    async def exclude(request: web.Request) -> web.Response:
        return answer(await service.exclude(library(request), await json_body(request), True))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/unexclude")
    async def unexclude(request: web.Request) -> web.Response:
        return answer(await service.exclude(library(request), await json_body(request), False))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/create-folder")
    async def create_folder(request: web.Request) -> web.Response:
        return answer(await service.create_folder(library(request), await json_body(request)))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/rename-folder")
    async def rename_folder(request: web.Request) -> web.Response:
        return answer(await service.rename_folder(library(request), await json_body(request)))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/delete-folder")
    async def delete_folder(request: web.Request) -> web.Response:
        return answer(await service.delete_folder(library(request), await json_body(request)))

    @posts(routes, f"/lm/{LIBRARY_PREFIX}/forget-folder")
    async def forget_folder(request: web.Request) -> web.Response:
        return answer(await service.forget_folder(library(request), await json_body(request)))

    @routes.get("/lm/trash")
    @answers
    async def trash(request: web.Request) -> web.Response:
        return answer(await service.trash(request.query))

    @posts(routes, "/lm/trash/restore")
    async def trash_restore(request: web.Request) -> web.Response:
        results, nothing = await service.restore(await json_body(request))
        if nothing:
            return web.json_response({"success": False, "error": "No such batch.", "results": results}, status=404)
        return answer({"results": results})

    @posts(routes, "/lm/trash/purge")
    async def trash_purge(request: web.Request) -> web.Response:
        return answer(await service.purge(await json_body(request)))

    @routes.get("/lm/operations")
    @answers
    async def operations(request: web.Request) -> web.Response:
        return answer(await service.operations(request.query))

    @posts(routes, "/lm/operations/clear")
    async def clear_operations(request: web.Request) -> web.Response:
        return answer(await service.clear_operations())

    @posts(routes, f"/lm/{PREFIX}/verify-duplicates")
    async def verify_duplicates(request: web.Request) -> web.Response:
        return answer(await service.verify_duplicates(library(request), await json_body(request)))

    @routes.get(f"/lm/{PREFIX}/auto-organize")
    @answers
    async def auto_organize_plan(request: web.Request) -> web.Response:
        blocked = guard(request)
        if blocked is not None:
            return blocked
        if request.query.get("dry_run") != "true":
            raise error("invalid_parameter", "This route only plans: send dry_run=true.")
        return answer(await service.auto_organize(library(request), True))

    @posts(routes, f"/lm/{PREFIX}/auto-organize")
    async def auto_organize(request: web.Request) -> web.Response:
        body = await json_body(request)
        return answer(await service.auto_organize(library(request), body.get("dry_run") is True, body))

    @routes.get(f"/lm/{PREFIX}/auto-organize-progress")
    @answers
    async def auto_organize_progress(request: web.Request) -> web.Response:
        return answer(await service.auto_organize_progress(library(request)))

    @posts(routes, f"/lm/{PREFIX}/apply-filename-template")
    async def apply_filename_template(request: web.Request) -> web.Response:
        return answer(await service.apply_filename_template(library(request), await json_body(request)))

    @posts(routes, f"/lm/{PREFIX}/template-preview")
    async def template_preview(request: web.Request) -> web.Response:
        return answer(await service.template_preview(library(request), await json_body(request)))

    @posts(routes, "/lm/undo-delete")
    async def undo_delete(request: web.Request) -> web.Response:
        return answer(await service.undo(await json_body(request)))
