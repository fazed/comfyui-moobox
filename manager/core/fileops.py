"""File operations: delete with undo, rename, move, exclude and folder operations."""
from __future__ import annotations

import asyncio
import contextlib
import json
import os
import sqlite3
import threading
import time
from collections.abc import Callable

from . import fsops, modelkind
from .batches import KINDS, UNDO_SECONDS, Batches, read_manifest, write_manifest
from .db import save_model
from .detail import DetailService
from .fsops import STAGING, companions, error, exists_fold, fold, listing, owned_paths, remove_empty, validate_name, validate_path, valid_segment
from . import templates
from . import packstore
from .items import item_row
from .library import FILE_TYPES, MODEL_EXTENSIONS, info_for, is_model, read_sidecar
from .service import LibraryService
from .sidecar import DetailError, Layout, atomic_write, companion_dir, dumps, is_sidecar_name, mirror_of, mirror_root, owned_names, prepare, read_strict, sidecar_source

LANE_SECONDS = 15
BOOL_ERROR = "dry_run must be true or false."
# The template preview looks for a model the templates cannot fill among this many newest models.
PREVIEW_SCAN = 100


def plan_item(op: str, source, target, status: str, reason: str | None, model: str | None = None, **extra) -> dict:
    item = {"op": op, "source": source, "target": target, "status": status, "reason": reason}
    if model is not None:
        item["model"] = model
    item.update(extra)
    if status != "ok":
        item["message"] = f"{op} {status}: {reason}"
    return item


def summary(plan: list[dict]) -> dict:
    counts = {"ok": 0, "skip": 0, "conflict": 0, "error": 0}
    for item in plan:
        counts[item["status"]] += 1
    return {"total": len(plan), "ok": counts["ok"], "skipped": counts["skip"], "conflicts": counts["conflict"], "errors": counts["error"]}


def plan_reason(problem: DetailError) -> str:
    return {"invalid_path": "outside_roots", "invalid_parameter": "outside_roots", "outside_roots": "outside_roots", "invalid_extension": "invalid_extension", "not_found": "source_missing",
            "invalid_name": "invalid", "is_root": "is_root", "symlink": "symlink", "missing": "missing"}.get(problem.code, problem.code)


def body_bool(body: dict, name: str = "dry_run", default: bool = False) -> bool:
    value = body.get(name, default)
    if not isinstance(value, bool):
        raise error("invalid_parameter", BOOL_ERROR)
    return value


def body_paths(body: dict, name: str) -> list:
    value = body.get(name)
    if not isinstance(value, list) or not value or not all(isinstance(item, str) for item in value):
        raise error("invalid_parameter", f"{name} must be a non-empty list of text values.")
    return value


class FileOps:
    def __init__(self, library: LibraryService, detail: DetailService):
        self.library = library
        self.detail = detail
        self.clock: Callable[[], float] = time.time
        self.batches = Batches(lambda: self.clock())
        self.lane_seconds = LANE_SECONDS
        self.organize_state: dict[str, dict] = {}
        self.organize_cancel: dict[str, threading.Event] = {}
        self.organize_hook: Callable[[], None] | None = None
        self.slot_busy = False
        self.recipes = None
        self.characters = None
        self.protected: list[tuple[str, str]] = []

    # ------------------------------------------------------------------ shared

    async def settings(self) -> dict:
        return await self.library.settings.get()

    def roots_of(self, settings: dict, library: str) -> list:
        return self.library.roots(settings)[library]

    def all_root_paths(self, settings: dict) -> list[str]:
        return [root.path for group in self.library.roots(settings).values() for root in group]

    def batch_roots(self, settings: dict) -> list[str]:
        """The roots a staged batch may name: the model roots, the recipes root and the characters folder."""
        return list(dict.fromkeys([*self.all_root_paths(settings), *(path for path, _ in self.managed(settings))]))

    def managed(self, settings: dict) -> list[tuple[str, str]]:
        """(folder, what it holds) of the folders with records of our own."""
        found = [(service.root_of(settings), name) for service, name in ((self.recipes, "recipes"), (self.characters, "characters")) if service]
        return [(path, name) for path, name in found if path]

    def refuse_managed(self, path: str) -> None:
        for folder, name in self.protected:
            if fold(path) == fold(folder) or fold(path).startswith(fold(folder).rstrip("/") + "/"):
                raise error("protected", f"The {name} folder is managed by the {name} pages.")

    @contextlib.asynccontextmanager
    async def lane(self, *libraries: str):
        """The write lane of one or several libraries, shared with scans; waits a limited time, then answers busy."""
        await self.library.ensure()
        locks = [self.library._locks.setdefault(name, asyncio.Lock()) for name in sorted(set(libraries))]
        held = []
        try:
            for lock in locks:
                try:
                    await asyncio.wait_for(lock.acquire(), self.lane_seconds)
                except asyncio.TimeoutError:
                    raise DetailError("busy", "Another operation is running; try again in a moment.", 409) from None
                held.append(lock)
            yield
        finally:
            for lock in held:
                lock.release()

    async def writable(self) -> dict:
        settings = await self.settings()
        self.protected = self.managed(settings)
        return settings

    async def purge_expired(self, settings: dict | None = None) -> None:
        settings = settings or await self.settings()
        await asyncio.to_thread(self.batches.purge_expired, self.batch_roots(settings))

    def find_sync(self, library: str, path: str, roots: list, layout: Layout) -> sqlite3.Row | None:
        column = "path_lower" if fsops.WINDOWS else "file_path"
        wanted = path.casefold() if fsops.WINDOWS else path
        connection = self.library.database.connect()
        try:
            row = connection.execute(f"SELECT * FROM models WHERE library = ? AND {column} = ?", (library, wanted)).fetchone()
            if row is None and os.path.isfile(path):
                root = next((r for r in roots if fold(path).startswith(fold(r.path).rstrip("/") + "/")), None)
                info = info_for(path, root.path, os.path.dirname(path)[len(root.path) + 1:], layout) if root else None
                built = item_row(info, library, root.path, root.sub_type, read_sidecar(info.sidecar)) if info else None
                if built:
                    save_model(connection, built)
                    connection.commit()
                    row = connection.execute(f"SELECT * FROM models WHERE library = ? AND {column} = ?", (library, wanted)).fetchone()
            return row
        finally:
            connection.close()

    def reread_sync(self, library: str, roots: list, layout: Layout, removed: list[str], added: list[str], moved_hashes: list[tuple[str, str]] = ()) -> None:
        """Make the cache say what the disk says for these paths, as a scan would."""
        connection = self.library.database.connect()
        try:
            for path in removed:
                connection.execute("DELETE FROM models WHERE library = ? AND file_path = ?", (library, path))
            for old, new in moved_hashes:
                connection.execute("UPDATE hashes SET path = ? WHERE path = ?", (new, old))
            if library == "wildcards":
                packstore.follow(connection, removed, added)
            for path in added:
                root = next((r for r in roots if fold(path).startswith(fold(r.path).rstrip("/") + "/")), None)
                info = info_for(path, root.path, os.path.dirname(path)[len(root.path) + 1:], layout) if root else None
                built = item_row(info, library, root.path, root.sub_type, read_sidecar(info.sidecar)) if info else None
                if built:
                    save_model(connection, built)
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def item_test(root) -> Callable[[str], bool] | None:
        """The item test of a workflow or wildcard root for `companions`; None keeps the model rule."""
        return root.holds if root.sub_type in FILE_TYPES else None

    def validate_model(self, value, roots: list) -> tuple[str, object]:
        paths = [root.path for root in roots]
        path, root_path = validate_path(value, paths)
        root = next(root for root in roots if root.path == root_path)
        name = os.path.basename(path)
        if not (root.holds(name) if root.sub_type in FILE_TYPES else is_model(name, True)):
            raise error("invalid_extension", "Only model files can be handled here.")
        return path, root

    def display_name(self, row) -> str:
        return row["model_name"] or row["stem"]

    # ------------------------------------------------------------------ delete

    def _delete_sync(self, library: str, roots: list, layout: Layout, paths: list, retention: int, dry: bool) -> dict:
        """Plan or perform a delete of several request paths; returns per-path results and plan items."""
        results, plan, stage, forget = [], [], [], []
        for request in paths:
            try:
                path, root = self.validate_model(request, roots)
                row = self.find_sync(library, path, roots, layout)
                if row is None:
                    raise error("not_found", "Model not found in the library.", 404)
                actual = row["file_path"]
                if not os.path.lexists(actual):
                    forget.append(actual)
                    results.append({"file_path": request, "success": True, "already_missing": True, "_row": row})
                    plan.append(plan_item("delete", actual, None, "skip", "already_missing", self.display_name(row)))
                    continue
                owned = owned_paths(actual, layout, self.item_test(root))
                model = {"path": actual, "name": self.display_name(row), "file_name": row["stem"], "base_model": row["base_model"], "folder": row["folder"], "owned": owned}
                stage.append(model)
                results.append({"file_path": request, "success": None, "_model": model, "_row": row})
                disposal = "permanent" if retention <= 0 else "trash"
                plan.append(plan_item("delete", actual, None, "ok", None, model["name"], disposal=disposal))
                for entry in owned:
                    plan.append(plan_item("delete", entry, None, "ok", None, model["name"], disposal=disposal))
            except DetailError as problem:
                results.append({"file_path": request, "success": False, "error": str(problem), "_code": problem.code, "_status": problem.status})
                plan.append(plan_item("delete", request, None, "error", plan_reason(problem)))
        answer = {"results": results, "plan": plan, "models": len(stage) + len(forget), "batch_id": None, "deleted": {}}
        if dry:
            return answer
        if forget:
            self.reread_sync(library, roots, layout, forget, [])
        if stage:
            roots_all = [root.path for root in roots]
            batch_id, outcomes = self.batches.stage(library, retention, stage, roots_all)
            answer["batch_id"] = batch_id if any(outcome["ok"] for outcome in outcomes) else None
            for result, outcome in zip([r for r in results if r.get("_model")], outcomes):
                if outcome["ok"]:
                    result["success"] = True
                    answer["deleted"][result["file_path"]] = outcome["files"]
                else:
                    result["success"], result["error"], result["_code"], result["_status"] = False, outcome["error"], "io_error", 500
            done = [r["_model"]["path"] for r in results if r.get("_model") and r["success"]]
            self.reread_sync(library, roots, layout, done, [])
        return answer

    async def delete(self, library: str, body: dict) -> dict:
        dry = body_bool(body)
        if "file_path" not in body or not isinstance(body["file_path"], str):
            raise error("invalid_parameter", "file_path must be text.")
        settings = await (self.settings() if dry else self.writable())
        retention = settings["trash_retention_days"]
        roots = self.roots_of(settings, library)
        layout = self.library.layout(settings)
        if dry:
            await self.purge_expired(settings)
            answer = await asyncio.to_thread(self._delete_sync, library, roots, layout, [body["file_path"]], retention, True)
            return self.delete_plan(answer, retention)
        async with self.lane(library):
            await self.purge_expired(settings)
            answer = await asyncio.to_thread(self._delete_sync, library, roots, layout, [body["file_path"]], retention, False)
        result = answer["results"][0]
        if result["success"] is False:
            raise DetailError(result["_code"], result["error"], result["_status"])
        if result.get("already_missing"):
            return {"batch_id": None, "deleted_files": [], "already_missing": True}
        self.schedule_purge(settings)
        await self.log_delete(settings, library, answer)
        return {"batch_id": answer["batch_id"], "deleted_files": answer["deleted"][result["file_path"]]}

    def schedule_purge(self, settings: dict) -> None:
        """One purge just after an undo window ends, so the staged files are removed without another request."""
        if settings["trash_retention_days"] <= 0:
            asyncio.get_running_loop().call_later(UNDO_SECONDS + 1, lambda: asyncio.ensure_future(self.purge_expired()))

    async def log_delete(self, settings: dict, library: str, answer: dict) -> None:
        items = []
        for result in answer["results"]:
            status = "skipped" if result.get("already_missing") else "ok" if result["success"] else "failed"
            items.append(self.log_item(result["file_path"], None, status, None if status != "failed" else result.get("error")))
        await self.log(settings, "delete", library, items, {"batch_id": answer["batch_id"]} if answer["batch_id"] else None)

    def delete_plan(self, answer: dict, retention: int) -> dict:
        return {"dry_run": True, "summary": summary(answer["plan"]), "models": answer["models"], "disposal": "permanent" if retention <= 0 else "trash", "retention_days": retention, "plan": answer["plan"]}

    async def bulk_delete(self, library: str, body: dict) -> dict:
        dry = body_bool(body)
        paths = body_paths(body, "file_paths")
        settings = await (self.settings() if dry else self.writable())
        retention = settings["trash_retention_days"]
        roots = self.roots_of(settings, library)
        layout = self.library.layout(settings)
        if dry:
            await self.purge_expired(settings)
            return self.delete_plan(await asyncio.to_thread(self._delete_sync, library, roots, layout, paths, retention, True), retention)
        async with self.lane(library):
            await self.purge_expired(settings)
            answer = await asyncio.to_thread(self._delete_sync, library, roots, layout, paths, retention, False)
        self.schedule_purge(settings)
        await self.log_delete(settings, library, answer)
        results = [{key: value for key, value in result.items() if not key.startswith("_")} for result in answer["results"]]
        total = sum(1 for result in results if result["success"])
        response = {"batch_id": answer["batch_id"], "total_deleted": total, "total_attempted": len(paths), "results": results}
        if total == 0:
            response.update(success=False, error="No model was deleted.")
        return response

    # ------------------------------------------------------------------ undo

    async def undo(self, body: dict) -> dict:
        batch_id = body.get("batch_id")
        if not isinstance(batch_id, str) or len(batch_id) != 32 or batch_id != batch_id.lower() or any(char not in "0123456789abcdef" for char in batch_id):
            raise error("invalid_parameter", "batch_id must be 32 lower-case hex characters.")
        settings = await self.writable()
        libraries = [name for name, group in self.library.roots(settings).items() if group]
        kind = (self.batches.index.get(batch_id) or {}).get("kind", "model")
        async with self.lane(*libraries), self.characters.lock if kind == "character" else contextlib.nullcontext():
            roots = self.batch_roots(settings)
            layout = self.library.layout(settings)

            def work():
                restored, files = self.batches.undo(batch_id, roots, layout)
                if kind == "recipe":
                    self.recipes.reread(restored, self.recipes.root_of(settings))
                    return restored
                if kind == "character":
                    return restored
                for library, group in self.library.roots(settings).items():
                    mine = [path for path in restored if any(fold(path).startswith(fold(root.path).rstrip("/") + "/") for root in group)]
                    if mine:
                        self.reread_sync(library, group, layout, [], mine)
                return restored
            restored = await asyncio.to_thread(work)
        return {"restored": restored, "kind": kind}

    # ------------------------------------------------------------------ names and companions on disk

    @staticmethod
    def stem_taken(directory: str, stem: str, names: list[str], own: set[str], foreign_ext: list[str] = ()) -> bool:
        """True when a name of this stem is already in the directory; the model's own current names (modulo case) do not count."""
        wanted = {fold(name) for name in owned_names(stem)} | {fold(f"{stem}{ext}") for ext in MODEL_EXTENSIONS} | {fold(f"{stem}.{ext}") for ext in foreign_ext}
        return any(fold(name) in wanted and fold(name) not in own for name in names)

    def refresh_sidecar(self, model_path: str, old_stem: str | None, layout: Layout) -> None:
        """After a rename or move: file_name, file_path and preview_url follow. An unreadable sidecar travels unchanged; the sidecar
        is rewritten where it is."""
        path = sidecar_source(model_path, layout)
        if not os.path.exists(path):
            return
        try:
            data = read_strict(path)
        except DetailError:
            return
        stem = os.path.splitext(os.path.basename(model_path))[0]
        new = dict(data)
        new["file_name"], new["file_path"] = stem, os.path.basename(model_path)
        preview = next((entry for entry in owned_paths(model_path, layout) if not is_sidecar_name(entry)), None)
        if preview:
            new["preview_url"] = os.path.basename(preview)
        if old_stem is not None and "original_file_name" not in new:
            new["original_file_name"] = old_stem
        if new != data:
            atomic_write(path, dumps(new))

    def rename_group(self, pairs: list[tuple[str, str]]) -> None:
        """Rename several files; a failure renames back what was renamed."""
        done = []
        try:
            for source, target in pairs:
                fsops.rename_noreplace(source, target)
                done.append((source, target))
        except BaseException as problem:
            for source, target in reversed(done):
                try:
                    os.rename(target, source)
                except OSError:
                    pass
            if isinstance(problem, DetailError):
                raise
            raise DetailError("io_error", f"A file could not be renamed: {problem}", 500) from None

    # ------------------------------------------------------------------ rename

    def companions_taken(self, model_path: str, stem: str, owned: list[str], layout: Layout) -> bool:
        """True when an owned companion name of `stem` is taken in the mirror directory of the model's directory."""
        mirror = mirror_of(os.path.dirname(model_path), layout)
        if mirror is None:
            return False
        own = {fold(os.path.basename(entry)) for entry in owned if os.path.dirname(entry) == mirror}
        return self.stem_taken(mirror, stem, listing(mirror), own)

    def _rename_sync(self, library: str, roots: list, layout: Layout, request, new_name, dry: bool) -> dict:
        path, root = self.validate_model(request, roots)
        row = self.find_sync(library, path, roots, layout)
        if row is None:
            raise error("not_found", "Model not found in the library.", 404)
        actual = row["file_path"]
        if not os.path.lexists(actual):
            raise error("not_found", "Model file no longer exists", 404)
        model = self.display_name(row)
        try:
            stem = validate_name(new_name)
        except DetailError:
            if dry:
                return {"plan": [plan_item("rename", actual, None, "error", "invalid", model)]}
            raise
        directory, name = os.path.split(actual)
        old_stem, extension = os.path.splitext(name)
        if stem == old_stem:
            if dry:
                return {"plan": [plan_item("rename", actual, actual, "skip", "same_name", model)]}
            raise error("invalid_name", "The new name equals the old one.")
        names = listing(directory)
        owned = owned_paths(actual, layout)
        own = {fold(entry) for entry in [name, *(os.path.basename(path) for path in owned if os.path.dirname(path) == directory)]}
        target = f"{directory}/{stem}{extension}"
        if self.stem_taken(directory, stem, names, own) or self.companions_taken(actual, stem, owned, layout):
            if dry:
                return {"plan": [plan_item("rename", actual, target, "conflict", "target_exists", model)]}
            raise error("target_exists", "The new name is already taken.", 409)
        if fsops.long_path(target):
            if dry:
                return {"plan": [plan_item("rename", actual, None, "error", "path_too_long", model)]}
            raise error("invalid_path", "The new path is too long.")
        if dry:
            return {"plan": [plan_item("rename", actual, target, "ok", None, model)]}
        pairs = [(entry, f"{os.path.dirname(entry)}/{stem}{os.path.basename(entry)[len(old_stem):]}") for entry in owned] + [(actual, target)]
        self.rename_group(pairs)
        self.refresh_sidecar(target, old_stem, layout)
        self.reread_sync(library, roots, layout, [actual], [target], [(actual, target)])
        preview = next((new for _, new in pairs[:-1] if not is_sidecar_name(new)), None)
        return {"new_file_path": target, "new_preview_path": preview}

    async def rename(self, library: str, body: dict) -> dict:
        dry = body_bool(body)
        if not isinstance(body.get("file_path"), str) or not isinstance(body.get("new_file_name"), str):
            raise error("invalid_parameter", "file_path and new_file_name must be text.")
        settings = await (self.settings() if dry else self.writable())
        roots = self.roots_of(settings, library)
        layout = self.library.layout(settings)
        if dry:
            try:
                answer = await asyncio.to_thread(self._rename_sync, library, roots, layout, body["file_path"], body["new_file_name"], True)
            except DetailError as problem:
                answer = {"plan": [plan_item("rename", body["file_path"], None, "error", plan_reason(problem))]}
            return {"dry_run": True, "summary": summary(answer["plan"]), "plan": answer["plan"]}
        async with self.lane(library):
            await self.purge_expired(settings)
            async with self.detail.lock(body["file_path"]):
                result = await asyncio.to_thread(self._rename_sync, library, roots, layout, body["file_path"], body["new_file_name"], False)
            await self.log(settings, "rename", library, [self.log_item(body["file_path"], result["new_file_path"], "ok")])
            return result

    # ------------------------------------------------------------------ move

    def target_dir(self, roots: list, target, use_default: bool) -> tuple[str, object]:
        paths = [root.path for root in roots]
        path, root_path = validate_path(target, paths, strict=False)
        self.refuse_managed(path)
        root = next(item for item in roots if item.path == root_path)
        if use_default and fold(path) != fold(root.path):
            raise error("invalid_path", "With default paths the target must be a library folder.")
        below = path[len(root.path) + 1:] if len(path) > len(root.path) else ""
        probe = root.path
        for part in [item for item in below.split("/") if item]:
            probe = f"{probe}/{part}"
            if not os.path.isdir(probe) and not valid_segment(part):
                raise error("invalid_path", "A new folder name is not valid.")
        return path, root

    def _move_sync(self, library: str, roots: list, layout: Layout, requests: list, target, use_default: bool, dry: bool, settings: dict) -> list[dict]:
        base, target_root = self.target_dir(roots, target, use_default)
        results: list[dict] = []
        planned: set[tuple[str, str]] = set()
        for request in requests:
            item = {"request": request, "plan": None, "result": None}
            results.append(item)
            try:
                path, root = self.validate_model(request, roots)
                row = self.find_sync(library, path, roots, layout)
                if row is None or not os.path.lexists(row["file_path"]):
                    raise error("not_found", "Model not found in the library.", 404)
            except DetailError as problem:
                item["plan"] = plan_item("move", request, None, "error", plan_reason(problem))
                item["result"] = {"success": False, "message": str(problem), "code": problem.code, "status": problem.status}
                continue
            actual = row["file_path"]
            model = self.display_name(row)
            directory, name = os.path.split(actual)
            destination = base
            if use_default:
                folder = templates.folder_for(row, read_sidecar(sidecar_source(actual, layout)) or {}, settings, library)
                destination = f"{target_root.path}/{folder}" if folder else target_root.path
            if fold(directory) == fold(destination):
                item["plan"] = plan_item("move", actual, actual, "skip", "same_directory", model)
                item["result"] = {"success": True, "message": "Already in the target folder.", "new": actual}
                continue
            stem, extension = os.path.splitext(name)
            group = companions(actual, holds=self.item_test(root))
            owned = owned_paths(actual, layout, self.item_test(root))
            new_stem = self.free_stem(destination, stem, group.foreign, row["sha256"], layout, planned)
            status, reason = ("ok", None) if new_stem == stem else ("conflict", "renamed_on_conflict")
            planned.add((fold(destination), fold(new_stem)))
            new_path = f"{destination}/{new_stem}{extension}"
            if fsops.long_path(new_path):
                item["plan"] = plan_item("move", actual, None, "error", "path_too_long", model)
                item["result"] = {"success": False, "message": "The new path is too long.", "code": "invalid_path", "status": 400}
                continue
            item["plan"] = plan_item("move", actual, new_path, status, reason, model)
            item["move"] = (row, actual, new_path, group.foreign, owned, stem, new_stem, destination)
        if dry:
            return results
        for item in results:
            if "move" not in item:
                continue
            row, actual, new_path, foreign, owned, stem, new_stem, destination = item["move"]
            try:
                self.move_one(library, roots, layout, row, actual, new_path, foreign, owned, stem, new_stem, destination)
                item["result"] = {"success": True, "message": "Moved.", "new": new_path}
            except DetailError as problem:
                item["result"] = {"success": False, "message": str(problem), "code": problem.code, "status": problem.status}
        return results

    def free_stem(self, destination: str, stem: str, foreign: list[str], sha: str | None, layout: Layout, planned: set[tuple[str, str]] = frozenset()) -> str:
        """The stem, or the first free `<stem>-<hash>` of it, a moved model gets in its new directory."""
        names = listing(destination) if os.path.isdir(destination) else []
        foreign_ext = [entry[len(stem) + 1:] for entry in foreign]
        mirror = mirror_of(destination, layout)
        mirror_names = listing(mirror) if mirror else []

        def taken(candidate: str) -> bool:
            return (fold(destination), fold(candidate)) in planned or self.stem_taken(destination, candidate, names, set(), foreign_ext) \
                or self.stem_taken(mirror, candidate, mirror_names, set())
        if not taken(stem):
            return stem
        digest = (sha or "")[:4]
        candidates = ([f"{stem}-{digest}"] + [f"{stem}-{digest}-{number}" for number in range(1, 1000)]) if digest else [f"{stem}-{number}" for number in range(1, 1000)]
        return next(candidate for candidate in candidates if not taken(candidate))

    def move_one(self, library: str, roots: list, layout: Layout, row, actual: str, new_path: str, foreign: list[str], owned: list[str], stem: str, new_stem: str, destination: str,
                 to: tuple[str, object] | None = None) -> None:
        """Move a model with its foreign companions; its owned companions go to the companion directory of the new place. `to` is the library and root when
        the model goes to another library."""
        directory = os.path.dirname(actual)
        os.makedirs(destination, exist_ok=True)
        place = prepare(new_path, layout) if owned else companion_dir(new_path, layout)
        files = [(entry, f"{place}/{new_stem}{os.path.basename(entry)[len(stem):]}") for entry in owned] \
            + [(f"{directory}/{entry}", f"{destination}/{new_stem}{entry[len(stem):]}") for entry in foreign] + [(actual, new_path)]
        done = []
        try:
            for source, target in files:
                fsops.move_file(source, target)
                done.append((source, target))
        except BaseException as problem:
            for source, target in reversed(done):
                try:
                    fsops.move_file(target, source)
                except (OSError, DetailError):
                    pass
            if isinstance(problem, DetailError):
                raise
            raise DetailError("io_error", f"The model could not be moved: {problem}", 500) from None
        old_mirror = mirror_of(directory, layout)
        if old_mirror:
            remove_empty(old_mirror, mirror_root(directory, layout))
        self.refresh_sidecar(new_path, None, layout)
        if to is None:
            self.reread_sync(library, roots, layout, [actual], [new_path], [(actual, new_path)])
            return
        self.retype_sidecar(new_path, None if to[0] == "loras" else to[1].sub_type, layout)
        self.reread_sync(library, roots, layout, [actual], [], [(actual, new_path)])
        self.reread_sync(to[0], [to[1]], layout, [], [new_path])

    def retype_sidecar(self, model_path: str, sub_type: str | None, layout: Layout) -> None:
        """The sub_type of a sidecar follows its model to another library; a LoRA has none. An unreadable sidecar stays as it is."""
        path = sidecar_source(model_path, layout)
        try:
            data = read_strict(path) if os.path.exists(path) else {}
        except DetailError:
            return
        if data and data.get("sub_type") != sub_type:
            new = {key: value for key, value in data.items() if key != "sub_type"}
            atomic_write(path, dumps({**new, "sub_type": sub_type} if sub_type else new))

    def relocate_plan(self, library: str, root, path: str, kind: str, settings: dict) -> tuple[object | None, str]:
        """(the root a misplaced model belongs in, its directory there): the same folder below the root. (None, "") without such a root."""
        home = modelkind.home_root(kind, os.path.basename(path), self.library.roots(settings), settings)
        if home is None:
            return None, ""
        below = os.path.dirname(path)[len(root.path):].strip("/")
        return home, f"{home.path}/{below}" if below else home.path

    async def relocate(self, library: str, path: str, kind: str, settings: dict) -> str:
        """Move a model to the folder of its kind in another library, with its metadata and preview; the new path. Raises DetailError."""
        layout = self.library.layout(settings)
        roots = self.roots_of(settings, library)
        target = modelkind.LIBRARY_OF_KIND[kind]

        def work() -> str:
            _, root = self.validate_model(path, roots)
            row = self.find_sync(library, path, roots, layout)
            if row is None or not os.path.lexists(row["file_path"]):
                raise error("not_found", "Model not found in the library.", 404)
            actual = row["file_path"]
            home, destination = self.relocate_plan(library, root, actual, kind, settings)
            if home is None:
                raise error("no_root", f"No folder for a {modelkind.KINDS[kind]} is set or switched on in Settings > Library.")
            stem, extension = os.path.splitext(os.path.basename(actual))
            foreign = companions(actual).foreign
            new_stem = self.free_stem(destination, stem, foreign, row["sha256"], layout)
            new_path = f"{destination}/{new_stem}{extension}"
            if fsops.long_path(new_path):
                raise error("invalid_path", "The new path is too long.")
            self.move_one(library, roots, layout, row, actual, new_path, foreign, owned_paths(actual, layout), stem, new_stem, destination, (target, home))
            return new_path
        async with self.lane(library, target):
            async with self.detail.lock(path):
                return await asyncio.to_thread(work)

    async def move(self, library: str, body: dict, bulk: bool) -> dict:
        dry = body_bool(body)
        use_default = body_bool(body, "use_default_paths")
        paths = body_paths(body, "file_paths") if bulk else [body.get("file_path")]
        if not bulk and not isinstance(paths[0], str):
            raise error("invalid_parameter", "file_path must be text.")
        if not isinstance(body.get("target_path"), str):
            raise error("invalid_parameter", "target_path must be text.")
        settings = await (self.settings() if dry else self.writable())
        roots = self.roots_of(settings, library)
        layout = self.library.layout(settings)
        if dry:
            results = await asyncio.to_thread(self._move_sync, library, roots, layout, paths, body["target_path"], use_default, True, settings)
            plan = [item["plan"] for item in results]
            return {"dry_run": True, "summary": summary(plan), "plan": plan}
        async with self.lane(library):
            await self.purge_expired(settings)
            results = await asyncio.to_thread(self._move_sync, library, roots, layout, paths, body["target_path"], use_default, False, settings)
        await self.log(settings, "move", library, [self.log_item(item["request"], item["result"].get("new"), "skipped" if item["plan"]["status"] == "skip" else "ok" if item["result"]["success"] else "failed",
                                                                  None if item["result"]["success"] else item["result"]["message"]) for item in results])
        if not bulk:
            result = results[0]["result"]
            if not result["success"]:
                raise DetailError(result["code"], result["message"], result["status"])
            return {"original_file_path": results[0]["plan"]["source"], "new_file_path": result["new"], "message": result["message"]}
        out = [{"original_file_path": item["request"], "new_file_path": item["result"].get("new"), "success": item["result"]["success"], "message": item["result"]["message"]} for item in results]
        ok = sum(1 for item in out if item["success"])
        return {"message": f"Moved {ok} of {len(out)} models.", "results": out, "success_count": ok, "failure_count": len(out) - ok}

    # ------------------------------------------------------------------ exclude

    async def exclude(self, library: str, body: dict, value: bool) -> dict:
        if not isinstance(body.get("file_path"), str):
            raise error("invalid_parameter", "file_path must be text.")
        settings = await self.writable()
        roots = self.roots_of(settings, library)
        path, _ = self.validate_model(body["file_path"], roots)
        row = await asyncio.to_thread(self.find_sync, library, path, roots, self.library.layout(settings))
        if row is None:
            raise error("not_found", "Model not found in the library.", 404)
        await self.detail.require_file(row)
        await self.detail.edit(row, lambda data: ({**data, "exclude": value}, {}))
        return {"message": "The model is excluded." if value else "The model is listed again."}

    # ------------------------------------------------------------------ folders

    def relative_folder(self, roots: list, path: str) -> str:
        root = next((r.path for r in roots if fold(path).startswith(fold(r.path).rstrip("/") + "/") or fold(path) == fold(r.path)), None)
        return path[len(root) + 1:] if root and len(path) > len(root) else ""

    def staging_state(self, folder: str, roots: list[str]) -> tuple[bool, int, int]:
        """(busy, trash models, trash bytes) of the staging folders in and below a folder; links are not entered."""
        self.batches.purge_expired(roots)
        busy, count, size = False, 0, 0
        stack = [folder]
        while stack:
            current = stack.pop()
            try:
                entries = list(os.scandir(current))
            except OSError:
                continue
            for entry in entries:
                if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                    continue
                if entry.name != STAGING:
                    stack.append(entry.path)
                    continue
                for batch in os.scandir(entry.path):
                    manifest = self.batches.adopt(batch.path.replace("\\", "/"), roots)
                    if manifest is None or manifest.get("retention") != "trash":
                        busy = True
                    else:
                        count += len(manifest["items"])
                        size += sum(file["size"] for item in manifest["items"] for file in item["files"])
        return busy, count, size

    def folder_counts(self, folder: str) -> dict:
        """Counts below a folder without following links: models, other files, directories."""
        models, files, dirs, size = set(), 0, 0, 0
        stack = [folder]
        while stack:
            current = stack.pop()
            try:
                entries = list(os.scandir(current))
            except OSError:
                continue
            for entry in entries:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name == STAGING:
                        continue
                    dirs += 1
                    if not entry.is_symlink():
                        stack.append(entry.path)
                    continue
                if is_model(entry.name, True) and not entry.name.startswith("."):
                    models.add(entry.path.replace("\\", "/"))
                else:
                    files += 1
                    size += fsops.lstat_size(entry.path)
        return {"models": models, "file_count": files, "dir_count": dirs, "total_bytes": size}

    def rows_below(self, folder: str) -> list[sqlite3.Row]:
        connection = self.library.database.connect()
        try:
            like = (folder.casefold() if fsops.WINDOWS else folder).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
            column = "path_lower" if fsops.WINDOWS else "file_path"
            return connection.execute(f"SELECT library, file_path, exclude FROM models WHERE {column} LIKE ? ESCAPE '\\'", (like,)).fetchall()
        finally:
            connection.close()

    def folder_message(self, problem: DetailError) -> dict:
        return {"success": False, "error": str(problem), "code": problem.code}

    def validate_folder(self, value, roots: list, *, allow_root: bool = False) -> tuple[str, object]:
        path, root_path = validate_path(value, [r.path for r in roots], strict=not allow_root)
        self.refuse_managed(path)
        return path, next(r for r in roots if r.path == root_path)

    async def create_folder(self, library: str, body: dict) -> dict:
        if not isinstance(body.get("folder_path"), str):
            raise error("invalid_parameter", "folder_path must be text.")
        settings = await self.writable()
        roots = self.roots_of(settings, library)

        def work():
            path, root = self.validate_folder(body["folder_path"], roots, allow_root=True)
            created = False
            if os.path.isdir(path):
                pass
            elif os.path.lexists(path):
                raise error("target_exists", "A file has this name.", 409)
            else:
                below = path[len(root.path) + 1:]
                probe = root.path
                for part in [item for item in below.split("/") if item]:
                    probe = f"{probe}/{part}"
                    if not os.path.isdir(probe) and not valid_segment(part):
                        raise error("invalid_name", "A folder name is not valid.")
                os.makedirs(path)
                created = True
            return {"folder": self.relative_folder(roots, path), "folder_path": path, "created": created}
        async with self.lane(library):
            return await asyncio.to_thread(work)

    def _rename_folder_sync(self, roots: list, settings: dict, body: dict, dry: bool) -> dict:
        all_roots = self.all_root_paths(settings)
        layout = self.library.layout(settings)
        target = None
        try:
            path, root = self.validate_folder(body["folder_path"], roots, allow_root=True)
            if fold(path) == fold(root.path):
                raise error("is_root", "A library root cannot be renamed.")
            if not os.path.isdir(path) and not os.path.islink(path):
                raise error("missing", "The folder does not exist.", 404)
            if os.path.islink(path) or (fsops.WINDOWS and self.is_junction(path)):
                raise error("symlink", "A linked folder cannot be renamed here.")
            name = validate_name(body["new_name"])
            if name == os.path.basename(path):
                raise error("invalid_name", "The new name equals the old one.")
            target = f"{os.path.dirname(path)}/{name}"
            busy, trash_count, _ = self.staging_state(path, all_roots)
            if busy:
                raise error("busy", "An undo batch is waiting inside this folder.", 409)
            if trash_count:
                raise self.refusal("trash_not_empty", "Kept trash is inside this folder.", {"trash_count": trash_count})
            parent = os.path.dirname(path)
            target = f"{parent}/{name}"
            if fold(os.path.basename(path)) != fold(name) and exists_fold(parent, name):
                raise error("target_exists", "A folder or file with this name exists.", 409)
            mirror = mirror_of(path, layout)
            if mirror and os.path.isdir(mirror) and fold(os.path.basename(path)) != fold(name) and exists_fold(os.path.dirname(mirror), name):
                raise error("target_exists", "The metadata folder of this name exists.", 409)
        except DetailError as problem:
            if not dry:
                raise
            same = problem.code == "invalid_name" and isinstance(body.get("new_name"), str) and body["new_name"].strip() == os.path.basename(str(body.get("folder_path", "")).replace("\\", "/").rstrip("/"))
            if same:
                return {"plan": [plan_item("rename_folder", body["folder_path"], body["folder_path"], "skip", "same_name")]}
            status = "conflict" if problem.code in ("target_exists", "busy", "trash_not_empty") else "error"
            reason = "invalid" if problem.code == "invalid_name" else plan_reason(problem)
            return {"plan": [plan_item("rename_folder", body["folder_path"] if status == "error" else path, target if status == "conflict" else None, status, reason)]}
        if dry:
            return {"plan": [plan_item("rename_folder", path, target, "ok", None)]}
        affected = self.rows_below(path)
        os.rename(path, target)
        if mirror and os.path.isdir(mirror):
            try:
                os.rename(mirror, mirror_of(target, layout))
            except OSError as problem:
                os.rename(target, path)
                raise DetailError("io_error", f"The metadata folder could not be renamed: {problem}", 500) from None
        connection = self.library.database.connect()
        try:
            connection.execute("UPDATE hashes SET path = ? || substr(path, ?) WHERE path LIKE ? ESCAPE '\\'", (target, len(path) + 1, path.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"))
            connection.commit()
        finally:
            connection.close()
        for library, group in self.library.roots(settings).items():
            mine = [row["file_path"] for row in affected if row["library"] == library]
            if mine:
                self.reread_sync(library, group, layout, mine, [target + row[len(path):] for row in mine])
        return {"renamed": True, "folder": self.relative_folder(roots, target), "folder_path": target}

    @staticmethod
    def is_junction(path: str) -> bool:
        return bool(getattr(os.path, "isjunction", lambda _: False)(path))

    async def rename_folder(self, library: str, body: dict) -> dict:
        dry = body_bool(body)
        if not isinstance(body.get("folder_path"), str) or not isinstance(body.get("new_name"), str):
            raise error("invalid_parameter", "folder_path and new_name must be text.")
        settings = await (self.settings() if dry else self.writable())
        roots = self.roots_of(settings, library)
        if dry:
            answer = await asyncio.to_thread(self._rename_folder_sync, roots, settings, body, True)
            return {"dry_run": True, "summary": summary(answer["plan"]), "plan": answer["plan"]}
        async with self.lane(*self.library.roots(settings)):
            result = await asyncio.to_thread(self._rename_folder_sync, roots, settings, body, False)
        await self.log(settings, "rename_folder", library, [self.log_item(body["folder_path"].replace("\\", "/"), result["folder_path"], "ok")])
        return result

    def _delete_folder_sync(self, roots: list, settings: dict, body: dict, dry: bool) -> dict:
        path, root = self.validate_folder(body["folder_path"], roots, allow_root=True)
        all_roots = self.all_root_paths(settings)
        if fold(path) == fold(root.path):
            raise error("is_root", "A library root cannot be deleted.")
        relative = self.relative_folder(roots, path)
        base = {"folder": relative, "folder_path": path}
        if not os.path.lexists(path):
            if not dry:
                self.forget_sync(settings, relative)
            return {**base, **({"dry_run": True, "plan": [plan_item("delete_folder", path, None, "skip", "already_missing")]} if dry else {}), "already_missing": True, "model_count": 0, "excluded_model_count": 0, "file_count": 0, "dir_count": 0, "total_bytes": 0, "restorable": True,
                    "manifest": {"model_count": 0, "excluded_model_count": 0, "file_count": 0, "trash_count": 0, "trash_bytes": 0}}
        if os.path.islink(path) or (fsops.WINDOWS and self.is_junction(path)):
            raise error("symlink", "A linked folder cannot be deleted here.")
        counts = self.folder_counts(path)
        mirror = mirror_of(path, self.library.layout(settings))
        if mirror and os.path.isdir(mirror):
            extra = self.folder_counts(mirror)
            for key in ("file_count", "dir_count", "total_bytes"):
                counts[key] += extra[key]
        else:
            mirror = None
        rows = self.rows_below(path)
        models = counts["models"] | {row["file_path"] for row in rows}
        excluded = sum(1 for row in rows if row["exclude"])
        busy, trash_count, trash_bytes = self.staging_state(path, all_roots)
        manifest = {"model_count": len(models), "excluded_model_count": excluded, "file_count": counts["file_count"], "trash_count": trash_count, "trash_bytes": trash_bytes}
        extra = {**base, "model_count": len(models), "excluded_model_count": excluded, "trash_count": trash_count, "manifest": manifest}
        if models:
            raise self.refusal("not_empty", "The folder still holds models.", extra)
        if busy:
            raise self.refusal("busy", "An undo batch is waiting inside this folder.", extra)
        if trash_count:
            raise self.refusal("trash_not_empty", "Kept trash is inside this folder.", extra)
        answer = {**base, "model_count": 0, "excluded_model_count": 0, "file_count": counts["file_count"], "dir_count": counts["dir_count"], "total_bytes": counts["total_bytes"],
                  "restorable": counts["file_count"] == 0, "manifest": {**manifest, "model_count": 0}}
        if dry:
            answer["dry_run"] = True
            answer["plan"] = [plan_item("delete_folder", path, None, "ok", None)]
            return answer
        try:
            self.remove_tree(path)
            if mirror:
                self.remove_tree(mirror)
        except OSError as problem:
            raise DetailError("io_error", f"The folder could not be removed: {problem}", 500) from None
        return answer

    @staticmethod
    def refusal(code: str, message: str, extra: dict) -> DetailError:
        problem = DetailError(code, message, 409)
        problem.extra = extra
        return problem

    @staticmethod
    def remove_tree(path: str) -> None:
        """Remove a folder bottom-up; links are unlinked and never entered."""
        for entry in os.scandir(path):
            if entry.is_symlink() or (fsops.WINDOWS and FileOps.is_junction(entry.path)):
                if entry.is_dir(follow_symlinks=False) or fsops.WINDOWS:
                    try:
                        os.unlink(entry.path)
                    except OSError:
                        os.rmdir(entry.path)
                else:
                    os.unlink(entry.path)
            elif entry.is_dir(follow_symlinks=False):
                FileOps.remove_tree(entry.path)
            else:
                os.unlink(entry.path)
        os.rmdir(path)

    async def delete_folder(self, library: str, body: dict) -> dict:
        dry = body_bool(body)
        if not isinstance(body.get("folder_path"), str):
            raise error("invalid_parameter", "folder_path must be text.")
        settings = await (self.settings() if dry else self.writable())
        roots = self.roots_of(settings, library)
        if dry:
            return await asyncio.to_thread(self._delete_folder_sync, roots, settings, body, True)
        async with self.lane(*self.library.roots(settings)):
            result = await asyncio.to_thread(self._delete_folder_sync, roots, settings, body, False)
        if not result.get("already_missing"):
            await self.log(settings, "delete_folder", library, [self.log_item(result["folder_path"], None, "ok")])
        return result

    def forget_sync(self, settings: dict, folder: str, library: str | None = None) -> int:
        connection = self.library.database.connect()
        try:
            where = "folder = ? OR (folder >= ? AND folder < ?)"
            args = [folder, folder + "/", folder + "0"]
            if library:
                where, args = f"library = ? AND ({where})", [library, *args]
            removed = connection.execute(f"DELETE FROM models WHERE {where}", args).rowcount
            connection.commit()
            return removed
        finally:
            connection.close()

    async def forget_folder(self, library: str, body: dict) -> dict:
        from .listing import valid_folder
        value = body.get("folder")
        if not isinstance(value, str):
            raise error("invalid_parameter", "folder must be text.")
        folder = valid_folder(value)
        settings = await self.writable()
        roots = self.roots_of(settings, library)

        def work():
            for root in roots:
                if os.path.isdir(os.path.join(root.path, *folder.split("/"))):
                    raise error("exists", "The folder still exists on disk.", 409)
            return {"folder": folder, "removed": self.forget_sync(settings, folder, library)}
        async with self.lane(library):
            return await asyncio.to_thread(work)

    # ------------------------------------------------------------------ kept trash

    def trash_batches(self, roots: list[str]) -> list[tuple[dict, str, dict]]:
        """(index entry, folder, manifest) of every valid kept-trash batch folder, newest first."""
        found = []
        for entry in list(self.batches.index.values()):
            if entry["retention"] != "trash":
                continue
            for folder in entry["folders"]:
                manifest = read_manifest(folder, roots)
                if manifest:
                    found.append((entry, folder, manifest))
        return sorted(found, key=lambda row: -row[0]["deleted_at"])

    def trash_item_sizes(self, folder: str, item: dict) -> int:
        return sum(fsops.lstat_size(os.path.join(folder, file["staged"])) for file in item["files"])

    def _trash_sync(self, settings: dict, kind: str | None, library: str | None) -> dict:
        roots = self.batch_roots(settings)
        layout = self.library.layout(settings)
        self.batches.purge_expired(roots)
        items = []
        for entry, folder, manifest in self.trash_batches(roots):
            if library and manifest.get("library") != library:
                continue
            directory = os.path.dirname(os.path.dirname(folder))
            names = {directory: listing(directory)}
            for item in manifest["items"]:
                places = [self.batches.place_of(manifest, item, index, directory, layout) for index in range(len(item["files"]))]
                for place in places:
                    names.setdefault(place, listing(place))
                free = all(not exists_fold(place, file["name"], names[place]) for place, file in zip(places, item["files"]))
                items.append({"batch_id": entry["id"], "kind": manifest["kind"], "model_type": manifest.get("library"), "original_path": item["original"], "name": item["name"], "file_name": item["file_name"],
                              "base_model": item["base_model"], "folder": item["folder"], "size": self.trash_item_sizes(folder, item), "deleted_at": entry["deleted_at"], "expires_at": entry["expires_at"], "restorable": free})
        if kind:
            items = [item for item in items if item["kind"] == kind]
        return {"retention_days": settings["trash_retention_days"], "total_bytes": sum(item["size"] for item in items), "items": items}

    async def trash(self, query) -> dict:
        kind, library = query.get("kind"), query.get("model_type")
        if kind not in (None, "", *KINDS) or library not in (None, "", "loras", "checkpoints", "embeddings", "other"):
            raise error("invalid_parameter", "kind or model_type is not valid.")
        return await asyncio.to_thread(self._trash_sync, await self.settings(), kind or None, library or None)

    def _restore_sync(self, settings: dict, requests: list) -> list[dict]:
        roots = self.batch_roots(settings)
        layout = self.library.layout(settings)
        self.batches.purge_expired(roots)
        results = []

        def add(batch_id, path, restored, problem=None):
            result = {"batch_id": batch_id, "path": path, "restored": restored, "error": problem}
            if problem:
                result["message"] = f"The model was not restored: {problem}."
            results.append(result)
        for request in requests:
            batch_id = request["batch_id"]
            folders = self.batches.folders_of(batch_id)
            if not folders:
                add(batch_id, None, False, "not_found")
                continue
            wanted = request.get("paths")
            manifests = []
            for folder in folders:
                manifest = read_manifest(folder, roots)
                if manifest is None:
                    add(batch_id, None, False, "not_restorable")
                else:
                    manifests.append((folder, manifest))
            order = list(wanted) if wanted is not None else [item["original"] for _, manifest in manifests for item in manifest["items"]]
            for path in order:
                try:
                    clean, _ = validate_path(path, roots)
                except DetailError:
                    add(batch_id, path, False, "unsafe_target")
                    continue
                found = next(((folder, manifest) for folder, manifest in manifests if any(fold(item["original"]) == fold(clean) for item in manifest["items"])), None)
                if found is None:
                    add(batch_id, path, False, "not_in_batch")
                    continue
                folder, manifest = found
                entry = self.batches.plan_restore(folder, manifest, layout, {item["original"] for item in manifest["items"] if fold(item["original"]) == fold(clean)})[0]
                original = entry["item"]["original"]
                if entry["taken"]:
                    add(batch_id, original, False, "target_occupied")
                elif not any(target == original for _, target in entry["move"]) and original not in entry["present"]:
                    add(batch_id, original, False, "staged_missing")
                else:
                    try:
                        self.batches.execute_restore(entry, layout)
                    except DetailError:
                        add(batch_id, original, False, "restore_failed")
                        continue
                    add(batch_id, original, True)
                    manifest["items"] = [item for item in manifest["items"] if item["original"] != original]
                    if manifest["items"]:
                        write_manifest(folder, manifest)
                    else:
                        try:
                            os.remove(os.path.join(folder, "manifest.json"))
                        except OSError:
                            pass
                        self.batches.remove_folder(folder)
                        if not os.path.exists(folder):
                            self.batches.forget(batch_id) if not any(os.path.exists(other) for other in self.batches.folders_of(batch_id) if other != folder.replace("\\", "/")) else None
        for result in results:
            if result["restored"] and result["path"].endswith(".recipe.json"):
                self.recipes.reread([result["path"]], self.recipes.root_of(settings))
            elif result["restored"] and not result["path"].endswith(".character.json"):
                for library, group in self.library.roots(settings).items():
                    if any(fold(result["path"]).startswith(fold(root.path).rstrip("/") + "/") for root in group):
                        self.reread_sync(library, group, layout, [], [result["path"]])
        return results

    async def restore(self, body: dict) -> tuple[list[dict], bool]:
        items = body.get("items")
        if not isinstance(items, list) or not items or not all(isinstance(item, dict) and isinstance(item.get("batch_id"), str) and (item.get("paths") is None or isinstance(item.get("paths"), list)) for item in items):
            raise error("invalid_parameter", "items must be a non-empty list of {batch_id, paths?}.")
        settings = await self.writable()
        async with self.lane(*[name for name, group in self.library.roots(settings).items() if group]), self.characters.lock:
            results = await asyncio.to_thread(self._restore_sync, settings, items)
        await self.log(settings, "restore", None, [self.log_item(result["path"] or result["batch_id"], None, "ok" if result["restored"] else "failed", result["error"]) for result in results])
        return results, all(result["error"] == "not_found" for result in results)

    def _purge_sync(self, settings: dict, body: dict) -> dict:
        roots = self.batch_roots(settings)
        self.batches.purge_expired(roots)
        if "batch_ids" in body:
            ids = body["batch_ids"]
        elif body.get("all") is True:
            ids = [entry["id"] for entry, _, _ in self.trash_batches(roots)]
        else:
            folder, _ = validate_path(body["folder"], roots, strict=False)
            ids = [entry["id"] for entry, directory, _ in self.trash_batches(roots) if fold(directory.replace("\\", "/")).startswith(fold(folder).rstrip("/") + "/")]
        results, total = [], 0
        for batch_id in dict.fromkeys(ids):
            if not self.batches.folders_of(batch_id):
                results.append({"batch_id": batch_id, "purged": 0, "error": "not_found"})
                continue
            try:
                count = self.batches.purge_batch(batch_id, roots)
                total += count
                results.append({"batch_id": batch_id, "purged": count, "error": None})
            except DetailError:
                results.append({"batch_id": batch_id, "purged": 0, "error": "purge_failed"})
        if "batch_ids" in body and results and all(result["error"] == "not_found" for result in results):
            raise DetailError("unknown_batch", "Unknown batch id", 404)
        return {"purged": total, "results": results}

    async def purge(self, body: dict) -> dict:
        given = [name for name in ("batch_ids", "all", "folder") if name in body]
        if len(given) != 1 or (given[0] == "batch_ids" and not (isinstance(body["batch_ids"], list) and all(isinstance(item, str) for item in body["batch_ids"]))) \
                or (given[0] == "all" and body["all"] is not True) or (given[0] == "folder" and not isinstance(body["folder"], str)):
            raise error("invalid_parameter", "Send exactly one of batch_ids, all: true or folder.")
        settings = await self.writable()
        async with self.lane(*[name for name, group in self.library.roots(settings).items() if group]):
            result = await asyncio.to_thread(self._purge_sync, settings, body)
        await self.log(settings, "purge", None, [self.log_item(item["batch_id"], None, "ok" if not item["error"] else "failed", item["error"]) for item in result["results"]])
        return result

    # ------------------------------------------------------------------ operation log

    LOG_OPS = ("move", "rename", "rename_folder", "delete", "delete_folder", "organize", "template", "restore", "purge", "sidecar_migration")
    LOG_ITEMS = 500

    def log_sync(self, settings: dict, op: str, library: str | None, items: list[dict], undo: dict | None = None, totals: dict | None = None) -> None:
        """One operation log record; `totals` replaces the summary counted from the items (a sidecar migration logs only its failures)."""
        limit = settings["operation_log_max_entries"]
        if limit <= 0 or not (items or totals):
            return
        counts = {"ok": 0, "failed": 0, "skipped": 0}
        for item in items:
            counts[item["status"]] += 1
        summary_ = totals or {"total": len(items), **counts}
        kept = items[: self.LOG_ITEMS]
        connection = self.library.database.connect()
        try:
            connection.execute("INSERT INTO oplog (ts, op, model_type, summary, items, truncated, undo) VALUES (?, ?, ?, ?, ?, ?, ?)",
                               (self.clock(), op, library, json.dumps(summary_), json.dumps(kept), int(len(items) > self.LOG_ITEMS), json.dumps(undo) if undo else None))
            connection.execute("DELETE FROM oplog WHERE id NOT IN (SELECT id FROM oplog ORDER BY id DESC LIMIT ?)", (limit,))
            connection.commit()
        finally:
            connection.close()

    async def log(self, settings: dict, op: str, library: str | None, items: list[dict], undo: dict | None = None, totals: dict | None = None) -> None:
        await asyncio.to_thread(self.log_sync, settings, op, library, items, undo, totals)

    @staticmethod
    def log_item(source, target, status: str, error: str | None = None) -> dict:
        return {"source": source, "target": target, "status": status, "error": error}

    def _operations_sync(self, settings: dict, limit: int, before: str | None, op: str | None) -> dict:
        if settings["operation_log_max_entries"] <= 0:
            return {"enabled": False, "entries": [], "has_more": False}
        connection = self.library.database.connect()
        try:
            where, args = ["1 = 1"], []
            if op:
                where.append("op = ?")
                args.append(op)
            if before is not None:
                if not before.isdigit() or connection.execute("SELECT 1 FROM oplog WHERE id = ?", (int(before),)).fetchone() is None:
                    return {"enabled": True, "entries": [], "has_more": False}
                where.append("id < ?")
                args.append(int(before))
            rows = connection.execute(f"SELECT * FROM oplog WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?", [*args, limit + 1]).fetchall()
            entries = []
            for row in rows[:limit]:
                entry = {"id": str(row["id"]), "ts": row["ts"], "op": row["op"], "model_type": row["model_type"], "summary": json.loads(row["summary"]), "items": json.loads(row["items"]), "items_truncated": bool(row["truncated"])}
                if row["undo"]:
                    entry["undo"] = json.loads(row["undo"])
                entries.append(entry)
            return {"enabled": True, "entries": entries, "has_more": len(rows) > limit}
        finally:
            connection.close()

    async def operations(self, query) -> dict:
        from .listing import Query
        q = Query(query)
        limit = min(max(q.integer("limit", 50), 1), 200)
        op = q.text("op")
        if op is not None and op not in self.LOG_OPS:
            raise error("invalid_parameter", "op is not an operation name.")
        return await asyncio.to_thread(self._operations_sync, await self.settings(), limit, q.text("before"), op)

    async def clear_operations(self) -> dict:
        def work():
            connection = self.library.database.connect()
            try:
                removed = connection.execute("DELETE FROM oplog").rowcount
                connection.commit()
                return removed
            finally:
                connection.close()
        return {"removed": await asyncio.to_thread(work)}

    # ------------------------------------------------------------------ verify duplicates

    async def verify_duplicates(self, library: str, body: dict) -> dict:
        paths = body_paths(body, "file_paths")
        settings = await self.writable()
        roots = self.roots_of(settings, library)
        layout = self.library.layout(settings)
        rows = []
        for request in paths:
            path, _ = self.validate_model(request, roots)
            row = await asyncio.to_thread(self.find_sync, library, path, roots, layout)
            if row is None:
                raise error("not_found", "Model not found in the library.", 404)
            await self.detail.require_file(row)
            rows.append((request, row))
        mismatched, new_map, hashes = [], {}, []
        for request, row in rows:
            state = {"bytes_done": 0}
            stat = await asyncio.to_thread(os.stat, row["file_path"])
            try:
                async with self.detail._hash_lock:
                    sha = await asyncio.to_thread(self.detail._hash_file, row["file_path"], state, stat)
            except OSError as problem:
                raise DetailError("io_error", f"The file could not be read: {problem}", 500) from None
            hashes.append(sha)
            if sha != (row["sha256"] or ""):
                mismatched.append(request)
                new_map[request] = sha
                await asyncio.to_thread(self.detail._remember, row["file_path"], stat, sha)
                size = stat.st_size
                await self.detail.edit(row, lambda data, sha=sha, size=size: ({**data, "sha256": sha, "hash_status": "completed", "size": size}, {}))
        return {"verified_as_duplicates": len(rows) >= 2 and not mismatched and len(set(hashes)) == 1, "mismatched_files": mismatched, "new_hash_map": new_map}

    # ------------------------------------------------------------------ auto-organize and filename template

    def library_rows(self, library: str, settings: dict) -> list[sqlite3.Row]:
        connection = self.library.database.connect()
        try:
            sfw = " AND nsfw < 4" if settings.get("show_only_sfw") else ""
            return connection.execute(f"SELECT * FROM models WHERE library = ? AND exclude = 0{sfw} ORDER BY key_rel, path_lower", (library,)).fetchall()
        finally:
            connection.close()

    def organize_plan(self, library: str, roots: list, settings: dict, layout: Layout) -> list[dict]:
        """One entry per checked model in order: {row, status, reason, target?}; status is move, skipped or issue."""
        import fnmatch
        patterns = [pattern.casefold() for pattern in settings.get("auto_organize_exclusions") or []]
        planned: set[tuple[str, str]] = set()
        entries = []
        for row in self.library_rows(library, settings):
            relative = row["file_path"][len(row["root"]) + 1:]
            if any(fnmatch.fnmatchcase(relative.casefold(), pattern) for pattern in patterns):
                continue
            actual, name = row["file_path"], os.path.basename(row["file_path"])
            folder = templates.folder_for(row, read_sidecar(sidecar_source(actual, layout)) or {}, settings, library)
            entry = {"row": row, "actual": actual}
            entries.append(entry)
            if folder is None:
                entry.update(status="skipped", reason="missing_metadata")
                continue
            destination = f"{row['root']}/{folder}" if folder else row["root"]
            target = f"{destination}/{name}"
            if fold(os.path.dirname(actual)) == fold(destination):
                entry.update(status="skipped", reason="already_organized")
                continue
            if fsops.long_path(target):
                entry.update(status="skipped", reason="path_too_long")
                continue
            stem = os.path.splitext(name)[0]
            names = listing(destination) if os.path.isdir(destination) else []
            companion_names = {fold(item) for item in companions(actual).foreign}
            mirror = mirror_of(destination, layout)
            if self.stem_taken(destination, stem, names, set()) or any(exists_fold(destination, item, names) for item in companions(actual).foreign) \
                    or self.stem_taken(mirror, stem, listing(mirror) if mirror else [], set()):
                entry.update(status="issue", reason="target_exists", target=target)
            elif (fold(destination), fold(name)) in planned:
                entry.update(status="issue", reason="planned_collision", target=target)
            else:
                planned.add((fold(destination), fold(name)))
                entry.update(status="move", reason="path_template" if folder else "flat_structure", target=target)
            del companion_names
        return entries

    def organize_answer(self, entries: list[dict], settings: dict, library: str, dry: bool, extra_summary: dict) -> dict:
        word = templates.TYPE_WORDS[library]
        template = (settings.get("download_path_templates") or {}).get(word, "")
        moves = [entry for entry in entries if entry["status"] == "move"]
        results = []
        for entry in entries:
            if entry["status"] == "move" and not entry.get("failed"):
                continue
            item = {"model": self.display_name(entry["row"]), "success": False, "status": "issue" if entry.get("failed") else entry["status"], "reason": entry.get("failed") or entry["reason"],
                    "message": f"{entry['status']}: {entry.get('failed') or entry['reason']}", "from": entry["actual"]}
            if entry.get("target") and (entry["status"] == "issue" or entry.get("failed")):
                item["to"] = entry["target"]
            results.append(item)
        failures = sum(1 for entry in entries if entry["status"] == "issue" or entry.get("failed"))
        skipped = sum(1 for entry in entries if entry["status"] == "skipped")
        answer = {"dry_run": dry, "message": f"{len(moves) - sum(1 for e in moves if e.get('failed'))} of {len(entries)} models {'would be' if dry else ''} organized.",
                  "summary": {"total": len(entries), "success": len(moves) - sum(1 for e in moves if e.get("failed")), "skipped": skipped, "failures": failures,
                              "organization_type": "structured" if template else "flat", "path_template": template, "operation_type": "dry_run" if dry else "organize", **extra_summary},
                  "results": results[:1000], "results_truncated": len(results) > 1000}
        if dry:
            answer["planned_moves"] = [{"model": self.display_name(entry["row"]), "from": entry["actual"], "to": entry["target"], "status": "planned_move", "reason": entry["reason"]} for entry in moves]
            answer["plan"] = [plan_item("move", entry["actual"], entry.get("target") if entry["status"] in ("move", "issue") else None, {"move": "ok", "skipped": "skip", "issue": "error"}[entry["status"]],
                                        None if False else entry["reason"], self.display_name(entry["row"])) for entry in entries]
            for item, entry in zip(answer["plan"], entries):
                if entry["status"] == "move":
                    item.pop("message", None)
        return answer

    def clean_empty_dirs(self, roots: list) -> dict[str, int]:
        cleaned = {}
        for root in roots:
            count = 0
            for current, dirs, files in os.walk(root.path, topdown=False, followlinks=False):
                if fold(current) == fold(root.path) or os.path.islink(current) or (fsops.WINDOWS and self.is_junction(current)):
                    continue
                if os.path.basename(current).startswith("."):
                    continue
                try:
                    if not os.listdir(current):
                        os.rmdir(current)
                        count += 1
                except OSError:
                    continue
            cleaned[root.path] = count
        return {path: count for path, count in cleaned.items() if count}

    def organize_progress_entry(self, library: str) -> dict | None:
        state = self.organize_state.get(library)
        if state and state["status"] in ("completed", "error", "cancelled") and self.clock() - state["finished"] > 60:
            return None
        return state

    async def auto_organize_progress(self, library: str) -> dict:
        state = self.organize_progress_entry(library)
        if state is None:
            raise DetailError("not_found", "No auto-organize operation in progress", 404)
        return {"progress": {key: value for key, value in state.items() if key != "finished"}}

    def cancel_organize(self, library: str) -> None:
        if library in self.organize_cancel:
            self.organize_cancel[library].set()

    def claim_slot(self):
        if self.slot_busy:
            raise DetailError("busy", "An organize or filename template run is already active.", 409)
        self.slot_busy = True

    async def auto_organize(self, library: str, dry: bool, body: dict | None = None) -> dict:
        if library not in templates.TYPE_WORDS:
            raise error("unsupported", "This library has no templates.")
        settings = await (self.settings() if dry else self.writable())
        roots = self.roots_of(settings, library)
        layout = self.library.layout(settings)
        if dry:
            entries = await asyncio.to_thread(self.organize_plan, library, roots, settings, layout)
            return self.organize_answer(entries, settings, library, True, {})
        self.claim_slot()
        try:
            async with self.lane(library):
                await self.purge_expired(settings)
                entries = await asyncio.to_thread(self.organize_plan, library, roots, settings, layout)
                moves = [entry for entry in entries if entry["status"] == "move"]
                state = self.organize_state[library] = {"status": "started", "total": len(entries), "processed": 0, "success": 0, "failures": 0, "skipped": 0, "operation_type": "organize", "finished": 0}
                cancel = self.organize_cancel[library] = threading.Event()
                state["skipped"] = sum(1 for entry in entries if entry["status"] == "skipped")
                state["failures"] = sum(1 for entry in entries if entry["status"] == "issue")
                state["processed"] = len(entries) - len(moves)
                state["status"] = "processing"

                def work():
                    for number, entry in enumerate(moves):
                        if cancel.is_set():
                            state["status"] = "cancelled"
                            return
                        row, target = entry["row"], entry["target"]
                        stem = os.path.splitext(os.path.basename(entry["actual"]))[0]
                        foreign, owned = companions(entry["actual"]).foreign, owned_paths(entry["actual"], layout)
                        try:
                            self.move_one(library, roots, layout, row, entry["actual"], target, foreign, owned, stem, stem, os.path.dirname(target))
                            state["success"] += 1
                        except DetailError as problem:
                            entry["failed"] = problem.code
                            state["failures"] += 1
                        state["processed"] += 1
                        if number == 0 and self.organize_hook:
                            self.organize_hook()
                    state["status"] = "cleaning"
                    return self.clean_empty_dirs(roots)
                cleaned = await asyncio.to_thread(work)
                if state["status"] != "cancelled":
                    state["status"] = "completed"
                state["finished"] = self.clock()
            answer = self.organize_answer(entries, settings, library, False, {"cleaned_dirs": cleaned or {}})
            await self.log(settings, "organize", library, [self.log_item(entry["actual"], entry["target"], "failed" if entry.get("failed") else "ok", entry.get("failed")) for entry in entries if entry["status"] == "move"])
            return answer
        finally:
            self.slot_busy = False

    # ------------------------------------------------------------------ template preview

    def preview_entry(self, row, layout: Layout, settings: dict, library: str) -> dict:
        word = templates.TYPE_WORDS[library]
        data = read_sidecar(sidecar_source(row["file_path"], layout)) or {}
        raw = templates.raw_values(row, data, settings, library)
        found = templates.values(row, data, settings, library)
        path_template = settings["download_path_templates"][word]
        name_template = settings["download_filename_templates"][word]
        return {"model_name": self.display_name(row), "file_path": row["file_path"], "extension": row["ext"], "values": found,
                "folder": templates.folder_for(row, data, settings, library), "folder_unfilled": templates.unfilled(path_template, found),
                "filename": templates.fill(name_template, found, names=True) if name_template else None, "filename_unfilled": templates.unfilled(name_template, found, names=True),
                "cleaned": [{"placeholder": key, "from": raw[key], "to": found[key]} for key in found if raw[key] != found[key] and f"{{{key}}}" in path_template + name_template]}

    def preview_sync(self, library: str, settings: dict, file_paths: list, limit: int) -> list[dict]:
        roots = self.roots_of(settings, library)
        layout = self.library.layout(settings)
        if file_paths:
            rows = [self.find_sync(library, self.validate_model(request, roots)[0], roots, layout) for request in file_paths]
            return [self.preview_entry(row, layout, settings, library) for row in rows if row is not None]
        connection = self.library.database.connect()
        try:
            rows = connection.execute("SELECT * FROM models WHERE library = ? AND exclude = 0 ORDER BY mtime_ns DESC LIMIT ?", (library, PREVIEW_SCAN)).fetchall()
        finally:
            connection.close()
        # The newest models, with the last place kept for the first one the templates cannot fill (the most useful line).
        entries = [self.preview_entry(row, layout, settings, library) for row in rows[:limit - 1]]
        for row in rows[limit - 1:]:
            entry = self.preview_entry(row, layout, settings, library)
            if entry["folder"] is None or entry["filename_unfilled"]:
                return [*entries, entry]
        return [*entries, self.preview_entry(rows[limit - 1], layout, settings, library)] if len(rows) >= limit else entries

    async def template_preview(self, library: str, body: dict) -> dict:
        """What the download folder and file name templates make of a few library models, with draft values on top of the saved settings.
        Reads sidecars only; writes nothing."""
        if library not in templates.TYPE_WORDS:
            raise error("unsupported", "This library has no templates.")
        word = templates.TYPE_WORDS[library]
        for name in ("path_template", "filename_template", "priority_tags", "unsorted_fallback_folder"):
            if name in body and not isinstance(body[name], str):
                raise error("invalid_parameter", f"{name} must be text.")
        if "unsorted_fallback_enabled" in body and not isinstance(body["unsorted_fallback_enabled"], bool):
            raise error("invalid_parameter", "unsorted_fallback_enabled must be true or false.")
        mappings = body.get("base_model_path_mappings")
        if mappings is not None and not (isinstance(mappings, dict) and all(isinstance(value, str) for value in mappings.values())):
            raise error("invalid_parameter", "base_model_path_mappings must map base models to folder names.")
        paths = body.get("file_paths") or []
        if not isinstance(paths, list) or not all(isinstance(item, str) for item in paths):
            raise error("invalid_parameter", "file_paths must be a list of text values.")
        limit = body.get("limit", 3)
        if not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 10:
            raise error("invalid_parameter", "limit must be a whole number from 1 to 10.")
        settings = dict(await self.settings())
        for name in ("download_path_templates", "download_filename_templates", "priority_tags"):
            settings[name] = dict(settings.get(name) or {})
        settings["download_path_templates"].setdefault(word, "")
        settings["download_filename_templates"].setdefault(word, "")
        if "path_template" in body:
            settings["download_path_templates"][word] = body["path_template"].strip()
        if "filename_template" in body:
            settings["download_filename_templates"][word] = body["filename_template"].strip()
        if "priority_tags" in body:
            settings["priority_tags"][word] = body["priority_tags"]
        if mappings is not None:
            settings["base_model_path_mappings"] = mappings
        for name in ("unsorted_fallback_enabled", "unsorted_fallback_folder"):
            if name in body:
                settings[name] = body[name]
        return {"models": await asyncio.to_thread(self.preview_sync, library, settings, paths, limit)}

    # ------------------------------------------------------------------ filename template

    def template_scope(self, library: str, roots: list, layout: Layout, body: dict) -> list:
        seen, rows = set(), []
        for request in body.get("file_paths") or []:
            path, _ = self.validate_model(request, roots)
            row = self.find_sync(library, path, roots, layout)
            if row is not None and row["file_path"] not in seen:
                seen.add(row["file_path"])
                rows.append(row)
        for request in body.get("folder_paths") or []:
            folder, _ = validate_path(request, [root.path for root in roots], strict=False)
            for row in self.rows_below(folder):
                pass
            connection = self.library.database.connect()
            try:
                like = (folder.casefold() if fsops.WINDOWS else folder).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "/%"
                column = "path_lower" if fsops.WINDOWS else "file_path"
                found = connection.execute(f"SELECT * FROM models WHERE library = ? AND exclude = 0 AND {column} LIKE ? ESCAPE '\\' ORDER BY path_lower", (library, like)).fetchall()
            finally:
                connection.close()
            for row in found:
                if row["file_path"] not in seen:
                    seen.add(row["file_path"])
                    rows.append(row)
        return rows

    def template_plan(self, library: str, rows: list, settings: dict, layout: Layout) -> list[dict]:
        template = (settings.get("download_filename_templates") or {}).get(templates.TYPE_WORDS[library], "")
        planned: set[tuple[str, str]] = set()
        entries = []
        for row in rows:
            actual = row["file_path"]
            directory, name = os.path.split(actual)
            stem, extension = os.path.splitext(name)
            data = read_sidecar(sidecar_source(actual, layout)) or {}
            entry = {"row": row, "actual": actual}
            entries.append(entry)
            if template:
                filled = templates.fill(template, templates.values(row, data, settings, library), names=True)
            else:
                original = data.get("original_file_name")
                filled = original if isinstance(original, str) and original else None
            if filled is None:
                entry.update(status="skipped", reason="missing_metadata")
                continue
            new_stem = filled.strip().rstrip(". ")
            if new_stem == stem:
                entry.update(status="skipped", reason="already_organized")
                continue
            try:
                new_stem = validate_name(new_stem)
            except DetailError:
                entry.update(status="issue", reason="invalid")
                continue
            target = f"{directory}/{new_stem}{extension}"
            names = listing(directory)
            owned = owned_paths(actual, layout)
            own = {fold(item) for item in [name, *(os.path.basename(path) for path in owned if os.path.dirname(path) == directory)]}
            entry["target"] = target
            if self.stem_taken(directory, new_stem, names, own) or self.companions_taken(actual, new_stem, owned, layout):
                entry.update(status="issue", reason="target_exists")
            elif (fold(directory), fold(new_stem)) in planned:
                entry.update(status="issue", reason="planned_collision")
            else:
                planned.add((fold(directory), fold(new_stem)))
                entry.update(status="move", reason=None, new_stem=new_stem)
        return entries

    async def apply_filename_template(self, library: str, body: dict) -> dict:
        if library not in templates.TYPE_WORDS:
            raise error("unsupported", "This library has no templates.")
        if not isinstance(body.get("dry_run"), bool):
            raise error("invalid_parameter", "dry_run is required and must be true or false.")
        for name in ("file_paths", "folder_paths"):
            if name in body and (not isinstance(body[name], list) or not all(isinstance(item, str) for item in body[name])):
                raise error("invalid_parameter", f"{name} must be a list of text values.")
        if not body.get("file_paths") and not body.get("folder_paths"):
            raise error("invalid_parameter", "Name file_paths or folder_paths.")
        dry = body["dry_run"]
        settings = await (self.settings() if dry else self.writable())
        roots = self.roots_of(settings, library)
        layout = self.library.layout(settings)
        template = (settings.get("download_filename_templates") or {}).get(templates.TYPE_WORDS[library], "")
        self.claim_slot()
        try:
            async def run():
                rows = await asyncio.to_thread(self.template_scope, library, roots, layout, body)
                entries = await asyncio.to_thread(self.template_plan, library, rows, settings, layout)
                if not dry:
                    def work():
                        for entry in entries:
                            if entry["status"] == "move":
                                try:
                                    self._rename_sync(library, roots, layout, entry["actual"], entry["new_stem"], False)
                                except DetailError as problem:
                                    entry["failed"] = problem.code
                    await asyncio.to_thread(work)
                return entries
            if dry:
                entries = await run()
            else:
                async with self.lane(library):
                    entries = await run()
        finally:
            self.slot_busy = False
        moves = [entry for entry in entries if entry["status"] == "move"]
        done = [entry for entry in moves if not entry.get("failed")]
        results = []
        for entry in entries:
            if entry["status"] == "move" and not entry.get("failed"):
                continue
            reason = entry.get("failed") or entry["reason"]
            item = {"model": self.display_name(entry["row"]), "success": False, "status": "skipped" if entry["status"] == "skipped" else "issue", "reason": reason, "message": f"{entry['status']}: {reason}", "from": entry["actual"]}
            if entry.get("target") and entry["status"] != "skipped":
                item["to"] = entry["target"]
            results.append(item)
        answer = {"dry_run": dry, "message": f"{len(done)} of {len(entries)} models {'would be ' if dry else ''}renamed.",
                  "summary": {"total": len(entries), "success": len(done), "skipped": sum(1 for e in entries if e["status"] == "skipped"), "failures": len(entries) - len(done) - sum(1 for e in entries if e["status"] == "skipped"),
                              "path_template": template, "operation_type": "dry_run" if dry else "template"},
                  "results": results[:1000], "results_truncated": len(results) > 1000}
        if dry:
            answer["planned_moves"] = [{"model": self.display_name(entry["row"]), "from": entry["actual"], "to": entry["target"]} for entry in done]
            answer["plan"] = []
            for entry in entries:
                status = {"move": "ok", "skipped": "skip", "issue": "error"}[entry["status"]]
                answer["plan"].append(plan_item("rename", entry["actual"], entry.get("target") if entry["status"] == "move" else None, status, entry["reason"], self.display_name(entry["row"])))
        else:
            await self.log(settings, "template", library, [self.log_item(entry["actual"], entry["target"], "failed" if entry.get("failed") else "ok", entry.get("failed")) for entry in moves])
        return answer
