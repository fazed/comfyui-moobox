"""Diagnostics: the health report, rebuilding the cache, renaming duplicate file names and the support bundle. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import hashlib
import io
import json
import logging
import os
import posixpath
import re
import shutil
import sqlite3
import zipfile
from collections.abc import Awaitable, Callable
from datetime import datetime, timezone

from . import filters, modelkind
from . import archive as archive_db
from .detail import DetailService
from .directories import environment
from .download import DownloadService
from .fileops import FileOps
from .library import FILE_LIBRARIES, LIBRARIES, Root, enabled_libraries, path_key, read_sidecar
from .logring import LogRing
from .natural import natural_key
from .provider import ProviderError
from .recipes import RecipeService
from .service import LibraryError, LibraryService
from .settings import SECRET_KEYS
from .sidecar import MARKER, DetailError, Layout, central_folder, comparison_key, companion_stem, is_companion_name, model_dir_of, sidecar_source
from .sync import SyncService
from .version import version_info

log = logging.getLogger(__name__)

KEY_CHECK_SECONDS = 300
MODEL_LIBRARIES = (("loras", "lora", "LoRAs"), ("checkpoints", "checkpoint", "Checkpoints"), ("embeddings", "embedding", "Embeddings"), ("other", "other", "Other models"))
RECIPES = ("recipe", "Recipes")
STALE_ERROR_SHARE = 20  # From 1/20 (5 %) stale rows a library's cache is an error.
MAX_LISTED = 20
MAX_MISPLACED = 200  # Listed in full up to here: the list is what the user agrees to move.
SUFFIX_LENGTHS = range(4, 9)
WALK_LIMIT = 200_000
LOW_SPACE = 1 << 30
TMP_FILES = 100
BODY_LIMIT = 1 << 20
ZIP_LIMIT = 5 << 20
CLIENT_TEXT = 2000
CLIENT_LOGS = 200
HIDDEN_SETTINGS = ("proxy_username", "proxy_host", "allowed_hosts")
BUNDLE_FIELDS = (("summary", dict), ("diagnostics", list), ("frontend_logs", list), ("client_context", dict))
URL_QUERY = re.compile(r"""(\bhttps?://[^\s?#"'<>]*)\?[^\s"'<>]*""", re.IGNORECASE)
CHECK_TITLES = {
    "civitai_api_key": "Civitai API key",
    "cache_health": "Model cache",
    "filename_conflicts": "Duplicate LoRA file names",
    "sidecar_mirror_orphans": "Central metadata folder",
    "ui_version": "Page version",
    "library_folders": "Library folders",
    "data_folder": "Data folder",
    "downloads": "Downloads",
    "metadata_archive": "Metadata archive",
    "misplaced_models": "Models in the wrong folder",
}
ACTION_LABELS = {
    "repair-cache": "Rebuild cache",
    "resolve-filename-conflicts": "Rename duplicates",
    "move-misplaced-models": "Move to the right folder",
    "open-settings": "Open settings",
    "open-settings-syntax-format": "Switch to full LoRA syntax",
    "reload-page": "Reload page",
}
STATUS_RANK = {"ok": 0, "warning": 1, "error": 2}
# A cached JSON column that holds an object, tested in SQLite so the report does not load every item.
VALID_ITEM = "CASE WHEN json_valid({0}) THEN json_type({0}) = 'object' ELSE 0 END"


def check(check_id: str, status: str, summary: str, details: list | None = None, actions: tuple[str, ...] = ()) -> dict:
    """One check with all six keys; actions go only with a check that is not ok (4)."""
    return {"id": check_id, "title": CHECK_TITLES[check_id], "status": status, "summary": summary, "details": details or [],
            "actions": [{"id": action, "label": ACTION_LABELS[action]} for action in actions] if status != "ok" else []}


def worst(statuses) -> str:
    return max(statuses, key=STATUS_RANK.__getitem__, default="ok")


def quick_check(connection: sqlite3.Connection) -> str | None:
    """The first line `PRAGMA quick_check` reports when it finds a problem, else None."""
    first = connection.execute("PRAGMA quick_check").fetchone()[0]
    return None if first == "ok" else str(first).splitlines()[0]


def listable(path: str) -> bool:
    try:
        with os.scandir(path):
            return True
    except OSError:
        return False


def stale(valid: bool, path: str, root: str, roots: set[str], unreachable: set[str]) -> bool:
    """A cache row that no longer describes a file; `valid` is whether its JSON is an object (VALID_ITEM). A row of an unreachable root
    is never counted as missing."""
    key = path_key(root)
    if not valid or not path or key not in roots or not path_key(path).startswith(key.rstrip("/") + "/"):
        return True
    return key not in unreachable and not os.path.exists(path)


def cache_detail(model_type: str, label: str, total: int, invalid: int, scanned: bool) -> dict:
    detail = {"model_type": model_type, "label": label}
    if not total:
        return {**detail, "status": "ok", "message": "Healthy" if scanned else "Not scanned yet"}
    status = "ok" if not invalid else "warning" if invalid * STALE_ERROR_SHARE < total else "error"
    return {**detail, "status": status, "message": f"{invalid} of {total} entries are stale" if invalid else "Healthy", "corruption_rate": f"{invalid / total * 100:.1f}%"}


def walk_files(folder: str, limit: int = WALK_LIMIT) -> tuple[list[str], bool]:
    """The files below a folder as paths relative to it with forward slashes, and True when the walk stopped after `limit` entries."""
    found: list[str] = []
    stack = [(folder, "")]
    entries = 0
    while stack:
        directory, relative = stack.pop()
        try:
            with os.scandir(directory) as scan:
                listed = list(scan)
        except OSError:
            continue
        for entry in listed:
            entries += 1
            if entries > limit:
                return found, True
            name = f"{relative}/{entry.name}" if relative else entry.name
            try:
                if entry.is_dir(follow_symlinks=False):
                    stack.append((entry.path, name))
                elif entry.is_file():
                    found.append(name)
            except OSError:
                continue
    return found, False


def conflict_groups(connection: sqlite3.Connection, settings: dict, roots: list[Root]) -> tuple[list[list[sqlite3.Row]], set[str]]:
    """The LoRA groups of C3, each ordered by root, natural folder key and path (6); and the folded stems of every LoRA."""
    order = {path_key(root.path): index for index, root in enumerate(roots)}
    groups = [sorted(members, key=lambda row: (order.get(path_key(row["root"]), len(order)), natural_key(row["folder"]), row["file_path"]))
              for members in filters.filename_conflict_groups(connection, "loras", settings)]
    return groups, {row["s_file"] for row in connection.execute("SELECT s_file FROM models WHERE library = 'loras'")}


def skip_reason(error: DetailError) -> str:
    """The S4 code of a failed rename; a refusal by the system is named as such instead of the generic io_error."""
    return "permission_denied" if error.code == "io_error" and isinstance(error.__context__, PermissionError) else error.code


def path_forms(path: str) -> list[str]:
    """A folder as it may appear in text: with forward slashes, with backslashes and with JSON-escaped backslashes."""
    forward = path.replace("\\", "/").rstrip("/")
    back = forward.replace("/", "\\")
    return list(dict.fromkeys(form for form in (forward, back, back.replace("\\", "\\\\")) if form))


def folder_namer(folders: list[tuple[str, str]]) -> Callable[[str], str]:
    """The folders in a text become their names (`<root N>`, `~`). Longer folders are replaced first, so a root inside the home folder keeps
    its own name."""
    forms = sorted(((form, name) for folder, name in folders for form in path_forms(folder)), key=lambda pair: len(pair[0]), reverse=True)
    patterns = [(re.compile(re.escape(form), re.IGNORECASE), name) for form, name in forms]

    def rename(text: str) -> str:
        for pattern, name in patterns:
            text = pattern.sub(lambda _: name, text)
        return text
    return rename


def sanitizer(secrets: list[str], hosts: list[str], folders: list[tuple[str, str]]) -> Callable[[str], str]:
    """Secret values become ***, host names too but only as a whole host name, the folders their names and URL query strings are cut (7)."""
    values = sorted({form for value in secrets if value for form in (value, json.dumps(value)[1:-1])}, key=len, reverse=True)
    names = sorted({host.strip() for host in hosts if host.strip()}, key=len, reverse=True)
    host_names = re.compile(r"(?<![\w.-])(?:" + "|".join(map(re.escape, names)) + r")(?![\w-]|\.[\w-])", re.IGNORECASE) if names else None
    rename = folder_namer(folders)

    def clean(text: str) -> str:
        for value in values:
            text = text.replace(value, "***")
        if host_names:
            text = host_names.sub("***", text)
        return URL_QUERY.sub(r"\1", rename(text))
    return clean


def cut(value, limit: int = CLIENT_TEXT):
    """Every string of a JSON value cut to `limit` characters."""
    if isinstance(value, str):
        return value[:limit]
    if isinstance(value, list):
        return [cut(item, limit) for item in value]
    if isinstance(value, dict):
        return {key[:limit]: cut(item, limit) for key, item in value.items()}
    return value


def sanitized_settings(settings: dict) -> dict:
    view = {key: value for key, value in settings.items() if key not in SECRET_KEYS and key not in HIDDEN_SETTINGS}
    return {**view, **{f"{key}_set": bool(settings[key]) for key in SECRET_KEYS}}


def pack(texts: dict[str, str], log: list[str]) -> bytes:
    """The zip of the members in order; `log.txt` holds the log lines, the oldest dropped until the zip fits ZIP_LIMIT."""
    while True:
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, text in texts.items():
                archive.writestr(name, "".join(f"{line}\n" for line in log) if name == "log.txt" else text)
        if buffer.tell() <= ZIP_LIMIT or not log:
            return buffer.getvalue()
        log = log[len(log) // 2 + 1:]


class DoctorService:
    def __init__(self, library: LibraryService, detail: DetailService, fileops: FileOps, sync: SyncService, downloads: DownloadService,
                 recipes: RecipeService, ring: LogRing):
        self.library = library
        self.detail = detail
        self.fileops = fileops
        self.sync = sync
        self.downloads = downloads
        self.recipes = recipes
        self.ring = ring
        self.home_dir = os.path.expanduser("~")
        self.now: Callable[[], datetime] = lambda: datetime.now(timezone.utc)
        self._key_check: tuple[str, float, tuple[str, str]] | None = None
        self._runs: dict[str, asyncio.Future] = {}
        self._repair: asyncio.Future | None = None

    def read(self, work):
        """A read of manager.db that writes nothing (no pending usage is folded, unlike LibraryService.read)."""
        connection = self.library.database.connect()
        try:
            return work(connection)
        finally:
            connection.close()

    # ------------------------------------------------------------------ X1

    async def diagnostics(self, client_version: str) -> dict:
        """The report; requests for the same page version at the same time share one run."""
        running = self._runs.get(client_version)
        if running is None:
            running = self._runs[client_version] = asyncio.ensure_future(self._report(client_version))
            running.add_done_callback(lambda _: self._runs.pop(client_version, None))
        return await asyncio.shield(running)

    async def local_diagnostics(self) -> dict:
        """The report without the request of check C1 (the chat assistant's run_diagnostics)."""
        return await self._report("", ask_civitai=False)

    async def _report(self, client_version: str, ask_civitai: bool = True) -> dict:
        await self.library.ensure()
        settings = await self.library.settings.get()
        # An unreadable database raises sqlite3.Error here and fails the request; every other failure stays inside its check.
        damage = await asyncio.to_thread(self.read, quick_check)
        server = version_info()["version"]
        steps: list[tuple[str, Callable[[], Awaitable[dict]]]] = [
            ("civitai_api_key", lambda: self.civitai_key(settings, ask_civitai)),
            ("cache_health", lambda: asyncio.to_thread(self.cache_health, settings, damage)),
            ("filename_conflicts", lambda: asyncio.to_thread(self.filename_conflicts, settings)),
            ("sidecar_mirror_orphans", lambda: asyncio.to_thread(self.central_folder_check, settings)),
            ("ui_version", lambda: self.ui_version(client_version, server)),
            ("library_folders", lambda: asyncio.to_thread(self.library_folders, settings)),
            ("data_folder", lambda: asyncio.to_thread(self.data_folder)),
            ("downloads", lambda: self.downloads_check(settings)),
            ("metadata_archive", lambda: asyncio.to_thread(self.metadata_archive, settings)),
            ("misplaced_models", lambda: asyncio.to_thread(self.misplaced_models, settings)),
        ]
        checks = []
        for check_id, run in steps:
            try:
                checks.append(await run())
            except Exception as error:
                log.exception("The Diagnostics check %s failed", check_id)
                checks.append(check(check_id, "warning", f"This check could not run: {error}"))
        summary = {"status": worst(item["status"] for item in checks), "issue_count": sum(item["status"] != "ok" for item in checks),
                   "checked_at": self.now().strftime("%Y-%m-%dT%H:%M:%SZ")}
        return {"app_version": server, "summary": summary, "diagnostics": checks}

    async def civitai_key(self, settings: dict, ask: bool) -> dict:
        key = settings["civitai_api_key"]
        if not key:
            return check("civitai_api_key", "warning", "No Civitai API key is set. Downloads of models that need an account will fail.", actions=("open-settings",))
        if not ask:
            return check("civitai_api_key", "ok", "A Civitai API key is set; it is not checked here.")
        status, reason = await self.key_outcome(key)
        if status == "error":
            return check("civitai_api_key", "error", "Civitai refused the API key.", actions=("open-settings",))
        if reason:
            return check("civitai_api_key", "ok", f"A Civitai API key is set; it could not be checked now ({reason}).")
        return check("civitai_api_key", "ok", "The Civitai API key works.")

    async def key_outcome(self, key: str) -> tuple[str, str]:
        """(status, reason) of the one live request, kept for KEY_CHECK_SECONDS per key; a running cooldown sends nothing and is not kept."""
        digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
        clock = self.sync.requester.clock
        if self._key_check and self._key_check[0] == digest and clock() - self._key_check[1] < KEY_CHECK_SECONDS:
            return self._key_check[2]
        civitai = self.sync.civitai
        try:
            status, _ = await self.sync.requester.send(civitai.host, "GET", f"{civitai.base}/models?limit=1", key=key)
            outcome = ("ok", "" if status == 200 else f"Civitai answered {status}")
        except ProviderError as error:
            if error.kind == "rate_limited":
                return "ok", "Civitai is rate limiting"
            # Only 401 and 403 count as a refused key.
            if error.kind == "unauthorized" and error.status in (401, 403):
                outcome = ("error", "")
            elif error.kind == "unavailable":
                outcome = ("ok", "Civitai could not be reached")
            else:
                outcome = ("ok", f"Civitai answered {error.status}" if error.status else "Civitai answered unexpectedly")
        self._key_check = (digest, clock(), outcome)
        return outcome

    def cache_health(self, settings: dict, damage: str | None) -> dict:
        roots = self.library.roots(settings)
        enabled = enabled_libraries(settings)
        recipes_root = self.recipes.root_of(settings)

        def work(connection):
            details, invalid = [], 0
            for library, model_type, label in MODEL_LIBRARIES:
                if library not in enabled:
                    continue
                current = {path_key(root.path) for root in roots[library]}
                unreachable = {path_key(root.path) for root in roots[library] if not os.path.isdir(root.path)}
                rows = connection.execute(f"SELECT file_path, root, {VALID_ITEM.format('item')} AS valid FROM models WHERE library = ?", (library,)).fetchall()
                count = sum(stale(row["valid"], row["file_path"], row["root"], current, unreachable) for row in rows)
                details.append(cache_detail(model_type, label, len(rows), count, self.library.scanned.get(library) is not None))
                invalid += count
            current = {path_key(recipes_root)} if recipes_root else set()
            unreachable = {key for key in current if not os.path.isdir(recipes_root)}
            rows = connection.execute(f"SELECT json_path, {VALID_ITEM.format('record')} AS valid FROM recipes").fetchall()
            count = sum(stale(row["valid"], row["json_path"], recipes_root or "", current, unreachable) for row in rows)
            details.append(cache_detail(*RECIPES, len(rows), count, self.recipes.scanned))
            return details, invalid + count
        details, invalid = self.read(work)
        if damage:
            return check("cache_health", "error", "The cache database is damaged. Restore a backup (Settings > Backups) if rebuilding does not help.",
                         [f"The database file is damaged: {damage}", *details], ("repair-cache",))
        summary = f"{invalid} cache entries are stale." if invalid else "The model cache matches the disk."
        return check("cache_health", worst(detail["status"] for detail in details), summary, details, ("repair-cache",))

    def filename_conflicts(self, settings: dict) -> dict:
        roots = self.library.roots(settings)["loras"]
        unreachable = {root.path for root in roots if not os.path.isdir(root.path)}
        scope = "loras" if "loras" in enabled_libraries(settings) else "-"
        groups = self.read(lambda connection: filters.find_filename_conflicts(connection, scope, settings, unreachable))
        if not groups:
            return check("filename_conflicts", "ok", "No duplicate LoRA file names.")
        files = sum(len(group["models"]) for group in groups)
        details: list = [{"conflict_groups": len(groups), "total_conflict_files": files}]
        details += [f"'{group['filename']}' found in {len(group['models'])} locations" for group in groups[:MAX_LISTED]]
        if len(groups) > MAX_LISTED:
            details.append(f"and {len(groups) - MAX_LISTED} more")
        return check("filename_conflicts", "warning", f"{len(groups)} file names are shared by {files} files.", details,
                     ("resolve-filename-conflicts", "open-settings-syntax-format"))

    def central_folder_check(self, settings: dict) -> dict:
        """C4: only reads the central folder; every change to it belongs to the sidecar migration."""
        central, _ = central_folder(settings, self.library.home)
        if settings["sidecar_storage_mode"] != "centralized":
            files, cut_short = walk_files(central)
            left = [name for name in files if is_companion_name(posixpath.basename(name))]
            if not left:
                return check("sidecar_mirror_orphans", "ok", "Metadata is stored next to the models.")
            count = f"more than {WALK_LIMIT:,}" if cut_short else len(left)
            return check("sidecar_mirror_orphans", "warning", f"{count} metadata and preview files are still in the central folder {central} and are not used.",
                         actions=("open-settings",))
        if not os.path.isdir(central) or not os.access(central, os.W_OK):
            return check("sidecar_mirror_orphans", "error", f"The central metadata folder {central} is missing or not writable.", actions=("open-settings",))
        layout = self.library.layout(settings)
        if not layout.centralized:
            # A stored centralized mode without the marker is read as alongside until the setting is saved again.
            return check("sidecar_mirror_orphans", "warning", f"The central metadata folder {central} has no {MARKER} file, so metadata is still stored next to the "
                         "models. Save the metadata storage setting again to use the central folder.", actions=("open-settings",))
        files, cut_short = walk_files(central)
        files = [name for name in files if name != MARKER]
        known = self.read(lambda connection: {(row["library"], comparison_key(posixpath.dirname(row["file_path"]), layout.folded), self.fold_stem(row["stem"], layout))
                                              for row in connection.execute("SELECT library, file_path, stem FROM models")})
        orphans = sorted(name for name in files if not self.belongs(name, layout, known))
        if not orphans:
            count = f"more than {WALK_LIMIT:,}" if cut_short else len(files)
            return check("sidecar_mirror_orphans", "ok", f"The central metadata folder is in order ({count} files).")
        return check("sidecar_mirror_orphans", "warning", f"{len(orphans)} files in the central folder belong to no model.", orphans[:MAX_LISTED], ("open-settings",))

    @staticmethod
    def fold_stem(stem: str, layout: Layout) -> str:
        return stem.lower() if layout.folded else stem

    def belongs(self, name: str, layout: Layout, known: set[tuple[str, str, str]]) -> bool:
        """True for a companion below a mirror folder of a current root whose model is in the cache."""
        directory, file_name = posixpath.split(name)
        stem = companion_stem(file_name)
        model_dir = model_dir_of(f"{layout.central}/{directory}", layout) if stem is not None and directory else None
        return model_dir is not None and (directory.split("/", 1)[0], comparison_key(model_dir, layout.folded), self.fold_stem(stem, layout)) in known

    async def ui_version(self, client_version: str, server: str) -> dict:
        if not client_version:
            return check("ui_version", "ok", "The page did not report its version.")
        details = [{"client_version": client_version, "server_version": server}]
        if client_version == server:
            return check("ui_version", "ok", "The page and the server are the same version.", details)
        return check("ui_version", "warning", "This page was loaded from another version than the server runs; reload it.", details, ("reload-page",))

    def library_folders(self, settings: dict) -> dict:
        roots = self.library.roots(settings)
        enabled = enabled_libraries(settings)
        problems = []
        for library, _, _ in MODEL_LIBRARIES:
            for root in roots[library] if library in enabled else []:
                if not os.path.isdir(root.path):
                    problems.append(f"{root.path} does not exist.")
                elif not listable(root.path):
                    problems.append(f"{root.path} cannot be listed.")
        folders = [("The recipes folder", settings["recipes_path"]), ("The characters folder", settings["characters_path"]), ("The example images folder", settings["example_images_path"])]
        folders += [(f"The {library} folder", settings[key]) for library, (_, switch, key) in FILE_LIBRARIES.items() if settings[switch]]
        problems += [f"{label} {value.strip()} does not exist." for label, value in folders if value.strip() and not os.path.isdir(value.strip())]
        if not any(roots[library] for library in ("loras", "checkpoints", "embeddings")):
            return check("library_folders", "error", "No folder is set for LoRAs, checkpoints or embeddings.", problems, ("open-settings",))
        if problems:
            return check("library_folders", "warning", f"{len(problems)} configured folders are missing or cannot be read.", problems, ("open-settings",))
        return check("library_folders", "ok", "Every library folder can be read.")

    def data_folder(self) -> dict:
        folder = self.library.home
        settings_file = self.library.settings.path
        if not (os.path.isdir(folder) and os.access(folder, os.W_OK) and (not os.path.exists(settings_file) or os.access(settings_file, os.W_OK))):
            return check("data_folder", "error", "MooBox LM cannot write to its data folder or to settings.json.", [folder], ("open-settings",))
        problems = []
        free = shutil.disk_usage(folder).free
        if free < LOW_SPACE:
            problems.append(f"Only {free // 1_000_000} MB are free on the drive of {folder}.")
        tmp = self.detail.tmp_dir
        left = 0
        if os.path.isdir(tmp):
            with os.scandir(tmp) as scan:
                left = sum(1 for entry in scan if entry.is_file())
        if left > TMP_FILES:
            problems.append(f"{left} files are left in the temporary folder {tmp}.")
        if problems:
            return check("data_folder", "warning", "The data folder needs attention.", problems, ("open-settings",))
        return check("data_folder", "ok", "The data folder is writable and has enough free space.")

    async def downloads_check(self, settings: dict) -> dict:
        if not (await self.downloads.worker())["loop_running"]:
            return check("downloads", "error", "The download queue is not running; restart ComfyUI.", actions=("open-settings",))
        if settings["download_backend"] == "aria2":
            reason = await self.downloads.aria2.fallback(settings)
            if reason:
                return check("downloads", "warning", "Downloads use the built-in downloader instead of aria2c.", [reason], ("open-settings",))
        return check("downloads", "ok", "The download queue is running.")

    def metadata_archive(self, settings: dict) -> dict:
        if not settings["enable_metadata_archive_db"]:
            return check("metadata_archive", "ok", "The metadata archive is off.")
        store = self.sync.archive
        state = store.state()
        path = store.path.replace("\\", "/")
        if state is None:
            return check("metadata_archive", "warning", f"The metadata archive is switched on, but {path} does not exist.", actions=("open-settings",))
        _, problem, indexed = state
        if problem:
            return check("metadata_archive", "warning", "The metadata archive is switched on, but its file cannot be used.", [problem], ("open-settings",))
        if not indexed:
            return check("metadata_archive", "warning", "The metadata archive has no index on model_files.sha256, so hash lookups skip it; lookups by id still work.",
                         actions=("open-settings",))
        if not archive_db.VERIFIED:
            return check("metadata_archive", "ok", "The metadata archive is usable; lookups do not use it until its format is verified.")
        return check("metadata_archive", "ok", "The metadata archive is usable.")

    def find_misplaced(self, settings: dict) -> list[dict]:
        """The models whose content belongs in another library than their folder, with the directory they would go to (None without a folder for them)."""
        roots = self.library.roots(settings)
        layout = self.library.layout(settings)
        enabled = enabled_libraries(settings)
        rows = self.read(lambda connection: connection.execute("SELECT library, file_path, root, sha256 FROM models WHERE library IN ('loras', 'checkpoints', 'other') "
                                                               "ORDER BY path_lower").fetchall())
        found = []
        for row in rows:
            path, library = row["file_path"], row["library"]
            root = next((root for root in roots[library] if path_key(root.path) == path_key(row["root"])), None) if library in enabled else None
            if root is None or not modelkind.judged(library, root.sub_type) or not os.path.isfile(path):
                continue
            kind = modelkind.file_kind(path) or modelkind.civitai_kind(read_sidecar(sidecar_source(path, layout)), row["sha256"])
            if modelkind.misplaced(kind, path, library, root.sub_type, roots):
                home, directory = self.fileops.relocate_plan(library, root, path, kind, settings)
                found.append({"library": library, "path": path, "kind": kind, "target": directory if home else None})
        return found

    def misplaced_models(self, settings: dict) -> dict:
        found = self.find_misplaced(settings)
        if not found:
            return check("misplaced_models", "ok", "Every model whose type can be read is in a folder for that type.")
        movable = sum(item["target"] is not None for item in found)
        details: list = [{"misplaced_models": len(found), "movable_models": movable}]
        details += [f"{item['path']} is a {modelkind.KINDS[item['kind']]}" + (f"; it belongs in {item['target']}" if item["target"] else "; no folder for that type is set or switched on")
                    for item in found[:MAX_MISPLACED]]
        if len(found) > MAX_MISPLACED:
            details.append(f"and {len(found) - MAX_MISPLACED} more")
        return check("misplaced_models", "warning", f"{len(found)} models are in a folder for another type of model.", details,
                     ("move-misplaced-models",) if movable else ("open-settings",))

    # ------------------------------------------------------------------ X2

    async def repair(self) -> dict:
        """Rebuild the cache; a second request during a run joins it, and a client that goes away does not stop it."""
        if self._repair is None or self._repair.done():
            self._repair = asyncio.ensure_future(self._rebuild())
        return await asyncio.shield(self._repair)

    async def _rebuild(self) -> dict:
        settings = await self.library.settings.get()
        roots = self.library.roots(settings)
        repaired, failures = [], []
        for library, _, label in MODEL_LIBRARIES:
            if library not in enabled_libraries(settings):
                continue
            try:
                await self.library.scan(library, full=True)
            except (LibraryError, sqlite3.Error) as error:
                failures.append({"label": label, "error": str(error)})
                continue
            unread = [root.path for root in roots[library] if not await asyncio.to_thread(listable, root.path)]
            if unread:
                failures.append({"label": label, "error": f"The folder {unread[0]} could not be read."})
            else:
                repaired.append({"label": label})
        try:
            await self.recipes.scan()
            repaired.append({"label": RECIPES[1]})
        except (DetailError, sqlite3.Error) as error:
            failures.append({"label": RECIPES[1], "error": str(error)})
        if failures and not repaired:
            problem = DetailError("storage_error", failures[0]["error"], 500)
            problem.extra = {"repaired": repaired, "failures": failures}
            raise problem
        return {"repaired": repaired, "failures": failures}

    # ------------------------------------------------------------------ X3

    async def resolve_conflicts(self) -> dict:
        settings = await self.fileops.writable()
        if settings["lora_syntax_format"] == "full":
            return {"count": 0, "renamed": [], "skipped": []}
        layout = self.library.layout(settings)
        renamed, skipped, items = [], [], []

        def fail(path: str, reason: str) -> None:
            skipped.append({"path": path, "reason": reason})
            items.append(self.fileops.log_item(path, None, "failed", reason))

        if "loras" in enabled_libraries(settings):
            roots = self.library.roots(settings)["loras"]
            groups, stems = await asyncio.to_thread(self.read, lambda connection: conflict_groups(connection, settings, roots))
            pending: list[tuple[sqlite3.Row, str]] = []
            for group in groups:
                items.append(self.fileops.log_item(group[0]["file_path"], None, "skipped"))
                for row in group[1:]:
                    path = row["file_path"]
                    if not await asyncio.to_thread(os.path.lexists, path):
                        fail(path, "file_missing")
                    elif row["hash_status"] == "completed" and row["sha256"]:
                        pending.append((row, row["sha256"]))
                    else:
                        try:
                            pending.append((row, await self.detail.calculate_hash("loras", path)))
                        except DetailError as error:
                            fail(path, error.code)
            if pending:
                async with self.fileops.lane("loras"):
                    for row, sha in pending:
                        path = row["file_path"]
                        new_path, reason = await self.rename_member("loras", roots, layout, row, sha, stems)
                        if reason:
                            fail(path, reason)
                            continue
                        renamed.append({"old_path": path, "new_path": new_path, "new_filename": posixpath.basename(new_path)})
                        items.append(self.fileops.log_item(path, new_path, "ok"))
        await self.fileops.log(settings, "rename", None, items)
        return {"count": len(renamed), "renamed": renamed, "skipped": skipped}

    async def rename_member(self, library: str, roots: list[Root], layout: Layout, row, sha: str, stems: set[str]) -> tuple[str | None, str | None]:
        """(new path, None) after renaming to the first free `<stem>-<4 to 8 hex of its hash>`, or (None, the reason it keeps its name)."""
        path = row["file_path"]
        for length in SUFFIX_LENGTHS:
            candidate = f"{row['stem']}-{sha[:length]}"
            if candidate.casefold() in stems:
                continue
            try:
                async with self.detail.lock(path):
                    result = await asyncio.to_thread(self.fileops._rename_sync, library, roots, layout, path, candidate, False)
            except DetailError as error:
                if error.code == "target_exists":
                    continue
                return None, skip_reason(error)
            stems.add(candidate.casefold())
            return result["new_file_path"], None
        return None, "no_free_name"

    async def move_misplaced(self) -> dict:
        """Move every model of the check "Models in the wrong folder" to the folder of its type, with its metadata and preview."""
        settings = await self.fileops.writable()
        await self.library.ensure()
        found = await asyncio.to_thread(self.find_misplaced, settings)
        moved, skipped, items = [], [], []
        for item in found:
            path = item["path"]
            try:
                new_path = await self.fileops.relocate(item["library"], path, item["kind"], settings)
            except (DetailError, OSError) as error:
                skipped.append({"path": path, "reason": skip_reason(error) if isinstance(error, DetailError) else str(error)})
                items.append(self.fileops.log_item(path, None, "failed", skipped[-1]["reason"]))
                continue
            moved.append({"old_path": path, "new_path": new_path})
            items.append(self.fileops.log_item(path, new_path, "ok"))
        await self.fileops.log(settings, "move", None, items)
        return {"count": len(moved), "moved": moved, "skipped": skipped}

    # ------------------------------------------------------------------ X4

    async def bundle(self, body: dict) -> tuple[str, bytes]:
        """(file name, zip bytes) of the support bundle, built in memory; nothing is written on the server."""
        for key, kind in BUNDLE_FIELDS:
            if key in body and not isinstance(body[key], kind):
                raise DetailError("invalid_parameter", f"{key} must be {'an object' if kind is dict else 'a list'}.", 400)
        settings = await self.library.settings.get()
        facts = await asyncio.to_thread(self.library_facts, settings)
        members = {
            "report.json": {"summary": body.get("summary", {}), "diagnostics": body.get("diagnostics", [])},
            "environment.json": environment(self.library.standalone, self.library.versions),
            "settings.json": sanitized_settings(settings),
            "library.json": facts,
            "log.txt": None,
            "client.json": {"client_context": cut(body.get("client_context", {})), "frontend_logs": cut(body.get("frontend_logs", [])[-CLIENT_LOGS:])},
        }
        clean = sanitizer([*(settings[key] for key in SECRET_KEYS), settings["proxy_username"]], [settings["proxy_host"], *settings["allowed_hosts"]],
                          self.private_folders(settings))
        log = self.ring.text()

        def build() -> bytes:
            texts = {name: "" if value is None else clean(json.dumps(value, indent=2, ensure_ascii=False)) for name, value in members.items()}
            return pack(texts, [clean(line) for line in log])
        data = await asyncio.to_thread(build)
        return f"moobox-lm-doctor-{self.now().strftime('%Y%m%d-%H%M%S')}.zip", data

    def private_folders(self, settings: dict) -> list[tuple[str, str]]:
        """The folders a text never shows: the named folders and the home folder (`~`); for the support bundle and the LLM requests."""
        return [*self.named_folders(settings), (self.home_dir, "~")]

    def named_folders(self, settings: dict) -> list[tuple[str, str]]:
        """Each library root, the recipes root, the example images folder, the characters folder, the central metadata folder, the data folder and
        its temporary folder as `<root N>`, numbered in that order."""
        found = [root.path for group in self.library.roots(settings).values() for root in group]
        found += [self.recipes.root_of(settings) or "", settings["example_images_path"].strip(), settings["characters_path"].strip(), central_folder(settings, self.library.home)[0],
                  self.library.home, self.detail.tmp_dir]
        unique: dict[str, str] = {}
        for path in found:
            if path:
                unique.setdefault(path_key(path), path)
        return [(path, f"<root {index}>") for index, path in enumerate(unique.values(), 1)]

    def library_facts(self, settings: dict) -> dict:
        """Counts only: no path and no file name."""
        roots = self.library.roots(settings)

        def work(connection):
            counts = {row["library"]: (row["total"], row["unhashed"]) for row in
                      connection.execute("SELECT library, COUNT(*) AS total, SUM(sha256 = '') AS unhashed FROM models GROUP BY library")}
            scanned = {row["library"]: row["scanned_at"] for row in connection.execute("SELECT library, scanned_at FROM library_state")}
            recipes = connection.execute("SELECT COUNT(*) FROM recipes").fetchone()[0]
            return counts, scanned, recipes, connection.execute("PRAGMA user_version").fetchone()[0]
        counts, scanned, recipes, version = self.read(work)
        libraries = {name: {"roots": len(roots[name]), "rows": counts.get(name, (0, 0))[0], "rows_without_hash": counts.get(name, (0, 0))[1] or 0,
                            "scanned_at": scanned.get(name)} for name in LIBRARIES}
        return {"libraries": libraries, "recipes": {"rows": recipes, "scanned": self.recipes.scanned}, "schema_version": version,
                "database_bytes": os.path.getsize(self.library.database.path), "downloads": self.downloads.store.stats()}
