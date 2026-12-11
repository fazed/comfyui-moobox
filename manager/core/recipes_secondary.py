"""Recipes secondary: reconnect suggestions, reconnect and restore of one entry, re-match (one, bulk, global), re-import, duplicates and batch import.

No aiohttp or ComfyUI imports. Every write goes through the recipes lane and the writer: the record is read immediately before the write, unknown keys and
their order stay, the file is replaced atomically, and a file that is not a JSON object is never overwritten.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import os
import re
import uuid
from dataclasses import dataclass, field

from . import genmeta
from .fsops import resolve_reference
from .library import MODEL_EXTENSIONS, GGUF
from .natural import natural_key
from .recipes import Matcher, SUFFIX, entry_fingerprint, invalid, not_found, preview_link
from .sidecar import DetailError, atomic_write, dumps

LIBRARY = {"lora": "loras", "checkpoint": "checkpoints"}
SUGGESTIONS = 10
MIN_SIMILARITY = 0.34
KEPT_SECONDS = 60
BATCH_KEPT_SECONDS = 600
MAX_L4 = 500
MAX_ITEMS = 500
MAX_FOLDER_FILES = 5000
BATCH_LISTED = 500
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".webp")
TOKENS = re.compile(r"[a-z]+|\d+")
ALNUM = re.compile(r"[^a-z0-9]")
BUSY_TEXT = "Recipe rematch already in progress"


def tokens(text) -> set[str]:
    return set(TOKENS.findall(str(text or "").lower()))


def similarity(first, second) -> float:
    one, two = tokens(first), tokens(second)
    return len(one & two) / len(one | two) if one and two else 0.0


def strip_extension(name: str) -> str:
    lowered = name.lower()
    for extension in (*MODEL_EXTENSIONS, GGUF):
        if lowered.endswith(extension):
            return name[: -len(extension)]
    return name


def busy(message: str = BUSY_TEXT) -> DetailError:
    return invalid(message, "busy", 409)


@dataclass
class Rematch:
    total: int
    status: str = "started"
    current: int = 0
    recipe_name: str = ""
    counts: dict = field(default_factory=lambda: {"matched_entries": 0, "matched_recipes": 0, "unresolved_entries": 0, "unresolved_recipes": 0, "skipped": 0, "errors": 0})
    l4: list = field(default_factory=list)
    error: str | None = None
    cancel: bool = False
    done_at: float | None = None
    task: asyncio.Task | None = None

    def view(self) -> dict:
        answer = {"status": self.status, "current": self.current, "total": self.total, "recipe_name": self.recipe_name, **self.counts, "l4_matches": self.l4[:MAX_L4]}
        if self.error:
            answer["error"] = self.error
        return answer


@dataclass
class BatchItem:
    source: str
    kind: str
    status: str = "pending"
    error: str | None = None
    recipe_name: str | None = None
    recipe_id: str | None = None


@dataclass
class Batch:
    operation_id: str
    items: list[BatchItem]
    tags: list[str]
    skip_no_metadata: bool
    status: str = "pending"
    current: str = ""
    cancel: bool = False
    done_at: float | None = None
    task: asyncio.Task | None = None
    note: str = ""

    def view(self) -> dict:
        counts = {name: sum(item.status == name for item in self.items) for name in ("success", "failed", "skipped")}
        done = sum(counts.values())
        total = len(self.items)
        started = [(index, item) for index, item in enumerate(self.items) if item.status != "pending"]
        listed = self.items if total <= BATCH_LISTED else None
        shown = list(enumerate(self.items)) if listed is not None else (started[-BATCH_LISTED:] or list(enumerate(self.items))[:BATCH_LISTED])
        answer = {"operation_id": self.operation_id, "total": total, "completed": done, **counts, "current_item": self.note or self.current, "status": self.status,
                  "progress_percent": round(done * 100 / total, 1) if total else 0, "items": [{"id": str(index), "source": item.source, "item_type": item.kind, "status": item.status,
                                                                                               "error_message": item.error, "recipe_name": item.recipe_name, "recipe_id": item.recipe_id} for index, item in shown]}
        if listed is None:
            answer["items_truncated"] = True
        return answer


class RecipeSecondary:
    def __init__(self, recipes, analysis, fileops):
        self.recipes, self.analysis, self.fileops = recipes, analysis, fileops
        self.rematch: Rematch | None = None
        self.batches: dict[str, Batch] = {}
        self.after_recipe = None
        self.before_item = None

    @property
    def clock(self):
        return self.recipes.clock

    # ------------------------------------------------------------------ candidates and suggestions

    async def candidates(self, library: str, reachable_only: bool = True) -> list:
        settings = await self.recipes.library.settings.get()
        roots = [root.path for root in self.recipes.library.roots(settings)[library]]
        missing = {path for path in roots if not os.path.isdir(path)} if reachable_only else set()
        rows = await self.recipes.library.read(lambda c: c.execute(
            "SELECT file_path, root, stem, folder, model_name, base_model, sha256, autov3, civ_id, civ_model_id, preview_path, preview_mtime_ns, json_extract(item, '$.civitai.name') AS version_name "
            "FROM models WHERE library = ? ORDER BY path_lower", (library,)).fetchall())
        return [row for row in rows if row["root"] not in missing]

    @staticmethod
    def target_names(rows: list) -> dict[str, str]:
        counts: dict[str, int] = {}
        for row in rows:
            counts[row["stem"].casefold()] = counts.get(row["stem"].casefold(), 0) + 1
        names = {}
        for row in rows:
            names[row["file_path"]] = row["stem"] if counts[row["stem"].casefold()] == 1 else f"{row['folder']}/{row['stem']}"
        return names

    def suggestion(self, row, names: dict, reason: str, score: float) -> dict:
        return {"file_name": row["stem"], "file_path": row["file_path"], "model_name": row["model_name"], "base_model": row["base_model"], "preview_url": preview_link(row["preview_path"], row["preview_mtime_ns"]) if row["preview_path"] else "",
                "hash": row["sha256"] or "", "score": round(min(score, 1.0), 3), "match_reason": reason, "target_name": names[row["file_path"]]}

    async def suggestions(self, kind: str, recipe_id: str, index: int | None, query: str | None) -> dict:
        row = await self.recipes.require(recipe_id)
        stored = json.loads(row["record"])
        entry = self.entry_of(stored, kind, index)
        rows = await self.candidates(LIBRARY[kind])
        names = self.target_names(rows)
        found = []
        text = (query or "").strip()
        for model in rows:
            if text:
                lowered = text.casefold()
                if lowered in model["stem"].casefold():
                    found.append(self.suggestion(model, names, "similar_filename", len(text) / len(model["stem"])))
                elif lowered in (model["model_name"] or "").casefold():
                    found.append(self.suggestion(model, names, "similar_name", len(text) / len(model["model_name"])))
                continue
            best = self.best_reason(entry, model, kind)
            if best:
                found.append(self.suggestion(model, names, *best))
        found.sort(key=lambda item: (-item["score"], item["target_name"]))
        return {"suggestions": found[:SUGGESTIONS]}

    @staticmethod
    def best_reason(entry: dict, model, kind: str):
        sha = (entry.get("hash") or "").strip().lower() if isinstance(entry.get("hash"), str) else ""
        if sha and (sha == (model["sha256"] or "") or (len(sha) == 10 and (model["sha256"] or "").startswith(sha)) or (model["autov3"] and sha == model["autov3"])):
            return "same_hash", 1.0
        version = entry.get("modelVersionId") or (entry.get("id") if kind == "checkpoint" else 0)
        if isinstance(version, int) and not isinstance(version, bool) and version > 0 and version == model["civ_id"]:
            return "same_version", 0.95
        name = entry.get("file_name") or (entry.get("name") if kind == "checkpoint" else "")
        by_file = similarity(name, model["stem"])
        by_name = similarity(entry.get("modelName"), model["model_name"])
        options = []
        if by_file >= MIN_SIMILARITY:
            options.append(("similar_filename", 0.5 + 0.4 * by_file))
        if by_name >= MIN_SIMILARITY:
            options.append(("similar_name", 0.3 + 0.4 * by_name))
        return max(options, key=lambda item: item[1]) if options else None

    @staticmethod
    def entry_of(stored: dict, kind: str, index: int | None) -> dict:
        if kind == "lora":
            loras = stored.get("loras") or []
            if index is None or index >= len(loras):
                raise not_found_text("LoRA entry not found")
            return loras[index]
        if not isinstance(stored.get("checkpoint"), dict):
            raise invalid("This recipe has no checkpoint.", "no_checkpoint", 404)
        return stored["checkpoint"]

    # ------------------------------------------------------------------ writing one record

    def write_sync(self, row, root: str, mutate):
        """Read the record, let `mutate` change it, write it atomically when it did; returns what `mutate` returned."""
        data = self.recipes.read_strict(row["json_path"])
        result = mutate(data)
        if result is not False:
            data["modified"] = self.clock()
            try:
                atomic_write(row["json_path"], dumps(data))
            except OSError as error:
                raise invalid(f"The recipe could not be written: {error}", "storage_error", 500) from None
            self.recipes.index_paths([row["json_path"]], root)
        return result

    async def edit(self, recipe_id: str, mutate):
        row = await self.recipes.require(recipe_id)
        root = await self.recipes.need_root()
        await self.recipes.acquire()
        try:
            async with self.recipes.lock(recipe_id):
                return await asyncio.to_thread(self.write_sync, row, root, mutate)
        finally:
            self.recipes.lane.release()

    async def entry_answer(self, recipe_id: str, kind: str, index: int | None) -> dict:
        row = await self.recipes.require(recipe_id)
        item = await self.recipes.answer(lambda c, m: self.recipes.item_of(row, m))
        return item["loras"][index] if kind == "lora" else item["checkpoint"]

    # ------------------------------------------------------------------ reconnect and restore

    def resolve(self, rows: list, target: str, kind: str):
        text = strip_extension(target.strip().replace("\\", "/"))
        if "/" in text:
            folder, _, stem = text.rpartition("/")
            same = [row for row in rows if row["folder"] == folder and row["stem"] == stem] or [row for row in rows if row["folder"].casefold() == folder.casefold() and row["stem"].casefold() == stem.casefold()]
        else:
            stem = text
            same = [row for row in rows if row["stem"] == stem] or [row for row in rows if row["stem"].casefold() == stem.casefold()]
        word = "LoRA" if kind == "lora" else "checkpoint"
        if not same:
            raise invalid(f"Local {word} not found with name: {target.strip()}", "target_not_found", 404)
        if len(same) > 1:
            names = self.target_names(rows)
            raise invalid(f"Several {word}s are named {stem}; use folder/name: {', '.join(sorted(names[row['file_path']] for row in same))}.", "ambiguous_target", 400)
        return same[0]

    @staticmethod
    def lora_rewrite(entry: dict, model) -> dict:
        snapshot = entry.get("reconnectSnapshot") if isinstance(entry.get("reconnectSnapshot"), dict) else {key: value for key, value in entry.items() if key != "reconnectSnapshot"}
        new = dict(entry)
        new.update(file_name=model["stem"], hash=model["sha256"], modelVersionId=model["civ_id"] or 0, modelName=model["model_name"], modelVersionName=model["version_name"] or "", isDeleted=False, hashInvalid=False)
        new["reconnectSnapshot"] = snapshot
        return new

    @staticmethod
    def checkpoint_rewrite(entry: dict, model) -> dict:
        snapshot = entry.get("reconnectSnapshot") if isinstance(entry.get("reconnectSnapshot"), dict) else {key: value for key, value in entry.items() if key != "reconnectSnapshot"}
        new = dict(entry)
        new.update(file_name=model["stem"], name=model["model_name"], modelName=model["model_name"], hash=model["sha256"], modelVersionId=model["civ_id"] or 0, id=model["civ_id"] or 0,
                   modelId=model["civ_model_id"], modelVersionName=model["version_name"] or "", version=model["version_name"] or "", baseModel=model["base_model"], isDeleted=False, hashInvalid=False)
        new["reconnectSnapshot"] = snapshot
        return new

    async def ensure_hash(self, model):
        if model["sha256"]:
            return model
        row = await self.fileops.detail.lookup(None, model["file_path"])
        return {**dict(model), "sha256": await self.fileops.detail.compute_hash(row)}

    async def reconnect(self, kind: str, body) -> dict:
        if not isinstance(body, dict):
            raise invalid("The request body is not valid JSON.")
        recipe_id, target = body.get("recipe_id"), body.get("target_name")
        index = body.get("lora_index")
        if not isinstance(recipe_id, str) or not recipe_id:
            raise invalid("recipe_id is required.")
        if kind == "lora" and (isinstance(index, bool) or not isinstance(index, int) or index < 0):
            raise invalid("lora_index must be a whole number of 0 or more.")
        if not isinstance(target, str) or not target.strip():
            raise invalid("target_name is required.")
        row = await self.recipes.require(recipe_id)
        stored = json.loads(row["record"])
        self.entry_of(stored, kind, index if kind == "lora" else None)
        model = await self.ensure_hash(self.resolve(await self.candidates(LIBRARY[kind], False), target, kind))
        rewrite = self.lora_rewrite if kind == "lora" else self.checkpoint_rewrite

        def mutate(data: dict):
            if kind == "lora":
                loras = data.get("loras")
                if not isinstance(loras, list) or index >= len(loras) or not isinstance(loras[index], dict):
                    raise not_found_text("LoRA entry not found")
                loras[index] = rewrite(loras[index], model)
            else:
                if not isinstance(data.get("checkpoint"), dict):
                    raise invalid("This recipe has no checkpoint.", "no_checkpoint", 404)
                data["checkpoint"] = rewrite(data["checkpoint"], model)
        await self.edit(recipe_id, mutate)
        answer = {f"updated_{'lora' if kind == 'lora' else 'checkpoint'}": await self.entry_answer(recipe_id, kind, index)}
        recipe_base, model_base = (stored.get("base_model") or "").strip(), (model["base_model"] or "").strip()
        if recipe_base and model_base and recipe_base.casefold() != model_base.casefold():
            answer["base_model_mismatch"] = {"recipe_base_model": recipe_base, f"{'lora' if kind == 'lora' else 'checkpoint'}_base_model": model_base}
        return answer

    async def restore(self, kind: str, body) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("recipe_id"), str):
            raise invalid("recipe_id is required.")
        index = body.get("lora_index")
        if kind == "lora" and (isinstance(index, bool) or not isinstance(index, int) or index < 0):
            raise invalid("lora_index must be a whole number of 0 or more.")
        recipe_id = body["recipe_id"]
        row = await self.recipes.require(recipe_id)
        self.entry_of(json.loads(row["record"]), kind, index if kind == "lora" else None)

        def put_back(entry: dict) -> dict:
            snapshot = entry.get("reconnectSnapshot")
            if not isinstance(snapshot, dict):
                raise invalid("Nothing to restore for this entry.", "nothing_to_restore", 400)
            restored = dict(snapshot)
            for key in ("strength", "exclude"):
                if key not in restored and key in entry:
                    restored[key] = entry[key]
            restored.pop("reconnectSnapshot", None)
            return restored

        def mutate(data: dict):
            if kind == "lora":
                loras = data.get("loras")
                if not isinstance(loras, list) or index >= len(loras) or not isinstance(loras[index], dict):
                    raise not_found_text("LoRA entry not found")
                loras[index] = put_back(loras[index])
            else:
                if not isinstance(data.get("checkpoint"), dict):
                    raise invalid("This recipe has no checkpoint.", "no_checkpoint", 404)
                data["checkpoint"] = put_back(data["checkpoint"])
        await self.edit(recipe_id, mutate)
        return {f"updated_{'lora' if kind == 'lora' else 'checkpoint'}": await self.entry_answer(recipe_id, kind, index)}

    # ------------------------------------------------------------------ re-match

    def rematch_sync(self, row, relaxed: bool, root: str) -> dict:
        """The rule for one recipe, in a worker thread: counts, the level-4 matches and the changed record, written once."""
        counts = {"matched_entries": 0, "matched_recipes": 0, "unresolved_entries": 0, "unresolved_recipes": 0, "skipped": 0, "errors": 0}
        l4: list[dict] = []
        connection = self.recipes.library.database.connect()
        try:
            data = self.recipes.read_strict(row["json_path"])
            matchers = {"loras": Matcher(connection, "loras"), "checkpoints": Matcher(connection, "checkpoints")}
            models = {library: connection.execute(
                "SELECT file_path, root, stem, folder, model_name, base_model, sha256, civ_id, civ_model_id, json_extract(item, '$.civitai.name') AS version_name FROM models WHERE library = ?", (library,)).fetchall()
                for library in ("loras", "checkpoints")}
            changed = False

            def stem_match(name: str, library: str):
                base = strip_extension(name or "")
                if not base:
                    return None
                tests = [lambda stem: stem.casefold() == base.casefold()]
                if relaxed:
                    tests.append(lambda stem: ALNUM.sub("", stem.casefold()) == ALNUM.sub("", base.casefold()))
                for test in tests:
                    found = [model for model in models[library] if test(model["stem"])]
                    if len(found) == 1:
                        return found[0]
                    if len(found) > 1:
                        return None
                return None

            def handle(entry: dict, library: str, kind: str, index):
                nonlocal changed
                sha = entry.get("hash").strip().lower() if isinstance(entry.get("hash"), str) else ""
                version = entry.get("modelVersionId") if isinstance(entry.get("modelVersionId"), int) and not isinstance(entry.get("modelVersionId"), bool) and entry["modelVersionId"] > 0 else 0
                present = matchers[library].find(sha, version) is not None
                flagged = entry.get("isDeleted") is True or entry.get("hashInvalid") is True
                if present:
                    if flagged:
                        entry["isDeleted"], entry["hashInvalid"] = False, False
                        counts["matched_entries"] += 1
                        changed = True
                    return entry
                if not (relaxed or flagged):
                    return entry
                name = entry.get("file_name") or (entry.get("name") if kind == "checkpoint" else "")
                model = stem_match(name if isinstance(name, str) else "", library)
                if model is None:
                    counts["unresolved_entries"] += 1
                    return entry
                new = (self.lora_rewrite if kind == "lora" else self.checkpoint_rewrite)(entry, model)
                match = {"recipe_id": row["id"], "type": kind, "entry": name, "file_name": model["stem"]}
                if kind == "lora":
                    match["lora_index"] = index
                l4.append(match)
                counts["matched_entries"] += 1
                changed = True
                return new

            loras = data.get("loras")
            if isinstance(loras, list):
                for index, entry in enumerate(loras):
                    if isinstance(entry, dict) and entry.get("exclude") is not True:
                        loras[index] = handle(entry, "loras", "lora", index)
            if isinstance(data.get("checkpoint"), dict):
                data["checkpoint"] = handle(data["checkpoint"], "checkpoints", "checkpoint", None)
            if changed:
                data["modified"] = self.clock()
                try:
                    atomic_write(row["json_path"], dumps(data))
                except OSError as error:
                    raise invalid(f"The recipe could not be written: {error}", "storage_error", 500) from None
                self.recipes.index_paths([row["json_path"]], root)
        finally:
            connection.close()
        counts["matched_recipes"] = 1 if counts["matched_entries"] else 0
        counts["unresolved_recipes"] = 1 if counts["unresolved_entries"] else 0
        counts["skipped"] = 1 if not counts["matched_entries"] and not counts["unresolved_entries"] else 0
        return {"counts": counts, "l4": l4, "changed": changed}

    def guard_rematch(self) -> None:
        if self.rematch and self.rematch.status in ("started", "processing"):
            raise busy()
        if self.running_batch():
            raise busy("A batch import is running.")

    @staticmethod
    def relaxed_of(body) -> bool:
        if body is None:
            return False
        if not isinstance(body, dict):
            raise invalid("The request body is not valid JSON.")
        value = body.get("relaxed", False)
        if not isinstance(value, bool):
            raise invalid("relaxed must be true or false.")
        return value

    async def rematch_one(self, recipe_id: str, relaxed: bool, root: str) -> dict:
        row = await self.recipes.require(recipe_id)
        await self.recipes.acquire()
        try:
            async with self.recipes.lock(recipe_id):
                return await asyncio.to_thread(self.rematch_sync, row, relaxed, root)
        finally:
            self.recipes.lane.release()

    async def rematch_single(self, recipe_id: str, body) -> dict:
        relaxed = self.relaxed_of(body)
        self.guard_rematch()
        root = await self.recipes.need_root()
        result = await self.rematch_one(recipe_id, relaxed, root)
        row = await self.recipes.require(recipe_id)
        item = await self.recipes.answer(lambda c, m: self.recipes.item_of(row, m))
        return {**result["counts"], "l4_matches": result["l4"], "recipe": item}

    async def rematch_bulk(self, body) -> dict:
        if not isinstance(body, dict):
            raise invalid("The request body is not valid JSON.")
        ids = body.get("recipe_ids")
        if not isinstance(ids, list) or not 1 <= len(ids) <= 1000 or not all(isinstance(item, str) for item in ids):
            raise invalid("recipe_ids must be 1 to 1000 text values.")
        relaxed = self.relaxed_of(body)
        self.guard_rematch()
        root = await self.recipes.need_root()
        totals = {"matched_entries": 0, "matched_recipes": 0, "unresolved_entries": 0, "unresolved_recipes": 0, "skipped": 0, "errors": 0}
        l4, changed = [], []
        for recipe_id in ids:
            try:
                result = await self.rematch_one(recipe_id, relaxed, root)
            except DetailError:
                totals["errors"] += 1
                continue
            for key, value in result["counts"].items():
                totals[key] += value
            l4.extend(result["l4"])
            if result["changed"]:
                row = await self.recipes.require(recipe_id)
                changed.append(await self.recipes.answer(lambda c, m, row=row: self.recipes.item_of(row, m)))
        return {**totals, "total": len(ids), "l4_matches": l4, "recipes": changed}

    async def rematch_start(self, body) -> dict:
        relaxed = self.relaxed_of(body)
        self.guard_rematch()
        root = await self.recipes.need_root()
        await self.recipes.library.ensure()
        await self.recipes.ensure_scanned()
        rows = await self.recipes.library.read(lambda c: c.execute("SELECT id, json_path, title FROM recipes").fetchall())
        rows.sort(key=lambda row: natural_key(row["json_path"][len(root) + 1:]))
        run = self.rematch = Rematch(total=len(rows))
        run.task = asyncio.create_task(self.rematch_run(run, rows, relaxed, root))
        return {}

    async def rematch_run(self, run: Rematch, rows: list, relaxed: bool, root: str) -> None:
        try:
            for index, row in enumerate(rows):
                if run.cancel:
                    run.status = "cancelled"
                    break
                run.status, run.recipe_name = "processing", row["title"]
                try:
                    result = await self.rematch_one(row["id"], relaxed, root)
                    for key, value in result["counts"].items():
                        run.counts[key] += value
                    run.l4.extend(result["l4"])
                except DetailError as error:
                    if error.code != "not_found":
                        run.counts["errors"] += 1
                run.current = index + 1
                run.recipe_name = rows[index + 1]["title"] if index + 1 < len(rows) else ""
                if self.after_recipe:
                    await self.after_recipe(index + 1)
            else:
                run.status = "completed"
            if run.status == "cancelled":
                run.recipe_name = ""
        except Exception as error:
            run.status, run.error = "error", str(error) or type(error).__name__
        run.recipe_name = "" if run.status != "processing" else run.recipe_name
        run.done_at = self.clock()

    def rematch_progress(self) -> dict:
        run = self.rematch
        if run is None or (run.done_at is not None and self.clock() - run.done_at > KEPT_SECONDS):
            raise invalid("No rematch in progress", "no_rematch", 404)
        return {"progress": run.view()}

    def rematch_cancel(self) -> dict:
        self.rematch_progress()
        run = self.rematch
        if run.status in ("started", "processing"):
            run.cancel = True
        return {}

    # ------------------------------------------------------------------ re-import

    async def reimport(self, recipe_id: str) -> dict:
        if (self.rematch and self.rematch.status in ("started", "processing")) or self.running_batch():
            raise busy("Another recipe operation is running.")
        row = await self.recipes.require(recipe_id)
        root = await self.recipes.need_root()
        old = json.loads(row["record"])
        temp, meta, level, delete_temp, channel = await self.reimport_source(row, old)
        try:
            answer = await self.analysis.analyze(temp, channel, meta, level)
            if answer.get("error") or (not answer.get("loras") and not answer.get("checkpoint") and not {key for key in (answer.get("gen_params") or {}) if key != "size"}):
                raise invalid("The source holds no generation data.", "no_metadata", 400)
            return await self.replace_recipe(row, old, answer, temp, root)
        finally:
            if delete_temp:
                self.analysis.remove(temp)

    async def reimport_source(self, row, old: dict):
        source = (old.get("source_path") or "").strip()
        if source.lower().startswith(("http://", "https://")):
            temp, meta, level = await self.analysis.fetch_url(source)
            return temp, meta, level, True, "url"
        if source:
            roots = self.recipes.library_roots(await self.recipes.library.settings.get())
            try:
                return await self.analysis.local_path(await asyncio.to_thread(resolve_reference, roots, source)), None, None, False, "local"
            except DetailError as error:
                if error.code not in ("not_found",):
                    raise
        media = row["media_path"]
        if media and media.lower().endswith(IMAGE_EXTENSIONS):
            return media, None, None, False, "local"
        raise invalid("Recipe has no re-importable source", "no_source", 400)

    async def replace_recipe(self, row, old: dict, answer: dict, temp: str, root: str) -> dict:
        found = await asyncio.to_thread(genmeta.read_image, temp)
        data, _, _ = await asyncio.to_thread(self.analysis.encode_preview, temp, found.get("parameters"), found.get("prompt"), found.get("workflow"))
        directory = os.path.dirname(row["json_path"])
        new_id, now = str(uuid.uuid4()), self.clock()
        loras = [self.analysis.reduce_lora(entry) for entry in answer.get("loras") or [] if isinstance(entry, dict)]
        settings = await self.recipes.library.settings.get()
        record = {"id": new_id, "file_path": f"{new_id}.webp", "title": old["title"], "modified": now, "created_date": row["created"], "base_model": answer.get("base_model") or "", "loras": loras,
                  "checkpoint": self.analysis.reduce_checkpoint(answer.get("checkpoint")), "gen_params": answer.get("gen_params") if isinstance(answer.get("gen_params"), dict) else {}, "tags": old["tags"],
                  "favorite": old["favorite"], "fingerprint": entry_fingerprint(loras), "source_path": self.recipes.source_reference(settings, old["source_path"]), "preview_nsfw_level": old["preview_nsfw_level"],
                  "has_workflow": found.get("workflow") is not None}
        await self.recipes.acquire()
        try:
            def write():
                media, json_path = f"{directory}/{new_id}.webp", f"{directory}/{new_id}{SUFFIX}"
                try:
                    atomic_write(media, data)
                    atomic_write(json_path, dumps(record))
                except OSError as error:
                    for path in (media, json_path):
                        self.analysis.remove(path)
                    raise invalid(f"The recipe could not be saved: {error}", "io_error", 500) from None
                self.recipes.index_paths([json_path], root)
                try:
                    batch_id, staged = self.recipes.stage_sync([row], settings["trash_retention_days"], [root, *self.fileops.all_root_paths(settings)], root)
                except Exception as error:
                    raise invalid(f"The new recipe {new_id} was saved but the old one could not be moved: {error}", "io_error", 500) from None
                if batch_id is None:
                    raise invalid(f"The new recipe {new_id} was saved but the old one could not be moved.", "io_error", 500)
                return batch_id
            batch_id = await asyncio.to_thread(write)
        finally:
            self.recipes.lane.release()
        return {"old_recipe_id": row["id"], "recipe_id": new_id, "loras_count": len(loras), "batch_id": batch_id}

    # ------------------------------------------------------------------ duplicates

    async def duplicates(self, include_prompt: bool) -> dict:
        root = await self.recipes.root()
        if root is None:
            return {"duplicate_groups": []}
        await self.recipes.library.ensure()
        await self.recipes.ensure_scanned()
        rows = await self.recipes.library.read(lambda c: c.execute("SELECT id, title, media_path, media_mtime_ns, modified, created, lora_count, fingerprint, record FROM recipes").fetchall())
        settings = await self.recipes.library.settings.get()
        members = []
        for row in rows:
            stored = json.loads(row["record"])
            prompt = stored["gen_params"].get("prompt") if isinstance(stored["gen_params"].get("prompt"), str) else ""
            members.append((row, self.recipes.source_reference(settings, stored["source_path"].strip()), " ".join(prompt.split()).casefold()))
        members.sort(key=lambda item: (-item[0]["modified"], item[0]["id"]))
        item_of = lambda row: {"id": row["id"], "title": row["title"], "file_url": preview_link(row["media_path"], row["media_mtime_ns"]), "modified": row["modified"], "created_date": row["created"], "lora_count": row["lora_count"]}
        by_print: dict[str, list] = {}
        by_source: dict[str, list] = {}
        for row, source, prompt in members:
            if row["fingerprint"]:
                key = f"fp:{row['fingerprint']}" + (f"#{hashlib.sha256(prompt.encode()).hexdigest()[:12]}" if include_prompt else "")
                by_print.setdefault(key, []).append(row)
            if source:
                by_source.setdefault(f"src:{source}", []).append(row)
        groups = [{"type": "fingerprint", "key": key, "fingerprint": rows_[0]["fingerprint"], "count": len(rows_), "recipes": [item_of(row) for row in rows_]} for key, rows_ in by_print.items() if len(rows_) > 1]
        groups.sort(key=lambda group: (-group["count"], group["key"]))
        sources = [{"type": "source_path", "key": key, "fingerprint": "", "count": len(rows_), "recipes": [item_of(row) for row in rows_]} for key, rows_ in by_source.items() if len(rows_) > 1]
        sources.sort(key=lambda group: (-group["count"], group["key"]))
        return {"duplicate_groups": groups + sources}

    # ------------------------------------------------------------------ batch import

    def running_batch(self) -> bool:
        return any(batch.status in ("pending", "running") for batch in self.batches.values())

    def forget_old_batches(self) -> None:
        for key in [key for key, batch in self.batches.items() if batch.done_at is not None and self.clock() - batch.done_at > BATCH_KEPT_SECONDS]:
            del self.batches[key]

    @staticmethod
    def batch_options(body) -> tuple[list[str], bool]:
        tags = body.get("tags", [])
        if not isinstance(tags, list) or len(tags) > 50 or not all(isinstance(tag, str) for tag in tags):
            raise invalid("tags must be at most 50 text values.")
        seen, clean = set(), []
        for tag in tags:
            tag = tag.strip()
            if tag and tag.casefold() not in seen:
                seen.add(tag.casefold())
                clean.append(tag)
        skip = body.get("skip_no_metadata", True)
        if not isinstance(skip, bool):
            raise invalid("skip_no_metadata must be true or false.")
        return clean, skip

    async def batch_start(self, body) -> dict:
        if not isinstance(body, dict):
            raise invalid("The request body is not valid JSON.")
        items = body.get("items")
        if not isinstance(items, list) or not 1 <= len(items) <= MAX_ITEMS:
            raise invalid("items must list 1 to 500 sources.")
        clean = []
        for item in items:
            if not isinstance(item, dict) or item.get("type") not in ("url", "local_path") or not isinstance(item.get("source"), str):
                raise invalid("Every item needs a source and the type url or local_path.")
            source = item["source"]
            if item["type"] == "url" and (len(source) > 2000 or not re.match(r"^https?://", source, re.I)):
                raise invalid("A url item needs an http or https address of at most 2000 characters.")
            if item["type"] == "local_path" and not 1 <= len(source) <= 4096:
                raise invalid("A local_path item needs a path of at most 4096 characters.")
            clean.append(BatchItem(source, item["type"]))
        tags, skip = self.batch_options(body)
        return await self.register(clean, tags, skip, None)

    async def batch_directory(self, body) -> dict:
        if not isinstance(body, dict) or not isinstance(body.get("directory"), str):
            raise invalid("directory is required.")
        recursive = body.get("recursive", True)
        if not isinstance(recursive, bool):
            raise invalid("recursive must be true or false.")
        tags, skip = self.batch_options(body)
        text = body["directory"].strip()
        path = self.analysis.plain_path(text.replace("\\", "/")) if text else None
        if not path:
            raise invalid("directory is required.")
        if not await asyncio.to_thread(os.path.isdir, path):
            raise invalid(f"Directory not found: {text}", "invalid_path", 400)
        return await self.register([], tags, skip, (path, recursive))

    async def register(self, items: list, tags: list, skip: bool, folder) -> dict:
        await self.recipes.need_root()
        self.forget_old_batches()
        if self.running_batch():
            raise busy("A batch import is already running.")
        if self.rematch and self.rematch.status in ("started", "processing"):
            raise busy()
        batch = Batch(uuid.uuid4().hex, items, tags, skip)
        self.batches[batch.operation_id] = batch
        batch.task = asyncio.create_task(self.batch_run(batch, folder))
        return {"operation_id": batch.operation_id}

    @staticmethod
    def list_folder(path: str, recursive: bool) -> tuple[list[str], bool]:
        found, seen = [], set()

        def walk(directory: str):
            real = os.path.realpath(directory)
            if real in seen:
                return
            seen.add(real)
            try:
                entries = sorted(os.scandir(directory), key=lambda entry: natural_key(entry.name))
            except OSError:
                return
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                if entry.is_dir() and recursive:
                    walk(entry.path)
                elif entry.is_file() and entry.name.lower().endswith(IMAGE_EXTENSIONS):
                    found.append(entry.path.replace("\\", "/"))
        walk(path)
        found.sort(key=lambda item: natural_key(item[len(path):].lstrip("/\\")))
        return found[:MAX_FOLDER_FILES], len(found) > MAX_FOLDER_FILES

    async def batch_run(self, batch: Batch, folder) -> None:
        try:
            if folder:
                paths, more = await asyncio.to_thread(self.list_folder, *folder)
                batch.items = [BatchItem(path, "local_path") for path in paths]
                batch.note = f"Only the first {MAX_FOLDER_FILES} images were imported." if more else ""
            batch.status = "running"
            for index, item in enumerate(batch.items):
                if batch.cancel:
                    batch.status = "cancelled"
                    break
                item.status, batch.current = "processing", item.source
                if self.before_item:
                    await self.before_item(index)
                await self.batch_item(batch, item)
            else:
                batch.status = "completed"
        except Exception as error:
            batch.status = "completed"
            batch.note = str(error) or type(error).__name__
        batch.current = ""
        batch.done_at = self.clock()

    @staticmethod
    def title_of(answer: dict, item: BatchItem) -> str:
        prompt = (answer.get("gen_params") or {}).get("prompt") if isinstance(answer.get("gen_params"), dict) else None
        words = prompt.split()[:10] if isinstance(prompt, str) else []
        if words:
            return " ".join(words)
        name = item.source.split("?")[0].rstrip("/").rsplit("/", 1)[-1].replace("\\", "/").rsplit("/", 1)[-1]
        stem = os.path.splitext(name)[0]
        return stem or "Imported recipe"

    async def batch_item(self, batch: Batch, item: BatchItem) -> None:
        temp, delete_temp = None, False
        try:
            if item.kind == "url":
                temp, meta, level = await self.analysis.fetch_url(item.source)
                delete_temp = True
                answer = await self.analysis.analyze(temp, "url", meta, level)
            else:
                temp = await self.analysis.local_path(item.source)
                answer = await self.analysis.analyze(temp, "local")
            empty = answer.get("error") or (not answer.get("loras") and not answer.get("checkpoint") and not {key for key in (answer.get("gen_params") or {}) if key != "size"})
            if empty and batch.skip_no_metadata:
                item.status, item.error = "skipped", "No generation data"
                return
            metadata = {} if answer.get("error") else {key: answer[key] for key in ("loras", "checkpoint", "base_model", "gen_params", "preview_nsfw_level") if key in answer}
            metadata["source_path"] = item.source
            title = self.title_of(answer, item)
            saved = await self.analysis.save({"name": title, "tags": list(batch.tags), "metadata": metadata}, temp, False)
            item.status, item.recipe_id, item.recipe_name = "success", saved["recipe_id"], title
        except DetailError as error:
            item.status, item.error = "failed", str(error)
        except Exception as error:
            item.status, item.error = "failed", str(error) or type(error).__name__
        finally:
            if delete_temp:
                self.analysis.remove(temp)

    def batch_progress(self, operation_id) -> dict:
        if not isinstance(operation_id, str) or not operation_id:
            raise invalid("operation_id is required.")
        self.forget_old_batches()
        batch = self.batches.get(operation_id)
        if batch is None:
            raise not_found()
        return {"progress": batch.view()}

    def batch_cancel(self, body) -> dict:
        operation_id = body.get("operation_id") if isinstance(body, dict) else None
        if not isinstance(operation_id, str) or not operation_id:
            raise invalid("operation_id is required.")
        self.forget_old_batches()
        batch = self.batches.get(operation_id)
        if batch is None:
            raise not_found()
        if batch.status in ("pending", "running"):
            batch.cancel = True
        return {}

    async def close(self) -> None:
        tasks = [task for task in ([self.rematch.task] if self.rematch else []) + [batch.task for batch in self.batches.values()] if task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


def not_found_text(message: str) -> DetailError:
    return DetailError("not_found", message, 404)

