"""HTTP routes of MooBox LM. They depend on aiohttp only, so ComfyUI and the dev server register the same table."""
from __future__ import annotations

import asyncio
import os
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from aiohttp import web

from ..core.agent import AgentService
from ..core.backups import BackupService
from ..core.bridge import Bridge
from ..core.characters import CharacterService
from ..core.detail import DetailService
from ..core.doctor import DoctorService
from ..core.download import DownloadService
from ..core.recipe_analysis import RecipeAnalysis
from ..core.recipes_secondary import RecipeSecondary
from ..core.recipes import RecipeService
from ..core.updates import UpdateService
from ..core.usage import UsageService
from ..core.example_downloads import ExampleDownloads
from ..core.examples import ExampleService, check_root
from ..core.fileops import FileOps
from ..core.mcp import McpServer
from ..core.service import LibraryService
from ..core.sidecar import DetailError
from ..core.sidecar_migration import SidecarService
from ..core.stacks import StackService
from ..core.studio import StudioService
from ..core.sync import SyncService
from ..core.tagcatalog import TagCatalog
from ..core.settings import SettingsError, SettingsStore, public_view, validate_patch
from ..core.ui_files import BUILD_HINT, THEME_FILE, inject_base, inside, list_themes
from ..core.version import version_info
from ..core.wildcards import WildcardService
from ..core.workflows import WorkflowService
from .agent_routes import register_agent
from .archive_routes import register_archive
from .backup_routes import register_backups
from .bridge_routes import register_bridge
from .character_routes import register_characters
from .common import failure
from .guard import guard_write
from .detail_routes import register_detail
from .doctor_routes import register_doctor
from .download_routes import register_downloads
from .hostcheck import checked
from .mcp_routes import register_mcp
from .recipe_routes import register_recipes
from .recipe_secondary_routes import register_recipe_secondary
from .sidecar_routes import register_sidecars
from .stack_routes import register_stacks
from .stats_routes import register_stats
from .studio_routes import register_studio
from .update_routes import register_updates
from .directory_routes import register_directories
from .example_routes import register_examples
from .fileops_routes import register_fileops
from .filter_routes import register_filters
from .library_routes import register_library
from .sync_routes import register_sync
from .tag_routes import register_tags
from .wildcard_routes import register_wildcards
from .workflow_routes import register_workflows

# When this process started: the Settings page compares it to tell whether ComfyUI was restarted since a save.
STARTED = time.time()
CONTENT_TYPES = {".js": "text/javascript", ".mjs": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml", ".json": "application/json", ".html": "text/html"}


@dataclass
class Context:
    settings: SettingsStore
    themes_dir: str
    dist_dir: str
    library: LibraryService
    detail: DetailService
    fileops: FileOps
    sync: SyncService
    downloads: DownloadService
    recipes: RecipeService
    recipe_analysis: RecipeAnalysis
    updates: UpdateService
    usage: UsageService
    examples: ExampleService
    example_downloads: ExampleDownloads
    recipes_secondary: RecipeSecondary
    bridge: Bridge
    workflows: WorkflowService
    wildcards: WildcardService
    sidecars: SidecarService
    backups: BackupService
    doctor: DoctorService
    agent: AgentService
    stacks: StackService
    tags: TagCatalog
    mcp: McpServer
    characters: CharacterService
    studio: StudioService
    background: asyncio.Task | None = None
    # The samplers and schedulers of the ComfyUI this runs in; None without one.
    sampling: Callable[[], dict] | None = None


def file_response(path: str, cache: str) -> web.FileResponse:
    headers = {"Cache-Control": cache}
    content_type = CONTENT_TYPES.get(os.path.splitext(path)[1].lower())
    if content_type:
        headers["Content-Type"] = content_type
    return web.FileResponse(path, headers=headers)


def register(target: web.RouteTableDef, context: Context) -> None:
    routes = web.RouteTableDef()

    @routes.get("/lm/health-check")
    async def health_check(request: web.Request) -> web.Response:
        return web.json_response({"status": "ok"})

    @routes.get("/lm/version-info")
    async def version(request: web.Request) -> web.Response:
        return web.json_response(version_info())

    @routes.get("/lm/settings")
    async def get_settings(request: web.Request) -> web.Response:
        settings = await context.settings.get()
        # settings_file and server_started are read-only facts for the Settings page (where the file lives, whether a restart happened).
        facts = {"settings_file": context.settings.path.replace("\\", "/"), "server_started": STARTED}
        return web.json_response({"settings": {**public_view(settings), **context.sidecars.derived(settings), **facts}})

    @routes.post("/lm/settings")
    async def post_settings(request: web.Request) -> web.Response:
        blocked = guard_write(request)
        if blocked:
            return blocked
        try:
            patch = await request.json()
        except ValueError:
            return failure("The request body is not valid JSON.", 400, "invalid_parameter")
        try:
            path = patch.get("example_images_path") if isinstance(patch, dict) else None
            if isinstance(path, str) and path.strip() and path.strip() != (await context.settings.get())["example_images_path"]:
                current = await context.settings.get()
                roots = [root.path for group in context.library.roots(current).values() for root in group]
                try:
                    await asyncio.to_thread(check_root, path.strip(), roots)
                except ValueError as reason:
                    raise SettingsError(f"example_images_path is not usable: {reason}.") from None
            await context.sidecars.check_settings(patch)
            cleaned = validate_patch(patch)
            current = await context.settings.get()
            if cleaned.get("recipes_path", current["recipes_path"]) != current["recipes_path"]:
                context.recipes_secondary.guard_rematch()
                await context.recipes.change_root({**current, **cleaned}, lambda: context.settings.update(patch))
            else:
                await context.settings.update(patch)
        except SettingsError as error:
            return failure(str(error), 400, "invalid_parameter")
        except DetailError as error:
            return failure(str(error), error.status, error.code)
        except OSError:
            return failure("The settings file could not be written.", 500, "storage_error")
        return web.json_response({"success": True})

    register_library(routes, context)
    register_filters(routes, context)
    register_detail(routes, context)
    register_fileops(routes, context)
    register_sync(routes, context)
    register_downloads(routes, context)
    register_recipes(routes, context)
    register_recipe_secondary(routes, context)
    register_updates(routes, context)
    register_stats(routes, context)
    register_examples(routes, context)
    register_directories(routes, context)
    register_bridge(routes, context)
    register_workflows(routes, context)
    register_wildcards(routes, context)
    register_stacks(routes, context)
    register_characters(routes, context)
    register_studio(routes, context)
    register_sidecars(routes, context)
    register_backups(routes, context)
    register_doctor(routes, context)
    register_archive(routes, context)
    register_tags(routes, context)
    register_agent(routes, context)
    register_mcp(routes, context)

    @routes.get("/lm/ui/themes")
    async def themes(request: web.Request) -> web.Response:
        found = await asyncio.to_thread(list_themes, context.themes_dir)
        return web.json_response({"themes": found, "directory": context.themes_dir})

    # Registered before the catch-all below, which would otherwise answer these paths with the page.
    @routes.get(r"/lm-ui/user-themes/{file:[\w.-]+\.css}")
    async def user_theme(request: web.Request) -> web.StreamResponse:
        name = request.match_info["file"]
        path = THEME_FILE.match(name) and inside(context.themes_dir, name)
        if not path:
            return web.Response(status=404, text="Theme not found.")
        return file_response(path, "no-cache")

    @routes.get("/lm-ui")
    async def ui_redirect(request: web.Request) -> web.Response:
        # Relative, so a proxy prefix in front of ComfyUI stays intact.
        return web.Response(status=308, headers={"Location": "lm-ui/"})

    @routes.get("/lm-ui/{tail:.*}")
    async def ui(request: web.Request) -> web.StreamResponse:
        tail = request.match_info["tail"]
        index = inside(context.dist_dir, "index.html")
        if not index:
            return web.Response(status=503, content_type="text/html", text=f"<!doctype html><title>MooBox LM</title><p>{BUILD_HINT}</p>")
        if os.path.splitext(tail)[1]:
            path = inside(context.dist_dir, tail)
            if not path:
                return web.Response(status=404, text="Not found.")
            return file_response(path, "public, max-age=31536000, immutable" if tail.startswith("assets/") else "no-cache")
        html = await asyncio.to_thread(Path(index).read_text, encoding="utf-8")
        return web.Response(text=inject_base(html, tail), content_type="text/html", headers={"Cache-Control": "no-cache"})

    @routes.route("*", "/lm/{tail:.*}")
    async def unknown(request: web.Request) -> web.Response:
        allowed: set[str] = set()
        for resource in request.app.router.resources():
            if resource.canonical != "/lm/{tail}" and resource.canonical != "/api/lm/{tail}":
                allowed |= (await resource.resolve(request))[1]
        if allowed - {"*"}:
            return failure("This route does not accept this method.", 405, "method_not_allowed", headers={"Allow": ", ".join(sorted(allowed - {"*"}))})
        return failure("This route is not part of MooBox LM.", 404, "not_found")

    for item in routes:
        target.route(item.method, item.path, **item.kwargs)(checked(item.handler, context))
