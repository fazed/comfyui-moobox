"""Centralized sidecar storage: the derived settings, the migration between the layouts with its dry run and progress, and showing the
central folder. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import dataclasses
import os
import re
from collections.abc import Callable

from .fsops import fold, is_cross_device, listing, move_file, owned_in, remove_empty, rename_noreplace
from .library import FILE_TYPES, LIBRARIES, enabled_libraries
from .settings import SettingsError, validate_patch
from .sidecar import (KEY_PATTERN, MARKER, PACK_DIR, DetailError, Layout, atomic_write, central_folder, check_central, dumps, inside, is_companion_name,
                      is_sidecar_name, mirror_key, mirror_of, mirror_root, owned_names, prepare, read_marker, read_strict, register)

NEEDS = {"to_centralized": "centralized", "to_alongside": "alongside", "relocate_root": "centralized"}
MAX_ERRORS = 200
UNRESOLVED = "cannot resolve the centralized sidecar root"
ENTRY = re.compile(rf"^({'|'.join(LIBRARIES)})/{KEY_PATTERN}$")


def idle_progress() -> dict:
    return {"status": "completed", "total": 0, "processed": 0, "moved": 0, "skipped": 0, "conflicts": 0, "errors": 0, "current": ""}


def invalid(message: str) -> DetailError:
    return DetailError("invalid_parameter", message, 400)


def merge_sidecars(base: dict, other: dict) -> dict:
    """The newer sidecar with every top-level key it lacks taken from the other, and inside `civitai` every key its `civitai` lacks."""
    merged = {**other, **base}
    if isinstance(base.get("civitai"), dict) and isinstance(other.get("civitai"), dict):
        merged["civitai"] = {**other["civitai"], **base["civitai"]}
    return merged


def readable(path: str) -> dict | None:
    try:
        return read_strict(path)
    except DetailError:
        return None


def reason_of(problem: Exception) -> str:
    text = problem.strerror if isinstance(problem, OSError) and problem.strerror else str(problem)
    return text.rstrip(".") + "."


@dataclasses.dataclass
class Tally:
    models_total: int = 0
    models_moved: int = 0
    moved: int = 0
    skipped: int = 0
    conflicts: int = 0
    errors: list[dict] = dataclasses.field(default_factory=list)
    error_count: int = 0

    def fail(self, model: str, error: str) -> None:
        self.error_count += 1
        if len(self.errors) < MAX_ERRORS:
            self.errors.append({"model": model, "error": error})


class SidecarService:
    def __init__(self, library, detail, fileops):
        self.library = library
        self.detail = detail
        self.fileops = fileops
        self.running = False
        self.progress = idle_progress()
        # Called in the worker after each model or file of a real run; tests hold a run with it.
        self.step_hook: Callable[[int], None] | None = None
        self._task: asyncio.Task | None = None

    # ------------------------------------------------------------------ settings

    def derived(self, settings: dict) -> dict:
        """The read-only keys GET settings adds."""
        root, default = central_folder(settings, self.library.home)
        return {"sidecar_storage_root": root, "sidecar_storage_root_is_default": default, "sidecar_storage_root_in_repo": inside(root, PACK_DIR)}

    async def check_settings(self, patch) -> None:
        """Check a settings patch that touches the two keys before it is saved; a centralized mode gets its folder and marker."""
        cleaned = validate_patch(patch)
        if "sidecar_storage_mode" not in cleaned and "sidecar_storage_path" not in cleaned:
            return
        settings = {**await self.library.settings.get(), **cleaned}
        if settings["sidecar_storage_path"]:
            try:
                self.library.check_central(settings, settings["sidecar_storage_path"])
            except ValueError as reason:
                raise SettingsError(f"sidecar_storage_path is not usable: {reason}.") from None
        try:
            await asyncio.to_thread(self.library.ensure_central, settings)
        except OSError as error:
            raise SettingsError(f"The central metadata folder cannot be created: {reason_of(error)}") from None

    def central(self, settings: dict) -> str:
        """The resolved central folder, checked again as when it was saved."""
        if settings["sidecar_storage_path"]:
            try:
                return self.library.check_central(settings, settings["sidecar_storage_path"])
            except ValueError as reason:
                raise DetailError("no_central_folder", f"{UNRESOLVED}: {reason}", 400) from None
        return central_folder(settings, self.library.home)[0]

    # ------------------------------------------------------------------ M2, M3

    def status(self) -> dict:
        return {"running": self.running, "progress": dict(self.progress)}

    async def open_location(self, request) -> dict:
        central = self.central(await self.library.settings.get())
        if not await asyncio.to_thread(os.path.isdir, central):
            raise DetailError("no_central_folder", f"{UNRESOLVED}: the folder does not exist yet", 400)
        return await asyncio.to_thread(self.detail.locations.show, central, self.detail.peer_of(request), request.headers)

    # ------------------------------------------------------------------ M1

    async def migrate(self, body: dict) -> dict:
        direction = body.get("direction")
        if direction not in NEEDS:
            raise invalid("direction must be to_centralized, to_alongside or relocate_root.")
        for name in ("force", "dry_run"):
            if name in body and not isinstance(body[name], bool):
                raise invalid(f"{name} must be true or false.")
        dry = body.get("dry_run", False)
        settings = await self.library.settings.get()
        if settings["sidecar_storage_mode"] != NEEDS[direction]:
            raise DetailError("mode_mismatch", f"Save the sidecar storage mode {NEEDS[direction]} before this migration.", 400)
        central = self.central(settings)
        old_root = await asyncio.to_thread(self.old_root, body, settings, central) if direction == "relocate_root" else None
        if dry:
            tally = await asyncio.to_thread(self.run_sync, direction, settings, central, old_root, True, None)
            return self.result(tally, direction, True, central)
        if self.running:
            raise DetailError("busy", "A sidecar migration is already running.", 409)
        self.running = True
        # A client that goes away does not stop the run.
        self._task = asyncio.create_task(self.run(direction, settings, central, old_root))
        return await asyncio.shield(self._task)

    def old_root(self, body: dict, settings: dict, central: str) -> str:
        value = body.get("old_root")
        if not isinstance(value, str) or not value.strip():
            raise DetailError("old_root_required", "old_root is required", 400)
        try:
            path = check_central(value.strip(), [], self.library.home)
        except ValueError as reason:
            raise invalid(f"old_root is not usable: {reason}.") from None
        if not os.path.isdir(path) or read_marker(path) is None:
            raise invalid("old_root is not a central metadata folder of MooBox LM.")
        if inside(path, central) or inside(central, path):
            raise invalid("old_root overlaps the current central folder.")
        return path

    async def run(self, direction: str, settings: dict, central: str, old_root: str | None) -> dict:
        try:
            async with self.fileops.lane(*LIBRARIES):
                self.progress = {**idle_progress(), "status": "started"}
                try:
                    if direction != "to_alongside":
                        await asyncio.to_thread(register, central, {})
                        self.library.marked(central)
                except OSError as error:
                    raise DetailError("no_central_folder", f"{UNRESOLVED}: {reason_of(error)}", 400) from None
                try:
                    if direction == "relocate_root":
                        tally = await asyncio.to_thread(self.run_sync, direction, settings, central, old_root, False, self.progress)
                    else:
                        tally = await self.run_models(direction, settings, central)
                except BaseException:
                    self.progress["status"] = "error"
                    raise
                self.progress.update(status="completed", current="")
        finally:
            self.running = False
        if tally.moved or tally.error_count:
            totals = {"total": tally.models_total, "ok": tally.models_moved, "failed": tally.error_count, "skipped": tally.skipped,
                      "moved": tally.moved, "conflicts": tally.conflicts, "direction": direction}
            items = [self.fileops.log_item(entry["model"], None, "failed", entry["error"]) for entry in tally.errors]
            await self.fileops.log(settings, "sidecar_migration", None, items, None, totals)
        return self.result(tally, direction, False, central)

    @staticmethod
    def result(tally: Tally, direction: str, dry: bool, central: str) -> dict:
        return {"success": tally.error_count == 0, "dry_run": dry, "direction": direction, "models_total": tally.models_total, "models_moved": tally.models_moved,
                "moved": tally.moved, "skipped": tally.skipped, "conflicts": tally.conflicts, "errors": tally.errors, "error_count": tally.error_count,
                "sidecar_root": central}

    # ------------------------------------------------------------------ the runs

    def layouts(self, settings: dict, central: str) -> tuple[Layout, Layout]:
        """(the mirror layout over the current roots, the layout the files end in for this direction)."""
        mirror = dataclasses.replace(self.library.layout(settings), mode="centralized")
        return mirror, mirror if settings["sidecar_storage_mode"] == "centralized" else dataclasses.replace(mirror, mode="alongside")

    def rows(self, settings: dict) -> list:
        def work(connection):
            return [row for library in enabled_libraries(settings) for row in connection.execute(
                "SELECT * FROM models WHERE library = ? ORDER BY key_rel, path_lower", (library,)).fetchall()]
        return self.library._read(work)

    async def run_models(self, direction: str, settings: dict, central: str) -> Tally:
        """6.2 for every cached model, each under its per-model lock."""
        rows = await asyncio.to_thread(self.rows, settings)
        mirror, target = self.layouts(settings, central)
        roots = {(library, root.path): root for library, group in self.library.roots(settings).items() for root in group}
        tally = Tally()
        self.progress.update(status="processing", total=len(rows))
        for row in rows:
            self.progress["current"] = os.path.basename(row["file_path"])
            async with self.detail.lock(row["file_path"]):
                await asyncio.to_thread(self.one_model, row, roots.get((row["library"], row["root"])), direction, mirror, target, False, tally)
            self.progress.update(processed=self.progress["processed"] + 1, moved=tally.moved, skipped=tally.skipped, conflicts=tally.conflicts, errors=tally.error_count)
            if self.step_hook:
                await asyncio.to_thread(self.step_hook, self.progress["processed"])
        if direction == "to_alongside":
            await asyncio.to_thread(self.orphans, rows, mirror, tally)
        return tally

    def run_sync(self, direction: str, settings: dict, central: str, old_root: str | None, dry: bool, progress: dict | None) -> Tally:
        """The dry run of every direction, and the real relocation."""
        tally = Tally()
        if direction == "relocate_root":
            self.relocate(old_root, central, settings, dry, tally, progress)
            return tally
        rows = self.rows(settings)
        mirror, target = self.layouts(settings, central)
        roots = {(library, root.path): root for library, group in self.library.roots(settings).items() for root in group}
        for row in rows:
            self.one_model(row, roots.get((row["library"], row["root"])), direction, mirror, target, True, tally)
        if direction == "to_alongside":
            self.orphans(rows, mirror, tally)
        return tally

    def one_model(self, row, root, direction: str, mirror: Layout, target: Layout, dry: bool, tally: Tally) -> None:
        """Move the owned companions of one model between its directory and its mirror directory."""
        path = row["file_path"]
        tally.models_total += 1
        if root is None or not os.path.isfile(path):
            tally.skipped += 1
            return
        holds = root.holds if root.sub_type in FILE_TYPES else None
        directory = os.path.dirname(path)
        mirror_dir = mirror_of(directory, mirror)
        source, destination = (directory, mirror_dir) if direction == "to_centralized" else (mirror_dir, directory)
        names = owned_in(source, path, holds)
        if not names:
            return
        existing = {fold(name): name for name in listing(destination)}
        moved = False
        try:
            for name in names:
                found = existing.get(fold(name))
                if found is None and dry:
                    tally.moved += 1
                elif found is None:
                    if direction == "to_centralized":
                        prepare(path, mirror)
                    move_file(f"{source}/{name}", f"{destination}/{name}")
                    tally.moved += 1
                    moved = True
                else:
                    tally.conflicts += 1
                    if not dry:
                        self.resolve(f"{source}/{name}", f"{destination}/{found}")
                        tally.moved += 1
                        moved = True
        except (OSError, DetailError) as problem:
            tally.fail(os.path.basename(path), f"{name} could not be moved: {reason_of(problem)}")
        if moved:
            tally.models_moved += 1
            self.fileops.refresh_sidecar(path, None, target)
            self.detail._refresh(row, target)
            if direction == "to_alongside":
                remove_empty(mirror_dir, mirror_root(directory, mirror))

    @staticmethod
    def resolve(source: str, target: str) -> None:
        """A conflict: the later sidecar is the base and missing keys are merged; the later preview stays."""
        later = os.stat(source).st_mtime_ns > os.stat(target).st_mtime_ns
        if not is_sidecar_name(source):
            if later:
                os.remove(target)
                move_file(source, target)
            else:
                os.remove(source)
            return
        mine, theirs = readable(source), readable(target)
        if mine is None and theirs is None:
            raise DetailError("sidecar_unreadable", "Both metadata files are unreadable")
        if theirs is None:
            rename_noreplace(target, f"{target}.unreadable")
            move_file(source, target)
        elif mine is None:
            rename_noreplace(source, f"{source}.unreadable")
        else:
            atomic_write(target, dumps(merge_sidecars(mine, theirs) if later else merge_sidecars(theirs, mine)))
            os.remove(source)

    @staticmethod
    def orphans(rows, mirror: Layout, tally: Tally) -> None:
        """Companion files in the mirror tree that belong to no cache row are reported, not moved."""
        known: dict[str, set[str]] = {}
        for row in rows:
            directory = mirror_of(os.path.dirname(row["file_path"]), mirror)
            if directory:
                stem = os.path.splitext(os.path.basename(row["file_path"]))[0]
                known.setdefault(fold(directory), set()).update(name.casefold() for name in owned_names(stem))
        for library in LIBRARIES:
            base = f"{mirror.central}/{library}"
            for key in listing(base):
                for current, _, files in os.walk(f"{base}/{key}"):
                    current = current.replace("\\", "/")
                    for name in files:
                        if is_companion_name(name) and name.casefold() not in known.get(fold(current), ()):
                            tally.fail(f"{current[len(mirror.central) + 1:]}/{name}", "It belongs to no model in the library and was not moved.")

    def relocate(self, old_root: str, central: str, settings: dict, dry: bool, tally: Tally, progress: dict | None) -> None:
        """6.3: the `<library>/<root key>` folders the old marker lists, renamed whole when possible, else file by file."""
        entries = {key: value for key, value in read_marker(old_root)["roots"].items() if ENTRY.match(key)}
        plan = {key: [os.path.relpath(os.path.join(current, name), f"{old_root}/{key}").replace("\\", "/")
                      for current, _, files in os.walk(f"{old_root}/{key}") for name in files] for key in entries}
        tally.models_total = sum(len(files) for files in plan.values())
        if progress is not None:
            progress.update(status="processing", total=tally.models_total)
        for key, files in plan.items():
            source, target = f"{old_root}/{key}", f"{central}/{key}"
            if dry:
                for relative in files:
                    if os.path.lexists(f"{target}/{relative}"):
                        tally.conflicts += 1
                    else:
                        tally.moved += 1
                continue
            if files and not os.path.lexists(target):
                try:
                    os.makedirs(os.path.dirname(target), exist_ok=True)
                    os.rename(source, target)
                    tally.moved += len(files)
                    tally.models_moved += len(files)
                    self.step(progress, tally, len(files), key)
                    continue
                except OSError as problem:
                    if not is_cross_device(problem):
                        tally.fail(key, f"The folder could not be moved: {reason_of(problem)}")
                        continue
            for relative in files:
                destination = f"{target}/{relative}"
                try:
                    os.makedirs(os.path.dirname(destination), exist_ok=True)
                    if os.path.lexists(destination):
                        tally.conflicts += 1
                        self.resolve(f"{source}/{relative}", destination)
                    else:
                        move_file(f"{source}/{relative}", destination)
                    tally.moved += 1
                    tally.models_moved += 1
                except (OSError, DetailError) as problem:
                    tally.fail(f"{key}/{relative}", f"The file could not be moved: {reason_of(problem)}")
                self.step(progress, tally, 1, relative)
            for current, _, _ in os.walk(source, topdown=False):
                try:
                    os.rmdir(current)
                except OSError:
                    pass
        if dry:
            return
        register(central, entries)
        if not tally.error_count:
            os.remove(os.path.join(old_root, MARKER))
            for library in {key.split("/")[0] for key in entries}:
                remove_empty(f"{old_root}/{library}", old_root)
            remove_empty(old_root, os.path.dirname(old_root))
        layout = self.library.layout(settings)
        for row in self.rows(settings):
            if f"{row['library']}/{mirror_key(row['library'], row['root'], layout)}" in entries and os.path.isfile(row["file_path"]):
                self.fileops.refresh_sidecar(row["file_path"], None, layout)
                self.detail._refresh(row, layout)

    def step(self, progress: dict | None, tally: Tally, count: int, current: str) -> None:
        if progress is None:
            return
        progress.update(processed=progress["processed"] + count, moved=tally.moved, conflicts=tally.conflicts, errors=tally.error_count, current=current)
        if self.step_hook:
            self.step_hook(progress["processed"])
