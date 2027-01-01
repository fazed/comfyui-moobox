"""The tools of the chat assistant: definitions, argument checks, library-relative paths, reduced results and the confirm text.

Every tool runs through the service method of the route it names, with that route's validation, locks, lanes and operation log. Paths towards
the provider are `<library>:<relative path>`; no result carries an absolute path. No aiohttp or ComfyUI imports.
"""
from __future__ import annotations

import json
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from . import editing, stats
from .batches import UNDO_SECONDS
from .doctor import folder_namer
from .fsops import reference
from .listing import ParamError
from .sidecar import DetailError

READ, WRITE = "read", "write"
LIBRARY_NAMES = ("loras", "checkpoints", "embeddings", "other")
UPDATE_LIBRARIES = ("loras", "checkpoints", "embeddings")
LIST_ITEMS = 50
RESULT_CHARS = 8000
DESCRIPTION_CHARS = 2000
NAMES_SHOWN = 10
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
ABSOLUTE = re.compile(r"^(?:[A-Za-z]:[\\/]|[\\/])")
SORTS = {"name": "name", "date": "date:desc", "size": "size:desc", "usage": "usage:desc"}


class ToolError(Exception):
    """Arguments or a service refusal, answered to the model as a tool error and shown as a failed row."""


class Params(dict):
    """A query mapping for the service methods that read request queries (`get`, `getall`)."""

    def getall(self, name: str, default=None) -> list[str]:
        value = self.get(name)
        if value is None:
            return default if default is not None else []
        return [str(item) for item in value] if isinstance(value, list) else [str(value)]


def text(**extra) -> dict:
    return {"type": "string", **extra}


def paths(maximum: int) -> dict:
    return {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": maximum, "description": "Paths as <library>:<relative path>."}


LIBRARY = {"type": "string", "enum": list(LIBRARY_NAMES)}
PATH = text(description="A model as <library>:<relative path>, for example loras:styles/alpha.safetensors.")


@dataclass(frozen=True)
class Tool:
    name: str
    kind: str
    description: str
    properties: dict = field(default_factory=dict)
    required: tuple = ()
    danger: bool = False

    def definition(self) -> dict:
        parameters = {"type": "object", "properties": self.properties, "required": list(self.required), "additionalProperties": False}
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": parameters}}


TOOLS = (
    Tool("search_models", READ, "Search the models of one library by name, base model, tags or folder.",
         {"library": LIBRARY, "search": text(), "base_model": text(), "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 20}, "folder": text(),
          "favorites_only": {"type": "boolean"}, "sort_by": {"type": "string", "enum": list(SORTS)}, "limit": {"type": "integer", "minimum": 1, "maximum": LIST_ITEMS}}, ("library",)),
    Tool("get_model", READ, "Show one model: its metadata, description, trigger words, notes and source link.", {"path": PATH}, ("path",)),
    Tool("list_folders", READ, "List the folders of one library.", {"library": LIBRARY}, ("library",)),
    Tool("library_stats", READ, "Show the collection overview and the storage numbers of all libraries."),
    Tool("find_duplicates", READ, "Find models of one library that have the same file hash.", {"library": LIBRARY}, ("library",)),
    Tool("find_name_conflicts", READ, "Find models of one library that have the same file name in different folders.", {"library": LIBRARY}, ("library",)),
    Tool("list_recipes", READ, "List or search the saved recipes.", {"search": text(), "limit": {"type": "integer", "minimum": 1, "maximum": LIST_ITEMS}}),
    Tool("get_recipe", READ, "Show one recipe: its LoRAs, checkpoint and generation parameters.", {"id": text()}, ("id",)),
    Tool("list_downloads", READ, "Show the download queue and the newest 20 finished downloads."),
    Tool("list_updates", READ, "Show the model updates found by the last update check (stored data only)."),
    Tool("run_diagnostics", READ, "Run the library health checks."),
    Tool("edit_metadata", WRITE, "Change the metadata of one model; the user confirms first.",
         {"path": PATH, "model_name": text(), "base_model": text(), "notes": text(), "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 100},
          "favorite": {"type": "boolean"}, "preview_nsfw_level": {"type": "integer", "minimum": 0, "maximum": 32}}, ("path",)),
    Tool("add_tags", WRITE, "Add tags to models; the user confirms first.", {"paths": paths(200), "tags": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 20}}, ("paths", "tags")),
    Tool("rename_model", WRITE, "Rename the file of one model; the user confirms first.", {"path": PATH, "new_file_name": text(description="The new file name without its extension.")}, ("path", "new_file_name")),
    Tool("move_models", WRITE, "Move models to a folder of their library; the user confirms first.",
         {"paths": paths(200), "target_folder": text(description="<library>:<relative folder>, or <library>: for the library folder itself.")}, ("paths", "target_folder")),
    Tool("delete_models", WRITE, "Delete models; they can be restored for a while; the user confirms first.", {"paths": paths(50)}, ("paths",), danger=True),
    Tool("exclude_models", WRITE, "Hide models from the lists (exclude: true) or list them again (exclude: false); the user confirms first.",
         {"paths": paths(200), "exclude": {"type": "boolean"}}, ("paths", "exclude")),
    Tool("fetch_metadata", WRITE, "Look models up on Civitai and store their metadata; the user confirms first.", {"paths": paths(20)}, ("paths",)),
    Tool("queue_download", WRITE, "Queue a Civitai model download; the user confirms first.",
         {"model_id": {"type": "integer", "minimum": 1}, "model_version_id": {"type": "integer", "minimum": 1}, "library": LIBRARY}),
)
BY_NAME = {tool.name: tool for tool in TOOLS}


def listing() -> list[dict]:
    return [{"name": tool.name, "kind": tool.kind, "description": tool.description} for tool in TOOLS]


def definitions() -> list[dict]:
    return [tool.definition() for tool in TOOLS]


def check_value(name: str, schema: dict, value) -> None:
    kind = schema["type"]
    valid = {"string": isinstance(value, str), "boolean": isinstance(value, bool), "array": isinstance(value, list),
             "integer": isinstance(value, int) and not isinstance(value, bool), "object": isinstance(value, dict),
             "number": isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)}[kind]
    if not valid:
        raise ToolError(f"{name} must be of type {kind}.")
    if "enum" in schema and value not in schema["enum"]:
        raise ToolError(f"{name} must be one of: {', '.join(schema['enum'])}.")
    if kind in ("integer", "number") and not schema.get("minimum", value) <= value <= schema.get("maximum", value):
        raise ToolError(f"{name} is out of range.")
    if kind == "array":
        if not schema.get("minItems", 0) <= len(value) <= schema.get("maxItems", len(value)):
            raise ToolError(f"{name} must hold {schema.get('minItems', 0)} to {schema.get('maxItems')} entries.")
        for item in value:
            check_value(name, schema["items"], item)
    if kind == "object" and "properties" in schema:
        check_object(value, schema["properties"], schema.get("required", ()), f" in {name}")


def check_object(value: dict, properties: dict, required, where: str = "") -> None:
    unknown = [key for key in value if key not in properties]
    if unknown:
        raise ToolError(f"Unknown arguments{where}: {', '.join(unknown)}.")
    missing = [key for key in required if key not in value]
    if missing:
        raise ToolError(f"Missing arguments{where}: {', '.join(missing)}.")
    for key, item in value.items():
        check_value(key, properties[key], item)


def check_arguments(tool: Tool, raw) -> dict:
    """The arguments of a call as an object matching the tool's schema; anything else is a ToolError."""
    if isinstance(raw, str):
        try:
            raw = json.loads(raw) if raw.strip() else {}
        except ValueError:
            raise ToolError("The arguments are not valid JSON.") from None
    if not isinstance(raw, dict):
        raise ToolError("The arguments must be a JSON object.")
    check_object(raw, tool.properties, tool.required)
    return raw


def split_path(value: str, folder: bool = False) -> tuple[str, str]:
    """(library, relative path) of `<library>:<relative path>`; a drive letter, a leading slash, `..` or a control character is refused."""
    library, colon, relative = value.partition(":")
    if not colon or library not in LIBRARY_NAMES:
        raise ToolError(f"{value!r} is not a path of the form <library>:<relative path> with library {', '.join(LIBRARY_NAMES)}.")
    parts = relative.split("/") if relative else []
    if CONTROL.search(relative) or "\\" in relative or ":" in relative or any(part in ("", ".", "..") for part in parts) or (not parts and not folder):
        raise ToolError(f"{value!r} is not a valid relative path.")
    return library, relative


def size_words(size: int) -> str:
    value, units, index = float(size), ("bytes", "KB", "MB", "GB", "TB"), 0
    while value >= 1024 and index < len(units) - 1:
        value /= 1024
        index += 1
    return f"{value:.0f} {units[index]}" if index == 0 or value >= 10 else f"{value:.1f} {units[index]}"


def plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def strip_html(value: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", value)).strip()


@dataclass
class Outcome:
    """What a tool gives back: the result for the model, the one-line summary for the page, and the libraries it changed."""

    result: Any
    summary: str
    libraries: list[str] = field(default_factory=list)


@dataclass
class Confirm:
    title: str
    lines: list[str]


class Tools:
    def __init__(self, library, detail, fileops, sync, downloads, recipes, updates, doctor):
        self.library, self.detail, self.fileops, self.sync = library, detail, fileops, sync
        self.downloads, self.recipes, self.updates, self.doctor = downloads, recipes, updates, doctor

    # ------------------------------------------------------------------ paths

    async def roots(self) -> dict[str, list[str]]:
        settings = await self.library.settings.get()
        return {name: [root.path for root in group] for name, group in self.library.roots(settings).items() if name in LIBRARY_NAMES}

    async def path_filter(self) -> Callable[[str], str]:
        """Replaces the folders of this computer in a text sent to the provider, also inside sentences such as check summaries and
        error texts, where `scrub` cannot see them."""
        return folder_namer(self.doctor.private_folders(await self.library.settings.get()))

    async def resolve(self, value: str):
        """(library, cache row) of a library-relative model path."""
        library, relative = split_path(value)
        for root in (await self.roots())[library]:
            try:
                return library, await self.detail.lookup(library, f"{root.rstrip('/')}/{relative}")
            except DetailError:
                continue
        raise ToolError(f"There is no model {value}.")

    async def resolve_all(self, values: list[str]) -> list[tuple[str, Any]]:
        return [await self.resolve(value) for value in dict.fromkeys(values)]

    def scrub(self, value, roots: dict[str, list[str]]):
        """A result without absolute paths: a path below a root becomes library-relative, any other absolute path or local URL is left out."""
        if isinstance(value, dict):
            cleaned = {}
            for key, item in value.items():
                item = self.scrub(item, roots)
                if item is not None:
                    cleaned[key] = item
            return cleaned
        if isinstance(value, list):
            return [item for item in (self.scrub(item, roots) for item in value) if item is not None]
        if isinstance(value, str) and ABSOLUTE.match(value):
            return reference(roots, value)
        return value

    @staticmethod
    def item(row, reference: str) -> dict:
        stored = json.loads(row["item"])
        civitai = stored.get("civitai") or {}
        return {"path": reference, "name": stored["model_name"], "file": os.path.basename(row["file_path"]), "folder": stored["folder"], "base_model": stored["base_model"],
                "tags": stored["tags"], "size": row["size"], "has_preview": bool(row["preview_path"]), "has_hash": bool(row["sha256"]), "favorite": stored["favorite"],
                "civitai_model_id": civitai.get("modelId"), "civitai_version_id": civitai.get("id")}

    @staticmethod
    def listed(item: dict, reference: str) -> dict:
        civitai = item.get("civitai") or {}
        return {"path": reference, "name": item["model_name"], "file": os.path.basename(item["file_path"]), "folder": item["folder"], "base_model": item["base_model"],
                "tags": item["tags"], "size": item["file_size"], "has_preview": bool(item.get("preview_url")), "has_hash": bool(item.get("sha256")), "favorite": item["favorite"],
                "civitai_model_id": civitai.get("modelId"), "civitai_version_id": civitai.get("id")}

    # ------------------------------------------------------------------ read tools

    async def read(self, name: str, args: dict) -> Outcome:
        try:
            return await getattr(self, f"read_{name}")(args)
        except (DetailError, ParamError) as problem:
            raise ToolError(str(problem)) from None

    async def read_search_models(self, args: dict) -> Outcome:
        query = Params(page_size=str(args.get("limit", 20)), sort_by=SORTS[args.get("sort_by", "name")])
        if args.get("search"):
            query["search"] = args["search"]
        if args.get("base_model"):
            query["base_model"] = args["base_model"]
        if args.get("tags"):
            query["tag_include"] = args["tags"]
        if args.get("folder"):
            query["folder"] = args["folder"]
        if args.get("favorites_only"):
            query["favorites_only"] = "true"
        answer = await self.library.list(args["library"], query)
        roots = await self.roots()
        items = [self.listed(item, reference(roots, item["file_path"]) or "") for item in answer["items"]]
        return Outcome({"total": answer["total"], "shown": len(items), "more": max(0, answer["total"] - len(items)), "items": items}, plural(answer["total"], "model"))

    async def read_get_model(self, args: dict) -> Outcome:
        library, row = await self.resolve(args["path"])
        data = await self.detail.sidecar_of(row)
        civitai = data.get("civitai") if isinstance(data.get("civitai"), dict) else {}
        words = civitai.get("trainedWords") if isinstance(civitai.get("trainedWords"), list) else []
        link = next((data[key] for key in ("source_url", "hf_url") if isinstance(data.get(key), str) and data[key]), "")
        if not link and row["civ_model_id"] is not None:
            link = f"https://civitai.com/models/{row['civ_model_id']}" + (f"?modelVersionId={row['civ_id']}" if row["civ_id"] is not None else "")
        result = {**self.item(row, args["path"]), "description": strip_html(self.detail.description_of(data))[:DESCRIPTION_CHARS],
                  "trigger_words": [word for word in words if isinstance(word, str)], "notes": data.get("notes") or "", "usage_tips": data.get("usage_tips") or "", "source_link": link}
        return Outcome(result, row["model_name"] or row["stem"])

    async def read_list_folders(self, args: dict) -> Outcome:
        tree = await self.library.tree(args["library"], None, False)
        folders: list[str] = []

        def walk(node: dict, prefix: str) -> None:
            for name in sorted(node):
                folders.append(prefix + name)
                walk(node[name], prefix + name + "/")
        walk(tree, "")
        return Outcome({"total": len(folders), "folders": folders[:LIST_ITEMS], "more": max(0, len(folders) - LIST_ITEMS)}, plural(len(folders), "folder"))

    async def read_library_stats(self, args: dict) -> Outcome:
        settings = await self.library.settings.get()
        result = await self.library.read(lambda connection: {"overview": stats.overview(connection, settings), "storage": stats.storage_analytics(connection, settings)})
        return Outcome(self.scrub(result, await self.roots()), "library statistics")

    async def groups(self, library: str, kind: str, label: str) -> Outcome:
        groups = await self.library.tool_list(library, kind)
        roots = await self.roots()
        reduced = [{label: group.get(label), "models": [reference(roots, item["file_path"]) for item in group["models"]]} for group in groups[:LIST_ITEMS]]
        return Outcome({"total": len(groups), "groups": reduced, "more": max(0, len(groups) - LIST_ITEMS)}, plural(len(groups), "group"))

    async def read_find_duplicates(self, args: dict) -> Outcome:
        return await self.groups(args["library"], "duplicates", "hash")

    async def read_find_name_conflicts(self, args: dict) -> Outcome:
        return await self.groups(args["library"], "conflicts", "filename")

    @staticmethod
    def recipe(item: dict) -> dict:
        params = item.get("gen_params") if isinstance(item.get("gen_params"), dict) else {}
        return {"id": item["id"], "title": item["title"], "base_model": item["base_model"], "tags": item["tags"], "favorite": item["favorite"],
                "loras": [{"name": lora.get("modelName") or lora.get("file_name"), "file": lora.get("file_name"), "strength": lora.get("strength"), "in_library": lora.get("inLibrary"), "same_name_in_library": bool(lora.get("possiblePath"))} for lora in item["loras"]],
                "checkpoint": (item["checkpoint"] or {}).get("modelName") or (item["checkpoint"] or {}).get("name") if item["checkpoint"] else None,
                "prompt": params.get("prompt") or "", "negative_prompt": params.get("negative_prompt") or ""}

    async def read_list_recipes(self, args: dict) -> Outcome:
        query = Params(page_size=str(args.get("limit", 20)))
        if args.get("search"):
            query["search"] = args["search"]
        answer = await self.recipes.list(query)
        items = [{**self.recipe(item), "prompt": self.recipe(item)["prompt"][:300]} for item in answer["items"]]
        return Outcome({"total": answer["total"], "shown": len(items), "more": max(0, answer["total"] - len(items)), "recipes": items}, plural(answer["total"], "recipe"))

    async def read_get_recipe(self, args: dict) -> Outcome:
        item = await self.recipes.detail(args["id"])
        result = {**self.recipe(item), "gen_params": item.get("gen_params") or {}}
        return Outcome(self.scrub(result, await self.roots()), item["title"] or args["id"])

    async def read_list_downloads(self, args: dict) -> Outcome:
        queue = await self.downloads.queue_answer()
        history = await self.downloads.history_answer(Params(limit="20"))
        keys = ("download_id", "model_id", "model_version_id", "model_name", "version_name", "status", "progress", "error")
        rows = [{key: row.get(key) for key in keys} for row in queue["queue"][:LIST_ITEMS]]
        finished = [{key: row.get(key) for key in (*keys, "completed_at")} for row in history["items"]]
        return Outcome({"queued": len(queue["queue"]), "queue": rows, "history": finished}, f"{plural(len(queue['queue']), 'queued download')}, {len(finished)} finished")

    async def read_list_updates(self, args: dict) -> Outcome:
        return await self.found_updates(UPDATE_LIBRARIES)

    async def found_updates(self, libraries: tuple[str, ...]) -> Outcome:
        found = []
        for library in libraries:
            answer = await self.updates.overview(library)
            for group in answer["groups"]:
                found.append({"library": library, "model_id": group["modelId"], "model_name": group["modelName"], "tier": group["tier"], "ignored": group["isIgnored"],
                              "newest_owned": group["newestOwned"]["name"], "candidates": [{"version_id": item.get("versionId"), "name": item.get("name")} for item in group["candidates"]]})
        return Outcome({"total": len(found), "updates": found[:LIST_ITEMS], "more": max(0, len(found) - LIST_ITEMS)}, plural(len(found), "update"))

    async def read_run_diagnostics(self, args: dict) -> Outcome:
        report = await self.doctor.local_diagnostics()
        checks = [{key: item.get(key) for key in ("id", "status", "title", "summary")} for item in report["diagnostics"]]
        return Outcome(self.scrub({"summary": report["summary"], "checks": checks}, await self.roots()), f"{plural(report['summary']['issue_count'], 'issue')}")

    # ------------------------------------------------------------------ write tools: the confirm text

    async def plan(self, name: str, args: dict) -> Confirm:
        try:
            return await getattr(self, f"plan_{name}")(args)
        except (DetailError, ParamError) as problem:
            raise ToolError(str(problem)) from None

    @staticmethod
    def names(found: list[tuple[str, Any]]) -> list[str]:
        shown = [os.path.basename(row["file_path"]) for _, row in found[:NAMES_SHOWN]]
        return shown + ([f"and {len(found) - NAMES_SHOWN} more"] if len(found) > NAMES_SHOWN else [])

    async def plan_edit_metadata(self, args: dict) -> Confirm:
        fields = {key: value for key, value in args.items() if key != "path"}
        if not fields:
            raise ToolError("Name at least one field to change.")
        edits = editing.validate_save(fields)
        _, row = await self.resolve(args["path"])
        current = json.loads(row["item"])

        def shown(value) -> str:
            return ", ".join(value) if isinstance(value, list) else json.dumps(value) if isinstance(value, bool) or value is None else str(value)
        lines = [f"{key}: {shown(current.get(key, ''))} → {shown(value)}" for key, value in edits.items()]
        return Confirm(f"Change the metadata of {os.path.basename(row['file_path'])}?", lines)

    async def plan_add_tags(self, args: dict) -> Confirm:
        tags = editing.clean_tags("tags", args["tags"])
        found = await self.resolve_all(args["paths"])
        return Confirm(f"Add tags to {plural(len(found), 'model')}?", [f"Tags: {', '.join(tags)}", plural(len(found), "model"), *self.names(found)])

    async def plan_rename_model(self, args: dict) -> Confirm:
        library, row = await self.resolve(args["path"])
        answer = await self.fileops.rename(library, {"file_path": row["file_path"], "new_file_name": args["new_file_name"], "dry_run": True})
        problem = next((item for item in answer["plan"] if item["status"] != "ok"), None)
        if problem:
            raise ToolError(f"The rename cannot be done: {problem['reason']}.")
        old = os.path.basename(row["file_path"])
        return Confirm(f"Rename {old}?", [f"Old name: {old}", f"New name: {args['new_file_name']}{row['ext']}"])

    async def move_target(self, args: dict, found: list[tuple[str, Any]]) -> tuple[str, str]:
        library, folder = split_path(args["target_folder"], folder=True)
        if any(name != library for name, _ in found):
            raise ToolError("Models can only be moved to a folder of their own library.")
        root = found[0][1]["root"]
        return library, f"{root}/{folder}" if folder else root

    async def plan_move_models(self, args: dict) -> Confirm:
        found = await self.resolve_all(args["paths"])
        library, target = await self.move_target(args, found)
        answer = await self.fileops.move(library, {"file_paths": [row["file_path"] for _, row in found], "target_path": target, "dry_run": True}, True)
        roots = await self.roots()
        conflicts = [f"Not moved: {reference(roots, item['source']) or os.path.basename(item['source'])} ({item['reason']})" for item in answer["plan"] if item["status"] in ("conflict", "error")]
        return Confirm(f"Move {plural(len(found), 'model')}?", [f"{plural(len(found), 'model')} to {args['target_folder']}", *self.names(found), *conflicts])

    async def plan_delete_models(self, args: dict) -> Confirm:
        found = await self.resolve_all(args["paths"])
        settings = await self.library.settings.get()
        days = settings["trash_retention_days"]
        total = sum(row["size"] for _, row in found)
        roots = await self.roots()
        shown = [reference(roots, row["file_path"]).partition(":")[2] for _, row in found[:NAMES_SHOWN]]
        more = [f"and {len(found) - NAMES_SHOWN} more"] if len(found) > NAMES_SHOWN else []
        undo = f"They can be restored for {UNDO_SECONDS} seconds." if days <= 0 else f"They stay in the trash for {plural(days, 'day')}."
        return Confirm(f"Delete {plural(len(found), 'model')}?", [f"{plural(len(found), 'model')}, {size_words(total)} in total", *shown, *more, undo])

    async def plan_exclude_models(self, args: dict) -> Confirm:
        found = await self.resolve_all(args["paths"])
        title = f"Exclude {plural(len(found), 'model')}?" if args["exclude"] else f"List {plural(len(found), 'model')} again?"
        return Confirm(title, [plural(len(found), "model"), *self.names(found)])

    async def plan_fetch_metadata(self, args: dict) -> Confirm:
        found = await self.resolve_all(args["paths"])
        return Confirm(f"Fetch metadata for {plural(len(found), 'model')}?", [plural(len(found), "model"), *self.names(found), "This contacts Civitai."])

    async def download_target(self, args: dict) -> str | None:
        if "library" not in args:
            return None
        roots = (await self.roots())[args["library"]]
        if not roots:
            raise ToolError(f"The library {args['library']} has no folder.")
        return roots[0]

    async def plan_queue_download(self, args: dict) -> Confirm:
        if "model_id" not in args and "model_version_id" not in args:
            raise ToolError("Give model_id or model_version_id.")
        model_id, version_id = args.get("model_id"), args.get("model_version_id")
        known = await self.library.read(lambda connection: connection.execute(
            "SELECT model_name FROM models WHERE civ_model_id = ? OR civ_id = ? LIMIT 1", (model_id, version_id)).fetchone())
        ids = ", ".join(part for part in (f"model {model_id}" if model_id else "", f"version {version_id}" if version_id else "") if part)
        target = await self.download_target(args)
        lines = [f"Civitai {ids}"]
        if known:
            lines.append(f"Known as: {known['model_name']}")
        lines.append(f"Destination: the {args['library']} library" if target else "Destination: the default folder for its model type")
        lines.append("This downloads from Civitai.")
        return Confirm("Queue a download?", lines)

    # ------------------------------------------------------------------ write tools: running an approved call

    async def write(self, name: str, args: dict) -> Outcome:
        try:
            return await getattr(self, f"write_{name}")(args)
        except (DetailError, ParamError) as problem:
            raise ToolError(str(problem)) from None

    async def write_edit_metadata(self, args: dict) -> Outcome:
        library, row = await self.resolve(args["path"])
        await self.detail.save(library, {"file_path": row["file_path"], **{key: value for key, value in args.items() if key != "path"}})
        return Outcome({"changed": args["path"]}, "metadata saved", [library])

    def by_library(self, found: list[tuple[str, Any]]) -> dict[str, list[str]]:
        grouped: dict[str, list[str]] = {}
        for library, row in found:
            grouped.setdefault(library, []).append(row["file_path"])
        return grouped

    async def write_add_tags(self, args: dict) -> Outcome:
        found = await self.resolve_all(args["paths"])
        updated = 0
        for library, group in self.by_library(found).items():
            updated += (await self.detail.bulk_save(library, {"file_paths": group, "add_tags": args["tags"]}))["updated"]
        return Outcome({"updated": updated}, f"tags added to {plural(updated, 'model')}", sorted(self.by_library(found)))

    async def write_rename_model(self, args: dict) -> Outcome:
        library, row = await self.resolve(args["path"])
        answer = await self.fileops.rename(library, {"file_path": row["file_path"], "new_file_name": args["new_file_name"]})
        renamed = reference(await self.roots(), answer["new_file_path"])
        return Outcome({"new_path": renamed}, f"renamed to {os.path.basename(answer['new_file_path'])}", [library])

    async def write_move_models(self, args: dict) -> Outcome:
        found = await self.resolve_all(args["paths"])
        library, target = await self.move_target(args, found)
        answer = await self.fileops.move(library, {"file_paths": [row["file_path"] for _, row in found], "target_path": target}, True)
        roots = await self.roots()
        results = [{"path": reference(roots, item["original_file_path"]), "new_path": reference(roots, item["new_file_path"]) if item["new_file_path"] else None,
                    "moved": item["success"], "message": item["message"]} for item in answer["results"]]
        return Outcome(self.scrub({"results": results}, roots), f"{plural(answer['success_count'], 'model')} moved", [library])

    async def write_delete_models(self, args: dict) -> Outcome:
        found = await self.resolve_all(args["paths"])
        deleted, batches = 0, []
        for library, group in self.by_library(found).items():
            answer = await self.fileops.bulk_delete(library, {"file_paths": group})
            deleted += answer["total_deleted"]
            if answer["batch_id"]:
                batches.append(answer["batch_id"])
        return Outcome({"deleted": deleted, "undo_batches": batches}, f"{plural(deleted, 'model')} deleted", sorted(self.by_library(found)))

    async def write_exclude_models(self, args: dict) -> Outcome:
        found = await self.resolve_all(args["paths"])
        for library, row in found:
            await self.fileops.exclude(library, {"file_path": row["file_path"]}, args["exclude"])
        return Outcome({"changed": len(found)}, f"{plural(len(found), 'model')} {'excluded' if args['exclude'] else 'listed again'}", sorted(self.by_library(found)))

    async def write_fetch_metadata(self, args: dict) -> Outcome:
        found = await self.resolve_all(args["paths"])
        roots = await self.roots()
        results = []
        for library, row in found:
            answer = await self.sync.fetch(library, {"file_path": row["file_path"]})
            results.append({"path": reference(roots, row["file_path"]), "found": answer["success"], "error": answer.get("error")})
        found_count = sum(1 for item in results if item["found"])
        return Outcome({"results": results}, f"metadata found for {found_count} of {plural(len(found), 'model')}", sorted(self.by_library(found)))

    async def write_queue_download(self, args: dict) -> Outcome:
        query = Params()
        for key in ("model_id", "model_version_id"):
            if key in args:
                query[key] = str(args[key])
        target = await self.download_target(args)
        if target:
            query.update(model_root=target, use_default_paths="true")
        answer = await self.downloads.add(query)
        return Outcome({"queued": answer["queued"], "reason": answer["reason"]}, "download queued" if answer["queued"] else f"not queued: {answer['reason']}")
