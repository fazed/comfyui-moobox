"""Detail reads and metadata writes: sidecar edits, hashing, previews, locations and the widget routes."""
from __future__ import annotations

import asyncio
import hashlib
import itertools
import json
import os
import sqlite3
import sys
import threading
import time
from collections.abc import Callable
from urllib.parse import quote

from . import editing, netfetch, previews
from .db import save_model
from .items import item_row
from .library import MODEL_EXTENSIONS, info_for, read_sidecar
from .locations import Locations, safe_path
from .service import LibraryService
from .sidecar import DetailError, Layout, atomic_write, companion_dir, dumps, prepare, preview_target, read_strict, sidecar_path, sidecar_source

NOT_FOUND = "Model not found in the library."
FILE_MISSING = "Model file no longer exists"
BLOCK = 1 << 20
PROGRESS_KEEP_SECONDS = 60
FOLDED = sys.platform == "win32"
TEMP_IDS = itertools.count()  # a clock repeats within one tick on Windows, so it cannot name two part files


def not_found() -> DetailError:
    return DetailError("not_found", NOT_FOUND, 404)


class DetailService:
    def __init__(self, library: LibraryService, tmp_dir: str):
        self.library = library
        self.tmp_dir = tmp_dir
        self.clock = time.monotonic
        self.open_file: Callable[[str], object] = lambda path: open(path, "rb")
        self.resolver = netfetch.system_resolver
        self.connector = netfetch.connector
        self.locations = Locations()
        self.peer_of: Callable = lambda request: (request.transport.get_extra_info("peername") or (None,))[0] if request.transport else None
        self._locks: dict[str, asyncio.Lock] = {}
        self._hash_lock = asyncio.Lock()
        self._jobs: dict[str, asyncio.Future] = {}
        self._progress: dict[str, dict] = {}
        self._bulk_locks: dict[str, asyncio.Lock] = {}
        self._bulk_cancel: dict[str, threading.Event] = {}
        self._tasks: set[asyncio.Task] = set()
        self._closing = threading.Event()

    # ------------------------------------------------------------------ lookup and checks

    async def lookup(self, library: str | None, value) -> sqlite3.Row:
        """The cached model named by a path, decided from the cache alone."""
        if not isinstance(value, str) or not value.strip():
            raise DetailError("invalid_parameter", "file_path is required.", 400)
        path = value.replace("\\", "/").rstrip("/")
        column = "path_lower" if FOLDED else "file_path"
        wanted = path.casefold() if FOLDED else path
        query = f"SELECT * FROM models WHERE {column} = ?" + (" AND library = ?" if library else "")
        rows = await self.library.read(lambda connection: connection.execute(query, [wanted, library] if library else [wanted]).fetchall())
        if not rows:
            raise not_found()
        return rows[0]

    async def require_file(self, row) -> None:
        if not await asyncio.to_thread(os.path.isfile, row["file_path"]):
            raise DetailError("file_missing", FILE_MISSING, 409)

    def lock(self, path: str) -> asyncio.Lock:
        return self._locks.setdefault(path.casefold(), asyncio.Lock())

    async def layout(self) -> Layout:
        return self.library.layout(await self.library.settings.get())

    # ------------------------------------------------------------------ reading

    async def sidecar_of(self, row) -> dict:
        layout = await self.layout()
        return await asyncio.to_thread(lambda: read_sidecar(sidecar_source(row["file_path"], layout)) or {})

    async def readable_sidecar(self, row) -> dict:
        """The sidecar of a model, or sidecar_unreadable (W3); the lookup of its place runs in the thread too."""
        layout = await self.layout()
        return await asyncio.to_thread(lambda: read_strict(sidecar_source(row["file_path"], layout)))

    async def metadata(self, library: str, path) -> dict | None:
        data = await self.sidecar_of(await self.lookup(library, path))
        civitai = data.get("civitai")
        return civitai if isinstance(civitai, dict) and civitai else None

    @staticmethod
    def description_of(data: dict) -> str:
        civitai = data.get("civitai") if isinstance(data.get("civitai"), dict) else {}
        model = civitai.get("model") if isinstance(civitai.get("model"), dict) else {}
        for value in (data.get("modelDescription"), model.get("description"), civitai.get("description")):
            if isinstance(value, str) and value:
                return value
        return ""

    async def description(self, library: str, path) -> str:
        return self.description_of(await self.sidecar_of(await self.lookup(library, path)))

    async def civitai_url(self, library: str, name) -> str:
        if not isinstance(name, str) or not name.strip():
            raise DetailError("invalid_parameter", "name is required.", 400)
        rows = await self.library.read(lambda connection: connection.execute(
            "SELECT civ_model_id, civ_id FROM models WHERE library = ? AND s_file = ? ORDER BY key_rel, path_lower", (library, name.strip().casefold())).fetchall())
        if not rows:
            raise not_found()
        model_id, version = rows[0]["civ_model_id"], rows[0]["civ_id"]
        if model_id is None:
            return ""
        return f"https://civitai.com/models/{model_id}" + (f"?modelVersionId={version}" if version is not None else "")

    # ------------------------------------------------------------------ writing

    def _refresh(self, row, layout: Layout) -> None:
        """Rebuild the cache row of a model from the disk with the code a scan uses (W9)."""
        info = info_for(row["file_path"], row["root"], row["folder"], layout)
        if info is None:
            return
        connection = self.library.database.connect()
        try:
            hashed = connection.execute("SELECT sha256 FROM hashes WHERE path = ? AND size = ? AND mtime_ns = ?", (info.path, info.size, info.mtime_ns)).fetchone()
            built = item_row(info, row["library"], row["root"], row["sub_type"], read_sidecar(info.sidecar), hashed["sha256"] if hashed else "")
            if built is not None:
                save_model(connection, built)
                connection.commit()
        finally:
            connection.close()

    def _edit(self, row, mutate: Callable[[dict], tuple[dict, dict]], before: Callable[[], None] | None, layout: Layout) -> dict:
        """Read the sidecar where it is (in centralized mode possibly still next to the model), write it where the layout puts it."""
        path = sidecar_path(row["file_path"], layout)
        try:
            source = sidecar_source(row["file_path"], layout)
            data = read_strict(source)
            if before:
                before()
            new, extra = mutate(data)
            changed = new != data
            if changed:
                prepare(row["file_path"], layout)
                atomic_write(path, dumps(new))
            if changed or before:
                self._refresh(row, layout)
        except OSError as error:
            raise DetailError("storage_error", f"The metadata could not be written: {error}", 500) from None
        except sqlite3.Error as error:
            raise DetailError("storage_error", f"The library cache could not be updated: {error}", 500) from None
        return extra

    async def edit(self, row, mutate, before=None) -> dict:
        layout = await self.layout()
        async with self.lock(row["file_path"]):
            return await asyncio.to_thread(self._edit, row, mutate, before, layout)

    async def save(self, library: str, body: dict) -> dict:
        edits = editing.validate_save(body)
        row = await self.lookup(library, body.get("file_path"))
        await self.require_file(row)
        return await self.edit(row, lambda data: editing.apply_edits(data, edits, lambda: editing.detect_quantization(row["file_path"], data.get("civitai"))))

    # ------------------------------------------------------------------ bulk

    def cancel_bulk(self, library: str) -> None:
        if library in self._bulk_cancel:
            self._bulk_cancel[library].set()

    async def bulk_save(self, library: str, body: dict) -> dict:
        paths, updates, tags, dry = editing.validate_bulk(body)
        if dry:
            return await self._dry_run(library, paths, updates, tags)
        lock = self._bulk_locks.setdefault(library, asyncio.Lock())
        async with lock:
            cancel = self._bulk_cancel[library] = threading.Event()
            updated, failed, results = 0, 0, []
            cancelled = False
            for path in paths:
                if cancel.is_set():
                    cancelled = True
                    break
                try:
                    row = await self.lookup(library, path)
                    await self.require_file(row)
                    await self.edit(row, lambda data: (editing.apply_bulk(data, updates, tags), {}))
                    updated += 1
                except DetailError as error:
                    failed += 1
                    results.append({"file_path": path, "success": False, "error": str(error)})
            self._bulk_cancel.pop(library, None)
        return {"updated": updated, "failed": failed, "cancelled": cancelled, "results": results}

    async def _dry_run(self, library: str, paths, updates, tags) -> dict:
        plan, counts = [], {"ok": 0, "skip": 0, "error": 0}
        for path in paths:
            try:
                row = await self.lookup(library, path)
                await self.require_file(row)
                data = await self.readable_sidecar(row)
                status, reason = ("skip", "unchanged") if editing.apply_bulk(data, updates, tags) == data else ("ok", None)
            except DetailError as error:
                status, reason = "error", error.code
            counts[status] += 1
            plan.append({"op": "bulk_metadata", "source": path, "target": None, "status": status, "reason": reason})
        return {"dry_run": True, "summary": {"total": len(paths), "ok": counts["ok"], "skipped": counts["skip"], "conflicts": 0, "errors": counts["error"]}, "plan": plan}

    # ------------------------------------------------------------------ hashing

    def hash_progress(self, row) -> dict:
        state = self._progress.get(row["file_path"].casefold())
        if state and state["status"] in ("completed", "failed") and self.clock() - state["finished"] > PROGRESS_KEEP_SECONDS:
            state = None
        if state is None:
            return {"status": "idle", "bytes_done": 0, "bytes_total": 0}
        answer = {key: state[key] for key in ("status", "bytes_done", "bytes_total")}
        for key in ("sha256", "error"):
            if key in state:
                answer[key] = state[key]
        return answer

    async def progress(self, library: str, path) -> dict:
        return self.hash_progress(await self.lookup(library, path))

    async def calculate_hash(self, library: str, path) -> str:
        row = await self.lookup(library, path)
        await self.require_file(row)
        key = row["file_path"].casefold()
        job = self._jobs.get(key)
        if job is None:
            job = self._jobs[key] = asyncio.get_running_loop().create_future()
            self._progress[key] = {"status": "queued", "bytes_done": 0, "bytes_total": 0}
            task = asyncio.create_task(self._hash_job(row, key, job))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        return await asyncio.shield(job)

    async def _hash_job(self, row, key: str, job: asyncio.Future) -> None:
        state = self._progress[key]
        try:
            async with self._hash_lock:
                state["status"] = "calculating"
                await self.readable_sidecar(row)
                stat = await asyncio.to_thread(os.stat, row["file_path"])
                state["bytes_total"] = stat.st_size
                if row["sha256"] and row["hash_status"] == "completed":
                    sha, state["bytes_done"] = row["sha256"], stat.st_size
                else:
                    sha = await asyncio.to_thread(self._hash_file, row["file_path"], state, stat)
                    await asyncio.to_thread(self._remember, row["file_path"], stat, sha)
                size = stat.st_size
                await self.edit(row, lambda data: ({**data, "sha256": sha, "hash_status": "completed", "size": size}, {}))
            state.update(status="completed", sha256=sha, finished=self.clock())
            job.set_result(sha)
        except BaseException as error:
            problem = error if isinstance(error, DetailError) else DetailError("storage_error", f"The file could not be read: {error}", 500)
            state.update(status="failed", error=str(problem), finished=self.clock())
            if isinstance(error, OSError):
                await asyncio.to_thread(self._mark_failed, row["file_path"])
            if not job.done():
                job.set_exception(problem)
            if isinstance(error, asyncio.CancelledError):
                raise
        finally:
            self._jobs.pop(key, None)

    async def compute_hash(self, row) -> str:
        """The SHA-256 of a model file, read in a worker thread and kept in the hash table; a file that changes while it is read is read once more."""
        path = row["file_path"]
        async with self._hash_lock:
            for attempt in (1, 2):
                try:
                    stat = await asyncio.to_thread(os.stat, path)
                    sha = await asyncio.to_thread(self._hash_file, path, {"bytes_done": 0}, stat)
                except OSError as error:
                    raise DetailError("hash_failed", f"The file could not be read: {error}", 500) from None
                except DetailError as error:
                    if error.code != "file_changed":
                        raise
                    if attempt == 2:
                        raise DetailError("hash_failed", "The file kept changing while it was read.", 500) from None
                    continue
                await asyncio.to_thread(self._remember, path, stat, sha)
                return sha

    def _hash_file(self, path: str, state: dict, before) -> str:
        digest = hashlib.sha256()
        with self.open_file(path) as file:
            while block := file.read(BLOCK):
                if self._closing.is_set():
                    raise DetailError("storage_error", "The server is shutting down.", 500)
                digest.update(block)
                state["bytes_done"] += len(block)
        after = os.stat(path)
        if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
            raise DetailError("file_changed", "The file changed while it was read.", 409)
        return digest.hexdigest()

    def _remember(self, path: str, stat, sha: str) -> None:
        connection = self.library.database.connect()
        try:
            connection.execute("INSERT INTO hashes (path, size, mtime_ns, sha256) VALUES (?, ?, ?, ?) ON CONFLICT(path) DO UPDATE SET size = excluded.size, mtime_ns = excluded.mtime_ns, sha256 = excluded.sha256",
                               (path, stat.st_size, stat.st_mtime_ns, sha))
            connection.commit()
        finally:
            connection.close()

    def _mark_failed(self, path: str) -> None:
        connection = self.library.database.connect()
        try:
            connection.execute("UPDATE models SET hash_status = 'failed' WHERE file_path = ?", (path,))
            connection.commit()
        finally:
            connection.close()

    # ------------------------------------------------------------------ trained words

    async def trained_words(self, path) -> dict:
        row = await self.lookup(None, path)
        if os.path.splitext(row["file_path"])[1].lower() not in (".safetensors", ".sft"):
            raise DetailError("invalid_parameter", "File must be a safetensors file", 400)
        await self.require_file(row)
        header = await asyncio.to_thread(editing.read_header, row["file_path"])
        words, tokens = editing.trained_words(header)
        return {"trained_words": words, "class_tokens": tokens}

    # ------------------------------------------------------------------ previews

    def temp_path(self, name: str = "upload") -> str:
        os.makedirs(self.tmp_dir, exist_ok=True)
        return os.path.join(self.tmp_dir, f"{name}-{os.getpid()}-{next(TEMP_IDS)}.part")

    @staticmethod
    def level_of(value, text: bool) -> int:
        if value is None:
            return 0
        if text:
            if not isinstance(value, str) or not value.strip().isdecimal():
                raise DetailError("invalid_parameter", "nsfw_level must be one of 0, 1, 2, 4, 8, 16, 32.", 400)
            value = int(value)
        return editing._level("nsfw_level", value)

    async def replace_preview(self, library: str, temp: str, model_path, level) -> dict:
        """Replace the preview with the checked upload at `temp` (the caller removes the temp file)."""
        value = self.level_of(level, True)
        row = await self.lookup(library, model_path)
        await self.require_file(row)
        return await self._place_preview(row, temp, value)

    async def preview_from_url(self, library: str, body: dict) -> dict:
        url, level = body.get("image_url"), body.get("nsfw_level", 0)
        if not isinstance(url, str):
            raise DetailError("invalid_parameter", "image_url must be text.", 400)
        value = self.level_of(level, False)
        row = await self.lookup(library, body.get("model_path"))
        await self.require_file(row)
        netfetch.check_url(url)
        temp = self.temp_path("url")
        try:
            await asyncio.to_thread(netfetch.download, url, temp, self.resolver, self.connector, self.clock)
            return await self._place_preview(row, temp, value)
        finally:
            await asyncio.to_thread(_remove, temp)

    async def _place_preview(self, row, temp: str, level: int) -> dict:
        extension, data = await asyncio.to_thread(previews.prepare, temp)
        layout = await self.layout()
        target = preview_target(row["file_path"], extension, layout)

        def before():
            prepare(row["file_path"], layout)
            previews.place(target, temp, data)
            previews.remove_others(row["file_path"], target, layout)
        await self.edit(row, lambda sidecar: ({**sidecar, "preview_url": target.replace("\\", "/"), "preview_nsfw_level": level}, {}), before)
        fresh = await self.lookup(row["library"], row["file_path"])
        return {"preview_url": preview_url(fresh), "preview_nsfw_level": level}

    # ------------------------------------------------------------------ locations

    async def open_location(self, kind: str, body: dict, request) -> dict:
        settings = await self.library.settings.get()
        roots = [root.path for group in self.library.roots(settings).values() for root in group]
        path = safe_path(body.get("file_path"), roots)
        if kind == "sidecar":
            row = await self.lookup(None, path)
            layout = self.library.layout(settings)
            sidecar = await asyncio.to_thread(sidecar_source, row["file_path"], layout)
            target = sidecar if await asyncio.to_thread(self.locations.exists, sidecar) else companion_dir(row["file_path"], layout)
        else:
            if not await asyncio.to_thread(self.locations.exists, path):
                raise not_found()
            target = path
        return await asyncio.to_thread(self.locations.show, target, self.peer_of(request), request.headers)

    # ------------------------------------------------------------------ widget routes

    async def resolve_name(self, name) -> sqlite3.Row:
        if not isinstance(name, str) or not name.strip():
            raise DetailError("invalid_parameter", "name is required.", 400)
        text = name.strip().replace("\\", "/").lstrip("/")
        lower = text.casefold()
        for extension in MODEL_EXTENSIONS:
            if lower.endswith(extension):
                lower = lower[: -len(extension)]
                break
        last = lower.rsplit("/", 1)[-1]
        settings = await self.library.settings.get()
        roots = [root.path for root in self.library.roots(settings)["loras"]]

        def work(connection):
            exact = [row for extension in MODEL_EXTENSIONS for row in connection.execute("SELECT * FROM models WHERE library = 'loras' AND rel_lower = ?", (lower + extension,))]
            return exact or connection.execute("SELECT * FROM models WHERE library = 'loras' AND s_file = ?", (last,)).fetchall()
        rows = await self.library.read(work)
        if not rows:
            raise not_found()
        rows.sort(key=lambda row: (row["ext"] != ".safetensors", roots.index(row["root"]) if row["root"] in roots else len(roots), row["key_rel"]))
        return rows[0]

    async def details(self, name) -> dict:
        row = await self.resolve_name(name)
        item = json.loads(row["item"])
        data = await self.sidecar_of(row)
        civitai = {key: item["civitai"][key] for key in ("id", "modelId", "name") if item.get("civitai") and key in item["civitai"]}
        civitai["trainedWords"] = trigger_words_of(item)
        return {"metadata": {
            "file_path": row["file_path"], "file_name": item["file_name"], "model_name": item["model_name"], "base_model": item["base_model"],
            "sha256": item["sha256"], "notes": item["notes"], "usage_tips": item["usage_tips"], "tags": item["tags"],
            "preview_url": f"/api/lm/previews?v={row['preview_mtime_ns'] // 1_000_000_000}&path={quote(row['preview_path'], safe='')}" if row["preview_path"] else "",
            "preview_nsfw_level": item["preview_nsfw_level"],
            "civitai": civitai, "description": self.description_of(data)}}

    async def trigger_words(self, name) -> list[str]:
        return trigger_words_of(json.loads((await self.resolve_name(name))["item"]))

    async def notes(self, name) -> str:
        return json.loads((await self.resolve_name(name))["item"])["notes"]

    async def close(self) -> None:
        self._closing.set()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)


def trigger_words_of(item: dict) -> list[str]:
    words = (item.get("civitai") or {}).get("trainedWords") or []
    return [word.strip() for word in words if isinstance(word, str) and word.strip()]


def preview_url(row) -> str:
    return f"/api/lm/previews?path={quote(row['preview_path'], safe='')}&v={row['preview_mtime_ns'] // 1_000_000_000}" if row["preview_path"] else ""


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass
