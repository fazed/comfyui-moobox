"""MooBox LM backend. Only `comfy.py` talks to ComfyUI; everything else also runs in a plain aiohttp app."""
from __future__ import annotations

import asyncio
import logging
import os
from collections.abc import Callable, Mapping

from aiohttp import web

from .core import legacy, logring
from .core.agent import AgentService
from .core.agent_tools import Tools
from .core.backups import BackupService, work_in_progress
from .core.bridge import Bridge
from .core.characters import CharacterService
from .core.db import Database
from .core.detail import DetailService
from .core.doctor import DoctorService
from .core.example_downloads import ExampleDownloads
from .core.examples import ExampleService
from .core.download import DownloadService
from .core.fileops import FileOps
from .core.mcp import McpServer
from .core.mcp_canvas import McpCanvasTools
from .core.recipe_analysis import RecipeAnalysis
from .core.recipes_secondary import RecipeSecondary
from .core.recipes import RecipeService
from .core.updates import UpdateService
from .core.usage import UsageService
from .core.service import LibraryService
from .core.sync import SyncService
from .core.tagcatalog import TagCatalog
from .core.settings import SettingsStore
from .core.sidecar import PACK_DIR, VIDEO_SUFFIXES, companion_dirs, preview_names, sidecar_source
from .core.sidecar_migration import SidecarService
from .core.stacks import StackService
from .core.studio import StudioService
from .core.wildcards import WildcardService
from .core.workflows import WorkflowService
from .http.routes import Context, register

ENV_FLAG = "MOOBOX_MANAGER"


def make_context(user_dir: str, folders: Callable[[str], list[str]], standalone: bool = False, transport: Callable | None = None, versions: Callable[[], dict] | None = None, bridge_transport=None,
                 sampling: Callable[[], dict] | None = None) -> Context:
    folder = os.path.join(user_dir, "moobox")
    settings = SettingsStore(os.path.join(folder, "settings.json"))
    library = LibraryService(Database(os.path.join(folder, "manager.db")), folders, settings, standalone)
    library.versions = versions
    detail = DetailService(library, os.path.join(folder, "tmp"))
    fileops = FileOps(library, detail)
    sync = SyncService(library, detail, transport)
    downloads = DownloadService(library, detail, fileops, sync)
    sync.downloaded_versions = lambda model_id: downloads.store.downloaded_versions([model_id])[model_id]
    recipes = RecipeService(library, fileops)
    updates = UpdateService(library, downloads.store)
    sync.civitai.on_model = updates.store_record
    downloads.updates = updates
    updates.now = lambda: sync.now()
    usage = UsageService(library)
    examples = ExampleService(library, detail)
    example_downloads = ExampleDownloads(examples, sync)
    downloads.after_download = example_downloads.auto_download
    analysis = RecipeAnalysis(recipes, detail, sync)
    secondary = RecipeSecondary(recipes, analysis, fileops)
    sidecars = SidecarService(library, detail, fileops)
    themes = os.path.join(folder, "themes")
    tags = TagCatalog(folder, library, downloads)
    characters = CharacterService(library, fileops, recipes, tags)
    studio = StudioService(folder, characters, lambda: fileops.clock())
    backups = BackupService(folder, settings, fileops, detail, themes, recipes, characters, studio)
    backups.active = lambda: work_in_progress(library, recipes, downloads, sync, example_downloads, fileops, secondary, sidecars)
    backups.after_restore = downloads.poke
    doctor = DoctorService(library, detail, fileops, sync, downloads, recipes, logring.install(logging.getLogger(__name__)))
    tool_services = (library, detail, fileops, sync, downloads, recipes, updates, doctor)
    agent = AgentService(library, detail, sync, Tools(*tool_services))
    stacks = StackService(library, lambda: fileops.clock())
    bridge = Bridge(bridge_transport)
    return Context(settings, themes, os.path.join(PACK_DIR, "ui", "dist"), library, detail, fileops, sync, downloads, recipes, analysis, updates, usage, examples, example_downloads, secondary, bridge=bridge,
                   workflows=WorkflowService(library, fileops, sync, downloads), wildcards=WildcardService(library, fileops, detail.temp_path),
                   sidecars=sidecars, backups=backups, doctor=doctor, agent=agent, stacks=stacks, tags=tags, characters=characters, studio=studio, sampling=sampling,
                   mcp=McpServer(McpCanvasTools(bridge, stacks, characters, *tool_services)))


def clear_folder(folder: str) -> None:
    """Delete what a stopped request left in the manager's own temp folder."""
    if os.path.isdir(folder):
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                os.remove(path)


async def scan_recipes(context: Context) -> None:
    """The characters deleted in an earlier run, then the recipe scan after the startup scans of the libraries."""
    try:
        await context.characters.adopt_staged()
        await context.background
        await context.recipes.scan()
    except (asyncio.CancelledError, Exception):
        return


def attach(app: web.Application, context: Context, legacy_dirs: list[str] | None = None) -> None:
    """Start the background scan with the server and stop running scans when it shuts down. `legacy_dirs` are the folders of the earlier manager to import from once."""
    async def start(_: web.Application) -> None:
        await asyncio.to_thread(clear_folder, context.detail.tmp_dir)
        if legacy_dirs:
            await legacy.import_once(os.path.dirname(context.themes_dir), legacy_dirs, context.settings, context.usage, context.library.folders)
        context.background = asyncio.create_task(context.library.startup_scan())
        await context.downloads.start()
        context.recipes.background = asyncio.create_task(scan_recipes(context))
        context.backups.start()

    async def stop(_: web.Application) -> None:
        context.background.cancel()
        await context.agent.close()
        await context.tags.shutdown()
        await context.backups.close()
        await context.recipes_secondary.close()
        await context.example_downloads.close()
        await context.updates.close()
        await context.recipes.close()
        await context.downloads.close()
        await context.sync.close()
        await context.detail.close()
        await context.library.close()

    app.on_startup.append(start)
    app.on_cleanup.append(stop)


def install(prompt_server, get_user_dir: Callable[[], str], folders: Callable[[str], list[str]], versions: Callable[[], dict] | None = None, bridge_transport=None,
            sampling: Callable[[], dict] | None = None) -> bool:
    """Register the routes on the ComfyUI server unless MOOBOX_MANAGER=0."""
    if os.environ.get(ENV_FLAG) == "0":
        return False
    global _installed
    context = make_context(get_user_dir(), folders, versions=versions, bridge_transport=bridge_transport, sampling=sampling)
    register(prompt_server.routes, context)
    attach(prompt_server.app, context, legacy.default_dirs())
    _installed = context
    return True


# The context install() built in this process; the Wildcards node reads the active packs through it.
_installed: Context | None = None


def offer_nodes(guide) -> None:
    """Hand the pack's knowledge of its nodes (`NodeGuide`) to the MCP server, which offers the tools about nodes from then on. Nothing happens without the manager."""
    if _installed:
        _installed.mcp.tools.guide = guide


def active_wildcards() -> Mapping[str, list[str]] | None:
    """Effective key -> values of the active wildcard packs (values read when asked for); None when the manager is not installed. Blocking."""
    return _installed.wildcards.active_table_sync() if _installed else None


def preview_of(model_path: str) -> str | None:
    """The picture of a model where the manager keeps it (its central folder in centralized mode, else next to the model); None without the manager or a picture. Videos are skipped: the nodes show the file in an <img>. Blocking."""
    if _installed is None:
        return None
    library = _installed.library
    layout = library.layout(library.settings.current())
    stem = os.path.splitext(os.path.basename(model_path))[0]
    names = [name for name in preview_names(stem) if not name.endswith(VIDEO_SUFFIXES)]
    return next((path for directory in companion_dirs(model_path, layout) for path in (os.path.join(directory, name) for name in names) if os.path.isfile(path)), None)


def sidecar_of(model_path: str) -> str | None:
    """Where the manager reads the sidecar of a model (its central folder in centralized mode, else next to the model); None without the manager. Blocking."""
    if _installed is None:
        return None
    library = _installed.library
    return sidecar_source(model_path, library.layout(library.settings.current()))


def wildcards_revision() -> int | None:
    """The active revision of the wildcard packs (raised by every change of the active set); None without the manager."""
    return _installed.wildcards.revision_sync() if _installed else None
