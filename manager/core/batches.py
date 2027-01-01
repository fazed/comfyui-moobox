"""Staged deletes: manifests, undo, kept trash and purging. No ComfyUI imports."""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
from collections.abc import Callable

from .fsops import STAGED_SUFFIX, STAGING, exists_fold, fold, listing, lstat_size, move_file, validate_path
from .sidecar import DetailError, Layout, companion_dir, prepare

UNDO_SECONDS = 20
EXPIRED_MEMORY = 600
KINDS = ("model", "recipe", "character")
BATCH_ID = re.compile(r"^[0-9a-f]{32}$")


def staging_dir(directory: str, batch_id: str) -> str:
    return os.path.join(directory, STAGING, batch_id)


def last_segment(path: str) -> str:
    """The file name of a path written on either OS."""
    return re.split(r"[\\/]", path)[-1]


def write_manifest(folder: str, manifest: dict) -> None:
    """The model is stored by file name only, so a models folder shared between operating systems reads the same manifest."""
    temp = os.path.join(folder, ".manifest.tmp")
    with open(temp, "w", encoding="utf-8") as file:
        json.dump({**manifest, "items": [{**item, "original": last_segment(item["original"])} for item in manifest["items"]]}, file, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    os.replace(temp, os.path.join(folder, "manifest.json"))


def read_manifest(folder: str, roots: list[str]) -> dict | None:
    """The manifest of a batch folder, or None when it is missing, not of the known shape or names anything unsafe. Each `original` becomes the
    full path beside the staging folder; an older manifest holds the absolute path, of which only the file name is used."""
    if os.path.islink(folder):
        return None
    try:
        with open(os.path.join(folder, "manifest.json"), encoding="utf-8") as file:
            data = json.load(file)
        items = data["items"]
        if data.get("version") != 1 or not BATCH_ID.match(data["batch_id"]) or data.get("kind") not in KINDS or not isinstance(items, list):
            return None
        parent = os.path.dirname(os.path.dirname(folder)).replace("\\", "/")
        for item in items:
            name = last_segment(item["original"])
            if not name:
                return None
            item["original"] = f"{parent}/{name}"
            validate_path(item["original"], roots)
            for entry in item["files"]:
                for key in ("staged", "name"):
                    if not isinstance(entry[key], str) or entry[key] in ("", ".", "..") or "/" in entry[key] or "\\" in entry[key]:
                        return None
        return data
    except (OSError, ValueError, KeyError, TypeError, DetailError):
        return None


def model_back(entry: dict) -> bool:
    """True when the model file of a restore plan entry is moved back now or already in place."""
    original = entry["item"]["original"]
    return any(target == original or fold(target) == fold(original) for _, target in entry["move"]) or any(fold(path) == fold(original) for path in entry["present"])


class Batches:
    def __init__(self, clock: Callable[[], float]):
        self.clock = clock
        self.lock = threading.RLock()
        self.index: dict[str, dict] = {}
        self.expired: dict[str, float] = {}

    # ------------------------------------------------------------------ registry

    def register(self, batch_id: str, kind: str, library: str, deleted_at: float, expires_at: float, retention: str, folder: str) -> None:
        folder = folder.replace("\\", "/")
        with self.lock:
            entry = self.index.setdefault(batch_id, {"id": batch_id, "kind": kind, "library": library, "deleted_at": deleted_at, "expires_at": expires_at, "retention": retention, "folders": []})
            if folder not in entry["folders"]:
                entry["folders"].append(folder)

    def forget(self, batch_id: str) -> None:
        with self.lock:
            self.index.pop(batch_id, None)

    def adopt(self, folder: str, roots: list[str]) -> dict | None:
        """Register a staging folder met on disk from its manifest, when the index does not know it."""
        manifest = read_manifest(folder, roots)
        if manifest:
            self.register(manifest["batch_id"], manifest["kind"], manifest.get("library", ""), manifest["deleted_at"], manifest["expires_at"], manifest.get("retention", "undo"), folder)
        return manifest

    # ------------------------------------------------------------------ staging

    def stage(self, library: str | None, retention_days: int, models: list[dict], roots: list[str], batch_id: str | None = None, kind: str = "model", window: int | None = None) -> tuple[str, list[dict]]:
        """Stage models into one batch. Each model is a dict {path, name, file_name, base_model, folder, owned: [full paths]}; an owned file may
        live in a mirror directory on another volume. Returns the batch id and, per model, {ok, files | error}.
        A model is staged whole or not at all."""
        batch_id = batch_id or secrets.token_hex(16)
        now = self.clock()
        undo = retention_days <= 0
        expires = now + ((window or UNDO_SECONDS) if undo else retention_days * 86400)
        by_dir: dict[str, list[dict]] = {}
        for model in models:
            by_dir.setdefault(os.path.dirname(model["path"]), []).append(model)
        results = {id(model): {"ok": False, "files": [], "error": "not staged"} for model in models}
        for directory, group in by_dir.items():
            folder = staging_dir(directory, batch_id)
            os.makedirs(folder, exist_ok=True)
            manifest = {"version": 1, "batch_id": batch_id, "kind": kind, "library": library, "deleted_at": now, "expires_at": expires, "retention": "undo" if undo else "trash", "items": []}
            for model in group:
                name = os.path.basename(model["path"])
                files = [{"staged": name + STAGED_SUFFIX if kind == "model" else name, "name": name, "size": lstat_size(model["path"])}]
                files += [{"staged": os.path.basename(entry), "name": os.path.basename(entry), "size": lstat_size(entry)} for entry in model["owned"]]
                manifest["items"].append({"original": model["path"], "name": model["name"], "file_name": model["file_name"], "base_model": model["base_model"], "folder": model["folder"], "files": files})
            write_manifest(folder, manifest)
            kept = []
            for model, item in zip(group, manifest["items"]):
                done: list[tuple[str, str]] = []
                try:
                    for source, entry in zip([model["path"], *model["owned"]], item["files"]):
                        target = os.path.join(folder, entry["staged"])
                        if not os.path.lexists(source):
                            continue
                        move_file(source, target)
                        done.append((source, target))
                    results[id(model)] = {"ok": True, "files": [source.replace("\\", "/") for source, _ in done]}
                    kept.append(item)
                except (OSError, DetailError) as problem:
                    for source, target in reversed(done):
                        try:
                            move_file(target, source)
                        except (OSError, DetailError):
                            pass
                    results[id(model)] = {"ok": False, "files": [], "error": str(problem) or "io_error"}
            if kept:
                manifest["items"] = kept
                write_manifest(folder, manifest)
                self.register(batch_id, kind, library, now, expires, manifest["retention"], folder)
            else:
                try:
                    os.remove(os.path.join(folder, "manifest.json"))
                except OSError:
                    pass
                self.remove_folder(folder)
        return batch_id, [results[id(model)] for model in models]

    # ------------------------------------------------------------------ undo, restore, purge

    def remember_expired(self, batch_id: str) -> None:
        with self.lock:
            self.expired[batch_id] = self.clock()

    def purge_expired(self, roots: list[str]) -> None:
        now = self.clock()
        with self.lock:
            for batch_id in [key for key, at in self.expired.items() if now - at > EXPIRED_MEMORY]:
                del self.expired[batch_id]
            due = [entry for entry in self.index.values() if entry["expires_at"] <= now]
        for entry in due:
            try:
                self.purge_batch(entry["id"], roots)
            except DetailError:
                continue
            self.remember_expired(entry["id"])

    def folders_of(self, batch_id: str) -> list[str]:
        """The staging folders of a batch that still exist; folders that are gone are dropped from the index."""
        with self.lock:
            entry = self.index.get(batch_id)
            if not entry:
                return []
            entry["folders"] = [folder for folder in entry["folders"] if os.path.lexists(folder)]
            if not entry["folders"]:
                del self.index[batch_id]
                return []
            return list(entry["folders"])

    def purge_batch(self, batch_id: str, roots: list[str]) -> int:
        """Remove exactly the files the manifests list, then the empty folders; an invalid manifest purges nothing. Returns the models purged."""
        purged = 0
        for folder in self.folders_of(batch_id):
            manifest = read_manifest(folder, roots)
            if manifest is None:
                raise DetailError("purge_failed", "The batch manifest is not valid.", 500)
            for item in manifest["items"]:
                for entry in item["files"]:
                    try:
                        os.remove(os.path.join(folder, entry["staged"]))
                    except FileNotFoundError:
                        pass
                purged += 1
            try:
                os.remove(os.path.join(folder, "manifest.json"))
            except OSError:
                pass
            self.remove_folder(folder)
        self.forget(batch_id)
        return purged

    @staticmethod
    def remove_folder(folder: str) -> None:
        """Remove a batch folder and the staging folder above it when they are empty; anything else stays."""
        for path in (folder, os.path.dirname(folder)):
            try:
                os.rmdir(path)
            except OSError:
                break

    @staticmethod
    def place_of(manifest: dict, item: dict, index: int, directory: str, layout: Layout) -> str:
        """The directory a staged file goes back to: model, recipe and character files to their folder, a model's owned companions to where the current
        layout keeps them."""
        return companion_dir(item["original"], layout) if manifest["kind"] == "model" and index > 0 else directory

    def plan_restore(self, folder: str, manifest: dict, layout: Layout, only: set[str] | None = None) -> dict:
        """What restoring would do for the models of one manifest: per model the files to move, present or missing."""
        directory = os.path.dirname(os.path.dirname(folder)).replace("\\", "/")
        names = {directory: os.listdir(directory) if os.path.isdir(directory) else []}
        plan = []
        for item in manifest["items"]:
            if only is not None and item["original"] not in only:
                continue
            move, present, taken, missing = [], [], [], []
            for index, entry in enumerate(item["files"]):
                place = self.place_of(manifest, item, index, directory, layout)
                if place not in names:
                    names[place] = listing(place)
                staged, original = os.path.join(folder, entry["staged"]), f"{place}/{entry['name']}"
                if os.path.lexists(staged):
                    (taken if exists_fold(place, entry["name"], names[place]) else move).append((staged, original))
                elif exists_fold(place, entry["name"], names[place]):
                    present.append(original)
                else:
                    missing.append(original)
            plan.append({"item": item, "move": move, "present": present, "taken": taken, "missing": missing})
        return plan

    @staticmethod
    def execute_restore(entry: dict, layout: Layout) -> list[tuple[str, str]]:
        done: list[tuple[str, str]] = []
        try:
            for staged, original in entry["move"]:
                if os.path.dirname(original) == companion_dir(entry["item"]["original"], layout):
                    prepare(entry["item"]["original"], layout)
                os.makedirs(os.path.dirname(original), exist_ok=True)
                move_file(staged, original)
                done.append((staged, original))
        except (OSError, DetailError) as problem:
            for staged, original in reversed(done):
                try:
                    move_file(original, staged)
                except (OSError, DetailError):
                    pass
            raise DetailError("io_error", f"A file could not be restored: {problem}", 500) from None
        return done

    def undo(self, batch_id: str, roots: list[str], layout: Layout) -> tuple[list[str], list[str]]:
        """Restore a whole batch or nothing. Returns the original model paths restored and the paths of restored files."""
        self.purge_expired(roots)
        with self.lock:
            known = batch_id in self.index
            was_expired = batch_id in self.expired
        if not known:
            if was_expired:
                raise DetailError("expired", "Undo window expired", 404)
            raise DetailError("unknown_batch", "Unknown batch id", 404)
        folders = self.folders_of(batch_id)
        plans = []
        for folder in folders:
            manifest = read_manifest(folder, roots)
            if manifest is None:
                raise DetailError("not_restorable", "This batch cannot be restored.", 404)
            plans.append((folder, manifest, self.plan_restore(folder, manifest, layout)))
        entries = [entry for _, _, plan in plans for entry in plan]
        if any(entry["taken"] for entry in entries):
            raise DetailError("target_occupied", "Target path occupied", 404)
        if not any(model_back(entry) for entry in entries):
            raise DetailError("not_restorable", "This batch cannot be restored.", 404)
        done_all: list[tuple[str, str]] = []
        try:
            for entry in entries:
                done_all += self.execute_restore(entry, layout)
        except DetailError:
            for staged, original in reversed(done_all):
                try:
                    move_file(original, staged)
                except (OSError, DetailError):
                    pass
            raise
        restored = [entry["item"]["original"] for entry in entries if os.path.lexists(entry["item"]["original"])]
        for folder, _, _ in plans:
            try:
                os.remove(os.path.join(folder, "manifest.json"))
            except OSError:
                pass
            self.remove_folder(folder)
        self.forget(batch_id)
        return restored, [original for _, original in done_all]
