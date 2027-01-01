"""The tools of the MCP server: read only, on top of the read tools of the chat assistant, whose definitions and results stay as they are.

Every answer is an object of at most RESULT_CHARS characters of JSON without an absolute path; no tool makes a network request. No aiohttp or
ComfyUI imports.
"""
from __future__ import annotations

import difflib
import json
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass

from .agent_tools import (DESCRIPTION_CHARS, LIBRARY_NAMES, LIST_ITEMS, READ, SORTS, UPDATE_LIBRARIES, Params, Tool, ToolError, Tools, check_arguments, plural,
                          size_words, split_path, text)
from .detail import trigger_words_of
from .fsops import reference
from .library import SOURCES, enabled_libraries, normalise_path, path_key
from .listing import ParamError
from .service import LibraryError
from .sidecar import DetailError

RESULT_CHARS = 40_000
# Room kept for the fields that say what was left out.
NOTE_CHARS = 300
TEXT_CHARS = 4000
# How far texts, lists and objects are cut when an answer is still too long after its last entries were dropped.
HARDER = (1000, 200, 40, 10)
PROMPT_CHARS = 300
MAX_MODELS = 20
NAMES_SUGGESTED = 8
WEB_ADDRESS = re.compile(r"^https?://\S+$", re.IGNORECASE)
# Fields that hold places within a library, which are relative already.
RELATIVE = ("path", "file_path", "loader_name", "folder")
REPORTS = ("statistics", "duplicates", "name_conflicts", "updates", "downloads", "health")
REPORTS_PER_LIBRARY = ("duplicates", "name_conflicts", "updates")


def library(description: str) -> dict:
    return text(enum=list(LIBRARY_NAMES), description=description)


LIMIT = {"type": "integer", "minimum": 1, "maximum": LIST_ITEMS, "description": "How many to return; 20 when left out."}
OFFSET = {"type": "integer", "minimum": 0, "description": "How many to skip: pass next_offset of the previous answer to read on."}

TOOLS = (
    Tool("search_models", READ,
         "Find LoRAs, checkpoints, embeddings or other models (VAE, text encoder, upscaler, ...) in the user's own library. Use this first when a task needs a model. "
         "Each hit has loader_name, the exact value for the file field of a ComfyUI loader node, and the trigger words that belong in the prompt. "
         "Next: get_models on the one to three best hits, for the recommended strength and the notes.",
         {"library": library("loras when left out. checkpoints also holds diffusion models (see sub_type)."),
          "search": text(description="Words that must all occur in the name, file name, tags or trigger words. Short words work best: 'ink sketch', not a sentence."),
          "base_model": text(description="Exact base model as the library writes it, for example 'SDXL 1.0'. A LoRA only works with a checkpoint of the same family."),
          "tags": {"type": "array", "items": {"type": "string"}, "maxItems": 20, "description": "Models with at least one of these tags."},
          "folder": text(description="Folder within the library, sub folders included, for example styles/ink."),
          "favorites_only": {"type": "boolean"},
          "sort_by": text(enum=list(SORTS), description="usage puts the models the user uses most first, date the newest."),
          "limit": LIMIT, "offset": OFFSET}),
    Tool("get_models", READ,
         f"Read up to {MAX_MODELS} models at once: description, trigger words, the user's notes, recommended strength and source link. Use it after search_models and before "
         "you put a model in a workflow. A model that does not exist gives an entry with an error; the others are still answered.",
         {"paths": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MAX_MODELS,
                    "description": "The path (loras:styles/ink.safetensors) or the loader_name (styles/ink.safetensors) of each model, as search_models gave it."}}, ("paths",)),
    Tool("search_recipes", READ,
         "Find saved recipes: pictures the user kept with the LoRAs, strengths, prompt and settings that made them. Use it to see which combinations worked before you choose "
         "strengths yourself. The prompt is shortened here. Next: get_recipe for the whole prompt and the sampler settings.",
         {"search": text(description="Words that must all occur in the title, tags, prompt or LoRA names. Leave out for the newest recipes."), "limit": LIMIT, "offset": OFFSET}),
    Tool("get_recipe", READ,
         "Read one recipe completely: LoRAs with strengths, checkpoint, prompts and generation settings. A LoRA or checkpoint with in_library false is not installed.",
         {"id": text(description="The id of search_recipes.")}, ("id",)),
    Tool("list_stacks", READ,
         "Show the user's Preset Stacks: named sets of LoRAs they use together, with model and CLIP strength and trigger words. Use it when the user names a stack or wants their "
         "usual combination. All trigger words of a LoRA are on except those in words_off. Leave out a LoRA with active false or missing true.",
         {"id": text(description="One stack by its id."), "search": text(description="Words that must all occur in the name or tags of a stack.")}),
    Tool("library_report", READ,
         "Answer a question about the library as a whole; not needed to build a workflow. kind: statistics (counts, sizes, unused models), duplicates (same file twice), "
         "name_conflicts (same file name in several folders), updates (newer versions found by the last check, which this does not repeat), downloads (queue and last finished), "
         "health (library checks).",
         {"kind": text(enum=list(REPORTS)),
          "library": library("Only for duplicates and name_conflicts (loras when left out) and updates (all when left out).")}, ("kind",)),
)
BY_NAME = {tool.name: tool for tool in TOOLS}


def definitions() -> list[dict]:
    return [{"name": tool.name, "description": tool.description, "inputSchema": tool.definition()["function"]["parameters"],
             "annotations": {"readOnlyHint": True, "openWorldHint": False}} for tool in TOOLS]


def lean(item: dict) -> dict:
    """An entry without its empty fields."""
    return {key: value for key, value in item.items() if value is not None and value != "" and value != [] and value != {}}


def serialised(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def limited(value, size: int):
    """A JSON value with every text cut to `size` characters and every list and object to `size` entries; NaN and infinity, which JSON has not, become null."""
    if isinstance(value, str):
        return value if len(value) <= size else f"{value[:size]}... [{len(value) - size} more characters]"
    if isinstance(value, list):
        return [limited(item, size) for item in value[:size]]
    if isinstance(value, dict):
        return {limited(key, size): limited(item, size) for key, item in list(value.items())[:size]}
    return None if isinstance(value, float) and not math.isfinite(value) else value


def renamed(value, rename: Callable[[str], str]):
    """A JSON value with `rename` applied to every text, except web addresses and places within a library: a part of those can look like a model folder."""
    if isinstance(value, str):
        return value if WEB_ADDRESS.match(value) else rename(value)
    if isinstance(value, list):
        return [renamed(item, rename) for item in value]
    if isinstance(value, dict):
        return {rename(key): item if key in RELATIVE else renamed(item, rename) for key, item in value.items()}
    return value


@dataclass
class Answer:
    """The result of a tool; `entries` names its list that may lose the last entries, `offset` where that list starts when it is paged."""
    result: dict
    entries: str = ""
    offset: int | None = None


def fit(answer: Answer) -> dict:
    """The result within RESULT_CHARS: the last entries go first, then long texts and lists are cut. What is left is always whole JSON."""
    result = limited(answer.result, TEXT_CHARS)
    entries = result.get(answer.entries) or []
    room = RESULT_CHARS - NOTE_CHARS - len(serialised({**result, answer.entries: []}))
    kept = 0
    for entry in entries:
        room -= len(serialised(entry)) + 2
        if room < 0:
            break
        kept += 1
    if entries and kept < len(entries):
        kept = max(kept, 1)
        left_out = len(entries) - kept
        result.update({answer.entries: entries[:kept], "left_out": left_out})
        result["note"] = f"{left_out} of these {answer.entries} were left out because the answer was too long. "
        if answer.offset is None:
            result["note"] += "Ask for fewer at a time."
        else:
            result["next_offset"] = answer.offset + kept
            result["note"] += "Read on with next_offset."
    for size in HARDER:
        if len(serialised(result)) <= RESULT_CHARS:
            return result
        result = {**limited(result, size), "note": "Long texts and lists in this answer were cut because it was too long."}
    if len(serialised(result)) > RESULT_CHARS:
        raise ToolError("The answer is too long to return.")
    return result


def paged(entries: str, items: list[dict], total: int, offset: int) -> Answer:
    result = {"total": total, entries: items}
    if items and offset + len(items) < total:
        result["next_offset"] = offset + len(items)
    elif not items and offset and total:
        result["hint"] = f"offset is past the end: there are {total} in all."
    return Answer(result, entries, offset)


def tips_of(value) -> dict:
    """The usage tips (JSON text or an object) as an object, with the stored strength as a number in `recommended_strength`."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            value = None
    tips = lean(value) if isinstance(value, dict) else {}
    try:
        strength = float(tips["strength"])
    except (KeyError, TypeError, ValueError):
        return {"usage_tips": tips}
    return {"recommended_strength": strength, "usage_tips": {key: item for key, item in tips.items() if key != "strength"}}


def word_choices(selection: dict | None) -> dict:
    """What a stack entry changes about the trigger words: the groups and words switched off, and the weights other than 1."""
    off, weights = [], {}
    for group in (selection or {}).get("groups", []):
        if not group["active"]:
            off.append(group["text"])
            continue
        for part in (group, *group["items"]):
            if not part["active"]:
                off.append(part["text"])
            elif part.get("strength", 1) != 1:
                weights[part["text"]] = part["strength"]
    return {"words_off": off, "word_weights": weights}


class McpTools(Tools):
    def __init__(self, stacks, *services):
        super().__init__(*services)
        self.stacks = stacks

    async def call(self, name: str, raw) -> dict:
        """The result of a tool as an object; wrong arguments and refusals of a service are a ToolError with a text for the agent."""
        private = await self.path_filter()
        try:
            answer = await getattr(self, f"tool_{name}")(check_arguments(BY_NAME[name], raw))
            return fit(Answer(renamed(answer.result, private), answer.entries, answer.offset))
        except (ToolError, DetailError, ParamError, LibraryError) as problem:
            raise ToolError(private(str(problem))) from None

    async def loader_names(self) -> Callable[[str, str], str | None]:
        """Gives the name ComfyUI's loaders list for (library, path): relative to ComfyUI's own folder, with the separators of this system. None for a file
        in an extra folder of MooBox LM, which ComfyUI does not list."""
        roots = {name: [] for name in LIBRARY_NAMES}
        for name, _, folder, _, _ in SOURCES:
            roots[name] += [normalise_path(path) for path in self.library.folders(folder)]

        def name_of(name: str, path: str) -> str | None:
            root = next((root for root in roots[name] if path_key(path).startswith(path_key(root).rstrip("/") + "/")), None)
            return path[len(root.rstrip("/")) + 1:].replace("/", os.sep) if root else None
        return name_of

    @staticmethod
    def file_fields(loader_name: str | None) -> dict:
        return {"loader_name": loader_name} if loader_name else {"not_loadable": "This file is in a folder that ComfyUI does not search."}

    @staticmethod
    async def window(fetch, query: Params, limit: int, offset: int) -> tuple[list, int]:
        """`limit` entries from `offset` of a list that is served in pages, and the total."""
        first, skip = offset // limit + 1, offset % limit
        items, total = [], 0
        for page in (first, first + 1)[:2 if skip else 1]:
            answer = await fetch(Params(query, page=str(page), page_size=str(limit)))
            items, total = items + answer["items"], answer["total"]
        return items[skip:skip + limit], total

    async def tool_search_models(self, args: dict) -> Answer:
        name, offset = args.get("library", "loras"), args.get("offset", 0)
        query = Params(search_tags="true", search_trigger_words="true")
        for key, parameter in (("search", "search"), ("base_model", "base_model"), ("tags", "tag_include"), ("folder", "folder")):
            if args.get(key):
                query[parameter] = args[key]
        if args.get("favorites_only"):
            query["favorites_only"] = "true"
        if "sort_by" in args:
            query["sort_by"] = SORTS[args["sort_by"]]
        found, total = await self.window(lambda page: self.library.list(name, page), query, args.get("limit", 20), offset)
        roots, loader_name = await self.roots(), await self.loader_names()
        hits = [lean({"path": reference(roots, item["file_path"]), **self.file_fields(loader_name(name, item["file_path"])), "name": item["model_name"],
                      "sub_type": item.get("sub_type") if name in ("checkpoints", "other") else None, "base_model": item["base_model"], "tags": item["tags"],
                      "trigger_words": trigger_words_of(item), "favorite": item["favorite"] or None, "usage_count": item["usage_count"] or None,
                      "size": size_words(item["file_size"])}) for item in found]
        answer = paged("models", hits, total, offset)
        if not total:
            answer.result["hint"] = await self.search_hint(name, args)
        return answer

    async def search_hint(self, name: str, args: dict) -> str:
        """What to try after a search without a hit."""
        if name not in enabled_libraries(await self.library.settings.get()):
            return f"The library {name} is switched off in the settings of MooBox LM; only the user can switch it on."
        if self.library.scanned.get(name) is None:
            return f"The library {name} has not been scanned yet, so what it holds is unknown. The user can open MooBox LM and start the first scan there; if it is running, try again later."
        if not (await self.library.list(name, Params(page_size="1")))["total"]:
            return f"The library {name} has no models."
        names = [entry["name"] for entry in await self.library.options(name, "base-models", Params(limit="500"))]
        wanted = args.get("base_model", "").strip().casefold()
        if wanted and wanted not in (base.casefold() for base in names):
            close = [base for base in names if wanted in base.casefold() or base.casefold() in wanted]
            close += [base for base in difflib.get_close_matches(args["base_model"], names, NAMES_SUGGESTED, 0.5) if base not in close]
            return f"No model in {name} has base model {args['base_model']!r}. {'Close' if close else 'Most used'}: {', '.join((close or names)[:NAMES_SUGGESTED])}."
        used = [key for key in ("base_model", "tags", "folder", "favorites_only") if args.get(key)]
        tries = (["fewer, shorter or other words: every word has to match"] if args.get("search") else []) + ([f"leaving out {', '.join(used)}"] if used else [])
        return f"Nothing matches. Try {', or '.join(tries)}."

    async def locate(self, value: str) -> str:
        """The `<library>:<relative path>` of a path or a loader name."""
        if value.partition(":")[0] in LIBRARY_NAMES:
            return value
        relative = value.replace("\\", "/")
        split_path(f"{LIBRARY_NAMES[0]}:{relative}")
        found = []
        for name in LIBRARY_NAMES:
            try:
                await self.resolve(f"{name}:{relative}")
                found.append(f"{name}:{relative}")
            except ToolError:
                continue
        if len(found) > 1:
            raise ToolError(f"Several libraries have this name; use one of: {', '.join(found)}.")
        if not found:
            raise ToolError("There is no model with this name. Use search_models to find the right one.")
        return found[0]

    async def model(self, value: str, loader_name) -> dict:
        path = await self.locate(value)
        name, row = await self.resolve(path)
        data = (await self.read_get_model({"path": path})).result
        description = data["description"] + (" ..." if len(data["description"]) == DESCRIPTION_CHARS else "")
        return lean({"path": path, **self.file_fields(loader_name(name, row["file_path"])), "name": data["name"], "sub_type": row["sub_type"] if name in ("checkpoints", "other") else None,
                     "base_model": data["base_model"], "tags": data["tags"], "trigger_words": [word.strip() for word in data["trigger_words"] if word.strip()],
                     **tips_of(data["usage_tips"]), "notes": data["notes"], "description": description, "favorite": data["favorite"] or None, "size": size_words(data["size"]),
                     "source_link": data["source_link"]})

    async def tool_get_models(self, args: dict) -> Answer:
        loader_name, models = await self.loader_names(), []
        for value in dict.fromkeys(args["paths"]):
            try:
                models.append(await self.model(value, loader_name))
            except (ToolError, DetailError) as problem:
                models.append({"path": value, "error": str(problem)})
        return Answer({"models": models}, "models")

    async def recipe_of(self, item: dict) -> dict:
        """A recipe as the chat assistant shows it, with the place of each LoRA and the checkpoint in the library."""
        roots, loader_name = await self.roots(), await self.loader_names()

        def placed(name: str, entry: dict) -> dict:
            path = entry["localPath"]
            return {"in_library": entry["inLibrary"], **({"path": reference(roots, path), **self.file_fields(loader_name(name, path))} if path else {})}
        reduced = self.recipe(item)
        reduced["loras"] = [lean({"name": short["name"], "file": short["file"], "strength": short["strength"], **placed("loras", entry)}) for short, entry in zip(reduced["loras"], item["loras"])]
        if item["checkpoint"]:
            reduced["checkpoint"] = lean({"name": reduced["checkpoint"], **placed("checkpoints", item["checkpoint"])})
        return lean({**reduced, "favorite": reduced["favorite"] or None})

    async def tool_search_recipes(self, args: dict) -> Answer:
        query, offset = Params({"search": args["search"]} if args.get("search") else {}), args.get("offset", 0)
        found, total = await self.window(self.recipes.list, query, args.get("limit", 20), offset)
        recipes = [await self.recipe_of(item) for item in found]
        for recipe in recipes:
            recipe.pop("negative_prompt", None)
            if len(recipe.get("prompt", "")) > PROMPT_CHARS:
                recipe["prompt"] = recipe["prompt"][:PROMPT_CHARS] + "..."
        answer = paged("recipes", recipes, total, offset)
        if not total:
            answer.result["hint"] = "No recipe matches. Try fewer or other words." if args.get("search") else "The user has not saved any recipes."
        return answer

    async def tool_get_recipe(self, args: dict) -> Answer:
        item = await self.recipes.detail(args["id"])
        params = item["gen_params"] if isinstance(item["gen_params"], dict) else {}
        settings = {key: value for key, value in params.items() if key not in ("prompt", "negative_prompt")}
        return Answer(lean({**await self.recipe_of(item), "gen_params": self.scrub(settings, await self.roots())}))

    async def stack(self, stack_id: str, roots: dict, loader_name) -> dict:
        stack = await self.stacks.detail(stack_id)
        loras = []
        for entry in stack["entries"]:
            path = entry["file_path"]
            where = {"missing": True} if entry["missing"] else {"path": reference(roots, path), **self.file_fields(loader_name("loras", path))}
            loras.append(lean({"name": entry["model_name"] or entry["name"], **where, "strength": entry["strength"], "clip_strength": entry["clip_strength"], "active": entry["active"],
                               "base_model": entry["base_model"], "trigger_words": entry["trigger_words"], **word_choices(entry.get("selection"))}))
        return lean({"id": stack["id"], "name": stack["name"], "tags": stack["tags"], "pinned": stack["pinned"] or None, "loras": loras})

    async def tool_list_stacks(self, args: dict) -> Answer:
        roots, loader_name = await self.roots(), await self.loader_names()
        if args.get("id"):
            return Answer({"total": 1, "stacks": [await self.stack(args["id"], roots, loader_name)]}, "stacks")
        words = args.get("search", "").casefold().split()
        found = [stack["id"] for stack in await self.stacks.list() if all(word in " ".join([stack["name"], *stack["tags"]]).casefold() for word in words)]
        result = {"total": len(found), "stacks": [await self.stack(stack_id, roots, loader_name) for stack_id in found]}
        if not found:
            result["hint"] = "No stack matches; leave out search to see all of them." if words else "The user has not made any Preset Stacks."
        return Answer(result, "stacks")

    async def tool_library_report(self, args: dict) -> Answer:
        kind, name = args["kind"], args.get("library")
        if name and kind not in REPORTS_PER_LIBRARY:
            raise ToolError(f"{kind} covers all libraries; leave out library.")
        if kind in ("duplicates", "name_conflicts"):
            read = self.read_find_duplicates if kind == "duplicates" else self.read_find_name_conflicts
            outcome = await read({"library": name or "loras"})
            return Answer({"library": name or "loras", **outcome.result}, "groups")
        if kind == "updates":
            if name and name not in UPDATE_LIBRARIES:
                raise ToolError(f"Updates are only tracked for {', '.join(UPDATE_LIBRARIES)}.")
            return Answer((await self.found_updates((name,) if name else UPDATE_LIBRARIES)).result, "updates")
        read = {"statistics": self.read_library_stats, "downloads": self.read_list_downloads, "health": self.read_run_diagnostics}[kind]
        return Answer((await read({})).result)
