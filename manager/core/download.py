"""Civitai downloads: the queue worker and one download (resolve, destination, name, transfer, verify, finish). No ComfyUI imports."""
from __future__ import annotations

import asyncio
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import sys
import time
import uuid
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlsplit

from . import fsops, merge, templates
from .aria2 import OUTCOMES, Aria2Engine, Crash, Lost, RpcFailure, Unavailable
from .detail import DetailService
from .dlstore import HISTORY_KEEP, QUEUE_LIMIT, DownloadStore
from .fileops import FileOps
from .library import MODEL_EXTENSIONS, GGUF, enabled_libraries, normalise_path, path_key
from .listing import valid_folder, ParamError
from .replace import Replacer
from .source_downloads import STATUS_OF, SourceDownloads
from .provider import BULK, INTERACTIVE, USER_AGENT, ConnectionFailure, ProviderError, Response, proxy_url, retry_hint
from .sidecar import DetailError, atomic_write, dumps, inside, mirror_of, prepare, read_strict, sidecar_path
from .sync import SyncService
from . import modelkind
from . import updates as updates_module

log = logging.getLogger(__name__)

STALL_SECONDS = 60.0
DISK_MARGIN = 64 * 1024 * 1024
BACKOFF = (2, 4, 8, 16, 30)
ATTEMPTS = 5
MAX_HOPS = 5
MAX_COOLDOWNS = 10
ENDED_SECONDS = 60
WEIGHT_TYPES = {"Model", "Pruned Model", "Negative", "UNet", "Diffusion Model", "Enhancement LoRA"}
LIBRARY_OF_TYPE = {"lora": "loras", "locon": "loras", "dora": "loras", "checkpoint": "checkpoints", "textualinversion": "embeddings"}
KIND_WORD = {"loras": "lora", "checkpoints": "checkpoint", "embeddings": "embedding"}
DEFAULT_ROOT_KEY = {"loras": "default_lora_root", "checkpoints": "default_checkpoint_root", "embeddings": "default_embedding_root"}
ID_PATTERN = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
CONTENT_RANGE = re.compile(r"^bytes (\d+)-(\d+)/(\d+|\*)$")
UNSATISFIED = re.compile(r"^bytes \*/(\d+)$")
HISTORY_STATUSES = ("completed", "failed", "canceled", "skipped")
RATE_TEXT = "Rate limited by Civitai; retrying automatically."


class Ending(Exception):
    def __init__(self, status: str, code: str | None, text: str | None, **fields):
        super().__init__(text or "")
        self.status, self.code, self.text, self.fields = status, code, text, fields


class Transient(Exception):
    def __init__(self, kind: str):
        super().__init__(kind)
        self.kind = kind


class Requeue(Exception):
    pass


class Restart(Exception):
    """Another attempt from byte 0, at once."""


class FreshAttempt(Exception):
    """aria2c reported an error that one more attempt with a newly resolved URL may cure."""

    def __init__(self, code: int, error_code: str):
        super().__init__(str(code))
        self.code, self.error_code = code, error_code


@dataclass
class Live:
    task: asyncio.Task | None = None
    reason: str = ""
    text: str | None = None
    stage: str | None = "resolving"
    bytes: int = 0
    total: int | None = None
    rate: int | None = None
    samples: deque = field(default_factory=lambda: deque(maxlen=64))


def human(count: float) -> str:
    return f"{count / 1048576:.1f} MB"


def row_error(message: str, code: str = "invalid_parameter", status: int = 400) -> DetailError:
    return DetailError(code, message, status)


def file_id_of(text: str | None) -> int | None:
    try:
        value = json.loads(text) if text else None
    except ValueError:
        return None
    return value.get("id") if isinstance(value, dict) else None


def same_download(first: dict, second: dict) -> bool:
    """True when two queue rows ask for the same file: the same version and file id, or the same model when neither names a version."""
    if first["version_id"] is not None and second["version_id"] is not None:
        if first["version_id"] != second["version_id"]:
            return False
        a, b = file_id_of(first["file_params"]), file_id_of(second["file_params"])
        return a is None or b is None or a == b
    return first["version_id"] is None and second["version_id"] is None and first["model_id"] is not None and first["model_id"] == second["model_id"]


def stem_of(name: str, limit: int = 200) -> str:
    text = fsops.BAD_NAME.sub("_", name).lstrip(".").rstrip(". ")[:limit].rstrip(". ")
    return f"model_{text}" if not text or fsops.DEVICE.match(text) else text


def parse_content_disposition(value: str | None) -> str | None:
    if not value:
        return None
    from urllib.parse import unquote
    star = re.search(r"filename\*\s*=\s*[^']*'[^']*'([^;]+)", value, re.I)
    plain = re.search(r'filename\s*=\s*("([^"]*)"|[^;]+)', value, re.I)
    name = unquote(star.group(1).strip()) if star else (plain.group(2) if plain and plain.group(2) is not None else plain.group(1).strip() if plain else None)
    return os.path.basename((name or "").replace("\\", "/")) or None


class DownloadService(SourceDownloads):
    def __init__(self, library, detail: DetailService, fileops: FileOps, sync: SyncService, base_url: str = "https://civitai.com", allow_loopback: bool = False,
                 free_space: Callable[[str], int] | None = None):
        self.library, self.detail, self.fileops, self.sync = library, detail, fileops, sync
        self.store = DownloadStore(library.database)
        self.base_url = base_url
        self.allow_loopback = allow_loopback
        self.free_space = free_space or self.disk_free
        self.updates = None
        self.after_download = None
        self.replacer = Replacer(self)
        self.sources_live: set[str] = set()
        self.stall = STALL_SECONDS
        self.open_part: Callable = open
        self.held = False
        self.now = sync.now
        self.sleep = sync.requester.sleep
        self.live: dict[str, Live] = {}
        self.transfers: dict[str, Live] = {}
        self.ended: dict[str, tuple[float, dict]] = {}
        self.lock = asyncio.Lock()
        self.wake = asyncio.Event()
        self.loop_task: asyncio.Task | None = None
        self.timer: asyncio.Task | None = None
        self.rate_text: str | None = None
        self.started = False
        self.closing = False
        self.aria2 = Aria2Engine(os.path.join(library.home, "aria2"), sync.requester.clock, sync.requester.sleep)

    @staticmethod
    def disk_free(path: str) -> int:
        while path and not os.path.isdir(path):
            parent = os.path.dirname(path)
            if parent == path:
                break
            path = parent
        return shutil.disk_usage(path or ".").free

    @property
    def gate(self):
        return self.sync.requester.gate("civitai.com")

    async def settings(self) -> dict:
        return await self.library.settings.get()

    # ------------------------------------------------------------------ lifecycle

    async def start(self) -> None:
        await self.library.ensure()
        await asyncio.to_thread(self.store.requeue_interrupted)
        await asyncio.to_thread(self.store.interrupt_replaces)
        self.started = True
        self.ensure_loop()
        self.poke()

    def ensure_loop(self) -> None:
        if self.loop_task is None or self.loop_task.done():
            if self.loop_task is not None and not self.loop_task.cancelled() and self.loop_task.exception():
                log.warning("The download worker stopped and is started again.")
            self.loop_task = asyncio.create_task(self.loop())

    def poke(self) -> None:
        self.wake.set()

    async def close(self) -> None:
        self.closing = True
        for live in self.live.values():
            live.reason = "shutdown"
            if live.task:
                live.task.cancel()
        tasks = [live.task for live in self.live.values() if live.task]
        for task in [*tasks, self.loop_task, self.timer]:
            if task:
                task.cancel()
        await asyncio.gather(*[task for task in [*tasks, self.loop_task, self.timer] if task], return_exceptions=True)
        await self.aria2.close()

    async def loop(self) -> None:
        while True:
            await self.wake.wait()
            self.wake.clear()
            await self.pump()

    async def pump(self) -> None:
        if self.held or self.closing:
            return
        async with self.lock:
            if await asyncio.to_thread(self.store.flag, "dl_paused"):
                return
            remaining = self.gate.remaining()
            if remaining:
                self.schedule_wake(remaining)
                return
            limit = (await self.settings())["download_queue_max_concurrent"]
            for row in await asyncio.to_thread(self.store.queue):
                if len(self.live) >= limit or self.held:
                    break
                if row["status"] == "queued" and row["download_id"] not in self.live:
                    await asyncio.to_thread(self.store.update, row["download_id"], status="downloading", started_at=self.now())
                    live = self.live[row["download_id"]] = Live(bytes=row["bytes_downloaded"], total=row["total_bytes"])
                    live.task = asyncio.create_task(self.run(row["download_id"], live))

    def schedule_wake(self, seconds: float) -> None:
        if self.timer is None or self.timer.done():
            async def later():
                await self.sleep(seconds)
                self.poke()
            self.timer = asyncio.create_task(later())

    # ------------------------------------------------------------------ rows as the clients see them

    def speed(self, live: Live | None) -> float:
        if not live or live.stage:
            return 0
        if live.rate is not None:
            return live.rate
        if not live.samples:
            return 0
        now, last = live.samples[-1]
        window = [sample for sample in live.samples if now - sample[0] <= 5]
        span = now - window[0][0]
        return round((last - window[0][1]) / span, 1) if span > 0 else 0

    def present(self, row) -> dict:
        live = self.live.get(row["download_id"])
        done = live.bytes if live else row["bytes_downloaded"]
        total = (live.total if live and live.total else None) or row["total_bytes"]
        return {
            "download_id": row["download_id"], "model_id": row["model_id"], "model_version_id": row["version_id"], "model_name": row["model_name"], "version_name": row["version_name"],
            "thumbnail_url": row["thumbnail_url"], "source": row["source"], "file_params": row["file_params"], "destination": row["destination"],
            "status": "downloading" if live else row["status"], "priority": row["priority"], "progress": round(done * 100 / total, 1) if total else 0,
            "bytes_downloaded": done, "total_bytes": total, "bytes_per_second": self.speed(live), "error": row["error"], "file_path": row["file_path"],
            "added_at": row["added_at"], "started_at": row["started_at"], "completed_at": None, "stage": live.stage if live else None, "replace_targets": row["replace_targets"], "replace_status": row["replace_status"],
            "engine": row["engine"]}

    @staticmethod
    def present_history(row) -> dict:
        return {
            "id": row["id"], "download_id": row["download_id"], "model_id": row["model_id"], "model_version_id": row["version_id"], "model_name": row["model_name"],
            "version_name": row["version_name"], "thumbnail_url": row["thumbnail_url"], "source": row["source"], "file_params": row["file_params"], "destination": row["destination"],
            "status": row["status"], "error": row["error"], "error_code": row["error_code"], "file_path": row["file_path"], "bytes_downloaded": row["bytes_downloaded"],
            "total_bytes": row["total_bytes"], "progress": row["progress"], "added_at": row["added_at"], "started_at": row["started_at"], "completed_at": row["completed_at"],
            "is_already_exists": row["is_already_exists"], "replace_targets": row["replace_targets"], "replace_status": row["replace_status"], "engine": row["engine"]}

    async def worker(self) -> dict:
        settings = await self.settings()
        remaining = self.gate.remaining()
        aria2 = settings["download_backend"] == "aria2"
        fallback = await self.aria2.fallback(settings) if aria2 else None
        return {"loop_running": bool(self.started and self.loop_task and not self.loop_task.done()), "paused": await asyncio.to_thread(self.store.flag, "dl_paused"),
                "max_concurrent": settings["download_queue_max_concurrent"], "active": len(self.live), "rate_limited": bool(remaining),
                "rate_limited_until": self.now() + remaining if remaining else None, "retry_after": remaining, "rate_limit_error": (self.rate_text or "429 Too Many Requests") if remaining else None,
                "engine": "aria2" if aria2 and fallback is None else "python", "engine_fallback": fallback}

    async def queue_answer(self) -> dict:
        await self.library.ensure()
        rows, stats = await asyncio.to_thread(lambda: (self.store.queue(), self.store.stats()))
        return {"success": True, "queue": [self.present(row) for row in rows], "stats": stats, "queue_worker": True, "worker": await self.worker()}

    async def history_answer(self, query) -> dict:
        await self.library.ensure()
        limit, offset = int_param(query, "limit", 50, 1, 500), int_param(query, "offset", 0, 0, None)
        status = query.get("status")
        if status is not None and status not in HISTORY_STATUSES:
            raise row_error("status must be completed, failed, canceled or skipped.")
        rows, total = await asyncio.to_thread(self.store.history, limit, offset, status)
        return {"success": True, "items": [self.present_history(row) for row in rows], "total": total, "limit": limit, "offset": offset}

    # ------------------------------------------------------------------ D3

    async def add(self, query) -> dict:
        await self.library.ensure()
        settings = await self.settings()
        model_id, version_id = optional_id(query, "model_id"), optional_id(query, "model_version_id")
        if model_id is None and version_id is None:
            raise row_error("model_id or model_version_id is required.")
        download_id = query.get("download_id")
        if download_id is not None and not ID_PATTERN.match(download_id):
            raise row_error("download_id must be 1 to 64 letters, digits, dots, underscores or hyphens.")
        if query.get("source", "civitai") != "civitai":
            raise row_error("Only Civitai downloads are supported.", "unsupported_source")
        file_params = clean_file_params(query.get("file_params"))
        destination = self.parse_destination(query, settings)
        replace = query.getall("replace_file_path", []) if hasattr(query, "getall") else ([query["replace_file_path"]] if "replace_file_path" in query else [])
        thumbnail = query.get("thumbnail_url", "")
        new = {"download_id": download_id or str(uuid.uuid4()), "model_id": model_id, "version_id": version_id, "model_name": (query.get("model_name") or "").strip()[:300],
               "version_name": (query.get("version_name") or "").strip()[:300], "thumbnail_url": thumbnail if re.match(r"^https?://", thumbnail) and len(thumbnail) <= 2000 else "",
               "source": "civitai", "file_params": file_params, "destination": destination, "status": "queued", "priority": 0, "added_at": self.now()}
        async with self.lock:
            queue = await asyncio.to_thread(self.store.queue)
            targets = await self.replacer.targets_of(replace, model_id, version_id, queue) if replace else []
            for row in queue:
                if row["download_id"] == new["download_id"] or same_download(new, row):
                    return {"success": True, "queued": False, "duplicate": True, "reason": "already_queued", "item": self.present(row), "replace_attached": False}
            if download_id and await asyncio.to_thread(self.store.history_ids, download_id):
                return {"success": True, "queued": False, "duplicate": False, "reason": "already_finished", "item": {}, "replace_attached": False}
            if len(queue) >= QUEUE_LIMIT:
                raise row_error("The download queue is full (1000 rows).", "queue_full", 409)
            if targets:
                new["replace_targets"], new["replace_status"] = json.dumps(targets), "pending"
            await asyncio.to_thread(self.store.insert, new)
            row = await asyncio.to_thread(self.store.get, new["download_id"])
        self.ensure_loop()
        self.poke()
        return {"success": True, "queued": True, "duplicate": False, "reason": None, "item": self.present(row), "replace_attached": bool(targets)}

    def parse_destination(self, query, settings: dict) -> str | None:
        root, folder = query.get("model_root"), query.get("relative_path")
        if root is None:
            if folder:
                raise row_error("relative_path needs model_root.")
            return None
        known = {path_key(item.path): item.path for group in self.library.roots(settings).values() for item in group}
        key = path_key(normalise_path(root))
        if key not in known:
            raise row_error(f"model_root is not a configured model root: {root}", "unknown_root")
        use_default = query.get("use_default_paths", "false").lower() == "true"
        try:
            relative = "" if use_default or not folder else valid_folder(folder)
        except ParamError as error:
            raise row_error(str(error), "invalid_folder") from None
        if len(folder or "") > 400:
            raise row_error("relative_path is too long.", "invalid_folder")
        return json.dumps({"model_root": known[key], "relative_path": relative, "use_default_paths": use_default})

    # ------------------------------------------------------------------ row actions

    async def stop(self, download_id: str, reason: str, text: str | None = None) -> bool:
        live = self.live.get(download_id)
        if not live or not live.task or live.stage in ("verifying", "metadata"):
            return False
        live.reason, live.text = reason, text
        live.task.cancel()
        await asyncio.wait({live.task}, timeout=2)
        return True

    async def row_or_missing(self, query):
        download_id = query.get("download_id")
        if not download_id:
            raise row_error("download_id is required.")
        await self.library.ensure()
        return await asyncio.to_thread(self.store.get, download_id)

    @staticmethod
    def missing() -> dict:
        return {"success": False, "error": "Download not found in queue", "code": "not_in_queue"}

    async def pause(self, query) -> dict:
        row = await self.row_or_missing(query)
        if row is None:
            return self.missing()
        async with self.lock:
            if row["download_id"] in self.live:
                if not await self.stop(row["download_id"], "pause"):
                    return {"success": True}
            elif row["status"] == "queued":
                await asyncio.to_thread(self.store.update, row["download_id"], status="paused")
        self.poke()
        return {"success": True}

    async def resume(self, query) -> dict:
        row = await self.row_or_missing(query)
        if row is None:
            return self.missing()
        if row["status"] == "paused" and row["download_id"] not in self.live:
            await asyncio.to_thread(self.store.update, row["download_id"], status="queued")
        self.ensure_loop()
        self.poke()
        return {"success": True}

    async def cancel(self, query) -> dict:
        row = await self.row_or_missing(query)
        if row is None:
            return self.missing()
        await self.end_row(row, "cancel", "Canceled")
        return {"success": True}

    async def remove(self, query) -> dict:
        row = await self.row_or_missing(query)
        if row is None:
            return self.missing()
        await self.end_row(row, "remove")
        return {"success": True}

    async def end_row(self, row, reason: str, text: str | None = None) -> None:
        """Cancel or remove one row, whether or not a transfer runs."""
        download_id = row["download_id"]
        if download_id in self.live:
            if not await self.stop(download_id, reason, text):
                return
        else:
            await asyncio.to_thread(self.drop_files, row)
            if reason == "remove":
                await asyncio.to_thread(self.store.delete, download_id)
            else:
                await asyncio.to_thread(self.store.finish, download_id, status="canceled", error=text, error_code=None, progress=0, completed_at=self.now(), is_already_exists=0, part_path=None)
        self.poke()

    @staticmethod
    def drop_part(path: str | None) -> None:
        """Delete a download's own leftover; any other file name is refused."""
        if path and path.endswith((".part", ".part.aria2")):
            try:
                os.remove(path)
            except OSError:
                pass

    @classmethod
    def drop_files(cls, row) -> None:
        """The .part of a row and the aria2 control file recorded with it; nothing by pattern."""
        cls.drop_part(row["part_path"])
        cls.drop_part(row["control_path"])

    @staticmethod
    def done_bytes(row, part: str | None) -> int:
        """What a stopped row holds: the last completedLength aria2 reported while its control file exists (the .part is sparse), else the .part size."""
        if row["control_path"] and os.path.exists(row["control_path"]):
            return row["aria2_completed"]
        return os.path.getsize(part) if part and os.path.exists(part) else 0

    async def move(self, query, top: bool) -> dict:
        row = await self.row_or_missing(query)
        if row is None:
            return self.missing()
        await asyncio.to_thread(self.store.move_priority, row["download_id"], top)
        self.poke()
        return {"success": True}

    async def set_pause_all(self, value: bool) -> dict:
        await self.library.ensure()
        await asyncio.to_thread(self.store.set_flag, "dl_paused", value)
        self.ensure_loop()
        self.poke()
        return {"success": True, "worker": await self.worker()}

    async def clear(self, query) -> dict:
        await self.library.ensure()
        status = query.get("status")
        if status is not None and status not in ("queued", "paused", "downloading"):
            raise row_error("status must be queued, paused or downloading.")
        wanted = (status,) if status else ("queued", "paused")
        cleared = 0
        for row in await asyncio.to_thread(self.store.queue):
            if (row["status"] if row["download_id"] not in self.live else "downloading") in wanted:
                await self.end_row(row, "remove")
                cleared += 1
        return {"success": True, "cleared": cleared}

    async def set_status(self, query) -> dict:
        status = query.get("status")
        if status not in ("queued", "downloading", "paused"):
            raise row_error("status must be queued, downloading or paused.")
        return await (self.pause(query) if status == "paused" else self.resume(query))

    async def complete(self, query) -> dict:
        status = query.get("status")
        if status not in ("failed", "canceled"):
            raise row_error("The backend completes downloads itself." if status == "completed" else "status must be failed or canceled.")
        text = (query.get("error") or "")[:500]
        row = await self.row_or_missing(query)
        if row is None:
            return self.missing()
        if status == "canceled":
            await self.end_row(row, "cancel", text or "Canceled")
        else:
            await self.fail_row(row, text or "Marked as failed.")
        return {"success": True}

    async def fail_row(self, row, text: str) -> None:
        download_id = row["download_id"]
        if download_id in self.live:
            await self.stop(download_id, "fail", text)
        else:
            await asyncio.to_thread(self.store.finish, download_id, status="failed", error=text, error_code="interrupted", progress=0, completed_at=self.now(), is_already_exists=0)
        self.poke()

    # ------------------------------------------------------------------ history actions

    @staticmethod
    def selector(query) -> tuple[str | None, int | None]:
        number = query.get("id")
        try:
            number = int(number) if number else None
        except ValueError:
            raise row_error("id must be a whole number.") from None
        if not number and not query.get("download_id"):
            raise row_error("download_id or id is required.")
        return query.get("download_id"), (number if number and number > 0 else None)

    async def retry_row(self, row) -> dict | None:
        """Queue a history row again; the queue row it duplicates when there is one. None when the history row is not retryable."""
        async with self.lock:
            queue = await asyncio.to_thread(self.store.queue)
            probe = {"model_id": row["model_id"], "version_id": row["version_id"], "file_params": row["file_params"]}
            for other in queue:
                if same_download(probe, other):
                    return {"item": self.present(other), "duplicate": True}
            part = row["part_path"] if row["part_path"] and os.path.exists(row["part_path"]) else None
            control = row["control_path"] if part and row["control_path"] and os.path.exists(row["control_path"]) else None
            queued = {"download_id": row["download_id"], "model_id": row["model_id"], "version_id": row["version_id"], "model_name": row["model_name"], "version_name": row["version_name"],
                      "thumbnail_url": row["thumbnail_url"], "source": row["source"], "file_params": row["file_params"], "destination": row["destination"], "status": "queued", "priority": 0,
                      "bytes_downloaded": row["bytes_downloaded"] if control else os.path.getsize(part) if part else 0, "total_bytes": row["total_bytes"],
                      "file_path": row["file_path"] if part else None, "part_path": part, "etag": row["etag"] if part else None, "retried": 1, "added_at": self.now(),
                      "source_params": row["source_params"], "engine": row["engine"], "control_path": control, "aria2_completed": row["bytes_downloaded"] if control else 0}
            if row["replace_status"] == "pending" and row["replace_targets"]:
                again = [{**target, "status": None, "note": None, "batch_id": None, "undo_until": None} for target in self.replacer.parse(row["replace_targets"])]
                queued["replace_targets"], queued["replace_status"] = json.dumps(again), "pending"
            await asyncio.to_thread(self.store.retry, row["id"], queued)
            new = await asyncio.to_thread(self.store.get, row["download_id"])
        self.ensure_loop()
        self.poke()
        return {"item": self.present(new)}

    async def history_retry(self, query) -> dict:
        await self.library.ensure()
        download_id, number = self.selector(query)
        row = await asyncio.to_thread(self.store.history_get, download_id, number)
        if row is None:
            return {"success": False, "error": "Download not found in history", "code": "not_in_history"}
        if row["status"] == "completed":
            return {"success": False, "error": "Only failed, canceled or skipped downloads can be retried.", "code": "not_retryable"}
        return {"success": True, **await self.retry_row(row)}

    async def history_retry_all(self) -> dict:
        await self.library.ensure()
        rows, _ = await asyncio.to_thread(self.store.history, HISTORY_KEEP, 0, "failed")
        count = 0
        for row in reversed(rows):
            answer = await self.retry_row(row)
            count += 0 if answer.get("duplicate") else 1
        return {"success": True, "retry_count": count}

    async def history_delete(self, query) -> dict:
        await self.library.ensure()
        download_id, number = self.selector(query)
        row = await asyncio.to_thread(self.store.history_get, download_id, number)
        if row is None:
            return {"success": False, "error": "Download not found in history", "code": "not_in_history"}
        await asyncio.to_thread(self.store.history_delete, row["id"])
        await asyncio.to_thread(self.drop_files, row)
        return {"success": True}

    async def history_clear(self, query) -> dict:
        await self.library.ensure()
        status = query.get("status")
        if status is not None and status not in HISTORY_STATUSES:
            raise row_error("status must be completed, failed, canceled or skipped.")
        rows = await asyncio.to_thread(self.store.history_clear, status)
        for row in rows:
            await asyncio.to_thread(self.drop_files, row)
        return {"success": True, "cleared": len(rows)}

    # ------------------------------------------------------------------ D12

    def track(self, download_id: str) -> Live:
        """A transfer outside the queue that D12 reports like a row until `untrack`."""
        live = self.transfers[download_id] = Live()
        return live

    def untrack(self, download_id: str, status: str) -> None:
        live = self.transfers.pop(download_id)
        progress = 100 if status == "completed" else round(live.bytes * 100 / live.total, 1) if live.total else 0
        self.ended[download_id] = (self.now() + ENDED_SECONDS, {"success": True, "progress": progress, "bytes_downloaded": live.bytes, "total_bytes": live.total,
                                                               "bytes_per_second": 0, "status": status})

    def progress(self, download_id: str) -> dict | None:
        live = self.live.get(download_id) or self.transfers.get(download_id)
        if live:
            total = live.total
            answer = {"success": True, "progress": round(live.bytes * 100 / total, 1) if total else 0, "bytes_downloaded": live.bytes, "total_bytes": total,
                      "bytes_per_second": self.speed(live), "status": "downloading"}
            if live.stage:
                answer["stage"] = live.stage
                if live.stage == "metadata" and download_id in self.sources_live:
                    answer["status"] = "metadata"
            return answer
        ended = self.ended.get(download_id)
        if ended and ended[0] > self.now():
            return ended[1]
        return None

    async def progress_answer(self, download_id: str) -> dict | None:
        await self.library.ensure()
        answer = self.progress(download_id)
        if answer is not None:
            return answer
        row = await asyncio.to_thread(self.store.get, download_id)
        if row is None:
            return None
        part = row["part_path"]
        done = self.done_bytes(row, part) if part and os.path.exists(part) else row["bytes_downloaded"]
        total = row["total_bytes"]
        answer = {"success": True, "progress": round(done * 100 / total, 1) if total else 0, "bytes_downloaded": done, "total_bytes": total, "bytes_per_second": 0, "status": row["status"]}
        if row["error"] and row["status"] == "queued":
            answer["message"] = row["error"]
        return answer

    # ------------------------------------------------------------------ one download

    async def run(self, download_id: str, live: Live) -> None:
        try:
            row = await asyncio.to_thread(self.store.get, download_id)
            await self.execute(dict(row), live)
        except asyncio.CancelledError:
            await asyncio.shield(self.stopped(download_id, live))
            if live.reason == "shutdown":
                raise
        except Ending as end:
            await self.conclude(download_id, live, end)
        except Requeue:
            await asyncio.to_thread(self.store.update, download_id, status="queued", error=RATE_TEXT, bytes_downloaded=live.bytes)
        except Exception as error:
            log.exception("A download failed unexpectedly.")
            await self.conclude(download_id, live, Ending("failed", "storage_error", f"The download failed: {type(error).__name__}"))
        finally:
            self.live.pop(download_id, None)
            self.sources_live.discard(download_id)
            self.poke()

    async def stopped(self, download_id: str, live: Live) -> None:
        reason, size = live.reason, live.bytes
        row = await asyncio.to_thread(self.store.get, download_id)
        if row is None:
            return
        held = {"aria2_completed": size} if row["control_path"] else {}
        if reason == "pause":
            await asyncio.to_thread(self.store.update, download_id, status="paused", bytes_downloaded=size, **held)
        elif reason in ("cancel", "remove"):
            await asyncio.to_thread(self.drop_files, row)
            if reason == "remove":
                await asyncio.to_thread(self.store.delete, download_id)
            else:
                await asyncio.to_thread(self.store.finish, download_id, status="canceled", error=live.text or "Canceled", error_code=None, progress=0,
                                        completed_at=self.now(), is_already_exists=0, part_path=None)
        elif reason == "fail":
            await asyncio.to_thread(self.store.finish, download_id, status="failed", error=live.text, error_code="interrupted", progress=0, completed_at=self.now(), is_already_exists=0)
        else:
            await asyncio.to_thread(self.store.update, download_id, bytes_downloaded=size, **held)

    async def conclude(self, download_id: str, live: Live, end: Ending) -> None:
        completed = end.status == "completed"
        fields = {"status": end.status, "error": end.text, "error_code": end.code, "completed_at": self.now(), "is_already_exists": int(end.fields.get("existing", False)),
                  "progress": 100 if completed else 0}
        for key in ("file_path", "bytes_downloaded", "total_bytes"):
            if key in end.fields:
                fields[key] = end.fields[key]
        if not completed and live.total:
            fields["progress"] = round(live.bytes * 100 / live.total, 1)
        if not completed:
            fields.setdefault("bytes_downloaded", live.bytes)
        await asyncio.to_thread(self.store.finish, download_id, **fields)
        if completed:
            await self.replacer.complete(download_id)
        if completed and not end.fields.get("existing") and end.fields.get("sha256") and self.after_download:
            self.after_download(end.fields["sha256"])
        self.ended[download_id] = (self.now() + ENDED_SECONDS, {"success": True, "progress": fields["progress"], "bytes_downloaded": fields.get("bytes_downloaded", live.bytes),
                                                                   "total_bytes": fields.get("total_bytes", live.total), "bytes_per_second": 0, "status": end.status})

    async def save(self, row: dict, **fields) -> None:
        row.update(fields)
        if not row.get("_plain"):
            await asyncio.to_thread(self.store.update, row["download_id"], **fields)

    def provider_ending(self, error: ProviderError, key: str, early: bool = False) -> Exception:
        if error.kind == "rate_limited":
            return Requeue()
        if error.kind == "unauthorized":
            return self.unauthorized(key, early)
        if error.kind == "unavailable":
            text = str(error) if "Settings" in str(error) else "Civitai could not be reached."
            return Ending("failed", "source_unavailable", text)
        return Ending("failed", "source_error", f"Civitai answered with an error ({error.status or 'unexpected answer'}).")

    @staticmethod
    def unauthorized(key: str, early: bool) -> Ending:
        if early:
            return Ending("failed", "early_access", "This version is in early access on Civitai; the account of the API key has no access yet." if key
                          else "This version is in early access on Civitai; set a Civitai API key of an account with access.")
        return Ending("failed", "source_unauthorized", "Civitai refused the download with this API key." if key else "Civitai refused the download; set a Civitai API key in Settings.")

    async def lookup(self, row: dict, key: str):
        civitai = self.sync.civitai
        try:
            version_id = row["version_id"]
            if version_id is None:
                model = await civitai.model(row["model_id"], BULK)
                versions = [item for item in (model or {}).get("modelVersions") or [] if isinstance(item, dict) and isinstance(item.get("id"), int)]
                if not versions:
                    raise Ending("failed", "source_not_found", "Not found on Civitai: removed, private or a wrong id.")
                version_id = versions[0]["id"]
            version = await civitai.version(version_id, BULK)
            if version is None:
                raise Ending("failed", "source_not_found", "Not found on Civitai: removed, private or a wrong id.")
            model = None
            if isinstance(version.get("modelId"), int):
                try:
                    model = await civitai.model(version["modelId"], BULK)
                except ProviderError as error:
                    if error.kind == "rate_limited":
                        raise
        except ProviderError as error:
            problem = self.provider_ending(error, key)
            if isinstance(problem, Requeue):
                await self.cooldown(row, error)
            raise problem from None
        return version, model

    async def cooldown(self, row: dict, error: ProviderError | None = None, response: Response | None = None) -> None:
        self.rate_text = "429 Too Many Requests"
        count = row["cooldowns"] + 1
        await self.save(row, cooldowns=count)
        if count >= MAX_COOLDOWNS:
            raise Ending("failed", "rate_limited", "Civitai kept rate limiting the download; try again later.")
        self.schedule_wake(max(self.gate.remaining(), 1))

    async def execute(self, row: dict, live: Live) -> None:
        if row["source"] != "civitai":
            return await self.execute_source(row, live)
        settings = await self.settings()
        key = settings.get("civitai_api_key") or ""
        live.stage = "resolving"
        version, model = await self.lookup(row, key)
        version_id = version.get("id", row["version_id"])
        info = version.get("model") if isinstance(version.get("model"), dict) else {}
        fill = {"model_id": version.get("modelId", row["model_id"]), "version_id": version_id}
        fill["model_name"] = row["model_name"] or info.get("name") or (model or {}).get("name") or ""
        fill["version_name"] = row["version_name"] or version.get("name") or ""
        image = next((item.get("url") for item in version.get("images") or [] if isinstance(item, dict) and item.get("type") != "video" and isinstance(item.get("url"), str)), "")
        fill["thumbnail_url"] = row["thumbnail_url"] or image
        await self.save(row, **fill)
        me = (row["added_at"], await self.sequence(row["download_id"]))
        for other in await asyncio.to_thread(self.store.queue):
            if other["download_id"] != row["download_id"] and same_download(row, other) and (other["download_id"] in self.live or (other["added_at"], other["seq"]) < me):
                raise Ending("skipped", "duplicate", "Skipped: the same version is already in the queue.")
        kind = str(info.get("type") or (model or {}).get("type") or "")
        file = self.choose_file(version, row)
        if not row["retried"]:
            await self.skip_rules(version, settings)
        destination = json.loads(row["destination"]) if row["destination"] else None
        library, root, directory, final, stem, plain = self.destination(settings, version, model, file, kind, destination, row)
        sha = ((file.get("hashes") or {}).get("SHA256") or "").lower()
        existing = await self.existing_model(settings, sha, version_id, plain)
        if existing:
            await asyncio.to_thread(self.store.remember_version, fill["model_id"], version_id, self.now())
            raise Ending("completed", None, None, existing=True, file_path=existing["file_path"], bytes_downloaded=0, total_bytes=existing["size"])
        part = f"{final}.part"
        await self.prepare_folder(directory)
        estimate = int(file.get("sizeKB", 0) * 1024)
        self.check_space(directory, row["total_bytes"] or estimate, part)
        await self.save(row, file_path=final, part_path=part)
        original = templates.clean(os.path.splitext(file.get("name") or "")[0])
        resumed = await self.transfer(row, live, version, file, part, key, sha, settings)
        live.stage = "metadata"
        await self.finish(row, live, version, model, library, root, directory, final, part, stem, original, sha, resumed, settings)

    async def sequence(self, download_id: str) -> int:
        row = await asyncio.to_thread(self.store.get, download_id)
        return row["seq"]

    def choose_file(self, version: dict, row: dict) -> dict:
        files = [item for item in version.get("files") or [] if isinstance(item, dict)]
        wanted = file_id_of(row["file_params"])
        if wanted is not None:
            file = next((item for item in files if item.get("id") == wanted), None)
            if file is None:
                raise Ending("failed", "no_file", "This version has no downloadable model file.")
        else:
            weights = [item for item in files if not item.get("type") or item.get("type") in WEIGHT_TYPES]
            file = next((item for item in weights if item.get("primary")), weights[0] if weights else None)
            if file is None:
                raise Ending("failed", "no_file", "This version has no downloadable model file.")
        extension = os.path.splitext(file.get("name") or "")[1].lower()
        if extension not in (*MODEL_EXTENSIONS, GGUF):
            raise Ending("failed", "unsupported_file", f"{file.get('name') or 'This file'} is not a model file MooBox LM can store here.")
        return file

    async def skip_rules(self, version: dict, settings: dict) -> None:
        base = str(version.get("baseModel") or "")
        if base.casefold() in {item.casefold() for item in settings.get("download_skip_base_models") or []}:
            raise Ending("skipped", "skipped_base_model", f"Skipped: base model {base} is on the skip list (Settings > Downloads).")
        if settings.get("skip_previously_downloaded_model_versions") and await asyncio.to_thread(self.store.version_downloaded, version.get("id")):
            listed = await self.library.read(lambda connection: connection.execute("SELECT 1 FROM models WHERE civ_id = ? LIMIT 1", (version.get("id"),)).fetchone())
            if listed is None:
                raise Ending("skipped", "skipped_downloaded_before", "Skipped: this version was downloaded before (Settings > Downloads).")

    async def existing_model(self, settings: dict, sha: str, version_id, name: str) -> dict | None:
        libraries = enabled_libraries(settings)
        marks = ",".join("?" * len(libraries))

        def work(connection):
            if sha:
                return connection.execute(f"SELECT file_path, size FROM models WHERE sha256 = ? AND library IN ({marks}) ORDER BY path_lower LIMIT 1", [sha, *libraries]).fetchone()
            rows = connection.execute(f"SELECT file_path, size FROM models WHERE civ_id = ? AND library IN ({marks}) ORDER BY path_lower", [version_id, *libraries])
            return next((found for found in rows if found["file_path"].rsplit("/", 1)[-1].casefold() == name.casefold()), None)
        return await self.library.read(work)

    def destination(self, settings: dict, version: dict, model: dict | None, file: dict, kind: str, destination: dict | None, row: dict):
        roots = self.library.roots(settings)
        library = LIBRARY_OF_TYPE.get(kind.lower())
        extension = os.path.splitext(file.get("name") or "")[1].lower()
        chosen = None
        if destination:
            key = path_key(destination["model_root"])
            for name, group in roots.items():
                for item in group:
                    if path_key(item.path) == key:
                        chosen, library_of_root = item, name
            if chosen is None:
                raise Ending("failed", "no_root", "No library folder is configured for the chosen folder.")
            if library is None and library_of_root != "other":
                raise Ending("failed", "unsupported_type", f"Civitai type {kind} has no MooBox LM library.")
            library = library_of_root
        else:
            if library is None:
                raise Ending("failed", "unsupported_type", f"Civitai type {kind} has no MooBox LM library.")
            group = roots[library]
            if library == "checkpoints":
                diffusion = file.get("type") in ("UNet", "Diffusion Model") or extension == GGUF
                group = [item for item in group if (item.sub_type == "diffusion_model") == diffusion]
                preferred = settings.get("default_unet_root" if diffusion else "default_checkpoint_root") or ""
            else:
                preferred = settings.get(DEFAULT_ROOT_KEY.get(library, "")) or ""
            chosen = next((item for item in group if preferred and path_key(item.path) == path_key(normalise_path(preferred))), group[0] if group else None)
            if chosen is None:
                raise Ending("failed", "no_root", f"No library folder is configured for {library}.")
        if extension == GGUF and not chosen.gguf:
            raise Ending("failed", "unsupported_file", f"{file.get('name')} is not a model file MooBox LM can store here.")
        sha = ((file.get("hashes") or {}).get("SHA256") or "").lower()
        original = os.path.splitext(file.get("name") or "")[0]
        info = version.get("model") if isinstance(version.get("model"), dict) else {}
        data = merge.merge_record({}, version, model, source="civitai_api", deleted=False, now=0)
        data["original_file_name"] = original
        like = {"base_model": version.get("baseModel") or "", "model_name": info.get("name") or row["model_name"], "sha256": sha, "stem": original}
        if destination and not destination["use_default_paths"]:
            relative = destination["relative_path"]
        else:
            relative = templates.folder_for(like, data, settings, library) or ""
        directory = f"{chosen.path}/{relative}" if relative else chosen.path
        word = KIND_WORD.get(library)
        template = (settings.get("download_filename_templates") or {}).get(word, "") if word else ""
        filled = templates.fill(template, templates.values(like, data, settings, library), names=True) if template else None
        stem = stem_of(filled if filled else original)
        names = fsops.listing(directory)
        taken = {name.casefold() for name in names}

        mirror = mirror_of(directory, self.library.layout(settings))
        mirror_names = fsops.listing(mirror) if mirror else []

        def busy(candidate: str) -> bool:
            wanted = {f"{candidate}{ext}.part".casefold() for ext in (*MODEL_EXTENSIONS, GGUF)}
            return FileOps.stem_taken(directory, candidate, names, set()) or bool(wanted & taken) or FileOps.stem_taken(mirror, candidate, mirror_names, set())
        base, number, candidate = stem, 1, stem
        if (row["part_path"] and row["file_path"] and row["part_path"] == f"{row['file_path']}.part" and inside(row["file_path"], chosen.path)
                and os.path.exists(row["part_path"])):
            return library, chosen, directory, row["file_path"], os.path.splitext(os.path.basename(row["file_path"]))[0], f"{stem}{extension}"
        while busy(candidate):
            number += 1
            if number > 99:
                raise Ending("failed", "name_conflict", f"No free file name for {base} in {directory}.")
            candidate = f"{base}_{number}"
        return library, chosen, directory, f"{directory}/{candidate}{extension}", candidate, f"{stem}{extension}"

    async def prepare_folder(self, directory: str) -> None:
        try:
            await asyncio.to_thread(os.makedirs, directory, exist_ok=True)
        except PermissionError:
            raise Ending("failed", "permission_denied", f"MooBox LM cannot write to {directory}.") from None
        except OSError as error:
            raise Ending("failed", "permission_denied", f"MooBox LM cannot write to {directory}.") from error

    def check_space(self, directory: str, total: int, part: str, margin: int = DISK_MARGIN) -> None:
        have = os.path.getsize(part) if os.path.exists(part) else 0
        needed = max(total - have, 0) + margin
        free = self.free_space(directory)
        if free < needed:
            raise Ending("failed", "disk_full", f"Not enough free disk space in {directory} ({human(needed)} needed, {human(free)} free).")

    # ------------------------------------------------------------------ transfer

    async def transfer(self, row: dict, live: Live, version: dict, file: dict, part: str, key: str, sha: str, settings: dict) -> bool:
        """Download into the .part file and verify it; True when the last download resumed. Raises Ending."""
        site = row.get("_label", "Civitai")
        verify_retry = False
        while True:
            resumed = await self.receive(row, live, version, file, part, key)
            live.stage = "verifying"
            digest = await asyncio.to_thread(hash_file, part)
            if not os.path.getsize(part):
                raise Ending("failed", "source_error", f"{site} answered with an error (empty file).")
            if sha and digest != sha:
                await asyncio.to_thread(self.drop_part, part)
                if resumed and not verify_retry:
                    verify_retry = True
                    await self.save(row, etag=None, bytes_downloaded=0)
                    continue
                raise Ending("failed", "hash_mismatch", f"The downloaded file does not match {site}'s SHA-256; it was deleted.")
            row["digest"] = digest
            return resumed

    async def receive(self, row: dict, live: Live, version: dict, file: dict, part: str, key: str) -> bool:
        """The attempts until the .part holds the whole file; True when the successful attempt resumed. Raises Ending."""
        url = row.get("_url") or f"{self.base_url}/api/download/models/{row['version_id']}?fileId={file['id']}"
        site = row.get("_label", "Civitai")
        early = version.get("availability") == "EarlyAccess"
        no_range_retry, refused, failures, fresh = 0, 0, 0, 0
        while True:
            before = self.done_bytes(row, part)
            live.bytes = before
            live.stage = None
            try:
                outcome = await self.attempt(row, live, url, part, key, early, file, no_range_retry)
                return bool(before) and outcome != "restarted"
            except Restart:
                no_range_retry += 1
                if no_range_retry > 1:
                    raise Ending("failed", "source_error", f"{site} answered with an error (unexpected range answer).") from None
                await asyncio.to_thread(truncate, part)
            except Transient as problem:
                after = self.done_bytes(row, part)
                failures = 0 if after > before else failures + 1
                await self.save(row, bytes_downloaded=after)
                if failures >= ATTEMPTS:
                    raise Ending("failed", "source_unavailable" if problem.kind == "unavailable" else "source_error",
                                 f"{site} could not be reached." if problem.kind == "unavailable" else f"{site} answered with an error (server error).") from None
                await self.sleep(BACKOFF[min(max(failures - 1, 0), len(BACKOFF) - 1)])
            except SignedRefused:
                refused += 1
                if refused > 1:
                    raise Ending("failed", "source_error", f"{site} answered with an error (403).") from None
            except FreshAttempt as problem:
                fresh += 1
                if fresh > 1:
                    raise Ending("failed", problem.error_code, f"Not found on {site}: removed, private or a wrong id." if problem.error_code == "source_not_found"
                                 else f"{site} answered with an error (aria2c error {problem.code}).") from None

    async def fetch_plain(self, download_id: str, live: Live, url: str, part: str, margin: int) -> None:
        """One file from an address the user set into `part`: the attempts without a key, a Civitai cooldown or a hash, keeping
        `margin` bytes free. Raises DetailError with the codes of 7.6.
        A kept `part` is resumed only with the ETag stored beside it in `<part>.etag` (sent as If-Range); without one it starts again from byte 0."""
        parts = urlsplit(url)
        site = parts.hostname or "The archive address"
        validator = f"{part}.etag"
        etag = await asyncio.to_thread(read_validator, validator)
        if etag is None:
            await asyncio.to_thread(self.drop_part, part)
        row = {"download_id": download_id, "etag": etag, "total_bytes": None, "control_path": None, "aria2_completed": 0, "_url": url, "_label": site,
               "_source_host": parts.netloc.lower(), "_auth_host": "-", "_denied": f"{site} refused the download.", "_plain": True, "_margin": margin}
        done = False
        try:
            self.check_space(os.path.dirname(part), 0, part, margin)
            await self.receive(row, live, {}, {}, part, "")
            done = True
        except Ending as end:
            code = "storage_error" if end.code == "permission_denied" else end.code
            raise DetailError(code, end.text, STATUS_OF.get(code, 502)) from None
        finally:
            await asyncio.to_thread(write_validator, validator, None if done else row["etag"])

    def auth_host(self, row: dict) -> str:
        return (row["_auth_host"] if "_auth_host" in row else urlsplit(self.base_url).netloc).lower()

    async def chain(self, url: str, headers: dict, key: str, proxy: str | None, row: dict, early: bool):
        """Follow the redirects of the download request by hand; returns (stream, came_from_source_host, final URL). The key goes to the host that issued it only."""
        api = self.auth_host(row)
        source = (row.get("_source_host") or api).lower()
        hops, current = 0, url
        while True:
            parts = urlsplit(current)
            sent = dict(headers)
            if key and parts.netloc.lower() == api:
                sent["Authorization"] = f"Bearer {key}"
            try:
                stream = await self.sync.transport.stream("GET", current, sent, proxy, 30)
            except ConnectionFailure:
                raise Transient("unavailable") from None
            if stream.status not in (301, 302, 303, 307, 308):
                return stream, parts.netloc.lower() == source, current
            location = stream.headers.get("location")
            await stream.close()
            target = urlsplit(urljoin(current, location or ""))
            secure = target.scheme == "https" or (self.allow_loopback and target.scheme == "http" and target.hostname == "127.0.0.1")
            if hops >= MAX_HOPS or not location or not secure:
                raise Ending("failed", "source_error", f"{row.get('_label', 'Civitai')} answered with an error (bad redirect).")
            hops += 1
            if target.netloc.lower() == api and target.path.startswith("/login"):
                raise self.unauthorized(key, early)
            current = target.geturl()

    async def attempt(self, row: dict, live: Live, url: str, part: str, key: str, early: bool, file: dict, no_range: int) -> str:
        """One attempt with the engine: aria2c when chosen and usable, else the built-in transfer."""
        settings = await self.settings()
        try:
            proxy = proxy_url(settings)
        except ProviderError as error:
            raise Ending("failed", "source_unavailable", str(error)) from None
        if not row.get("_plain") and settings["download_backend"] == "aria2" and not await self.aria2.fallback(settings):
            outcome = await self.aria2_attempt(row, live, url, part, key, early, settings, proxy)
            if outcome is not None:
                return outcome
        dropped = await self.leave_aria2(row, part)
        await self.save(row, engine="python")
        size = os.path.getsize(part) if os.path.exists(part) else 0
        headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Encoding": "identity"}
        if size and not no_range:
            headers["Range"] = f"bytes={size}-"
            if row["etag"]:
                headers["If-Range"] = row["etag"]
        stream, from_api, _ = await self.chain(url, headers, key, proxy, row, early)
        try:
            outcome = await self.consume(row, live, stream, from_api, size, part, key, early, file, bool(headers.get("Range")))
        finally:
            await stream.close()
        return "restarted" if dropped else outcome

    async def leave_aria2(self, row: dict, part: str) -> bool:
        """The built-in engine resumes sequential files only: a .part that aria2 left with its control file is removed with it."""
        control = row["control_path"]
        if not control or not os.path.exists(control):
            return False
        await asyncio.to_thread(self.drop_part, part)
        await asyncio.to_thread(self.drop_part, control)
        await self.save(row, control_path=None, aria2_completed=0, bytes_downloaded=0, etag=None)
        return True

    async def refuse(self, row: dict, live: Live, status: int, headers: dict, from_api: bool, key: str, early: bool) -> None:
        """The answers of the 7.6 table that end, repeat or postpone the attempt, whichever engine moves the bytes."""
        site = row.get("_label", "Civitai")
        if row.get("_label"):
            self.source_status(row, status, headers, from_api)
        if status in (401, 403) and from_api or (status == 200 and not row.get("_plain") and headers.get("content-type", "").lower().startswith("text/html")):
            raise self.unauthorized(key, early)
        if status == 403:
            raise SignedRefused()
        if status in (404, 410):
            raise Ending("failed", "source_not_found", f"Not found on {site}: removed, private or a wrong id.")
        if status == 429 and row.get("_plain"):
            raise Ending("failed", "rate_limited", f"{site} is rate limiting requests; try again later.")
        if status == 429:
            self.rate_text = "429 Too Many Requests"
            self.gate.start_cooldown(retry_hint(Response(429, headers, b"")))
            await self.save(row, bytes_downloaded=live.bytes)
            await self.cooldown(row)
            raise Requeue()
        if status >= 500:
            raise Transient("error")

    async def aria2_attempt(self, row: dict, live: Live, url: str, part: str, key: str, early: bool, settings: dict, proxy: str | None) -> str | None:
        """Resolve the final URL here, hand it to aria2c, follow its progress. None when this attempt belongs to the built-in engine."""
        site = row.get("_label", "Civitai")
        headers = {"User-Agent": USER_AGENT, "Accept": "*/*", "Accept-Encoding": "identity", "Range": "bytes=0-0"}
        stream, from_api, final = await self.chain(url, headers, key, proxy, row, early)
        try:
            await self.refuse(row, live, stream.status, stream.headers, from_api, key, early)
        finally:
            await stream.close()
        status, answer = stream.status, stream.headers
        if status == 206:
            match = CONTENT_RANGE.match(answer.get("content-range", ""))
            total = int(match.group(3)) if match and match.group(3) != "*" else None
        elif status == 200:
            length = answer.get("content-length", "")
            total = int(length) if length.isdigit() else None
        else:
            raise Ending("failed", "source_error", f"{site} answered with an error ({status}).")
        if urlsplit(final).netloc.lower() == self.auth_host(row):
            return None
        try:
            await self.aria2.ensure(settings)
        except Unavailable:
            return None
        etag = answer.get("etag")
        etag = etag if etag and not etag.startswith("W/") else None
        control = f"{part}.aria2"
        if (row["total_bytes"] and total and total != row["total_bytes"]) or (row["etag"] and etag and etag != row["etag"]):
            await asyncio.to_thread(self.drop_part, part)
            await asyncio.to_thread(self.drop_part, control)
            await self.save(row, aria2_completed=0, bytes_downloaded=0)
            live.bytes = 0
        if total:
            live.total = total
            self.check_space(os.path.dirname(part), total, "" if os.path.exists(control) else part)
        await self.save(row, total_bytes=total or row["total_bytes"], etag=etag, engine="aria2", control_path=control)

        def progress(state: dict) -> None:
            live.bytes, live.rate = state["completedLength"], state["downloadSpeed"]
            if state["totalLength"] > 0:
                live.total = state["totalLength"]
            live.samples.append((self.sync.requester.clock(), live.bytes))
        try:
            state = await self.aria2.download(final, os.path.dirname(part), os.path.basename(part), proxy, progress)
        except (Crash, Lost, RpcFailure):
            await self.save(row, aria2_completed=live.bytes, bytes_downloaded=live.bytes)
            raise Transient("unavailable") from None
        finally:
            live.rate = None
        await self.save(row, aria2_completed=state["completedLength"], bytes_downloaded=state["completedLength"])
        if state["status"] == "complete":
            if os.path.exists(control) or not os.path.exists(part) or os.path.getsize(part) != state["totalLength"]:
                raise Transient("error")
            await self.save(row, control_path=None)
            return "ok"
        if state["status"] != "error":
            raise Transient("error")
        raise await self.aria2_failure(row, state["errorCode"], part)

    async def aria2_failure(self, row: dict, code: int, part: str) -> Exception:
        """The outcome of aria2's error code. aria2's errorMessage can hold the URL and is never used."""
        site, directory = row.get("_label", "Civitai"), os.path.dirname(part)
        kind = OUTCOMES.get(code)
        if kind in ("unavailable", "error"):
            return Transient(kind)
        if kind == "cooldown":
            self.rate_text = "429 Too Many Requests"
            self.gate.start_cooldown(None)
            await self.cooldown(row)
            return Requeue()
        if kind == "fresh":
            return FreshAttempt(code, "source_not_found" if code == 3 else "source_error")
        if kind == "restart":
            await asyncio.to_thread(self.drop_part, part)
            await asyncio.to_thread(self.drop_part, row["control_path"])
            await self.save(row, aria2_completed=0, bytes_downloaded=0)
            return Restart()
        if kind == "disk_full":
            return Ending("failed", "disk_full", f"Not enough free disk space in {directory} ({human(self.free_space(directory))} free).")
        if kind == "permission_denied":
            return Ending("failed", "permission_denied", f"MooBox LM cannot write to {directory}.")
        if kind == "storage_error":
            return Ending("failed", "storage_error", f"The downloaded file could not be stored (aria2c error {code}).")
        return Ending("failed", "source_error", f"{site} answered with an error (aria2c error {code}).")

    async def consume(self, row: dict, live: Live, stream, from_api: bool, size: int, part: str, key: str, early: bool, file: dict, ranged: bool) -> str:
        status, headers = stream.status, stream.headers
        site = row.get("_label", "Civitai")
        await self.refuse(row, live, status, headers, from_api, key, early)
        if status == 416:
            match = UNSATISFIED.match(headers.get("content-range", ""))
            if match and int(match.group(1)) == size and size:
                return "complete"
            raise Restart()
        total = None
        if status == 206:
            match = CONTENT_RANGE.match(headers.get("content-range", ""))
            if not match or int(match.group(1)) != size or not ranged:
                raise Restart()
            total = int(match.group(3)) if match.group(3) != "*" else size + int(headers.get("content-length", 0))
            if row["total_bytes"] and total != row["total_bytes"]:
                raise Restart()
            mode, offset = "ab", size
        elif status == 200:
            length = headers.get("content-length")
            total = int(length) if length and length.isdigit() else None
            mode, offset = "wb", 0
        else:
            raise Ending("failed", "source_error", f"{site} answered with an error ({status}).")
        if total:
            live.total = total
            self.check_space(os.path.dirname(part), total - offset + offset, part if mode == "ab" else "", row.get("_margin", DISK_MARGIN))
        etag = headers.get("etag")
        await self.save(row, total_bytes=total, etag=etag if etag and not etag.startswith("W/") else None)
        expected = None
        if headers.get("content-length", "").isdigit():
            expected = int(headers["content-length"])
        try:
            file_handle = await asyncio.to_thread(self.open_part, part, mode)
        except OSError:
            raise Ending("failed", "permission_denied", f"MooBox LM cannot write to {os.path.dirname(part)}.") from None
        received = 0
        last_saved = self.sync.requester.clock()
        iterator = stream.chunks.__aiter__()
        try:
            while True:
                try:
                    block = await asyncio.wait_for(iterator.__anext__(), self.stall)
                except StopAsyncIteration:
                    break
                except (asyncio.TimeoutError, ConnectionFailure):
                    raise Transient("unavailable") from None
                try:
                    await asyncio.to_thread(file_handle.write, block)
                except OSError as error:
                    if error.errno == errno.ENOSPC or getattr(error, "winerror", None) in (39, 112):
                        raise Ending("failed", "disk_full", f"Not enough free disk space in {os.path.dirname(part)} (0.0 MB free).") from None
                    raise Ending("failed", "permission_denied", f"MooBox LM cannot write to {os.path.dirname(part)}.") from None
                received += len(block)
                live.bytes = offset + received
                live.samples.append((self.sync.requester.clock(), live.bytes))
                if expected is not None and received > expected:
                    await asyncio.to_thread(file_handle.close)
                    await asyncio.to_thread(truncate, part)
                    raise Ending("failed", "source_error", f"{site} answered with an error (body longer than announced).")
                if self.sync.requester.clock() - last_saved >= 10:
                    last_saved = self.sync.requester.clock()
                    await self.save(row, bytes_downloaded=live.bytes)
        finally:
            await asyncio.to_thread(file_handle.close)
        if expected is not None and received < expected:
            raise Transient("unavailable")
        return "restarted" if mode == "wb" and size else "ok"

    # ------------------------------------------------------------------ finish

    async def finish(self, row: dict, live: Live, version: dict, model: dict | None, library: str, root, directory: str, final: str, part: str, stem: str,
                     original: str, sha: str, resumed: bool, settings: dict) -> None:
        digest = row.pop("digest")
        warning = None
        while True:
            try:
                async with self.fileops.lane(library):
                    final, stem = await asyncio.to_thread(self.rename_part, part, final, stem)
                    stat = await asyncio.to_thread(os.stat, final)
                    await asyncio.to_thread(self.detail._remember, final, stat, digest)
                    break
            except DetailError as error:
                if error.code != "busy":
                    raise Ending("failed", "storage_error", f"The downloaded file could not be stored: {error}") from None
                await self.sleep(1)
            except OSError as error:
                raise Ending("failed", "storage_error", f"The downloaded file could not be stored: {error}") from None
        relative = directory[len(root.path) + 1:] if len(directory) > len(root.path) else ""
        try:
            preview = await self.sync.fetch_preview({"preview_path": "", "file_path": final, "stem": stem}, version, BULK)
            defaults = merge.new_sidecar_defaults(final, stat.st_size, stat.st_mtime, None if library == "loras" else root.sub_type, preview[0] if preview else "")
            defaults.update(sha256=digest, hash_status="completed")
            data = merge.merge_record({}, version, model, source="civitai_api", deleted=False, now=self.now(), sha=digest, preview=preview, defaults=defaults)
            data["original_file_name"] = original
            layout = self.library.layout(settings)
            await asyncio.to_thread(prepare, final, layout)
            await asyncio.to_thread(atomic_write, sidecar_path(final, layout), dumps(data))
            like = {"file_path": final, "root": root.path, "folder": relative, "library": library, "sub_type": root.sub_type}
            await asyncio.to_thread(self.detail._refresh, like, layout)
        except Exception as error:
            log.warning("The metadata of a download could not be saved.")
            warning = f"Downloaded, but the metadata could not be saved: {error}"
        final, warning = await self.sort_by_kind(library, root, final, settings, warning, version, digest)
        await asyncio.to_thread(self.store.remember_version, version.get("modelId", row["model_id"]), version.get("id", row["version_id"]), self.now())
        raise Ending("completed", None, warning, file_path=final, bytes_downloaded=stat.st_size, total_bytes=stat.st_size, sha256=digest)

    async def sort_by_kind(self, library: str, root, path: str, settings: dict, warning: str | None, version: dict, digest: str) -> tuple[str, str | None]:
        """(path, note) of a stored download. The source only gives the type of the whole model page, so a text encoder can arrive as a checkpoint; a file
        whose content says it belongs in another library goes to the folder of its kind. Without such a folder it stays and the note says so."""
        kind = await asyncio.to_thread(modelkind.file_kind, path) or modelkind.civitai_kind({"civitai": version}, digest)
        if not modelkind.misplaced(kind, path, library, root.sub_type, self.library.roots(settings)):
            return path, warning
        word = modelkind.KINDS[kind]
        try:
            path, note = await self.fileops.relocate(library, path, kind, settings), f"This file is a {word}, so it was stored in the {word} folder."
        except (DetailError, OSError) as error:
            note = f"This file is a {word}, but it could not be moved to a folder for that: {error}"
        return path, f"{warning} {note}" if warning else note

    @staticmethod
    def rename_part(part: str, final: str, stem: str) -> tuple[str, str]:
        directory, name = os.path.split(final)
        extension = os.path.splitext(name)[1]
        base, number = re.sub(r"_\d+$", "", stem) if stem != os.path.splitext(name)[0] else stem, 1
        candidate, target = stem, final
        while True:
            try:
                fsops.rename_noreplace(part, target)
                return target, candidate
            except DetailError as error:
                if error.code != "target_exists":
                    raise
            number += 1
            if number > 99:
                raise OSError("No free file name.")
            candidate = f"{base}_{number}"
            target = f"{directory}/{candidate}{extension}"

    # ------------------------------------------------------------------ D20, D21

    async def versions_status(self, query) -> tuple[dict, dict | None]:
        """(answer, headers) of model-versions-status; raises ProviderError when nothing can be served."""
        model_id = optional_id(query, "modelId", required=True)
        refresh = (query.get("refresh") or "").lower() in ("1", "true")
        civitai = self.sync.civitai
        url = f"{civitai.base}/models/{model_id}"
        stored = await updates_module.stored_model(self.updates, model_id) if self.updates else None
        cached = False if refresh else civitai.cache.get(url) is not None
        stale, from_store = False, False
        if not refresh and stored and stored[1] is not None and self.updates.now() - stored[1] < 3600 and stored[0] in ("ok", "missing"):
            if stored[0] == "missing":
                raise not_found_error(model_id)
            model, cached, from_store = stored[2], True, True
        else:
            try:
                model = await civitai.model(model_id, INTERACTIVE, fresh=refresh)
                if model is None:
                    if stored and self.updates:
                        await updates_module.mark_missing(self.updates, model_id)
                    raise not_found_error(model_id)
            except ProviderError as error:
                if not stored or stored[0] != "ok":
                    raise
                model, cached, stale, from_store = stored[2], True, True, True
        await self.library.ensure()
        settings = await self.settings()
        libraries = enabled_libraries(settings)
        local = await self.library.read(lambda c: {row[0] for row in c.execute(f"SELECT civ_id FROM models WHERE civ_model_id = ? AND library IN ({','.join('?' * len(libraries))})", [model_id, *libraries])})
        before = await asyncio.to_thread(self.store.downloaded_versions, [model_id])
        kind = str(model.get("type") or "")
        word = {"lora": "lora", "locon": "lora", "dora": "lora", "checkpoint": "checkpoint", "textualinversion": "embedding"}.get(kind.lower())
        versions = []
        for item in model.get("modelVersions") or []:
            if not isinstance(item, dict):
                continue
            image = next((entry.get("url") for entry in item.get("images") or [] if isinstance(entry, dict) and isinstance(entry.get("url"), str)), None)
            versions.append({"id": item.get("id"), "name": item.get("name") if isinstance(item.get("name"), str) else "", "thumbnailUrl": image,
                             "inLibrary": item.get("id") in local, "hasBeenDownloaded": item.get("id") in before.get(model_id, [])})
        answer = {"success": True, "modelId": model_id, "modelName": model.get("name") or "", "modelType": word or kind, "supported": word is not None, "versions": versions,
                  "cached": cached, "stale": stale, "source": "cache" if cached or from_store else "remote"}
        if word is None:
            answer["reason"] = f"Civitai type {kind}"
        return answer, None


class SignedRefused(Exception):
    pass


def not_found_error(model_id: int) -> DetailError:
    error = DetailError("source_not_found", f"Civitai model {model_id} was not found.", 404)
    error.extra = {"cached": False}
    return error


def hash_file(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as file:
        while block := file.read(1 << 20):
            digest.update(block)
    return digest.hexdigest()


def truncate(path: str) -> None:
    try:
        open(path, "wb").close()
    except OSError:
        pass


def read_validator(path: str) -> str | None:
    try:
        with open(path, encoding="utf-8") as file:
            return file.read().strip() or None
    except OSError:
        return None


def write_validator(path: str, etag: str | None) -> None:
    """Keep the ETag a kept .part was received with; None removes the file."""
    try:
        if etag:
            atomic_write(path, etag.encode("utf-8"))
        else:
            os.remove(path)
    except OSError:
        pass


def optional_id(query, name: str, required: bool = False) -> int | None:
    value = query.get(name)
    if value is None:
        if required:
            raise row_error(f"{name} must be a positive whole number.")
        return None
    if not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise row_error(f"{name} must be a positive whole number.")
    return int(value)


def int_param(query, name: str, default: int, low: int, high: int | None) -> int:
    value = query.get(name)
    if value is None:
        return default
    if not value.lstrip("-").isdecimal() or int(value) < low or (high is not None and int(value) > high):
        raise row_error(f"{name} must be a whole number from {low}{f' to {high}' if high else ' up'}.")
    return int(value)


def clean_file_params(text: str | None) -> str | None:
    if text is None:
        return None
    try:
        value = json.loads(text)
    except ValueError:
        raise row_error("file_params is not valid JSON.") from None
    if not isinstance(value, dict) or isinstance(value.get("id"), bool) or not isinstance(value.get("id"), int) or value["id"] <= 0:
        raise row_error("file_params needs an integer id.")
    kept = {"id": value["id"], **{key: value[key] for key in ("name", "type", "format", "size", "fp") if isinstance(value.get(key), str)}}
    return json.dumps(kept)

