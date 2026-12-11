"""The library service: scan jobs, first-run state and the answers. No ComfyUI imports."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import threading
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field

from .db import Database
from . import filters
from .library import DISPLAY_WORDS, FILE_LIBRARIES, LIBRARIES, Root, compute_roots, directories_below, enabled_libraries, normalise_path, path_key, walk
from .listing import ParamError, Query, folder_index, folder_tree, list_models, parse_list, path_item, relative_paths, valid_folder
from .scanner import Scope, ScanResult, scan_library
from . import sidecar
from .sidecar import Layout
from .usage import fold_pending

log = logging.getLogger(__name__)
COUNT_CACHE_SECONDS = 30


class LibraryError(Exception):
    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


@dataclass
class Job:
    library: str
    key: tuple
    future: asyncio.Future
    cancel: threading.Event = field(default_factory=threading.Event)
    running: bool = False


class LibraryService:
    def __init__(self, database: Database, folders: Callable[[str], list[str]], settings, standalone: bool = False,
                 scan_hook: Callable[[], None] | None = None):
        self.database = database
        self.folders = folders
        self.settings = settings
        self.standalone = standalone
        self.versions = None
        self.scan_hook = scan_hook
        self.first_run = "pending"
        self.scanned: dict[str, float | None] = {}
        self.first_error = ""
        self.first_task: asyncio.Task | None = None
        self.first_pending: set[str] = set()
        self.after_first_scan: Callable[[], Awaitable] | None = None
        self.recipes = None
        self.updates = None
        self.progress: dict[str, str] = {}
        self._jobs: dict[str, list[Job]] = {name: [] for name in LIBRARIES}
        self._locks: dict[str, asyncio.Lock] = {}
        self._ready: asyncio.Lock | None = None
        self._loaded = False
        self._counts: tuple[float, tuple, dict] | None = None
        self._tasks: set[asyncio.Task] = set()
        self._rebuild: asyncio.Task | None = None
        self._unmarked: dict[str, bool] = {}
        self._root_files: dict[str, str | None] = {}

    # ------------------------------------------------------------------ state

    async def ensure(self) -> None:
        if self._loaded:
            return
        self._ready = self._ready or asyncio.Lock()
        async with self._ready:
            if not self._loaded:
                upgraded = await asyncio.to_thread(self.database.init)
                self.first_run, self.scanned = await asyncio.to_thread(self.database.load_state)
                settings = await self.settings.get()
                await asyncio.to_thread(self.mark_roots, settings)
                self._loaded = True
                if upgraded:
                    self._rebuild = asyncio.create_task(self._rebuild_after_upgrade())

    def roots(self, settings: dict) -> dict[str, list[Root]]:
        return compute_roots(self.folders, settings)

    @property
    def home(self) -> str:
        """`<user dir>/moobox`, the folder of the settings file."""
        return os.path.dirname(self.settings.path)

    def layout(self, settings: dict) -> Layout:
        """Where the sidecars and previews of the current roots live; built wherever the settings and roots are read."""
        central = sidecar.central_folder(settings, self.home)[0]
        without_marker = settings["sidecar_storage_mode"] == "centralized" and self.unmarked(central)
        roots = self.roots(settings)
        files = {root.path: self.root_file(root.path) for group in roots.values() for root in group}
        return sidecar.build_layout(settings, roots, self.home, without_marker, files)

    def unmarked(self, central: str) -> bool:
        """`sidecar.unmarked` of a central folder, checked once and then kept: the marker only appears through ensure_central or a migration.
        The first check is done in a thread at start and when the setting is saved, so the event loop does not wait on a slow share."""
        if central not in self._unmarked:
            self._unmarked[central] = sidecar.unmarked(central)
        return self._unmarked[central]

    def marked(self, central: str) -> None:
        self._unmarked[central] = False

    def root_file(self, root: str) -> str | None:
        """`sidecar.read_root_key` of a root, kept like `unmarked`; read again by `mark_roots` in a thread at start and when the setting is saved."""
        if root not in self._root_files:
            self._root_files[root] = sidecar.read_root_key(root)
        return self._root_files[root]

    def mark_roots(self, settings: dict) -> None:
        """Read the root files again; in an effective centralized mode, write the root file of every root that has none with the key the root
        has now, so that an existing mirror stays in use and another OS that reaches the root by another path finds it. A root whose file names
        another mirror than the one this system made before has that older mirror merged into it. Blocking."""
        for group in self.roots(settings).values():
            for root in group:
                self._root_files[root.path] = sidecar.read_root_key(root.path)
        layout = self.layout(settings)
        if not layout.centralized:
            return
        for library, root in layout.roots:
            key, own = sidecar.mirror_key(library, root, layout), sidecar.root_key(root, layout.folded)
            if self._root_files[root] is None:
                self._root_files[root] = key if sidecar.write_root_file(root, key) else None
            elif key != own and os.path.isdir(f"{layout.central}/{library}/{own}"):
                # The mirror this system used before the root file named another one.
                try:
                    sidecar.absorb(layout.central, library, own, key)
                except OSError as error:
                    log.warning("MooBox LM could not merge the metadata folder %s/%s into %s, trying again at the next start: %s", library, own, key, error)

    def check_central(self, settings: dict, value: str) -> str:
        """A stored central folder against the roots, the recipes root, the example images folder and the manager's own folder."""
        blocked = [root.path for group in self.roots(settings).values() for root in group]
        recipes = self.recipes.root_of(settings) if self.recipes else None
        examples = settings["example_images_path"].strip()
        blocked += [folder for folder in (recipes, examples) if folder]
        return sidecar.check_central(value, blocked, self.home)

    def ensure_central(self, settings: dict) -> None:
        """Create the central folder with its marker when the stored mode is centralized; that makes the mode effective."""
        if settings["sidecar_storage_mode"] == "centralized":
            central = sidecar.central_folder(settings, self.home)[0]
            sidecar.register(central, {})
            self.marked(central)
            self.mark_roots(settings)

    def _rebuilding(self) -> bool:
        """The rebuild after an upgrade has been started and has not ended; it has not registered its scan jobs yet in the first moments."""
        return bool(self._rebuild and not self._rebuild.done())

    def _active(self, library: str) -> bool:
        return bool(self._jobs[library]) or library in self.first_pending or (self._rebuilding() and self.scanned.get(library) is not None)

    def _scanning(self) -> bool:
        return any(self._jobs.values()) or bool(self.first_task and not self.first_task.done()) or self._rebuilding()

    def _details(self, library: str | None = None) -> str:
        if library:
            return self.progress.get(library) or f"Scanning {DISPLAY_WORDS[library]}"
        running = next((job.library for jobs in self._jobs.values() for job in jobs if job.running), None) or next(iter(self.first_pending), None) or next((name for name, jobs in self._jobs.items() if jobs), None)
        return self._details(running) if running else "Preparing the first scan"

    async def init_status(self, page: str | None) -> dict:
        await self.ensure()
        settings = await self.settings.get()
        if page == "recipes":
            return self.recipes.init_status() if self.recipes else {"status": "complete", "details": ""}
        if page:
            if page not in enabled_libraries(settings):
                return {"status": "complete", "details": ""}
            if self._active(page):
                return {"status": "initializing", "details": self._details(page)}
            return {"status": "awaiting_first_scan" if self.scanned.get(page) is None else "complete", "details": ""}
        if self._scanning():
            return {"status": "initializing", "details": self._details()}
        if self.first_error:
            return {"status": "error", "details": self.first_error}
        return {"status": "awaiting_first_scan" if self.first_run == "pending" else "complete", "details": ""}

    # ------------------------------------------------------------------ first run

    def _count(self, roots: dict[str, list[Root]], libraries: list[str], layout: Layout) -> dict:
        info = {}
        for library in libraries:
            files = size = 0
            visited: set[str] = set()
            listed = []
            for root in roots[library]:
                exists = os.path.isdir(root.path)
                listed.append({"path": root.path, "exists": exists})
                if exists:
                    for listing in walk(root.path, "", root.holds, visited, layout):
                        files += len(listing.files)
                        size += sum(file.size for file in listing.files)
            info[library] = {"roots": listed, "file_count": files, "total_bytes": size}
        return info

    async def first_run_info(self) -> dict:
        await self.ensure()
        self.first_error = ""
        settings = await self.settings.get()
        base = {"sidecar_storage_mode": settings["sidecar_storage_mode"], "sidecar_storage_path": settings["sidecar_storage_path"], "standalone": self.standalone}
        if self.first_run != "pending":
            return {"status": "completed", **base}
        libraries = enabled_libraries(settings)
        roots = self.roots(settings)
        key = tuple((name, tuple(root.path for root in roots[name])) for name in libraries)
        if self._counts and self._counts[1] == key and time.monotonic() - self._counts[0] < COUNT_CACHE_SECONDS:
            info = self._counts[2]
        else:
            info = await asyncio.to_thread(self._count, roots, libraries, self.layout(settings))
            self._counts = (time.monotonic(), key, info)
        files = sum(item["file_count"] for item in info.values())
        return {"status": "awaiting_first_scan", **info, "file_count": files, "total_bytes": sum(item["total_bytes"] for item in info.values()),
                "estimated_seconds": max(1, math.ceil(files / 200)), **base}

    async def first_scan_start(self, body: dict) -> dict:
        await self.ensure()
        if not isinstance(body, dict):
            raise LibraryError("invalid_parameter", "Send a JSON object.")
        mode, path, defer = body.get("sidecar_storage_mode"), body.get("sidecar_storage_path"), body.get("defer", False)
        if mode is not None and mode not in sidecar.MODES:
            raise LibraryError("invalid_parameter", "sidecar_storage_mode must be alongside or centralized.")
        if path is not None and not isinstance(path, str):
            raise LibraryError("invalid_parameter", "sidecar_storage_path must be text.")
        if not isinstance(defer, bool):
            raise LibraryError("invalid_parameter", "defer must be true or false.")
        stored = {key: value for key, value in (("sidecar_storage_mode", mode), ("sidecar_storage_path", path)) if value is not None}
        if stored:
            settings = {**await self.settings.get(), **{key: value.strip() for key, value in stored.items()}}
            if settings["sidecar_storage_path"]:
                try:
                    settings["sidecar_storage_path"] = self.check_central(settings, settings["sidecar_storage_path"])
                except ValueError as reason:
                    text = "sidecar_storage_path is required" if str(reason) == "it is not an absolute path" else f"sidecar_storage_path is not usable: {reason}."
                    raise LibraryError("invalid_parameter", text) from None
            try:
                await asyncio.to_thread(self.ensure_central, settings)
            except OSError as error:
                raise LibraryError("invalid_parameter", f"The central metadata folder cannot be created: {error}") from None
            await self.settings.update({key: settings[key] for key in stored})
        if self.first_task and not self.first_task.done():
            return {"status": "already_running"}
        if defer:
            if self.first_run == "pending":
                await self._set_first_run("deferred")
            return {"status": "deferred"}
        settings = await self.settings.get()
        libraries = [name for name in enabled_libraries(settings) if self.scanned.get(name) is None]
        if not libraries:
            if self.first_run != "done":
                await self._set_first_run("done")
            return {"status": "completed"}
        self.first_error = ""
        self.first_pending = set(libraries)
        self.first_task = asyncio.create_task(self._first_scan(libraries))
        return {"status": "scanning"}

    async def _set_first_run(self, value: str) -> None:
        self.first_run = value
        await asyncio.to_thread(self.database.set_first_run, value)

    async def _first_scan(self, libraries: list[str]) -> None:
        first = self.first_run != "done"
        try:
            for library in libraries:
                try:
                    await self.scan(library, full=True)
                finally:
                    self.first_pending.discard(library)
            await self._set_first_run("done")
            if first and self.after_first_scan:
                await self.after_first_scan()
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.first_error = str(error) or "The first scan failed."
        finally:
            self.first_pending.clear()

    # ------------------------------------------------------------------ scanning

    async def scan(self, library: str, roots: list[str] | None = None, folder: str | None = None, full: bool = False) -> dict:
        await self.ensure()
        settings = await self.settings.get()
        library_roots = self.roots(settings)[library] if library in enabled_libraries(settings) else []
        keys = {path_key(root.path) for root in library_roots}
        wanted = None
        if roots:
            wanted = frozenset(path_key(normalise_path(value)) for value in roots)
            if not wanted <= keys:
                raise LibraryError("unknown_root", "roots names a folder that is not a root of this library.")
        if folder is not None:
            try:
                folder = valid_folder(folder)
            except ParamError as error:
                raise LibraryError(error.code, str(error)) from None
        full = full or self.scanned.get(library) is None
        key = ("full",) if full else ("quick", wanted, folder)
        for job in self._jobs[library]:
            if job.key == key:
                return {**await asyncio.shield(job.future), "joined": True}
        job = Job(library, key, asyncio.get_running_loop().create_future())
        self._jobs[library].append(job)
        self.progress.setdefault(library, f"Scanning {DISPLAY_WORDS[library]}: 0 files")
        scope = Scope() if full else Scope(wanted, folder)
        task = asyncio.create_task(self._run(job, library_roots, scope, full, self.layout(settings)))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return await asyncio.shield(job.future)

    async def _run(self, job: Job, roots: list[Root], scope: Scope, full: bool, layout: Layout) -> None:
        library = job.library
        lock = self._locks.setdefault(library, asyncio.Lock())
        try:
            async with lock:
                job.running = True
                self.progress[library] = f"Scanning {DISPLAY_WORDS[library]}: 0 files"
                if job.cancel.is_set():
                    result = ScanResult(cancelled=True)
                else:
                    def progress(count: int) -> None:
                        self.progress[library] = f"Scanning {DISPLAY_WORDS[library]}: {count} files"
                    result = await asyncio.to_thread(scan_library, self.database, library, roots, scope, full, job.cancel, progress, layout, self.scan_hook)
                if not result.cancelled:
                    now = time.time()
                    await asyncio.to_thread(self.database.set_scanned, library, now, json.dumps([root.path for root in roots]))
                    self.scanned[library] = now
            answer = {"status": "cancelled", "message": "The scan was cancelled."} if result.cancelled else {"status": "success", "message": f"Scan finished: {result.added} added, {result.removed} removed, {result.updated} updated."}
            if not result.cancelled and not full:
                answer.update(added=result.added, removed=result.removed, updated=result.updated, scanned_roots=result.scanned_roots, skipped_roots=result.skipped_roots)
            job.future.set_result(answer)
        except BaseException as error:
            if not job.future.done():
                job.future.set_exception(LibraryError("storage_error", f"The scan failed: {error}", 500))
            if isinstance(error, asyncio.CancelledError):
                raise
        finally:
            self._jobs[library].remove(job)
            if not self._jobs[library]:
                self.progress.pop(library, None)

    def cancel(self, library: str) -> None:
        for job in self._jobs[library]:
            job.cancel.set()

    async def _rebuild_after_upgrade(self) -> None:
        """A database upgraded in place keeps its rows; one background full scan per scanned library derives them again."""
        for library in enabled_libraries(await self.settings.get()):
            if self.scanned.get(library) is not None:
                try:
                    await self.scan(library, full=True)
                except LibraryError:
                    continue

    async def startup_scan(self) -> None:
        """One quick scan of every library that was scanned before; list requests answer from the cache meanwhile."""
        await asyncio.sleep(2)
        await self.ensure()
        if self._rebuild:
            return
        for library in enabled_libraries(await self.settings.get()):
            if self.scanned.get(library) is not None:
                try:
                    await self.scan(library)
                except LibraryError:
                    continue

    async def close(self) -> None:
        for jobs in self._jobs.values():
            for job in jobs:
                job.cancel.set()
        pending = [*self._tasks, *([self.first_task] if self.first_task else []), *([self._rebuild] if self._rebuild else [])]
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)

    # ------------------------------------------------------------------ reading

    def _read(self, work):
        connection = self.database.connect()
        try:
            fold_pending(connection)
            return work(connection)
        finally:
            connection.close()

    async def read(self, work):
        await self.ensure()
        return await asyncio.to_thread(self._read, work)

    async def _enabled(self, library: str) -> tuple[dict, str]:
        """The settings and the library to query; a disabled library is answered like an empty one."""
        settings = await self.settings.get()
        return settings, library if library in enabled_libraries(settings) else "-"

    async def list(self, library: str, query) -> dict:
        params = parse_list(query)
        if self.updates and not self._active(library):
            await self.updates.ensure(library)
        settings, scope = await self._enabled(library)
        roots = self.roots(settings)[library]
        library = scope

        def work(connection):
            unreachable = {root.path for root in roots if not os.path.isdir(root.path)}
            return list_models(connection, library, params, settings, unreachable)
        return await self.read(work)

    async def facets(self, library: str, query) -> dict:
        params = parse_list(query, paged=False)
        requested = Query(query).values("facet")
        names = [name for name in dict.fromkeys(requested) if name in filters.FACETS] if requested else list(filters.FACETS)
        settings, scope = await self._enabled(library)
        return await self.read(lambda connection: filters.facets(connection, scope, params, names, settings))

    async def options(self, library: str, kind: str, query) -> list[dict]:
        limit = filters.limit_of(query)
        settings, scope = await self._enabled(library)
        if kind == "model-types" and library in FILE_LIBRARIES:
            return []
        text = Query(query).text("q", "") or ""
        work = {"base-models": lambda c: filters.base_models(c, scope, settings, limit), "top-tags": lambda c: filters.top_tags(c, scope, settings, limit),
                "model-types": lambda c: filters.model_types(c, scope, settings, limit), "search-tags": lambda c: filters.top_tags(c, scope, settings, limit, text)}[kind]
        return await self.read(work)

    async def excluded(self, library: str, query) -> dict:
        settings, scope = await self._enabled(library)
        roots = self.roots(settings)[library]
        return await self.read(lambda connection: filters.excluded(connection, scope, query, settings, {root.path for root in roots if not os.path.isdir(root.path)}))

    async def priority_tags(self) -> dict:
        texts = (await self.settings.get())["priority_tags"]
        return {name: filters.priority_tags(texts.get(name, "")) for name in ("lora", "checkpoint", "embedding")}

    async def check_models_exist(self, value: str | None) -> list[dict]:
        ids = filters.parse_model_ids(value)
        libraries = [name for name in enabled_libraries(await self.settings.get()) if name not in FILE_LIBRARIES]
        return await self.read(lambda connection: filters.check_models_exist(connection, ids, libraries))

    async def tool_list(self, library: str, kind: str) -> list[dict]:
        settings, scope = await self._enabled(library)
        roots = self.roots(settings)[library]
        function = filters.find_duplicates if kind == "duplicates" else filters.find_filename_conflicts
        return await self.read(lambda connection: function(connection, scope, settings, {root.path for root in roots if not os.path.isdir(root.path)}))

    def root_paths(self, settings: dict, library: str) -> list[str]:
        return [root.path for root in self.roots(settings)[library]]

    async def tree(self, library: str, model_root: str | None, include_empty: bool) -> dict:
        settings = await self.settings.get()
        roots = self.roots(settings)[library]
        if model_root is not None:
            roots = [root for root in roots if path_key(root.path) == path_key(normalise_path(model_root))]

        def work(connection):
            folders: list[str] = []
            for root in roots:
                folders += [row[0] for row in connection.execute("SELECT DISTINCT folder FROM models WHERE library = ? AND root = ? AND exclude = 0", (library, root.path))]
            if include_empty:
                visited: set[str] = set()
                for root in roots:
                    if os.path.isdir(root.path):
                        folders += list(directories_below(root.path, visited))
            return folder_tree(folders)
        return await self.read(work)

    async def relative_paths(self, library: str, search: str, limit: int, match_model_name: bool) -> list[dict]:
        rows = await self.read(lambda connection: relative_paths(connection, library, search, limit, match_model_name))
        return [path_item(row) for row in rows]

    async def resolve_folder(self, library: str, folder: str) -> list[dict]:
        settings = await self.settings.get()
        roots = self.roots(settings)[library]

        def work():
            found = []
            for root in roots:
                parts = folder.split("/")
                path = root.path
                linked = False
                for part in parts:
                    path = f"{path}/{part}"
                    linked = linked or os.path.islink(path) or getattr(os.path, "isjunction", lambda _: False)(path)
                if os.path.isdir(path):
                    found.append({"folder_path": path, "root": root.path, "is_symlink": linked})
            return found
        return await asyncio.to_thread(work)

    async def folder_index(self) -> dict:
        return await self.read(lambda connection: folder_index(connection, "loras"))

    async def preview_known(self, path: str) -> bool:
        wanted = path.replace("\\", "/")
        return await self.read(lambda connection: connection.execute("SELECT 1 FROM models WHERE preview_path = ? LIMIT 1", (wanted,)).fetchone() is not None
                               or connection.execute("SELECT 1 FROM recipes WHERE media_path = ? LIMIT 1", (wanted,)).fetchone() is not None)
