"""The read tools of the MCP server, on top of the read tools of the chat assistant, whose definitions and results stay as they are; mcp_canvas.py adds the
tools for the open ComfyUI tab.

Every answer is an object of at most RESULT_CHARS characters of JSON without an absolute path; no tool makes a network request. No aiohttp or
ComfyUI imports: what the tools about the MooBox nodes know comes from `McpTools.guide`, which the pack sets when it loads inside ComfyUI.
"""
from __future__ import annotations

import asyncio
import difflib
import json
import math
import os
import re
from collections.abc import Callable
from dataclasses import dataclass, field

from .agent_tools import (DESCRIPTION_CHARS, LIBRARY_NAMES, LIST_ITEMS, READ, SORTS, UPDATE_LIBRARIES, Params, Tool, ToolError, Tools, check_arguments, plural,
                          size_words, split_path, text)
from .characterfiles import ID, ROLES
from .characters import item_of
from .charactertext import snapshot_of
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
# The most a value may take of an answer; the rest is for what is said about it.
VALUE_CHARS = RESULT_CHARS - 4000
MAX_MODELS = 20
MAX_NODES_READ = 10
MAX_LORAS = 64
MAX_STRENGTH = 100
NAMES_SUGGESTED = 8
WEB_ADDRESS = re.compile(r"^https?://\S+$", re.IGNORECASE)
# Fields that hold places within a library, which are relative already.
RELATIVE = ("path", "file_path", "file", "loader_name", "folder")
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
    Tool("search_characters", READ,
         "Find the user's characters: persons with a saved look (prompt tags and sentences), outfits, LoRAs and reference images. Use it when the user names a person or wants the same person as before. "
         "Without search it lists all of them. Next: get_character for the texts and LoRAs.",
         {"search": text(description="Words that must all occur in the name, own tags, prompt tags or outfit names."), "limit": LIMIT, "offset": OFFSET}),
    Tool("get_character", READ,
         "Read one character. prompt holds the ready tags and description for a prompt: per outfit, and under prompt_without_outfit for none. negative belongs in the negative prompt. tags are the user's "
         "own labels and notes their own remarks: neither goes in a prompt. Leave out a LoRA with active false or missing true; the trigger words of the others belong in the prompt, except those in words_off. "
         "Of the images only role, outfit and size are given.",
         {"character": text(description="The id of search_characters, or the exact name.")}, ("character",)),
    Tool("library_report", READ,
         "Answer a question about the library as a whole; not needed to build a workflow. kind: statistics (counts, sizes, unused models), duplicates (same file twice), "
         "name_conflicts (same file name in several folders), updates (newer versions found by the last check, which this does not repeat), downloads (queue and last finished), "
         "health (library checks).",
         {"kind": text(enum=list(REPORTS)),
          "library": library("Only for duplicates and name_conflicts (loras when left out) and updates (all when left out).")}, ("kind",)),
)
STRENGTH = {"type": "number", "minimum": -MAX_STRENGTH, "maximum": MAX_STRENGTH}
# Offered only inside ComfyUI, where the pack hands over what it knows of its nodes.
NODE_TOOLS = (
    Tool("get_nodes", READ,
         "Learn to use the MooBox nodes in an API-format workflow. Without names: a short list of all of them with when to choose each. With names: every input with type, default and options, the "
         "outputs by index, the format of JSON values, what goes wrong easily, and a snippet to copy. Read a node here before you write it: ComfyUI's own node list calls the JSON values plain text. "
         "Next: make_lora_value for the LoRA nodes, make_character_value for the Character node.",
         {"names": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": MAX_NODES_READ, "description": "Node ids (MooBoxLoraTriggers) or titles (LoRA Loader + Triggers)."}}),
    Tool("make_lora_value", READ,
         "Write the JSON text for a MooBox LoRA node, from LoRAs of your choice or from a saved Preset Stack. Never write that JSON yourself. The answer has value, to put in the input it names "
         "exactly as it is, and per LoRA the file, the strength with where it comes from, the trigger words that are on, and with model whether it fits. Give loras or stack_id, not both.",
         {"node": text(enum=["MooBoxLoraTriggers", "MooBoxLoraLoader", "MooBoxLoraStackLoader"],
                       description="MooBoxLoraTriggers: LoRAs with a choice of trigger words, the usual one. MooBoxLoraLoader: all words. MooBoxLoraStackLoader: a Preset Stack."),
          "loras": {"type": "array", "minItems": 1, "maxItems": MAX_LORAS, "description": "The LoRAs in the order to apply them.", "items": {
              "type": "object", "required": ["name"], "additionalProperties": False, "properties": {
                  "name": text(description="loader_name or path, as search_models gave it."),
                  "strength": {**STRENGTH, "description": "Left out: the strength the library recommends, else 1."},
                  "clip_strength": {**STRENGTH, "description": "Left out: in the proportion to strength that the library recommends, else the same as strength."},
                  "active": {"type": "boolean", "description": "false keeps the LoRA in the list but switched off."},
                  "words": {"type": "array", "items": {"type": "string"}, "maxItems": 200,
                            "description": "The trigger words to switch on, as search_models gave them or single words of them; (word:1.2) gives a weight. Left out: all on. Empty list: none."}}}},
          "stack_id": text(description="The id of a Preset Stack from list_stacks, with its own strengths and word choices."),
          "model": text(description="loader_name of the checkpoint or diffusion model, to check that the LoRAs fit it.")}, ("node",)),
    Tool("make_character_value", READ,
         "Write the JSON text for the node MooBoxCharacter from a character of the library. Never write that JSON yourself. The answer has value, to put in character_data exactly as it is, the outfit "
         "that is worn, what to connect, the image roles that Character Image can load, and the LoRAs without a file.",
         {"character": text(description="The id of search_characters, or the exact name."),
          "outfit": text(description="The name or id of an outfit of get_character. Left out: the default outfit of the character."),
          "no_outfit": {"type": "boolean", "description": "true leaves the outfit out, also the default one."}}, ("character",)),
    Tool("check_moobox_nodes", READ,
         "Check the MooBox nodes of a finished workflow before it runs: inputs, values, files, JSON, links, LoRAs applied twice or made for another model family, characters, and trigger words that go nowhere. "
         "Correct every error, and every warning you did not mean, and check again. It does not check other nodes and runs nothing. Next: validate_workflow of comfy-mcp for the whole workflow.",
         {"workflow": {"type": "object", "description": "The whole workflow in API format: {\"<node id>\": {\"class_type\": ..., \"inputs\": {...}}}."}}, ("workflow",)),
)


def definitions(tools) -> list[dict]:
    return [{"name": tool.name, "description": tool.description, "inputSchema": tool.definition()["function"]["parameters"],
             "annotations": {"readOnlyHint": tool.kind == READ, **({} if tool.kind == READ else {"destructiveHint": tool.danger}), "openWorldHint": False}} for tool in tools]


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
    """The result of a tool; `entries` names its list that may lose the last entries, `offset` where that list starts when it is paged. `exact` holds
    fields that are useless when they are changed or cut: they go into the answer whole or not at all."""
    result: dict
    entries: str = ""
    offset: int | None = None
    exact: dict = field(default_factory=dict)


def fit(answer: Answer) -> dict:
    """The result within RESULT_CHARS: the last entries go first, then long texts and lists are cut. What is left is always whole JSON."""
    exact = answer.exact
    most = RESULT_CHARS - (len(serialised(exact)) if exact else 0)
    result = limited(answer.result, TEXT_CHARS)
    entries = result.get(answer.entries) or []
    room = most - NOTE_CHARS - len(serialised({**result, answer.entries: []}))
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
        if len(serialised(result)) <= most:
            return {**result, **exact}
        result = {**limited(result, size), "note": "Long texts and lists in this answer were cut because it was too long."}
    if len(serialised(result)) > most:
        raise ToolError("The answer is too long to return.")
    return {**result, **exact}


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


def recommended_clip(tips: dict, strength: float) -> float:
    """The CLIP strength that goes with a model strength, from `tips_of`: in the proportion of the stored tips, else the same as the strength.
    The rule of `clipStrengthFor` in ui/src/utils/workflow.ts; tests/clip_cases.json holds the cases of both."""
    stored, base = tips["usage_tips"], tips.get("recommended_strength", 1)
    try:
        clip = float(stored.get("clip_strength", stored.get("clipStrength")))
    except (TypeError, ValueError):
        return strength
    return round(strength * clip / base, 3) + 0.0 if base and math.isfinite(clip / base) else strength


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


def spaced(value: str) -> str:
    """A text to search in or for: tags are written with spaces or underscores."""
    return value.replace("_", " ").casefold()


def searched(record: dict) -> str:
    """The texts search_characters looks in."""
    return spaced("\n".join([record["name"], *record["tags"], record["face"], record["body"], *(outfit[key] for outfit in record["outfits"] for key in ("name", "tags"))]))


def role_name(role: str) -> str:
    """The role of an image as the node Character Image writes it."""
    return role.replace("_", " ")


def outfit_id(item: dict, wanted: str) -> str:
    """The id of an outfit of a character by that id or its name."""
    outfits = item["outfits"]
    found = [outfit["id"] for outfit in outfits if outfit["id"] == wanted.strip()] or [outfit["id"] for outfit in outfits if outfit["name"].casefold() == wanted.strip().casefold()]
    if len(found) == 1:
        return found[0]
    if found:
        raise ToolError(f"Several outfits have this name; use one of these ids: {', '.join(found)}.")
    names = ", ".join(outfit["name"] for outfit in outfits)
    raise ToolError(f"{item['name']} has no such outfit. {f'Its outfits: {names}.' if outfits else 'It has no outfits; leave outfit out.'}")


class McpTools(Tools):
    def __init__(self, stacks, characters, *services):
        super().__init__(*services)
        self.stacks, self.characters = stacks, characters
        # The pack's NodeGuide (agent_nodes.py); None outside ComfyUI, where the tools about nodes are not offered.
        self.guide = None

    async def offered(self) -> dict[str, Tool]:
        return {tool.name: tool for tool in (TOOLS if self.guide is None else TOOLS + NODE_TOOLS)}

    async def call(self, name: str, raw) -> dict:
        """The result of a tool as an object; wrong arguments and refusals of a service are a ToolError with a text for the agent."""
        private = await self.path_filter()
        try:
            answer = await getattr(self, f"tool_{name}")(check_arguments((await self.offered())[name], raw))
            return fit(Answer(renamed(answer.result, private), answer.entries, answer.offset, answer.exact))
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

    def loras_of(self, entries: list[dict], roots: dict, loader_name) -> list[dict]:
        """The LoRAs of a stack or character."""
        loras = []
        for entry in entries:
            path = entry["file_path"]
            where = {"missing": True} if entry["missing"] else {"path": reference(roots, path), **self.file_fields(loader_name("loras", path))}
            loras.append(lean({"name": entry["model_name"] or entry["name"], **where, "strength": entry["strength"], "clip_strength": entry["clip_strength"], "active": entry["active"],
                               "base_model": entry["base_model"], "trigger_words": entry["trigger_words"], **word_choices(entry.get("selection"))}))
        return loras

    async def stack(self, stack_id: str, roots: dict, loader_name) -> dict:
        stack = await self.stacks.detail(stack_id)
        return lean({"id": stack["id"], "name": stack["name"], "tags": stack["tags"], "pinned": stack["pinned"] or None, "loras": self.loras_of(stack["entries"], roots, loader_name)})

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

    async def read_characters(self, work):
        """`work(connection, folder)` of the character service, without the path in the error of a folder that cannot be read."""
        try:
            return await self.characters.run(work, write=False)
        except DetailError as problem:
            if problem.code != "storage_error":
                raise
            raise ToolError("The characters folder cannot be read now. The user can look at the Characters page of MooBox LM.") from None

    async def character(self, value: str) -> dict:
        """A character by its id or name, with what the library knows of its LoRAs."""
        wanted = value.strip()

        def work(connection, folder):
            records, _ = self.characters.read_all(folder)
            found = [record for record in records if record["id"] == wanted] or [record for record in records if record["name"].casefold() == wanted.casefold()]
            if len(found) > 1:
                raise ToolError(f"Several characters have this name; use one of these ids: {', '.join(record['id'] for record in found)}.")
            if not found and ID.fullmatch(wanted):
                # Says whether there is no such file or one that cannot be read.
                self.characters.load(folder, wanted)
            if not found:
                names = {record["name"].casefold(): record["name"] for record in records}
                close = [names[name] for name in difflib.get_close_matches(wanted.casefold(), names, NAMES_SUGGESTED, 0.5)]
                raise ToolError(f"There is no character with this name or id.{' Close names: ' + ', '.join(close) + '.' if close else ''} search_characters finds them.")
            return item_of(found[0], connection)
        return await self.read_characters(work)

    async def tool_search_characters(self, args: dict) -> Answer:
        words, limit, offset = spaced(args.get("search", "")).split(), args.get("limit", 20), args.get("offset", 0)

        def work(connection, folder):
            records, unreadable = self.characters.matched(connection, folder)
            return [(record, models.count(None)) for record, models in records if all(word in searched(record) for word in words)], len(unreadable)
        found, unreadable = await self.read_characters(work)
        hits = [lean({"id": record["id"], "name": record["name"], "tags": record["tags"], "pinned": record["pinned"] or None, "outfits": [outfit["name"] for outfit in record["outfits"]],
                      "lora_count": len(record["loras"]), "missing_loras": missing or None, "image_roles": [role_name(role) for role in ROLES if any(image["role"] == role for image in record["images"])]})
                for record, missing in found[offset:offset + limit]]
        answer = paged("characters", hits, len(found), offset)
        if unreadable:
            answer.result["unreadable"] = f"{plural(unreadable, 'character file')} cannot be read (damaged or from a newer version of MooBox LM) and not in this list."
        if not found and (words or not unreadable):
            answer.result["hint"] = "No character matches. Try fewer or other words, or leave out search to see all of them." if words else "The user has not made any characters."
        return answer

    async def tool_get_character(self, args: dict) -> Answer:
        item = await self.character(args["character"])
        roots, loader_name = await self.roots(), await self.loader_names()
        prompts = {outfit_id: lean({"tags": text["tags"], "description": text["description"]}) for outfit_id, text in item["text"].items()}
        face_tags = item["text"][""]["face_tags"]
        return Answer(lean({**{key: item[key] for key in ("id", "name", "tags", "notes", "face", "body", "description", "negative")}, "pinned": item["pinned"] or None,
                            "face_tags": face_tags if face_tags != item["face"] else None, "prompt_without_outfit": prompts[""], "default_outfit": item["default_outfit"],
                            "outfits": [lean({**{key: outfit[key] for key in ("id", "name", "tags", "description")}, "prompt": prompts[outfit["id"]]}) for outfit in item["outfits"]],
                            "loras": self.loras_of(item["loras"], roots, loader_name),
                            "images": [lean({"role": role_name(image["role"]), "outfit": image["outfit"], "width": image["width"], "height": image["height"]}) for image in item["images"]]}))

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

    # ------------------------------------------------------------------ the MooBox nodes

    @staticmethod
    async def ask(work, *args):
        """An answer of the guide, which reads files; what it refuses is a text for the agent."""
        try:
            return await asyncio.to_thread(work, *args)
        except ValueError as problem:
            raise ToolError(str(problem)) from None

    async def tool_get_nodes(self, args: dict) -> Answer:
        if "names" not in args:
            return Answer({"nodes": await self.ask(self.guide.overview), "hint": "Ask again with names for the inputs, outputs and a snippet."}, "nodes")
        return Answer({"rules": self.guide.rules, "nodes": await self.ask(self.guide.describe, args["names"])}, "nodes")

    async def stored(self, name: str, file: str | None) -> dict:
        """What the library knows of a file by the name ComfyUI lists; empty for a file it does not hold."""
        try:
            return (await self.read_get_model({"path": f"{name}:{file.replace(os.sep, '/')}"})).result if file else {}
        except (ToolError, DetailError):
            return {}

    async def tool_make_lora_value(self, args: dict) -> Answer:
        if ("loras" in args) == ("stack_id" in args):
            raise ToolError("Give either loras or stack_id.")
        stack = await self.stacks.detail(args["stack_id"]) if "stack_id" in args else None
        if stack:
            loras = [{"name": entry["current_name"] or entry["name"], **{key: entry.get(key) for key in ("strength", "clip_strength", "active", "selection")}} for entry in stack["entries"]]
        else:
            loras = [{"active": True, **lora, "name": lora["name"].removeprefix("loras:")} for lora in args["loras"]]
        model = None
        if "model" in args:
            model = await self.ask(self.guide.find_model, args["model"].removeprefix("checkpoints:"))
            model["base_model"] = (await self.stored("checkpoints", model["file"])).get("base_model")
        files = await self.ask(self.guide.lora_files, [lora["name"] for lora in loras])
        known = [await self.stored("loras", files[lora["name"]]) for lora in loras]
        sources = []
        for lora, data in zip(loras, known):
            tips = tips_of(data.get("usage_tips"))
            recommended = tips.get("recommended_strength")
            if stack or "strength" in lora:
                sources.append("the stack" if stack else "you")
            else:
                sources.append("1, because the library recommends none" if recommended is None else "recommended in the library")
                lora["strength"] = 1 if recommended is None else recommended
            lora.setdefault("clip_strength", recommended_clip(tips, lora["strength"]))
        result = await self.ask(self.guide.lora_value, args["node"], loras, model, stack and {key: stack[key] for key in ("id", "name", "revision")})
        value = result.pop("value", None)
        result["loras"] = [lean({**report, "strength_from": source, "base_model": data.get("base_model")}) for report, source, data in zip(result["loras"], sources, known)]
        return Answer(lean({**result, "model": model and lean({key: model[key] for key in ("file", "family", "size", "base_model")})}), exact={} if value is None else {"value": value})

    async def tool_make_character_value(self, args: dict) -> Answer:
        if args.get("outfit") and args.get("no_outfit"):
            raise ToolError("Give either outfit or no_outfit.")
        item, private = await self.character(args["character"]), await self.path_filter()
        snapshot = snapshot_of(item, "" if args.get("no_outfit") else outfit_id(item, args["outfit"]) if args.get("outfit") else item["default_outfit"])
        # The value goes out unchanged, so a folder in it cannot be hidden.
        if renamed(snapshot, private) != snapshot:
            raise ToolError("A text of this character names a folder of this computer, which has no place in a workflow. Ask the user to take it out on the Characters page of MooBox LM.")
        result = await self.ask(self.guide.character_value, snapshot)
        value = result.pop("value")
        if len(serialised(value)) > VALUE_CHARS:
            raise ToolError(f"The value of this character is too long for an answer ({len(serialised(value))} characters, at most {VALUE_CHARS}). The user can choose the character in the node.")
        return Answer(lean(result), exact={"value": value})

    async def tool_check_moobox_nodes(self, args: dict) -> Answer:
        return Answer(await self.ask(self.guide.check, args["workflow"]), "problems")
