"""Backups of the manager's own data: the snapshot file, the stored automatic snapshots with their retention, and the restore with
its validation. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import calendar
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from . import backupfiles
from .backupfiles import Member, Restored, refuse
from .characters import CharacterService
from .db import SCHEMA_VERSION
from .library import LIBRARIES
from .packstore import bump
from .recipes import RecipeService, is_absolute
from .settings import SettingsError, SettingsStore, defaults, validate_patch
from .sidecar import DetailError, atomic_write
from .studio import StudioService
from .ui_files import THEME_FILE
from .version import VERSION

log = logging.getLogger(__name__)

APP = "moobox-lm"
# 2 added the recipe and character files, 3 the designs and styles of the Studio.
MANIFEST_VERSION = 3
STATE_TABLES = ("hashes", "usage", "usage_days", "usage_runs", "dl_history", "dl_versions", "ignored_models", "ignored_versions", "update_flags",
                "oplog", "recipe_opened", "wc_activation", "lora_stacks", "kv", "tag_notes")
# The sidecar files stay where the current mode put them, and a revoked MCP token stays revoked.
KEPT_SETTINGS = ("sidecar_storage_mode", "sidecar_storage_path", "mcp_token_hash")
# A folder of the machine that made the backup is taken over only when it is here too.
FOLDER_SETTINGS = ("recipes_path", "characters_path")
FILE_NAME = re.compile(r"^moobox-lm-backup-\d{8}-\d{6}-(auto|manual|pre-restore)\.zip$")
PREFIX = "moobox-lm-backup-"
STAMP = "%Y%m%d-%H%M%S"
SQLITE_HEADER = b"SQLite format 3\x00"
# Pictures go into a backup up to half of what a restore accepts, so the records and the database always fit in the other half.
MAX_BACKUP = 1 << 30
MAX_UPLOAD = 2 << 30
MAX_TOTAL = 2 << 30
MAX_MANIFEST = 32 << 20
SPOOL = 64 << 20
MAX_THEMES = 200
MAX_THEME_SIZE = 1 << 20
START_DELAY = 600
DAY = 86400
RETRY = 3600
BLOCK = 1 << 20
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def stamp_of(name: str) -> float:
    """The UTC time in a snapshot file name."""
    return calendar.timegm(time.strptime(name[len(PREFIX):len(PREFIX) + 15], STAMP))


def file_digest(path: str) -> tuple[int, str]:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as file:
        while block := file.read(BLOCK):
            size += len(block)
            digest.update(block)
    return size, digest.hexdigest()


def copy_state(database: str, target: str) -> None:
    """4.1: an online backup of manager.db with every table that is not a state table dropped; one consistent point in time."""
    source, copy = sqlite3.connect(database, timeout=10), sqlite3.connect(target)
    try:
        source.backup(copy)
        copy.execute("PRAGMA journal_mode = DELETE")
        for (table,) in copy.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'").fetchall():
            if table not in STATE_TABLES:
                copy.execute(f'DROP TABLE "{table}"')
        copy.commit()
        copy.execute("VACUUM")
    finally:
        copy.close()
        source.close()


# ---------------------------------------------------------------------------- validation

@dataclass
class Backup:
    """A validated upload: its manifest and the members extracted to a staging folder, by kind."""
    manifest: dict
    settings: dict | None = None
    state: str | None = None
    themes: list[tuple[str, str]] = field(default_factory=list)
    recipes: list[Member] = field(default_factory=list)
    characters: list[Member] = field(default_factory=list)
    designs: list[Member] = field(default_factory=list)
    styles: list[Member] = field(default_factory=list)

    @property
    def files(self) -> int:
        """The number of recipe, character and Studio files."""
        return len(self.recipes) + len(self.characters) + len(self.designs) + len(self.styles)


def check_manifest(manifest: Any) -> list[dict]:
    if not isinstance(manifest, dict):
        raise refuse("manifest.json is not a JSON object.")
    if manifest.get("app") != APP:
        raise refuse("The archive is not a MooBox LM backup.")
    version, schema, files = manifest.get("manifest_version"), manifest.get("schema_version"), manifest.get("files")
    if not is_int(version) or not is_int(schema) or not isinstance(files, list):
        raise refuse("The manifest lacks manifest_version, schema_version or files.")
    if version > MANIFEST_VERSION or schema > SCHEMA_VERSION:
        raise refuse("The backup was made by a newer version of MooBox LM.", "backup_too_new")
    if version < 1:
        raise refuse(f"manifest_version {version} is not supported.")
    counts = {"settings": 0, "state": 0, "theme": 0, **({"recipe": 0, "character": 0} if version > 1 else {}), **({"design": 0, "style": 0} if version > 2 else {})}
    for entry in files:
        if not (isinstance(entry, dict) and isinstance(entry.get("path"), str) and isinstance(entry.get("kind"), str) and is_int(entry.get("size"))
                and entry["size"] >= 0 and isinstance(entry.get("sha256"), str) and SHA256.match(entry["sha256"])):
            raise refuse("A files entry of the manifest lacks path, kind, size or sha256.")
        path, kind = entry["path"], entry["kind"]
        valid = {"settings": path == "settings.json", "state": path == "state.db", "theme": path.startswith("themes/") and bool(THEME_FILE.fullmatch(path[7:]))}
        if kind not in counts:
            raise refuse(f"{path} has the unknown kind {kind}.")
        if not valid.get(kind, True):
            raise refuse(f"{path} is not a valid name for a {kind} member.")
        counts[kind] += 1
    if counts["settings"] > 1 or counts["state"] > 1 or counts["theme"] > MAX_THEMES:
        raise refuse(f"The manifest lists more than one settings or state member, or more than {MAX_THEMES} themes.")
    if len({entry["path"] for entry in files}) != len(files):
        raise refuse("The manifest lists a member twice.")
    backupfiles.check_members(files)
    return files


def extract(archive: zipfile.ZipFile, info: zipfile.ZipInfo, entry: dict, target: str) -> None:
    """Copy one member in blocks, stopped as soon as it exceeds its announced size; its size and digest must match the manifest."""
    try:
        size, digest = backupfiles.unpack(archive, info, target, entry["size"])
    except backupfiles.BROKEN as error:
        raise refuse(f"{entry['path']} cannot be read: {error}.") from None
    if size > entry["size"]:
        raise refuse(f"{entry['path']} is larger than the manifest says.")
    if size != entry["size"] or digest != entry["sha256"]:
        raise refuse(f"{entry['path']} does not match its size or checksum in the manifest.")


def check_state(path: str) -> None:
    with open(path, "rb") as file:
        if file.read(len(SQLITE_HEADER)) != SQLITE_HEADER:
            raise refuse("state.db is not a SQLite database.")
    try:
        connection = sqlite3.connect(Path(path).as_uri() + "?mode=ro", uri=True)
        try:
            result = connection.execute("PRAGMA quick_check").fetchone()[0]
            tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'")}
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise refuse(f"state.db cannot be read: {error}.") from None
    if result != "ok":
        raise refuse("state.db is damaged.")
    extra = sorted(tables - set(STATE_TABLES))
    if extra:
        raise refuse(f"state.db holds tables that are not part of a backup: {', '.join(extra)}.")


def read_backup(path: str, staging: str) -> Backup:
    """5.2: everything is checked before anything is changed. A member name is never used as a path; the target comes from the kind."""
    try:
        archive = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, ValueError, EOFError):
        raise refuse("The file is not a zip archive.") from None
    with archive:
        infos = archive.infolist()
        names = [info.filename for info in infos]
        if any(info.flag_bits & 0x1 for info in infos):
            raise refuse("The archive is encrypted.")
        if len(set(names)) != len(names) or any(name.endswith("/") for name in names):
            raise refuse("The archive holds a member twice or a folder entry.")
        members = {info.filename: info for info in infos}
        if "manifest.json" not in members:
            raise refuse("The archive has no manifest.json.")
        if members["manifest.json"].file_size > MAX_MANIFEST:
            raise refuse("manifest.json is too large.")
        try:
            manifest = json.loads(archive.read("manifest.json"))
        except (ValueError, zipfile.BadZipFile, zlib.error, NotImplementedError):
            raise refuse("manifest.json is not valid JSON.") from None
        files = check_manifest(manifest)
        if set(names) != {"manifest.json", *(entry["path"] for entry in files)}:
            raise refuse("The archive members differ from the files the manifest lists.")
        if sum(entry["size"] for entry in files) > MAX_TOTAL:
            raise refuse("The backup announces more than 2 GiB.", "too_large", 413)
        os.makedirs(staging)
        backup = Backup(manifest)
        settings = None
        for index, entry in enumerate(files):
            target = f"{staging}/{index}"
            extract(archive, members[entry["path"]], entry, target)
            if entry["kind"] == "settings":
                settings = target
            elif entry["kind"] == "state":
                backup.state = target
            elif entry["kind"] == "theme":
                backup.themes.append((entry["path"][7:], target))
            else:
                member = Member(entry["path"], entry["kind"], target, entry["size"])
                if member.is_record and (member.size > backupfiles.MAX_RECORD or not backupfiles.valid_record(member, Path(target).read_bytes())):
                    raise refuse(f"{member.path} is not a valid {member.kind} file.")
                getattr(backup, f"{member.kind}s").append(member)
    if settings:
        try:
            backup.settings = json.loads(Path(settings).read_bytes())
        except ValueError:
            raise refuse("settings.json is not valid JSON.") from None
        if not isinstance(backup.settings, dict):
            raise refuse("settings.json is not a JSON object.")
    if backup.state:
        check_state(backup.state)
    return backup


def merged_settings(backup: dict, current: dict) -> dict:
    """5.3 step 3: the backup's valid keys; an invalid one keeps its current value, an unknown one is dropped; KEPT_SETTINGS stay.
    The folders of the recipes and characters stay too unless the backup names one that exists here."""
    values: dict = {}
    for key, value in backup.items():
        if key in KEPT_SETTINGS or key in FOLDER_SETTINGS and not (isinstance(value, str) and is_absolute(value.strip()) and os.path.isdir(value.strip())):
            continue
        try:
            values.update(validate_patch({key: value}))
        except SettingsError:
            if key in current:
                values[key] = current[key]
    values.update({key: current[key] for key in KEPT_SETTINGS if key in current})
    values.update({key: current[key] for key in FOLDER_SETTINGS if key in current and key not in values})
    return values


def work_in_progress(library, recipes, downloads, sync, examples, fileops, batches, sidecars) -> str | None:
    """What keeps a restore from starting, or None."""
    checks = (
        (library._scanning(), "A library scan is running."),
        (recipes.scan_task is not None and not recipes.scan_task.done(), "A recipe scan is running."),
        (bool(downloads.live), "A download is running."),
        (any(run.active for run in sync.runs.values()), "A metadata fetch is running."),
        (examples.job is not None and examples.job.active, "Example images are being downloaded."),
        (any(state["status"] in ("started", "processing") for state in fileops.organize_state.values()), "An auto-organize run is active."),
        (batches.running_batch(), "A recipe batch import is running."),
        (sidecars.running, "A metadata storage migration is running."),
    )
    return next((text for busy, text in checks if busy), None)


class BackupService:
    def __init__(self, folder: str, settings: SettingsStore, fileops, detail, themes_dir: str, recipes: RecipeService, characters: CharacterService, studio: StudioService):
        self.backup_dir = f"{folder}/backups".replace("\\", "/")
        self.settings = settings
        self.fileops = fileops
        self.detail = detail
        self.themes_dir = themes_dir
        self.recipes = recipes
        self.characters = characters
        self.studio = studio
        self.database = fileops.library.database.path
        self.active: Callable[[], str | None] = lambda: None
        self.after_restore: Callable[[], None] = lambda: None
        self.clock: Callable[[], float] = time.time
        self.sleep = asyncio.sleep
        self.running = False
        self.failing = False
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ snapshots

    def snapshots(self) -> list[dict]:
        """4.3: the snapshot files of the backup folder, newest first; other files are ignored and no zip is opened."""
        try:
            names = os.listdir(self.backup_dir)
        except OSError:
            return []
        found = []
        for name in names:
            match = FILE_NAME.match(name)
            path = f"{self.backup_dir}/{name}"
            if match and os.path.isfile(path):
                stat = os.stat(path)
                found.append({"name": name, "path": path, "size": stat.st_size, "mtime": stat.st_mtime, "is_auto": match.group(1) == "auto"})
        return sorted(found, key=lambda item: item["mtime"], reverse=True)

    async def status(self) -> dict:
        settings = await self.settings.get()
        snapshots = await asyncio.to_thread(self.snapshots)
        latest = next((item for item in snapshots if item["is_auto"]), None)
        contents = await asyncio.to_thread(self.contents, settings)
        return {"status": {"backupDir": self.backup_dir, "enabled": settings["backup_auto_enabled"], "retentionCount": settings["backup_retention_count"],
                           "snapshotCount": len(snapshots), "latestAutoSnapshot": latest}, "snapshots": snapshots, "contents": contents}

    def files(self, settings: dict) -> tuple[list[Member], list[Member], int]:
        """The records and the pictures of the recipes, the characters and the Studio, and the number of files that cannot go in."""
        records, media, unusable = backupfiles.collect(self.recipes.root_of(settings), self.characters.root_of(settings), self.recipes.walk)
        studio = backupfiles.collect_studio(self.studio.folder, self.studio.styles)
        return records + studio[0], media + studio[1], unusable

    def contents(self, settings: dict) -> dict:
        """What the recipe, character and Studio files add to a backup, and whether their pictures go over the limit."""
        records, media, _ = self.files(settings)
        size = sum(member.size for member in [*records, *media])
        return {**{f"{kind}s": sum(member.kind == kind for member in records) for kind in ("recipe", "character", "design", "style")},
                "bytes": size, "limit": MAX_BACKUP, "over": size > MAX_BACKUP}

    @contextlib.contextmanager
    def claim(self):
        """One export, restore or automatic snapshot at a time."""
        if self.running:
            raise DetailError("busy", "Another backup or restore is running.", 409)
        self.running = True
        try:
            yield
        finally:
            self.running = False

    def write_snapshot(self, directory: str, kind: str) -> str:
        """Store a snapshot of the current state in `directory` and answer its path; it is written as a dot file and renamed when complete."""
        try:
            os.makedirs(directory, exist_ok=True)
            stamp = int(self.clock())
            while any(os.path.exists(f"{directory}/{prefix}{self.name(stamp, kind)}{suffix}") for prefix, suffix in (("", ""), (".", ".tmp"))):
                stamp += 1
            name = self.name(stamp, kind)
            path, temp = f"{directory}/{name}", f"{directory}/.{name}.tmp"
            state = self.detail.temp_path("state") if os.path.isfile(self.database) else None
            try:
                members = self.members(state)
                files = [{"path": arcname, "kind": member_kind, "size": size, "sha256": digest} for arcname, member_kind, _, size, digest in members]
                manifest = {"manifest_version": MANIFEST_VERSION, "app": APP, "app_version": VERSION, "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(stamp)),
                            "snapshot_type": kind, "schema_version": SCHEMA_VERSION, "files": files}
                with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as handle:
                    with zipfile.ZipFile(handle, "w", zipfile.ZIP_DEFLATED) as archive:
                        for arcname, _, source, _, _ in members:
                            if isinstance(source, bytes):
                                archive.writestr(arcname, source)
                            else:
                                archive.write(source, arcname)
                        manifest["omitted"] = self.add_files(archive, files)
                        # Last, because the sizes and hashes of the files are known once they are in.
                        archive.writestr("manifest.json", json.dumps(manifest))
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temp, path)
            finally:
                for leftover in (state, temp):
                    if leftover and os.path.exists(leftover):
                        os.remove(leftover)
        except (OSError, sqlite3.Error) as error:
            raise DetailError("storage_error", f"The backup could not be written: {error}", 500) from None
        return path

    def add_files(self, archive: zipfile.ZipFile, files: list[dict]) -> int:
        """Put the recipes, the characters and the designs and styles of the Studio in the archive and in `files`; answers the number of files left out. Each file is read once, so its entry describes
        what went in although it may change meanwhile. A file that cannot be read or has no place under the limit is left out, and a picture without its record too."""
        records, media, omitted = self.files(self.settings.current())
        os.makedirs(self.detail.tmp_dir, exist_ok=True)
        used, listed, kept = sum(entry["size"] for entry in files), 0, set()
        for member in [*records, *media]:
            owner = (member.kind, member.path.rpartition("/")[0], self.owner(member))
            with tempfile.SpooledTemporaryFile(SPOOL, dir=self.detail.tmp_dir) as spool:
                fits = member.is_record or owner in kept and listed < MAX_MANIFEST // 2
                room = min(MAX_TOTAL - used, backupfiles.MAX_RECORD) if member.is_record else MAX_BACKUP - used
                entry = self.read_file(member, spool, room) if fits else None
                if entry is None:
                    omitted += 1
                    continue
                info = zipfile.ZipInfo(member.path, time.localtime(self.clock())[:6])
                info.compress_type = zipfile.ZIP_DEFLATED if member.is_record else zipfile.ZIP_STORED
                info.external_attr = 0o600 << 16
                info.file_size = entry["size"]
                with archive.open(info, "w") as target:
                    shutil.copyfileobj(spool, target, BLOCK)
            files.append(entry)
            kept.add(owner)
            used += entry["size"]
            listed += len(json.dumps(entry)) + 2
        if omitted:
            log.warning("MooBox LM left %d recipe, character and Studio files out of the backup: they could not be read, have a name that cannot be restored, or the backup "
                        "would be larger than %d MiB.", omitted, MAX_BACKUP >> 20)
        return omitted

    @staticmethod
    def owner(member: Member) -> str:
        name = member.path.rpartition("/")[2]
        if member.kind == "design":
            return member.path.split("/")[1]
        return name[:32] if member.kind in ("character", "style") else backupfiles.recipe_id(name).casefold()

    @staticmethod
    def read_file(member: Member, spool, room: int) -> dict | None:
        """Copy a file to `spool` and answer its manifest entry; None when it cannot be read, does not fit in `room` or is one a restore would refuse.
        The record of a design goes in without its unused drafts."""
        digest, size = hashlib.sha256(), 0
        if member.size > room:
            return None
        try:
            with open(member.source, "rb") as source:
                while block := source.read(BLOCK):
                    size += len(block)
                    if size > room:
                        return None
                    digest.update(block)
                    spool.write(block)
        except OSError:
            return None
        spool.seek(0)
        if member.kind == "design" and member.is_record:
            content = backupfiles.packed(spool.read(), member.path.split("/")[1])
            if content is None:
                return None
            digest, size = hashlib.sha256(content), len(content)
            spool.seek(0)
            spool.truncate()
            spool.write(content)
            spool.seek(0)
        if member.is_record and not backupfiles.valid_record(member, spool.read()) or not backupfiles.own_image(member.path, digest.hexdigest()):
            return None
        spool.seek(0)
        return {"path": member.path, "kind": member.kind, "size": size, "sha256": digest.hexdigest()}

    @staticmethod
    def name(stamp: int, kind: str) -> str:
        return f"{PREFIX}{time.strftime(STAMP, time.gmtime(stamp))}-{kind}.zip"

    def members(self, state: str | None) -> list[tuple[str, str, bytes | str, int, str]]:
        """(name in the zip, kind, bytes or file, size, sha256) of what 4.1 puts into a backup."""
        members = []
        if os.path.isfile(self.settings.path):
            data = Path(self.settings.path).read_bytes()
            members.append(("settings.json", "settings", data, len(data), hashlib.sha256(data).hexdigest()))
        if state:
            copy_state(self.database, state)
            members.append(("state.db", "state", state, *file_digest(state)))
        if not members:
            raise DetailError("nothing_to_back_up", "No backupable files were found", 500)
        names = sorted(os.listdir(self.themes_dir)) if os.path.isdir(self.themes_dir) else []
        themes = [name for name in names if THEME_FILE.fullmatch(name) and os.path.isfile(f"{self.themes_dir}/{name}") and os.path.getsize(f"{self.themes_dir}/{name}") <= MAX_THEME_SIZE]
        for name in themes[:MAX_THEMES]:
            data = Path(f"{self.themes_dir}/{name}").read_bytes()
            members.append((f"themes/{name}", "theme", data, len(data), hashlib.sha256(data).hexdigest()))
        return members

    async def export(self) -> str:
        """B2: a manual snapshot in the temp folder; the caller sends it and removes it."""
        with self.claim():
            return await asyncio.to_thread(self.write_snapshot, self.detail.tmp_dir, "manual")

    async def open_location(self, request) -> dict:
        await asyncio.to_thread(os.makedirs, self.backup_dir, exist_ok=True)
        return await asyncio.to_thread(self.detail.locations.show, self.backup_dir, self.detail.peer_of(request), request.headers)

    # ------------------------------------------------------------------ automatic snapshots

    def start(self) -> None:
        self._task = asyncio.create_task(self.run_auto())

    async def close(self) -> None:
        if self._task:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)

    async def run_auto(self) -> None:
        delay: float = START_DELAY
        while True:
            await self.sleep(delay)
            delay = await self.auto_step()

    def auto_stamps(self) -> list[tuple[float, str]]:
        found = []
        for item in self.snapshots():
            if item["is_auto"]:
                try:
                    found.append((stamp_of(item["name"]), item["path"]))
                except ValueError:
                    continue  # FILE_NAME takes any digits; a name that is no date is not one of ours.
        return sorted(found)

    async def auto_step(self) -> float:
        """Make an automatic snapshot when one is due; answers the seconds until the next check."""
        settings = await self.settings.get()
        if not settings["backup_auto_enabled"]:
            return DAY
        stamps = await asyncio.to_thread(self.auto_stamps)
        if stamps and self.clock() - stamps[-1][0] < DAY:
            return stamps[-1][0] + DAY - self.clock()
        try:
            with self.claim():
                await asyncio.to_thread(self.write_snapshot, self.backup_dir, "auto")
                await asyncio.to_thread(self.prune, settings["backup_retention_count"])
        except (DetailError, OSError) as error:
            if not self.failing:
                log.warning("MooBox LM could not make its automatic backup, trying again in an hour: %s", error)
            self.failing = True
            return RETRY
        self.failing = False
        return DAY

    def prune(self, keep: int) -> None:
        """Delete the oldest automatic snapshots beyond `keep`; manual and pre-restore files are never deleted."""
        for _, path in self.auto_stamps()[:-keep]:
            os.remove(path)

    # ------------------------------------------------------------------ restore

    async def restore(self, upload: str) -> dict:
        """B3 with the received file; the caller holds the claim and removes the upload."""
        staging = self.detail.temp_path("restore")
        try:
            backup = await asyncio.to_thread(read_backup, upload, staging)
            reason = self.active()
            if reason:
                raise DetailError("busy", reason, 409)
            async with self.fileops.lane(*LIBRARIES), self.edits(backup):
                reason = self.active()
                if reason:
                    raise DetailError("busy", reason, 409)
                # Also after a failure halfway the recipes are indexed again with the next recipe request.
                self.recipes.scanned = False
                answer = await self.apply(backup)
        finally:
            await asyncio.to_thread(shutil.rmtree, staging, True)
        # After the lane is free again, which the scan takes itself. The restore is done, so a scan that fails is no failure of it.
        try:
            await self.recipes.scan()
        except (DetailError, sqlite3.Error) as error:
            log.warning("MooBox LM could not index the recipes after the restore: %s", error)
        return answer

    @contextlib.asynccontextmanager
    async def edits(self, backup: Backup):
        """The locks that the edits of recipes, characters and the Studio take: the recipe lane, the lock of every recipe in the backup, the lock of the characters
        and the lock of the Studio."""
        ids = sorted({backupfiles.recipe_id(member.path.rpartition("/")[2]) for member in backup.recipes if member.is_record})
        await self.recipes.acquire()
        held = []
        try:
            for recipe_id in ids:
                lock = self.recipes.lock(recipe_id)
                await lock.acquire()
                held.append(lock)
            async with self.characters.lock, self.studio.lock:
                yield
        finally:
            for lock in held:
                lock.release()
            self.recipes.lane.release()

    async def apply(self, backup: Backup) -> dict:
        current = await self.settings.stored()
        safety = await asyncio.to_thread(self.write_snapshot, self.backup_dir, "pre-restore")
        applied = 0
        undo = f"The state before the restore is in {os.path.basename(safety)}."
        merged = merged_settings(backup.settings, current) if backup.settings is not None else None
        target = {**defaults(), **(current if merged is None else merged)}
        files = Restored()
        try:
            # The themes, recipes, characters, designs and styles only add or replace files, so they go first: a failure after them leaves the settings and the database as they were.
            for name, path in backup.themes:
                await asyncio.to_thread(self.write_theme, name, path)
                applied += 1
            await asyncio.to_thread(backupfiles.restore_recipes, backup.recipes, self.recipes.root_of(target), self.recipes.walk, files)
            await asyncio.to_thread(backupfiles.restore_characters, backup.characters, self.characters.root_of(target), files)
            await asyncio.to_thread(backupfiles.restore_designs, backup.designs, self.studio.folder, files)
            await asyncio.to_thread(backupfiles.restore_styles, backup.styles, self.studio.styles, files)
            applied += files.files
            if merged is not None:
                await self.settings.replace(merged)
                applied += 1
            if backup.state:
                try:
                    await asyncio.to_thread(self.apply_state, backup.state)
                except (sqlite3.Error, OSError) as error:
                    if backup.settings is not None:
                        await self.settings.replace(current)
                    raise DetailError("storage_error", f"The backup could not be written to the database: {error}. {self.written(backup, files)}{undo}", 500) from None
                applied += 1
        except OSError as error:
            raise DetailError("storage_error", f"The backup could not be restored: {error}. {self.written(backup, files)}{undo}", 500) from None
        self.after_restore()
        totals = {"total": applied + files.skipped, "ok": applied, "failed": 0, "skipped": files.skipped, "settings": backup.settings is not None, "state": backup.state is not None,
                  "themes": len(backup.themes), "recipes": files.recipes, "characters": files.characters, "designs": files.designs, "styles": files.styles, "safety_snapshot": os.path.basename(safety)}
        await self.fileops.log(await self.settings.get(), "restore_backup", None, [], None, totals)
        return {"restored_files": applied, "snapshot_type": backup.manifest.get("snapshot_type"), "safety_snapshot": os.path.basename(safety), "restart_required": False,
                "recipes": files.recipes, "characters": files.characters, "designs": files.designs, "styles": files.styles, "skipped_files": files.skipped}

    @staticmethod
    def written(backup: Backup, files: Restored) -> str:
        """What a restore that failed had put in place already; the settings and the database are as they were."""
        if not files.files:
            return ""
        return f"{files.files} files of the {backup.files} recipe, character and Studio files were already restored; the settings and the database were not changed. "

    def apply_state(self, path: str) -> None:
        """Step 4 in one transaction: each state table of the backup replaces the live rows, over the columns both have; kv keys are merged."""
        connection = sqlite3.connect(self.database, timeout=10, isolation_level=None)
        try:
            connection.execute("PRAGMA busy_timeout = 10000")
            connection.execute("ATTACH DATABASE ? AS backup", (path,))
            present = {row[0] for row in connection.execute("SELECT name FROM backup.sqlite_master WHERE type = 'table'")}
            connection.execute("BEGIN IMMEDIATE")
            try:
                for table in STATE_TABLES:
                    if table not in present:
                        continue
                    theirs = {row[1] for row in connection.execute(f"PRAGMA backup.table_info({table})")}
                    columns = ", ".join(f'"{row[1]}"' for row in connection.execute(f"PRAGMA main.table_info({table})") if row[1] in theirs)
                    if table == "kv":
                        # The wildcard revision only grows: it is raised below instead of taken from the backup.
                        connection.execute("INSERT INTO main.kv (key, value) SELECT key, value FROM backup.kv WHERE key != 'wildcards_revision' "
                                           "ON CONFLICT(key) DO UPDATE SET value = excluded.value")
                    else:
                        connection.execute(f"DELETE FROM main.{table}")
                        connection.execute(f"INSERT INTO main.{table} ({columns}) SELECT {columns} FROM backup.{table}")
                # The leftover files of a history row belong to the machine that made the backup; a restored row never names a file to resume or delete.
                connection.execute("UPDATE main.dl_history SET part_path = NULL, control_path = NULL, etag = NULL")
                bump(connection)
                connection.execute("COMMIT")
            except BaseException:
                connection.execute("ROLLBACK")
                raise
        finally:
            connection.close()

    def write_theme(self, name: str, path: str) -> None:
        os.makedirs(self.themes_dir, exist_ok=True)
        atomic_write(os.path.join(self.themes_dir, name), Path(path).read_bytes())
