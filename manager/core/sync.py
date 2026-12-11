"""Model-source sync: fetch by hash, relink, the bulk fetch, the missing previews, the metadata refresh, the licence fill, version lists and the source link. No ComfyUI imports."""
from __future__ import annotations

import asyncio
import functools
import logging
import os
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PureWindowsPath
from urllib.parse import urljoin, urlsplit

from . import merge, netfetch
from .archive import MetadataArchive
from .detail import FOLDED, DetailService
from .filters import ITEM_SELECT
from .library import enabled_libraries, normalise_path, path_key
from .listing import JOIN, build_item
from . import sources
from .sources import Sources
from .provider import (BULK, CONTROL, INTERACTIVE, PREVIEW_MAX_BYTES, PREVIEW_TIMEOUT, SOURCES, AiohttpTransport, Cancelled, Civitai, CivArchive, Control,
                       ProviderError, Requester, proxy_url, recognise_url)
from .service import LibraryService
from .settings import SettingsError
from .sidecar import POSTER_SUFFIX, VIDEO_SUFFIXES, DetailError, atomic_write, has_poster, prepare, preview_target, read_strict, sidecar_source

log = logging.getLogger(__name__)

MISS_SECONDS = 30 * 86400
BATCH = 100
ALLOWED_TYPES = {"loras": ("LORA", "LoCon", "DoRA"), "checkpoints": ("Checkpoint",), "embeddings": ("TextualInversion",)}
EXPECTED_TYPE = {"loras": "LORA", "checkpoints": "Checkpoint", "embeddings": "TextualInversion"}
PREVIEW_EXTENSIONS = {"image/jpeg": "jpeg", "image/png": "png", "image/webp": "webp", "image/gif": "gif", "video/mp4": "mp4", "video/webm": "webm"}
POSTER_TYPES = ("image/jpeg", "image/png", "image/webp")
STOPPED = {"rate_limited": "rate_limited", "unavailable": "offline", "unauthorized": "unauthorized", "bad_answer": "error"}
STOP_TEXT = {"rate_limited": "Stopped: Civitai is rate limiting requests.", "offline": "Stopped: Civitai could not be reached.",
             "unauthorized": "Stopped: Civitai refused the request; check the Civitai API key in Settings.", "error": "Stopped: Civitai answered with an error."}
VERSION_FILE_KEYS = ("id", "name", "type", "sizeKB", "primary", "metadata")
VERSION_IMAGE_KEYS = ("url", "type", "nsfwLevel")
CANDIDATES = ("FROM models m WHERE m.library = ? AND m.exclude = 0 AND m.skip_refresh = 0 AND m.civ_id IS NULL AND m.meta_source IN ('', 'civitai_api', 'civarchive') "
              "AND NOT (m.last_checked IS NOT NULL AND m.last_checked > ? AND (m.from_civ = 0 OR m.civ_deleted = 1)) "
              "AND NOT (m.sha256 != '' AND EXISTS (SELECT 1 FROM misses x WHERE x.sha256 = m.sha256 AND x.checked_at > ?)) ORDER BY m.path_lower")
# No preview, or a video one that may still lack its poster.
PREVIEW_TARGETS = ("SELECT * FROM models WHERE library = ? AND exclude = 0 AND civ_id IS NOT NULL "
                   "AND (preview_path = '' OR lower(preview_path) LIKE '%.mp4' OR lower(preview_path) LIKE '%.webm') ORDER BY path_lower")
REFRESHABLE = "SELECT * FROM models WHERE library = ? AND exclude = 0 AND skip_refresh = 0 AND civ_id IS NOT NULL ORDER BY path_lower"
MODEL_LIBRARIES = ("loras", "checkpoints", "embeddings", "other")
# One metadata refresh at a time, whatever libraries it covers.
REFRESH = ("*", "refresh")


class SourceError(DetailError):
    """A DetailError that may carry the Retry-After header and the retry_after body fields."""

    def __init__(self, code: str, message: str, status: int, retry_after: int = 0):
        super().__init__(code, message, status)
        self.extra = {"retry_after": retry_after, "retryAfter": retry_after} if retry_after else None
        self.headers = {"Retry-After": str(retry_after)} if retry_after else None


def invalid(message: str) -> DetailError:
    return DetailError("invalid_parameter", message, 400)


def positive(value, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
        raise invalid(f"{name} must be a positive whole number.")
    return value


def positive_text(value, name: str) -> int:
    if not isinstance(value, str) or not value.isascii() or not value.isdecimal() or int(value) <= 0:
        raise invalid(f"{name} must be a positive whole number.")
    return int(value)


def outage(error: ProviderError) -> bool:
    """Civitai could not answer: no connection, a timeout or a 5xx, the case where the metadata archive stands in."""
    return error.kind == "unavailable" or (error.kind == "bad_answer" and (error.status or 0) >= 500)


def miss_text(civarchive: bool, archive: bool) -> str:
    """The miss of E1, naming only the sources that were asked."""
    places = ["Civitai", *(["CivArchive"] if civarchive else [])]
    return f"Not found on {', '.join(places) if archive else ' or '.join(places)}{' or in the metadata archive' if archive else ''}."


def body_of(body) -> dict:
    if not isinstance(body, dict):
        raise invalid("The request body is not valid JSON.")
    return body


def owned(version: dict, version_id: int, model_id: int) -> dict:
    """The version when it belongs to the model the request named (E2)."""
    if version.get("modelId") != model_id:
        raise DetailError("version_mismatch", f"Version {version_id} belongs to Civitai model {version.get('modelId')}, not {model_id}.", 400)
    return version


def trimmed(version: dict) -> dict:
    """A version record with `images[]` and `files[]` cut down to the keys the UI types name."""
    answer = dict(version)
    answer["images"] = [{key: image[key] for key in VERSION_IMAGE_KEYS if key in image} for image in version.get("images") or [] if isinstance(image, dict)]
    answer["files"] = [{key: file[key] for key in VERSION_FILE_KEYS if key in file} for file in version.get("files") or [] if isinstance(file, dict)]
    return answer


def file_hashes(version: dict) -> list[str]:
    found = []
    for file in version.get("files") or []:
        hashes = file.get("hashes") if isinstance(file, dict) else None
        digest = hashes.get("SHA256") if isinstance(hashes, dict) else None
        if isinstance(digest, str) and digest:
            found.append(digest.lower())
    return found


def preview_images(version: dict) -> list[dict]:
    return [image for image in version.get("images") or [] if isinstance(image, dict) and isinstance(image.get("url"), str)]


def skip_entries(settings: dict) -> list[tuple[bool, str]]:
    entries = []
    for value in settings.get("metadata_refresh_skip_paths") or []:
        text = value.replace("\\", "/").strip().rstrip("/")
        absolute = os.path.isabs(text) or PureWindowsPath(text).is_absolute()
        text = (text if absolute else text.lstrip("./").strip("/"))
        if text:
            entries.append((absolute, text.casefold() if FOLDED else text))
    return entries


def path_skipped(row, entries: list[tuple[bool, str]]) -> bool:
    path, folder = row["file_path"], row["folder"]
    if FOLDED:
        path, folder = path.casefold(), folder.casefold()
    return any(path.startswith(text + "/") if absolute else folder == text or folder.startswith(text + "/") for absolute, text in entries)


@dataclass
class Found:
    source: str
    version: dict
    model: dict | None
    deleted: bool | None
    extra: dict | None = None


@dataclass
class Run:
    library: str
    started_at: float
    kind: str = "fetch"
    libraries: tuple[str, ...] = ()
    status: str = "running"
    total: int = 0
    processed: int = 0
    updated: int = 0
    failure: int = 0
    not_found: int = 0
    skipped: int = 0
    current: str = ""
    retry_after: int | None = None
    finished_at: float | None = None
    message: str = ""
    stopped: str = ""
    error: ProviderError | None = None
    event: asyncio.Event = field(default_factory=asyncio.Event)
    task: asyncio.Task | None = None
    written: list = field(default_factory=list)
    missing: list = field(default_factory=list)
    failed: list = field(default_factory=list)

    @property
    def active(self) -> bool:
        return self.status in ("hashing", "running", "waiting")

    def wait(self, seconds: int | None) -> None:
        if seconds is None:
            if self.status == "waiting":
                self.status = "running"
            self.retry_after = None
        else:
            self.status, self.retry_after = "waiting", seconds

    def progress(self) -> dict:
        return {"success": True, "status": self.status, "total": self.total, "processed": self.processed, "updated": self.updated, "failure_count": self.failure,
                "not_found_count": self.not_found, "skipped_count": self.skipped, "current": self.current, "retry_after": self.retry_after,
                "started_at": self.started_at, "finished_at": self.finished_at, "message": self.message}

    def answer(self, joined: bool) -> dict:
        answer = {"success": True, "total": self.total, "processed": self.processed, "updated": self.updated, "failure_count": self.failure,
                  "not_found_count": self.not_found, "skipped_count": self.skipped, "cancelled": self.status == "cancelled", "message": self.message}
        if self.stopped:
            answer["stopped"] = self.stopped
        if joined:
            answer["joined"] = True
        return answer


def converting(method):
    """Turn the errors of a provider into the error answers."""
    @functools.wraps(method)
    async def wrapper(self, *args, **kwargs):
        try:
            return await method(self, *args, **kwargs)
        except ProviderError as error:
            raise await self.convert(error) from None
    return wrapper


class SyncService:
    def __init__(self, library: LibraryService, detail: DetailService, transport: Callable | None = None, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable = asyncio.sleep, now: Callable[[], float] = time.time):
        self.library = library
        self.detail = detail
        self.now = now
        self.transport = transport or AiohttpTransport()
        self.resolver = netfetch.system_resolver
        self.requester = Requester(lambda: self.transport, library.settings.get, clock, sleep)
        self.civitai = Civitai(self.requester, library.settings.get, clock)
        self.civarchive = CivArchive(self.requester)
        self.index_logged = False
        self.providers = Sources(self.requester, library.settings.get, lambda: self.requester.clock())
        self.archive = MetadataArchive(library.home, library.settings)
        self.downloaded_versions: Callable[[int], list[int]] = lambda model_id: []
        self.runs: dict[tuple[str, str], Run] = {}
        self._file_locks: dict[str, asyncio.Lock] = {}
        self._tasks: set[asyncio.Task] = set()
        library.after_first_scan = self.first_scan_done

    # ------------------------------------------------------------------ shared steps

    async def settings(self) -> dict:
        return await self.library.settings.get()

    async def enabled(self, library: str) -> dict:
        settings = await self.settings()
        if library not in enabled_libraries(settings):
            raise DetailError("not_found", "This model library is not enabled.", 404)
        return settings

    def file_lock(self, path: str) -> asyncio.Lock:
        return self._file_locks.setdefault(path.casefold(), asyncio.Lock())

    async def convert(self, error: ProviderError) -> DetailError:
        if error.kind == "rate_limited":
            return SourceError("rate_limited", str(error), 429, error.retry_after)
        if error.kind == "unauthorized":
            key = (await self.settings()).get("civitai_api_key")
            return SourceError("source_unauthorized", "Civitai rejected the API key." if key else "Civitai refused the request; set a Civitai API key in Settings.", 401)
        if error.kind == "unavailable":
            return SourceError("source_unavailable", str(error), 503)
        return SourceError("source_error", str(error), 502)

    async def prepare(self, library: str, path) -> object:
        """The model row of an endpoint that writes: found, writable, on disk and with a readable sidecar, all before any request."""
        await self.enabled(library)
        row = await self.detail.lookup(library, path)
        await self.detail.require_file(row)
        await self.detail.readable_sidecar(row)
        return row

    async def item_of(self, library: str, path: str) -> dict:
        if self.library.updates:
            await self.library.updates.ensure(library)
        def work(connection):
            row = connection.execute(f"{ITEM_SELECT} {JOIN} WHERE m.library = ? AND m.file_path = ?", (library, path)).fetchone()
            return build_item(row, set(), row["versions"]) if row else None
        return await self.library.read(work)

    @staticmethod
    def name_of(row) -> str:
        return row["model_name"] or row["stem"]

    def remember_miss(self, sha: str, stamp: float) -> None:
        connection = self.library.database.connect()
        try:
            connection.execute("INSERT INTO misses (sha256, checked_at) VALUES (?, ?) ON CONFLICT(sha256) DO UPDATE SET checked_at = excluded.checked_at", (sha, stamp))
            connection.commit()
        finally:
            connection.close()

    def forget_miss(self, sha: str) -> None:
        connection = self.library.database.connect()
        try:
            connection.execute("DELETE FROM misses WHERE sha256 = ?", (sha,))
            connection.commit()
        finally:
            connection.close()

    async def optional_model(self, version: dict, priority: int, fresh: bool, swallow: bool) -> dict | None:
        model_id = version.get("modelId")
        if isinstance(model_id, bool) or not isinstance(model_id, int):
            return None
        try:
            return await self.civitai.model(model_id, priority, fresh)
        except ProviderError:
            if swallow:
                return None
            raise

    async def openmodeldb_for(self, row) -> bool:
        """The chain gains OpenModelDB for an upscaler of the `other` library when the provider is registered and the setting is on."""
        return "openmodeldb" in sources.ENABLED_PLATFORMS and row["library"] == "other" and row["sub_type"] == "upscaler" and bool((await self.settings()).get("enable_openmodeldb_api"))

    async def find_in_openmodeldb(self, row, sha: str) -> Found | None:
        try:
            hit = await self.providers.find_by_hash(sha)
        except DetailError as problem:
            if not self.index_logged:
                log.info("The OpenModelDB index could not be loaded: %s", problem.code)
                self.index_logged = True
            return None
        if hit is None:
            return None
        model_id, record, resource = hit
        data = sources.openmodeldb_match(model_id, record, resource, os.path.basename(row["file_path"]), self.now())
        return Found("openmodeldb", data["civitai"], None, False, data)

    def fallbacks(self, settings: dict, archive: bool) -> list[str]:
        """The providers after a Civitai miss, in the order of `metadata_provider_order`."""
        chain = ["civarchive"] if settings["enable_civarchive_api"] else []
        if archive:
            chain.insert(len(chain) if settings["metadata_provider_order"] == "civitai_archive_sqlite" else 0, "archive_db")
        return chain

    async def from_archive(self, lookup, value, deleted: bool | None) -> Found | None:
        hit = await asyncio.to_thread(lookup, value)
        return Found("archive_db", hit[0], hit[1], deleted) if hit else None

    async def fallback(self, name: str, sha: str, priority: int) -> Found | None:
        """One provider of the chain after a Civitai miss; the archive needs no pacing."""
        if name == "archive_db":
            return await self.from_archive(self.archive.by_hash, sha, True)
        hit = await self.civarchive.by_hash(sha, priority)
        return Found("civarchive", hit["version"], hit["model"], hit["deleted"]) if hit else None

    async def find_by_hash(self, sha: str, row=None) -> Found | None:
        """The hash lookup chain for one hash (E1), with the metadata archive."""
        settings = await self.settings()
        archive = await self.archive.usable(settings)
        try:
            version = await self.civitai.by_hash(sha, INTERACTIVE)
        except ProviderError as error:
            if not archive or not outage(error):
                raise
            found = await self.from_archive(self.archive.by_hash, sha, None)
            if found is None:
                raise
            return found
        if version is not None:
            return Found("civitai_api", version, await self.optional_model(version, INTERACTIVE, True, True), False)
        for name in self.fallbacks(settings, archive):
            found = await self.fallback(name, sha, INTERACTIVE)
            if found:
                return found
        if row is not None and await self.openmodeldb_for(row):
            return await self.find_in_openmodeldb(row, sha)
        return None

    async def fetch_preview(self, row, version: dict, priority: int) -> tuple[str, int] | None:
        """The preview: only for a model without one; any failure just leaves the model without."""
        if row["preview_path"]:
            return None
        images = preview_images(version)
        if not images:
            return None
        entry = next((image for image in images if image.get("type") == "image"), images[0])
        got = await self.download_image(entry["url"], priority)
        kind = PREVIEW_EXTENSIONS.get(got[0]) if got else None
        if not kind:
            log.info("The preview of %s could not be downloaded.", row["stem"])
            return None
        layout = await self.detail.layout()
        target = preview_target(row["file_path"], f".{kind}", layout)
        try:
            await asyncio.to_thread(prepare, row["file_path"], layout)
            await asyncio.to_thread(atomic_write, target, got[1])
        except OSError:
            log.info("The preview of %s could not be stored.", row["stem"])
            return None
        level = entry.get("nsfwLevel")
        return target, level if isinstance(level, int) and not isinstance(level, bool) else 0

    async def fetch_poster(self, row, version: dict, priority: int) -> bool:
        """A still of a video preview as `<stem>.poster.jpeg`, for the <img> of the node pickers; only when the model has none yet. The video,
        the sidecar and the model stay untouched; any failure just leaves the model without."""
        if not row["preview_path"].lower().endswith(VIDEO_SUFFIXES):
            return False
        layout = await self.detail.layout()
        if await asyncio.to_thread(has_poster, row["file_path"], layout):
            return False
        images = preview_images(version)
        video = next((image for image in images if image.get("type") == "video"), None)
        if video and "/original=true/" in video["url"]:
            # The image CDN answers a resized still of the video for these options.
            url = video["url"].replace("/original=true/", "/anim=false,width=450/", 1)
        else:
            still = next((image for image in images if image.get("type") == "image"), None)
            if still is None:
                return False
            url = still["url"]
        got = await self.download_image(url, priority)
        if not got or got[0] not in POSTER_TYPES:
            log.info("The poster of %s could not be downloaded.", row["stem"])
            return False
        try:
            await asyncio.to_thread(prepare, row["file_path"], layout)
            await asyncio.to_thread(atomic_write, preview_target(row["file_path"], POSTER_SUFFIX, layout), got[1])
        except OSError:
            log.info("The poster of %s could not be stored.", row["stem"])
            return False
        return True

    async def download_image(self, url: str, priority: int) -> tuple[str, bytes] | None:
        """(content type, body) of an https file of an image host after its redirects; None when it did not download."""
        parts = urlsplit(url)
        if parts.scheme.lower() != "https" or not parts.hostname:
            return None
        deadline = self.requester.clock() + PREVIEW_TIMEOUT
        named = parts.path.rsplit(".", 1)[-1].lower()
        try:
            for hop in range(netfetch.MAX_REDIRECTS + 1):
                status, reply = await self.requester.send(urlsplit(url).hostname, "GET", url, priority=priority, timeout=max(1.0, deadline - self.requester.clock()),
                                                          max_bytes=PREVIEW_MAX_BYTES, expect_json=False)
                location = reply.headers.get("location") if status in sources.REDIRECTS else None
                if not location or hop == netfetch.MAX_REDIRECTS:
                    break
                url = urljoin(url, location)
                await self.preview_redirect(url)
        except (ProviderError, DetailError):
            return None
        if status != 200 or not reply.body:
            return None
        kind = (reply.headers.get("content-type") or "").split(";")[0].strip().lower()
        if kind == "binary/octet-stream":
            # The image CDN answers the originals as a generic type; the file name then says what it is.
            kind = next((known for known, extension in PREVIEW_EXTENSIONS.items() if extension == named.replace("jpg", "jpeg")), kind)
        return kind, reply.body

    async def preview_redirect(self, url: str) -> None:
        """The image hosts redirect to their storage host: followed to https on public addresses only (a proxy resolves the name itself)."""
        scheme, host, _ = netfetch.check_url(url)
        if scheme != "https":
            raise netfetch.forbidden("Only https addresses are accepted.")
        if proxy_url(await self.settings()) is None:
            netfetch.check_addresses(await asyncio.to_thread(self.resolver, host))

    async def store(self, library: str, row, found: Found, sha: str | None, computed: bool, priority: int, keep_edited: bool = False) -> None:
        """The preview (or the poster of a video preview), then one merged sidecar write; the cache row follows in the same step. `keep_edited`: see merge.merge_record."""
        preview = await self.fetch_preview(row, found.version, priority)
        await self.fetch_poster(row, found.version, priority)
        defaults = merge.new_sidecar_defaults(row["file_path"], row["size"], row["mtime_ns"] / 1e9, None if library == "loras" else row["sub_type"],
                                              preview[0] if preview else row["preview_path"] or "")
        stamp = self.now()

        def mutate(data: dict) -> tuple[dict, dict]:
            write = sha if sha and (computed or not data.get("sha256")) else None
            if found.source == "openmodeldb":
                return sources.merge_openmodeldb(data, defaults, found.extra, stamp, write, preview), {}
            return merge.merge_record(data, found.version, found.model, source=found.source, deleted=found.deleted, now=stamp, sha=write, preview=preview, defaults=defaults,
                                      keep_edited=keep_edited), {}
        await self.detail.edit(row, mutate)
        if sha:
            await asyncio.to_thread(self.forget_miss, sha)

    async def record_miss(self, row, sha: str) -> None:
        stamp = self.now()
        await asyncio.to_thread(self.remember_miss, sha, stamp)
        layout = await self.detail.layout()
        if await asyncio.to_thread(lambda: os.path.exists(sidecar_source(row["file_path"], layout))):
            await self.detail.edit(row, lambda data: (merge.mark_miss(data, stamp), {}))

    # ------------------------------------------------------------------ E1, E2

    @converting
    async def fetch(self, library: str, body) -> dict:
        row = await self.prepare(library, body_of(body).get("file_path"))
        async with self.file_lock(row["file_path"]):
            computed = not row["sha256"]
            sha = row["sha256"] or await self.detail.compute_hash(row)
            found = await self.find_by_hash(sha, row)
            if found:
                await self.store(library, row, found, sha, computed, INTERACTIVE)
                return {"success": True, "metadata": await self.item_of(library, row["file_path"])}
            await self.record_miss(row, sha)
        settings = await self.settings()
        return {"success": False, "error": miss_text(settings["enable_civarchive_api"], await self.archive.usable(settings)), "code": "source_not_found",
                "metadata": await self.item_of(library, row["file_path"])}

    @converting
    async def relink(self, library: str, body) -> dict:
        body = body_of(body)
        model_id = positive(body.get("model_id"), "model_id")
        version_id = body.get("model_version_id")
        if version_id is not None:
            version_id = positive(version_id, "model_version_id")
        row = await self.prepare(library, body.get("file_path"))
        async with self.file_lock(row["file_path"]):
            await self.store(library, row, await self.relink_target(model_id, version_id, (row["sha256"] or "").lower()), None, False, INTERACTIVE)
        return {"success": True, "metadata": await self.item_of(library, row["file_path"])}

    async def relink_target(self, model_id: int, version_id: int | None, sha: str) -> Found:
        """Civitai first; on "not found" or an outage the metadata archive by version id, or the model's first version."""
        archive = await self.archive.usable(await self.settings())
        problem: ProviderError | None = None
        try:
            if version_id is not None:
                version = await self.civitai.version(version_id, INTERACTIVE, True)
                if version is not None:
                    return Found("civitai_api", owned(version, version_id, model_id), await self.optional_model(version, INTERACTIVE, True, True), False)
            else:
                model = await self.civitai.model(model_id, INTERACTIVE, True)
                entries = [entry for entry in (model or {}).get("modelVersions") or [] if isinstance(entry, dict) and isinstance(entry.get("id"), int)]
                if entries:
                    chosen = next((entry for entry in entries if sha and sha in file_hashes(entry)), entries[0])
                    return Found("civitai_api", await self.version_or_missing(chosen["id"]), model, False)
        except ProviderError as error:
            if not archive or not outage(error):
                raise
            problem = error
        if archive:
            lookup, value = (self.archive.by_model, model_id) if version_id is None else (self.archive.by_version, version_id)
            found = await self.from_archive(lookup, value, None if problem else True)
            if found:
                if version_id is not None:
                    owned(found.version, version_id, model_id)
                return found
        if problem:
            raise problem
        if version_id is not None:
            raise DetailError("source_not_found", f"Civitai version {version_id} was not found.", 404)
        raise DetailError("source_not_found", f"Civitai model {model_id} was not found.", 404)

    async def version_or_missing(self, version_id: int) -> dict:
        version = await self.civitai.version(version_id, INTERACTIVE, True)
        if version is None:
            raise DetailError("source_not_found", f"Civitai version {version_id} was not found.", 404)
        return version

    # ------------------------------------------------------------------ E5, E6

    @converting
    async def versions(self, library: str, model_id_text: str) -> list[dict]:
        model_id = positive_text(model_id_text, "model_id")
        await self.enabled(library)
        model = await self.civitai.model(model_id, INTERACTIVE)
        if model is None:
            raise DetailError("source_not_found", f"Civitai model {model_id} was not found.", 404)
        kind = model.get("type") if isinstance(model.get("type"), str) else ""
        if library in ALLOWED_TYPES and kind not in ALLOWED_TYPES[library]:
            raise DetailError("type_mismatch", f"Model type mismatch. Expected {EXPECTED_TYPE[library]}, got {kind}", 400)
        local = await self.library.read(lambda connection: connection.execute(
            "SELECT file_path, sha256, civ_id FROM models WHERE library = ? AND civ_model_id = ? AND exclude = 0 ORDER BY path_lower", (library, model_id)).fetchall())
        tags = [tag for tag in model.get("tags") or [] if isinstance(tag, str)]
        downloaded = set(await asyncio.to_thread(self.downloaded_versions, model_id))
        answer = []
        for entry in model.get("modelVersions") or []:
            if not isinstance(entry, dict):
                continue
            files = [file for file in entry.get("files") or [] if isinstance(file, dict)]
            item = trimmed(entry)
            item.update(modelId=model.get("id", model_id), model={"name": model.get("name"), "type": model.get("type")}, modelTags=tags)
            sized = next((file for file in files if file.get("primary")), files[0] if files else None)
            if sized and "sizeKB" in sized:
                item["modelSizeKB"] = sized["sizeKB"]
            mine = [row for row in local if row["civ_id"] == entry.get("id")]
            item["existsLocally"] = bool(mine)
            item["hasBeenDownloaded"] = entry.get("id") in downloaded
            if mine:
                item["localPath"] = mine[0]["file_path"]
            item["downloadedFiles"] = [self.downloaded(row, files) for row in mine]
            answer.append(item)
        return answer

    @staticmethod
    def downloaded(row, files: list[dict]) -> dict:
        name = row["file_path"].rsplit("/", 1)[-1]
        sha = (row["sha256"] or "").lower()
        match = next((file for file in files if sha and sha in file_hashes({"files": [file]})), None) or next((file for file in files if file.get("name") == name), None)
        return {"fileId": match.get("id") if match else None, "fileName": name, "filePath": row["file_path"]}

    @converting
    async def version_info(self, library: str, version_id_text: str) -> dict:
        version_id = positive_text(version_id_text, "version_id")
        await self.enabled(library)
        version = await self.civitai.version(version_id, INTERACTIVE)
        if version is None:
            raise DetailError("source_not_found", f"Civitai version {version_id} was not found.", 404)
        return trimmed(version)

    # ------------------------------------------------------------------ E8, E9, E10

    @staticmethod
    def sources() -> list[dict]:
        return [dict(source) for source in SOURCES]

    async def source_files(self, query) -> list[dict]:
        files = await self.providers.listing(query.get("platform"), query.get("repo"), query.get("revision"))
        return [{"filename": item["filename"], "size": item["size"]} for item in files]

    async def link_source(self, body) -> dict:
        body = body_of(body)
        path, url = body.get("file_path"), body.get("source_url")
        if not isinstance(path, str) or not path.strip() or not isinstance(url, str) or not url.strip():
            raise invalid("file_path and source_url are required.")
        site = recognise_url(url)
        if site is None:
            raise DetailError("unsupported_source", "This is not a supported model page.", 400)
        settings = await self.settings()
        roots = [root.path for group in self.library.roots(settings).values() for root in group]
        normal = path_key(normalise_path(path))
        if not any(normal.startswith(path_key(root) + "/") for root in roots):
            raise DetailError("not_in_library", "File is not within any configured model directory.", 400)
        row = await self.detail.lookup(None, path)
        await self.detail.require_file(row)
        canonical, platform = site["canonical_url"], site["platform"]
        defaults = merge.new_sidecar_defaults(row["file_path"], row["size"], row["mtime_ns"] / 1e9, None if row["library"] == "loras" else row["sub_type"], row["preview_path"] or "")
        if row["sha256"]:
            defaults.update(sha256=row["sha256"], hash_status="completed")

        def mutate(data: dict) -> tuple[dict, dict]:
            new = dict(data) if data else dict(defaults)
            new["source_url"], new["source_platform"] = canonical, platform
            if platform == "huggingface":
                new["hf_url"] = canonical
            else:
                new.pop("hf_url", None)
            return new, {}
        await self.detail.edit(row, mutate)
        return {"success": True, "source_url": canonical, "source_platform": platform, **({"hf_url": canonical} if platform == "huggingface" else {})}

    # ------------------------------------------------------------------ candidates (E11, 7.1)

    async def candidates(self, library: str, settings: dict, columns: str = "m.*") -> list:
        cutoff = self.now() - MISS_SECONDS
        rows = await self.library.read(lambda connection: connection.execute(f"SELECT {columns} {CANDIDATES}", (library, cutoff, cutoff)).fetchall())
        entries = skip_entries(settings)
        return [row for row in rows if not path_skipped(row, entries)] if entries else rows

    async def candidate_counts(self) -> dict:
        settings = await self.settings()
        return {"success": True, "counts": {library: len(await self.candidates(library, settings, "m.file_path, m.folder")) for library in enabled_libraries(settings)}}

    async def first_scan_done(self) -> None:
        """The first scan found models worth a metadata fetch, so the UI is to ask once."""
        counts = (await self.candidate_counts())["counts"]
        if sum(counts.values()):
            try:
                await self.library.settings.update({"bulk_fetch_prompt_pending": True})
            except (OSError, SettingsError):
                log.warning("The first-run fetch prompt could not be stored.")

    # ------------------------------------------------------------------ runs (E3, E4, E7)

    def spawn(self, coroutine) -> asyncio.Task:
        task = asyncio.create_task(coroutine)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def cancel(self, library: str) -> None:
        for kind in ("fetch", "licence", "previews"):
            run = self.runs.get((library, kind))
            if run and run.active:
                run.event.set()
        run = self.runs.get(REFRESH)
        if run and run.active and library in run.libraries:
            run.event.set()

    async def close(self) -> None:
        await self.archive.shutdown()
        for run in self.runs.values():
            run.event.set()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def progress(self, library: str) -> dict:
        return self.progress_of(self.runs.get((library, "fetch")))

    def refresh_progress(self) -> dict:
        return self.progress_of(self.runs.get(REFRESH))

    @staticmethod
    def progress_of(run: Run | None) -> dict:
        return run.progress() if run else {"success": True, "status": "idle", "total": 0, "processed": 0, "updated": 0, "failure_count": 0, "not_found_count": 0,
                                           "skipped_count": 0, "current": "", "retry_after": None, "started_at": None, "finished_at": None, "message": ""}

    async def start(self, library: str, kind: str, body, work) -> tuple[Run, bool]:
        body_of(body)
        await self.enabled(library)
        run = self.runs.get((library, kind))
        if run and run.active:
            return run, True
        run = self.runs[(library, kind)] = Run(library, self.now(), kind)
        run.task = self.spawn(self.drive(run, work))
        return run, False

    async def drive(self, run: Run, work) -> None:
        CONTROL.set(Control(run.event, run.wait))
        try:
            await work(run)
            run.status = "completed"
        except Cancelled:
            run.status, run.message = "cancelled", "Cancelled."
        except asyncio.CancelledError:
            run.status, run.message = "cancelled", "Cancelled."
            raise
        except ProviderError as error:
            run.error, run.stopped = error, STOPPED[error.kind]
            run.status, run.message = "stopped", STOP_TEXT[run.stopped]
        except Exception as error:
            run.stopped, run.status, run.message = "error", "stopped", f"The run failed: {error}"
        finally:
            run.finished_at, run.current, run.retry_after = self.now(), "", None

    async def fetch_all(self, library: str, body) -> dict:
        run, joined = await self.start(library, "fetch", body, self.bulk_fetch)
        await asyncio.shield(run.task)
        if run.error and not run.processed:
            raise await self.convert(run.error)
        return run.answer(joined)

    async def bulk_fetch(self, run: Run) -> None:
        settings = await self.settings()
        rows = await self.candidates(run.library, settings)
        run.total = len(rows)
        everything = await self.library.read(lambda connection: connection.execute("SELECT COUNT(*) FROM models WHERE library = ?", (run.library,)).fetchone()[0])
        run.skipped = everything - run.total
        groups: dict[str, list[tuple]] = {}
        run.status = "hashing"
        for row in rows:
            if run.event.is_set():
                raise Cancelled()
            if row["sha256"]:
                groups.setdefault(row["sha256"], []).append((row, False))
                continue
            run.current = self.name_of(row)
            try:
                sha = await self.detail.compute_hash(row)
            except DetailError:
                run.failure += 1
                run.processed += 1
                continue
            groups.setdefault(sha, []).append((row, True))
        run.status, run.current = "running", ""
        hashes = list(groups)
        matched = await self.match_hashes(hashes)
        models: dict[int, dict | None] = {}
        for sha in hashes:
            version = matched.get(sha)
            if version is None:
                continue
            if version.get("modelId") not in models:
                models[version.get("modelId")] = await self.optional_model(version, BULK, False, False)
            for row, computed in groups[sha]:
                await self.apply(run, row, Found("civitai_api", version, models[version.get("modelId")], False), sha, computed)
        chain = self.fallbacks(settings, await self.archive.usable(settings))
        for sha in hashes:
            if sha in matched:
                continue
            archived = None
            for name in chain:
                run.current = self.name_of(groups[sha][0][0])
                archived = await self.fallback(name, sha, BULK)
                if archived:
                    break
            for row, computed in groups[sha]:
                found = archived
                if found is None and await self.openmodeldb_for(row):
                    found = await self.find_in_openmodeldb(row, sha)
                if found:
                    await self.apply(run, row, found, sha, computed)
                else:
                    await self.miss(run, row, sha)

    async def match_hashes(self, hashes: list[str]) -> dict[str, dict]:
        """The batched hash lookup: each hash that Civitai knows, with its version."""
        matched: dict[str, dict] = {}
        for start in range(0, len(hashes), BATCH):
            batch = hashes[start:start + BATCH]
            wanted = set(batch)
            for version in await self.civitai.by_hashes(batch, BULK):
                for digest in file_hashes(version):
                    if digest in wanted:
                        matched.setdefault(digest, version)
        return matched

    async def apply(self, run: Run, row, found: Found, sha: str | None, computed: bool, keep_edited: bool = False) -> None:
        run.current = self.name_of(row)
        try:
            async with self.file_lock(row["file_path"]):
                await self.store(row["library"], row, found, sha, computed, BULK, keep_edited)
            run.updated += 1
        except DetailError:
            run.failure += 1
        run.processed += 1

    async def miss(self, run: Run, row, sha: str) -> None:
        run.current = self.name_of(row)
        try:
            async with self.file_lock(row["file_path"]):
                await self.record_miss(row, sha)
            run.not_found += 1
        except DetailError:
            run.failure += 1
        run.processed += 1

    async def preview_targets(self, library: str, body: dict) -> list:
        """The models without a preview, or with a video preview but no poster, whose Civitai version is known: all of the library, or those named in `file_paths`."""
        paths = body.get("file_paths")
        if paths is not None and (not isinstance(paths, list) or not all(isinstance(path, str) and path.strip() for path in paths)):
            raise invalid("file_paths must be a list of model paths.")
        rows = await self.library.read(lambda connection: connection.execute(PREVIEW_TARGETS, (library,)).fetchall())
        layout = await self.detail.layout()
        rows = await asyncio.to_thread(lambda: [row for row in rows if not row["preview_path"] or not has_poster(row["file_path"], layout)])
        if paths is None:
            return rows
        key = str.casefold if FOLDED else str
        wanted = {key(path.replace("\\", "/").rstrip("/")) for path in paths}
        return [row for row in rows if key(row["file_path"]) in wanted]

    async def fetch_previews(self, library: str, body) -> dict:
        """Only the preview of each model: one version lookup per Civitai version, then the image; no other metadata changes."""
        body = body_of(body)
        await self.enabled(library)
        rows = await self.preview_targets(library, body)
        if body.get("dry_run"):
            return {"success": True, "total": len(rows)}
        run, joined = await self.start(library, "previews", body, lambda run: self.bulk_previews(run, rows))
        await asyncio.shield(run.task)
        if run.error and not run.processed:
            raise await self.convert(run.error)
        return run.answer(joined)

    async def bulk_previews(self, run: Run, rows: list) -> None:
        run.total = len(rows)
        versions: dict[int, dict | None] = {}
        for row in rows:
            if run.event.is_set():
                raise Cancelled()
            run.current = self.name_of(row)
            if row["civ_id"] not in versions:
                versions[row["civ_id"]] = await self.civitai.version(row["civ_id"], BULK)
            version = versions[row["civ_id"]]
            if version is not None and not preview_images(version):
                run.skipped += 1
            else:
                await self.store_preview(run, row, version)
            run.processed += 1

    async def store_preview(self, run: Run, row, version: dict | None) -> None:
        """Writes only the preview and the version rating, or for a video preview only its poster; a gone version or an image that did not download counts as failed."""
        try:
            async with self.file_lock(row["file_path"]):
                if not version:
                    done = False
                elif row["preview_path"]:
                    done = await self.fetch_poster(row, version, BULK)
                else:
                    preview = await self.fetch_preview(row, version, BULK)
                    if preview:
                        await self.detail.edit(row, lambda data: ({**merge.fill_rating(data, version), "preview_url": os.path.basename(preview[0]), "preview_nsfw_level": preview[1]}, {}))
                    done = bool(preview)
        except DetailError:
            done = False
        if done:
            run.updated += 1
        else:
            run.failure += 1

    async def refresh_targets(self, library: str, body: dict) -> dict[str, tuple[list, int]]:
        """Per library: the models with a Civitai version id to refresh and how many others were left out. The scope is the models
        named in `file_paths`, the library of the route, or the enabled model libraries named in `libraries` ("all" for every one)."""
        settings = await self.enabled(library)
        paths, scope = body.get("file_paths"), body.get("libraries")
        if paths is not None and (not isinstance(paths, list) or not all(isinstance(path, str) and path.strip() for path in paths)):
            raise invalid("file_paths must be a list of model paths.")
        if scope is not None and scope != "all" and (not isinstance(scope, list) or not scope or not all(name in MODEL_LIBRARIES for name in scope)):
            raise invalid('libraries must be "all" or a list of model libraries.')
        if paths is not None and scope is not None:
            raise invalid("Send file_paths or libraries, not both.")
        names = [library] if scope is None else [name for name in enabled_libraries(settings) if name in MODEL_LIBRARIES and (scope == "all" or name in scope)]
        entries = skip_entries(settings)
        key = str.casefold if FOLDED else str
        wanted = None if paths is None else {key(path.replace("\\", "/").rstrip("/")) for path in paths}
        targets = {}
        for name in names:
            rows = await self.library.read(lambda connection: connection.execute(REFRESHABLE, (name,)).fetchall())
            rows = [row for row in rows if not path_skipped(row, entries)]
            if wanted is None:
                everything = await self.library.read(lambda connection: connection.execute("SELECT COUNT(*) FROM models WHERE library = ?", (name,)).fetchone()[0])
                targets[name] = (rows, everything - len(rows))
            else:
                rows = [row for row in rows if key(row["file_path"]) in wanted]
                targets[name] = (rows, len(wanted) - len(rows))
        return targets

    async def refresh_metadata(self, library: str, body) -> dict:
        """The single refresh for many models as one paced job; a second request joins the job that runs."""
        body = body_of(body)
        targets = await self.refresh_targets(library, body)
        if body.get("dry_run"):
            return {"success": True, "total": sum(len(rows) for rows, _ in targets.values()), "skipped_count": sum(skipped for _, skipped in targets.values()),
                    "counts": {name: len(rows) for name, (rows, _) in targets.items()}}
        run = self.runs.get(REFRESH)
        joined = bool(run and run.active)
        if not joined:
            run = self.runs[REFRESH] = Run(library, self.now(), "refresh", tuple(targets))
            run.task = self.spawn(self.drive(run, lambda run: self.bulk_refresh(run, targets)))
        await asyncio.shield(run.task)
        if run.error and not run.processed:
            raise await self.convert(run.error)
        return run.answer(joined)

    async def bulk_refresh(self, run: Run, targets: dict[str, tuple[list, int]]) -> None:
        """Each model as the single refresh stores it, except that a name or base model edited by hand is kept; versions come from one batched
        hash lookup, else by version id, each asked once per run."""
        rows = [row for found, _ in targets.values() for row in found]
        run.total, run.skipped = len(rows), sum(skipped for _, skipped in targets.values())
        matched = await self.match_hashes(list(dict.fromkeys(row["sha256"].lower() for row in rows if row["sha256"])))
        versions = {version.get("id"): version for version in matched.values()}
        models: dict[int, dict | None] = {}
        for row in rows:
            if run.event.is_set():
                raise Cancelled()
            run.current = self.name_of(row)
            sha = (row["sha256"] or "").lower()
            try:
                version = matched.get(sha)
                if version is None:
                    if row["civ_id"] not in versions:
                        versions[row["civ_id"]] = await self.civitai.version(row["civ_id"], BULK, True)
                    version = versions[row["civ_id"]]
                if version is not None and version.get("modelId") not in models:
                    models[version.get("modelId")] = await self.optional_model(version, BULK, True, False)
            except ProviderError as error:
                if error.kind != "bad_answer":
                    raise
                run.failure += 1
                run.processed += 1
                continue
            if version is not None:
                await self.apply(run, row, Found("civitai_api", version, models[version.get("modelId")], False), sha or None, False, keep_edited=True)
            elif sha:
                await self.miss(run, row, sha)
            else:
                run.not_found += 1
                run.processed += 1

    async def fill_licences(self, library: str, body) -> dict:
        run, joined = await self.start(library, "licence", body, self.licences)
        await asyncio.shield(run.task)
        if run.error and not run.written:
            raise await self.convert(run.error)
        answer = {"success": True, "updated": run.written, "missingModelIds": run.missing, "errors": run.failed}
        if run.stopped:
            answer.update(stopped=run.stopped, message=run.message)
        if run.status == "cancelled":
            answer["cancelled"] = True
        if joined:
            answer["joined"] = True
        return answer

    def has_no_licence(self, path: str, layout) -> bool:
        data = read_strict(sidecar_source(path, layout))
        civitai = data.get("civitai") if isinstance(data.get("civitai"), dict) else {}
        model = civitai.get("model") if isinstance(civitai.get("model"), dict) else {}
        return not any(key in model for key in merge.LICENCE_KEYS)

    async def licences(self, run: Run) -> None:
        rows = await self.library.read(lambda connection: connection.execute(
            "SELECT * FROM models WHERE library = ? AND civ_model_id IS NOT NULL AND allow_no_credit IS NULL ORDER BY path_lower", (run.library,)).fetchall())
        targets: dict[int, list] = {}
        layout = await self.detail.layout()
        for row in rows:
            try:
                if await asyncio.to_thread(self.has_no_licence, row["file_path"], layout):
                    targets.setdefault(row["civ_model_id"], []).append(row)
            except DetailError as error:
                run.failed.append({"filePath": row["file_path"], "error": str(error)})
        run.total = sum(len(group) for group in targets.values())
        for model_id, group in targets.items():
            model = await self.civitai.model(model_id, BULK)
            if model is None:
                run.missing.append(model_id)
                continue
            for row in group:
                run.current = self.name_of(row)
                try:
                    async with self.file_lock(row["file_path"]):
                        await self.detail.edit(row, lambda data: (merge.fill_licence(data, model), {}))
                    run.written.append({"modelId": model_id, "filePath": row["file_path"]})
                    run.updated += 1
                except DetailError as error:
                    run.failed.append({"filePath": row["file_path"], "error": str(error)})
                run.processed += 1
