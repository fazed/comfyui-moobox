from __future__ import annotations

import json
import logging
import os
import random
import struct

import numpy as np
import torch

import comfy.model_base
import comfy.model_sampling
import comfy.samplers
import comfy.sd
import comfy.utils
import folder_paths
from comfy.cldm.control_types import UNION_CONTROLNET_TYPES
import nodes
from comfy_api.latest import io
from PIL import Image, ImageOps

from .loaders import anima_expanded
from .logic import ANIMA_SIZES, ILLUSTRIOUS_RESOLUTIONS, anima_lora_blocks, anima_lora_fit, anima_lora_size, anima_to_illustrious, chain_stack, chosen_words, family_entries, family_match, filter_words, format_tags, header_words, join_prompt, krea2_shift, loader_words, lora_family, lora_stack_entries, lora_tag, order_anima, order_illustrious, read_categories, read_state, remap_anima_lora, resolve_lora_name, sidecar_words, split_sigmas, stack_rows
from .manager import active_wildcards, sidecar_of, wildcards_revision
from .manager.core.characterfiles import ROLES, image_file
from .manager.core.charactertext import added_negative, chosen_image, chosen_text, joined_tags, saved_character, sentences
from .manager.core.expand import expand
from .manager.core.loraheader import text_encoder_part
from .manager.core.studiofiles import picture_file

TAGS_FILE = os.path.join(folder_paths.get_user_directory(), "moobox", "tags.csv")
_categories = (None, {})
# Default for optional lazy inputs: tells "not connected" apart from None ("connected, not yet evaluated").
_MISSING = object()


def tag_categories() -> dict[str, int]:
    global _categories
    mtime = os.path.getmtime(TAGS_FILE) if os.path.isfile(TAGS_FILE) else None
    if _categories[0] != mtime:
        text = ""
        if mtime is not None:
            with open(TAGS_FILE, encoding="utf-8") as file:
                text = file.read()
        _categories = (mtime, read_categories(text))
    return _categories[1]


def resolve_lora(name: str) -> str:
    return folder_paths.get_full_path_or_raise("loras", resolve_lora_name(name, folder_paths.get_filename_list("loras")))


def file_words(path: str) -> list[str]:
    """Trigger words from the sidecar metadata file (where the manager keeps it), else the safetensors header; none when absent or unreadable."""
    try:
        with open(sidecar_of(path) or os.path.splitext(path)[0] + ".metadata.json", encoding="utf-8") as file:
            words = sidecar_words(file.read())
    except (OSError, ValueError):
        words = []
    if words or not path.lower().endswith(".safetensors"):
        return words
    try:
        return header_words(comfy.utils.safetensors_header(path))
    except (OSError, ValueError, struct.error):
        return []


# Header classifications by path, valid while size and mtime are unchanged; memory only.
_families: dict[str, tuple[tuple[int, int], tuple[str, set[int], bool | None]]] = {}


def lora_info(name: str) -> tuple[str, set[int], bool | None]:
    """The model family of a LoRA file, for an Anima LoRA the main blocks it uses, and whether it has a text encoder part (None when unknown)."""
    path = folder_paths.get_full_path("loras", name)
    if path is None or not path.lower().endswith(".safetensors"):
        return "Unknown", set(), None
    stat = os.stat(path)
    key = (stat.st_size, stat.st_mtime_ns)
    cached = _families.get(path)
    if cached is None or cached[0] != key:
        try:
            header = comfy.utils.safetensors_header(path)
            tensors = json.loads(header) if header else {}
        except (OSError, struct.error, ValueError):
            tensors = {}
        tensors.pop("__metadata__", None)
        family = lora_family(tensors)
        cached = _families[path] = (key, (family, anima_lora_blocks(tensors) if family == "Anima" else set(), text_encoder_part(tensors)))
    return cached[1]


def file_family(name: str) -> str:
    return lora_info(name)[0]


def file_fit(name: str, model_blocks: int | None, auto_remap: bool = True) -> dict:
    """Family and Anima size of a LoRA file, whether it has a text encoder part, and how it goes on an Anima model of `model_blocks` blocks (anima_lora_fit);
    None where that does not apply."""
    family, blocks, text_encoder = lora_info(name)
    size = anima_lora_size(blocks) if family == "Anima" else None
    info = {"family": family, "size": ANIMA_SIZES.get(size), "exact": None if size is None else max(blocks) + 1 == size, "fit": None, "applied": None, "used": None,
            "text_encoder": text_encoder}
    return {**info, **anima_lora_fit(blocks, model_blocks, auto_remap)} if family == "Anima" and model_blocks is not None else info


def in_family(name: str, family: str) -> bool:
    """Whether the family filter of a loader lists this file."""
    return family_match(file_family(name), family)


def loader_entries(loras: str) -> list[dict]:
    """The LoRA list in the `loras` value of a loader; a text that comes through a link can be anything."""
    try:
        entries = read_state(loras)
    except ValueError:
        entries = None
    if not isinstance(entries, list) or not all(isinstance(entry, dict) and isinstance(entry.get("name"), str) for entry in entries):
        raise ValueError('loras needs the JSON text of a list of LoRAs, such as [{"name": "style.safetensors", "strength": 1}].')
    return entries


def snapshot_entries(stack: str) -> list[dict]:
    """The LoRA list in the `stack` value of Load LoRA Stack."""
    try:
        state = read_state(stack)
    except ValueError:
        state = None
    if not isinstance(state, dict) or not isinstance(state.get("loras"), list):
        raise ValueError('stack needs the JSON text of a Preset Stack: an object with a list loras.')
    return loader_entries(state["loras"])


def check_entries(read, value: str | None) -> str | bool:
    """The answer of validate_inputs for a LoRA list. ComfyUI gives None for a link: what comes through it is only known, and then checked, when the node runs."""
    if value is None:
        return True
    try:
        return missing_loras(read(value))
    except ValueError as error:
        return str(error)


def missing_loras(entries: list[dict]) -> str | bool:
    files = folder_paths.get_filename_list("loras")
    problems = []
    for entry in entries:
        if entry.get("active", True):
            try:
                resolve_lora_name(entry["name"], files)
            except ValueError as error:
                problems.append(str(error))
    return "; ".join(problems) or True


def found_entries(entries: list[dict]) -> list[dict]:
    """The active entries under the names of the files found for them, for LORA_STACK."""
    files = folder_paths.get_filename_list("loras")
    return [{**entry, "name": resolve_lora_name(entry["name"], files)} for entry in entries if entry.get("active", True)]


def anima_blocks(model) -> int | None:
    """The number of main blocks of a loaded Anima model, None without a model or for another one."""
    return model.model.diffusion_model.num_blocks if model is not None and isinstance(model.model, comfy.model_base.Anima) else None


def load_remapped(model, clip, name: str, strength: float, clip_strength: float, model_blocks: int):
    """nodes.LoraLoader.load_lora for an Anima LoRA of another size than the model."""
    lora, metadata = comfy.utils.load_torch_file(folder_paths.get_full_path_or_raise("loras", name), safe_load=True, return_metadata=True)
    lora = remap_anima_lora(lora, anima_lora_size(anima_lora_blocks(lora)), model_blocks)
    return comfy.sd.load_lora_for_models(model, clip, lora, strength, clip_strength, lora_metadata=metadata)


def load_loras(model, clip, entries: list[dict], auto_remap: bool):
    """Apply the active entries with the native loader, or renumbered when they are Anima LoRAs of another size than the model.
    Returns the model, the clip, the loaded tags, each applied entry with its trigger words and a report for the editor: the block count of an Anima model
    and how each LoRA went on it. Without a model and a clip nothing is loaded, but names are still checked and words still read."""
    native = nodes.LoraLoader()
    model_blocks = anima_blocks(model)
    report = {"blocks": model_blocks, "loras": []}
    loaded = []
    words = []
    files = folder_paths.get_filename_list("loras")
    for entry in entries:
        if not entry.get("active", True):
            continue
        name = resolve_lora_name(entry["name"], files)
        strength = float(entry.get("strength", 1))
        clip_strength = float(entry.get("clipStrength", strength))
        fit = {"fit": None}
        if model_blocks is not None and (strength or clip_strength):
            fit = file_fit(name, model_blocks, auto_remap)
            report["loras"].append({"name": entry["name"], **fit})
        if fit["fit"] in ("remap", "partial"):
            dropped = fit["used"] - fit["applied"]
            logging.info("MooBox: remapped %s from Anima %s to %s%s", name, fit["size"], ANIMA_SIZES[model_blocks], f", blocks dropped: {dropped}" if dropped else "")
            model, clip = load_remapped(model, clip, name, strength, clip_strength, model_blocks)
        elif model is not None or clip is not None:
            model, clip = native.load_lora(model, clip, name, strength, clip_strength)
        loaded.append(lora_tag(name, strength, clip_strength))
        words.append((entry, entry.get("words") or file_words(folder_paths.get_full_path_or_raise("loras", name))))
    return model, clip, " ".join(loaded), words, report


FAMILY_TOOLTIP = "Only show LoRAs of this model family in the search, read from the file header. SDXL also covers Illustrious, NoobAI, Pony and SD 1.5. Unknown lists files that match no family. In the list of this node it only filters the search; added LoRAs are kept. Of a connected lora_stack only the LoRAs of this family are applied, so one stack can hold the LoRAs of two models."
FAMILIES = ["Any", "SDXL", "Anima", "Krea 2", "MOSS", "Unknown"]
LORA_STACK_TOOLTIP = "LoRAs of a stack node, such as Load LoRA Stack without model and clip. They are applied here before the list of this node; their trigger words follow the word choices of the stack."
AUTO_REMAP_TOOLTIP = "Anima comes in three sizes: 2B, 2.9B and 3.8B. On: a LoRA made for another size than the connected Anima model is renumbered while loading, so each part lands on the block it was trained for. Off: it is applied as it is, mostly to the wrong blocks. Only concerns Anima LoRAs on an Anima model of another size. The files are not changed."


class MooBoxLoraLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxLoraLoader",
            display_name="LoRA Loader (MooBox)",
            category="MooBox/LoRA",
            inputs=[
                io.Model.Input("model"),
                io.String.Input("loras", default="[]", extra_dict={"widgetType": "MOOBOX_LORAS"}),
                io.Clip.Input("clip", optional=True),
                io.Combo.Input("family", options=FAMILIES, default="Any", optional=True, socketless=True, tooltip=FAMILY_TOOLTIP),
                io.Custom("LORA_STACK").Input("lora_stack", optional=True, tooltip=LORA_STACK_TOOLTIP),
                io.Boolean.Input("auto_remap", default=True, optional=True, advanced=True, tooltip=AUTO_REMAP_TOOLTIP),
            ],
            outputs=[io.Model.Output("MODEL"), io.Clip.Output("CLIP"), io.String.Output("trigger_words"), io.String.Output("loaded_loras")],
        )

    @classmethod
    def validate_inputs(cls, loras, **kwargs):
        return check_entries(loader_entries, loras)

    @classmethod
    def execute(cls, model, loras, clip=None, family="Any", lora_stack=None, auto_remap=True):
        stacked = family_entries(lora_stack_entries(lora_stack), family, file_family)
        model, clip, loaded, words, report = load_loras(model, clip, stacked + loader_entries(loras), auto_remap)
        message = loader_words(words[:len(stacked)], words[len(stacked):])
        return io.NodeOutput(model, clip, message, loaded, ui={"trigger_words": [message], "anima": [report]})


class MooBoxLoraTriggers(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxLoraTriggers",
            display_name="LoRA Loader + Triggers (MooBox)",
            category="MooBox/LoRA",
            description="Loads a list of LoRAs and outputs the trigger words you switched on for each of them.",
            inputs=[
                io.Model.Input("model"),
                io.String.Input("loras", default="[]", extra_dict={"widgetType": "MOOBOX_LORATRIGGERS"}),
                io.Clip.Input("clip", optional=True),
                io.Combo.Input("family", options=FAMILIES, default="Any", optional=True, socketless=True, tooltip=FAMILY_TOOLTIP),
                io.Boolean.Input("default_active", default=False, optional=True, tooltip="Initial state of new word groups. Existing selections are kept."),
                io.Custom("LORA_STACK").Input("lora_stack", optional=True, tooltip=LORA_STACK_TOOLTIP),
                io.Boolean.Input("auto_remap", default=True, optional=True, advanced=True, tooltip=AUTO_REMAP_TOOLTIP),
            ],
            outputs=[io.Model.Output("MODEL"), io.Clip.Output("CLIP"), io.String.Output("trigger_words"), io.String.Output("loaded_loras")],
        )

    @classmethod
    def validate_inputs(cls, loras, **kwargs):
        return check_entries(loader_entries, loras)

    @classmethod
    def execute(cls, model, loras, clip=None, family="Any", default_active=False, lora_stack=None, auto_remap=True):
        stacked = family_entries(lora_stack_entries(lora_stack), family, file_family)
        model, clip, loaded, words, report = load_loras(model, clip, stacked + loader_entries(loras), auto_remap)
        message = chosen_words(words[:len(stacked)], words[len(stacked):], default_active)
        # The editor stores words read from the file on entries that came without any, so their pills show up.
        read = [[entry["name"], found] for entry, found in words[len(stacked):] if found and not entry.get("words")]
        return io.NodeOutput(model, clip, message, loaded, ui={"file_words": read, "anima": [report]})


EMPTY_STACK = '{"id":"","name":"","revision":0,"loras":[]}'


class MooBoxLoraStackLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        lora_stack = io.Custom("LORA_STACK")
        return io.Schema(
            node_id="MooBoxLoraStackLoader",
            display_name="Load LoRA Stack (MooBox)",
            category="MooBox/LoRA",
            description="Applies a Preset Stack of MooBox LM from the copy saved in the workflow, adds its switched-on LoRAs to LORA_STACK and outputs the trigger words switched on in the stack.",
            inputs=[
                io.Model.Input("model", optional=True),
                io.Clip.Input("clip", optional=True),
                io.String.Input("stack", default=EMPTY_STACK, socketless=True, extra_dict={"widgetType": "MOOBOX_LORASTACK"}),
                lora_stack.Input("lora_stack", optional=True, tooltip="LoRAs of earlier stack nodes; passed on first in LORA_STACK, not applied here."),
                io.Boolean.Input("auto_remap", default=True, optional=True, advanced=True, tooltip=AUTO_REMAP_TOOLTIP),
            ],
            outputs=[io.Model.Output("MODEL"), io.Clip.Output("CLIP"), lora_stack.Output("LORA_STACK"), io.String.Output("trigger_words"), io.String.Output("loaded_loras")],
        )

    @classmethod
    def validate_inputs(cls, stack, **kwargs):
        return check_entries(snapshot_entries, stack)

    @classmethod
    def execute(cls, stack, model=None, clip=None, lora_stack=None, auto_remap=True):
        entries = found_entries(snapshot_entries(stack))
        model, clip, loaded, words, report = load_loras(model, clip, entries, auto_remap)
        return io.NodeOutput(model, clip, chain_stack(lora_stack, stack_rows(entries)), loader_words(words, []), loaded, ui={"anima": [report]})


class MooBoxTriggerWords(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxTriggerWords",
            display_name="Trigger Words (MooBox)",
            category="MooBox/LoRA",
            inputs=[
                io.String.Input("selection", default='{"source":"","groups":[]}', extra_dict={"widgetType": "MOOBOX_TRIGGERS"}),
                io.Boolean.Input("default_active", default=False, tooltip="Initial state of new groups. Existing selections are kept."),
                io.String.Input("trigger_words", optional=True, force_input=True),
            ],
            outputs=[io.String.Output("filtered_trigger_words")],
        )

    @classmethod
    def execute(cls, selection, default_active=False, trigger_words=None):
        state = read_state(selection)
        source = state.get("source", "") if trigger_words is None else trigger_words
        return io.NodeOutput(filter_words(source, state, default_active), ui={"source": [source]})


EMPTY_CHARACTER = '{"id":"","name":"","revision":0,"outfit":"","cover":null,"face":"","body":"","description":"","negative":"","outfits":[],"loras":[],"images":[]}'


class MooBoxCharacter(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        lora_stack = io.Custom("LORA_STACK")
        return io.Schema(
            node_id="MooBoxCharacter",
            display_name="Character (MooBox)",
            category="MooBox/Prompt",
            description="Gives the tags, description, negative tags and LoRAs of a character of MooBox LM in the chosen outfit, from the copy saved in the workflow.",
            inputs=[
                io.String.Input("character_data", default=EMPTY_CHARACTER, socketless=True, extra_dict={"widgetType": "MOOBOX_CHARACTER_DATA"}),
                lora_stack.Input("lora_stack", optional=True, tooltip="LoRAs of earlier stack nodes; passed on first in LORA_STACK."),
            ],
            outputs=[
                io.Custom("MOOBOX_CHARACTER").Output("character", tooltip="The texts of the character in one wire, for the MooBox prompt nodes and Prompt Encode."),
                lora_stack.Output("LORA_STACK", tooltip="The LoRAs of the character, for the lora_stack input of a LoRA loader. This node loads nothing itself."),
                io.String.Output("tags", tooltip="Face, body and outfit."),
                io.String.Output("face_tags", tooltip="Face and hair only, for a face detailer."),
                io.String.Output("description", tooltip="The sentences about the character and the outfit."),
                io.String.Output("negative", tooltip="The negative tags."),
            ],
        )

    @classmethod
    def validate_inputs(cls, character_data):
        return missing_loras(saved_character(character_data)["loras"])

    @classmethod
    def execute(cls, character_data, lora_stack=None):
        saved = saved_character(character_data)
        character = chosen_text(saved)
        return io.NodeOutput(character, chain_stack(lora_stack, stack_rows(found_entries(saved["loras"]))), character["tags"], character["face_tags"], character["description"], character["negative"])


class MooBoxCharacterImage(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxCharacterImage",
            display_name="Character Image (MooBox)",
            category="MooBox/Prompt",
            description="Loads a reference image of a character from MooBox LM, in the outfit chosen in the Character node.",
            inputs=[
                io.Custom("MOOBOX_CHARACTER").Input("character", tooltip="A character of the Character node."),
                io.Combo.Input("role", options=[role.replace("_", " ") for role in ROLES], default=ROLES[0],
                               tooltip="Which image to load: the first one with this role in the chosen outfit, else the first one with this role that has no outfit."),
            ],
            outputs=[io.Image.Output("image")],
        )

    @classmethod
    def execute(cls, character, role):
        name = character["name"] or "The character"
        found = chosen_image(character, role.replace(" ", "_"))
        if found is None:
            outfit = f" for the outfit {character['outfit_name'] or character['outfit']}, nor one without an outfit" if character["outfit"] else ""
            raise ValueError(f"{name} has no image with the role '{role}'{outfit}. Add one on the Characters page of MooBox LM and press Refresh in the Character node.")
        path = image_file(os.path.join(folder_paths.get_user_directory(), "moobox"), character["id"], found["id"])
        if path is None:
            raise ValueError(f"The image of {name} with the role '{role}' is not in the library of this system.")
        return io.NodeOutput(image_tensor(path))


def image_tensor(path: str):
    """An image file as the IMAGE of one picture, turned as its EXIF says."""
    with Image.open(path) as image:
        pixels = np.array(ImageOps.exif_transpose(image).convert("RGB"))
    return torch.from_numpy(pixels.astype(np.float32) / 255.0)[None]


class MooBoxStudioImage(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxStudioImage",
            display_name="Studio Image (MooBox)",
            category="MooBox/Prompt",
            description="Loads a picture of a design of the Studio of MooBox LM. The Studio fills it in for the workflows it runs; a workflow opened from the Studio keeps working while the design is there.",
            inputs=[
                io.String.Input("design", default="", tooltip="The id of the design, as the Studio filled it in."),
                io.String.Input("picture", default="", tooltip="The id of the picture in that design."),
            ],
            outputs=[io.Image.Output("image")],
        )

    @classmethod
    def execute(cls, design, picture):
        path = picture_file(os.path.join(folder_paths.get_user_directory(), "moobox"), design, picture)
        if path is None:
            raise ValueError("This picture is not in a design of the Studio on this system. Draw it again from the Studio of MooBox LM.")
        return io.NodeOutput(image_tensor(path))


CHARACTER_TAGS_TOOLTIP = "A character of the Character node. Its tags go before those of this node, and a tag that repeats an earlier one is left out, whatever its weight."
CHARACTER_TEXT_TOOLTIP = CHARACTER_TAGS_TOOLTIP + " Its description goes before natural_text."


class MooBoxTagPrompt(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxTagPrompt",
            display_name="Tag Prompt (MooBox)",
            category="MooBox/Prompt",
            inputs=[io.String.Input("tags", default="", extra_dict={"widgetType": "MOOBOX_TAGS"})],
            outputs=[io.String.Output("tags")],
        )

    @classmethod
    def execute(cls, tags):
        return io.NodeOutput(format_tags(tags))


class MooBoxTagTextPrompt(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxTagTextPrompt",
            display_name="Tag + Text Prompt (MooBox)",
            category="MooBox/Prompt",
            inputs=[
                io.String.Input("tags", default="", extra_dict={"widgetType": "MOOBOX_TAGS"}),
                io.String.Input("natural_text", default="", multiline=True, extra_dict={"widgetType": "MOOBOX_TEXT"}),
                io.Combo.Input("order", options=["tags first", "text first"]),
                io.Custom("MOOBOX_CHARACTER").Input("character", optional=True, tooltip=CHARACTER_TEXT_TOOLTIP),
            ],
            outputs=[io.String.Output("prompt"), io.String.Output("tags"), io.String.Output("natural_language")],
        )

    @classmethod
    def execute(cls, tags, natural_text, order, character=None):
        if character:
            tags, natural_text = joined_tags(character["tags"], tags), sentences(character["description"], natural_text)
        parts = (format_tags(tags), natural_text.strip())
        return io.NodeOutput(join_prompt(*(parts if order == "tags first" else parts[::-1])), *parts)


class MooBoxWildcards(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxWildcards",
            display_name="Wildcards (MooBox)",
            category="MooBox/Prompt",
            description="Replaces __key__ with a value of an active wildcard pack of MooBox LM and {a|b} with one of its options; the seed decides the picks.",
            inputs=[
                io.String.Input("text", default="", multiline=True, extra_dict={"widgetType": "MOOBOX_TEXT"}),
                io.Int.Input("seed", default=0, min=0, max=0xffffffffffffffff, control_after_generate=True),
            ],
            outputs=[io.String.Output("text")],
        )

    # The active revision changes with every change of the active packs, so the node runs again after one.
    @classmethod
    def fingerprint_inputs(cls, text, seed):
        return text, seed, wildcards_revision()

    @classmethod
    def execute(cls, text, seed):
        table = active_wildcards()
        if table is None:
            return io.NodeOutput(text)
        picks = random.Random(seed)
        return io.NodeOutput(expand(text, table, lambda weights: picks.choices(range(len(weights)), weights)[0]))


MAX_SEEDS = 16
MAX_RANDOM = 2 ** 50


class MooBoxSeeds(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxSeeds",
            display_name="Seeds (MooBox)",
            category="MooBox/Utility",
            inputs=[io.String.Input("seeds", default="[-1]", socketless=True, extra_dict={"widgetType": "MOOBOX_SEEDS"})],
            outputs=[io.Int.Output(f"seed_{i}") for i in range(1, MAX_SEEDS + 1)],
            hidden=[io.Hidden.prompt, io.Hidden.unique_id],
        )

    # The editor replaces -1 when queueing; API prompts that still hold -1 get a new random seed on every run. A linked value is None here.
    @classmethod
    def fingerprint_inputs(cls, seeds):
        return float("nan") if seeds is None or -1 in json.loads(seeds) else seeds

    @classmethod
    def execute(cls, seeds):
        values = list(map(int, json.loads(seeds)))
        if not 1 <= len(values) <= MAX_SEEDS:
            raise ValueError(f"Use 1 to {MAX_SEEDS} seeds.")
        if -1 in values:
            values = [random.randrange(MAX_RANDOM) if seed == -1 else seed for seed in values]
            # Save nodes write this prompt into the picture and read the seed from it. It is the prompt of this run only, and its cache keys are already made.
            # A node that another node created while running is not in it.
            if cls.hidden.unique_id in cls.hidden.prompt:
                cls.hidden.prompt[cls.hidden.unique_id]["inputs"]["seeds"] = json.dumps(values)
        return io.NodeOutput(*values, *[0] * (MAX_SEEDS - len(values)))


class MooBoxIllustriousTags(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxIllustriousTags",
            display_name="Illustrious Tags (MooBox)",
            category="MooBox/Prompt",
            inputs=[
                io.String.Input("tags", default="", extra_dict={"widgetType": "MOOBOX_TAGS"}),
                io.Combo.Input("quality_tags", options=["front", "end"], tooltip="Where quality and year tags go. The rest is ordered: count, character, series, rating, artist, general, meta."),
                io.String.Input("trigger_words", optional=True, force_input=True),
                io.Combo.Input("unknown_tags", options=["end", "after series"], optional=True, tooltip="Where tags missing from the tag list go, such as LoRA trigger words: after the meta tags, or before the artist, where a model weighs them more."),
                io.Combo.Input("artist_tags", options=["before general", "after general"], optional=True, tooltip="NoobAI was trained with the artist before the general tags, Illustrious with the artist after them."),
                io.Boolean.Input("sort", default=True, optional=True, tooltip="Off: the tags keep the order you wrote them in; doubles are still removed."),
                io.Custom("MOOBOX_CHARACTER").Input("character", optional=True, tooltip=CHARACTER_TAGS_TOOLTIP),
            ],
            outputs=[io.String.Output("tags")],
        )

    @classmethod
    def execute(cls, tags, quality_tags, trigger_words=None, unknown_tags="end", artist_tags="before general", sort=True, character=None):
        words = trigger_words or ""
        text = joined_tags(character["tags"], tags, words) if character else join_prompt(tags, words)
        if not sort:
            return io.NodeOutput(format_tags(text))
        return io.NodeOutput(order_illustrious(text, tag_categories(), quality_tags == "front", unknown_tags == "after series", artist_tags == "after general"))


class MooBoxAnimaPrompt(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxAnimaPrompt",
            display_name="Anima Prompt (MooBox)",
            category="MooBox/Prompt",
            inputs=[
                io.String.Input("natural_text", default="", multiline=True, extra_dict={"widgetType": "MOOBOX_TEXT"}, optional=True, tooltip="Sentences for Anima, added after the tags exactly as written."),
                io.String.Input("tags", default="", optional=True, extra_dict={"widgetType": "MOOBOX_TAGS"}),
                io.String.Input("trigger_words", optional=True, force_input=True),
                io.Combo.Input("unknown_tags", options=["end", "after series"], optional=True, advanced=True, tooltip="Where tags missing from the tag list go, such as LoRA trigger words: last, or before the artist, where a model weighs them more."),
                io.Boolean.Input("sort", default=True, optional=True, advanced=True, tooltip="The order of the Anima model card: quality, score, meta, year and rating, then count, character, series, artist, general. Off: the tags keep the order you wrote them in. Artists of the tag list are written as @name either way; Anima barely follows an artist without the @."),
                io.Custom("MOOBOX_CHARACTER").Input("character", optional=True, tooltip=CHARACTER_TEXT_TOOLTIP),
            ],
            outputs=[io.String.Output("prompt"), io.String.Output("tags", tooltip="The tags of this node as they are in the prompt, without trigger_words and natural_text.")],
        )

    @classmethod
    def execute(cls, natural_text="", tags="", trigger_words=None, unknown_tags="end", sort=True, character=None):
        categories = tag_categories()
        words = trigger_words or ""
        text = join_prompt(tags, words)
        if character:
            text, tags, natural_text = joined_tags(character["tags"], tags, words), joined_tags(character["tags"], tags), sentences(character["description"], natural_text)
        ordered = order_anima(text, categories, unknown_tags == "after series", sort)
        return io.NodeOutput(join_prompt(ordered, natural_text), order_anima(tags, categories, unknown_tags == "after series", sort))


class MooBoxAnimaToIllustrious(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxAnimaToIllustrious",
            display_name="Anima to Illustrious Tags (MooBox)",
            category="MooBox/Prompt",
            description="Rewrites Anima tags for Illustrious: artists without the `@`, no score tags, and the order Illustrious models expect.",
            inputs=[
                io.String.Input("tags", default="", multiline=True, extra_dict={"widgetType": "MOOBOX_TEXT"}, tooltip="Anima tags, such as the tags output of Anima Prompt. Leave sentences out: they are split at their commas."),
                io.Combo.Input("quality_tags", options=["front", "end"], tooltip="Where quality and year tags go. The rest is ordered: count, character, series, rating, artist, general, meta."),
                io.Combo.Input("unknown_tags", options=["end", "after series"], tooltip="Where tags missing from the tag list go, such as LoRA trigger words: after the meta tags, or before the artist, where a model weighs them more."),
                io.Combo.Input("artist_tags", options=["before general", "after general"], tooltip="NoobAI was trained with the artist before the general tags, Illustrious with the artist after them."),
                io.String.Input("extra_tags", default="", multiline=True, extra_dict={"widgetType": "MOOBOX_TEXT"}, optional=True, tooltip="Tags to add for Illustrious, such as its quality tags and tags that ask for detail. They are ordered along with the rest."),
                io.String.Input("trigger_words", optional=True, force_input=True, tooltip="Trigger words of the LoRAs of the Illustrious model."),
            ],
            outputs=[io.String.Output("tags")],
        )

    @classmethod
    def execute(cls, tags, quality_tags, unknown_tags, artist_tags, extra_tags="", trigger_words=None):
        text = join_prompt(join_prompt(tags, extra_tags), trigger_words or "")
        return io.NodeOutput(anima_to_illustrious(text, tag_categories(), quality_tags == "front", unknown_tags == "after series", artist_tags == "after general"))


# The setting "Free the text encoders after Prompt Encode"; the canvas side sends it to /moobox-encode/free-encoders.
_free_encoders = False


def set_free_encoders(enabled: bool) -> None:
    global _free_encoders
    _free_encoders = enabled


class MooBoxPromptEncode(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxPromptEncode",
            display_name="Prompt Encode (MooBox)",
            category="MooBox/Prompt",
            description="Encodes the text plus trigger words as positive and builds the negative from its own text or by zeroing out the positive. With a Qwen3.5 encoder chosen in Load Combined, the positive uses both text encoders.",
            inputs=[
                io.Clip.Input("clip"),
                io.String.Input("text", default="", multiline=True, extra_dict={"widgetType": "MOOBOX_TEXT"}),
                io.String.Input("trigger_words", optional=True, force_input=True),
                io.Combo.Input("negative_mode", options=["text", "zero out"], tooltip="text: encode negative_text, for SDXL, Anima and MOSS. zero out: zero the positive conditioning, for models without a negative prompt such as Krea 2."),
                io.String.Input("negative_text", default="", multiline=True, extra_dict={"widgetType": "MOOBOX_TEXT"}, tooltip="Only used when negative_mode is text."),
                io.Custom("MOOBOX_CHARACTER").Input("character", optional=True, tooltip="A character of the Character node. Only its negative tags are used, when negative_mode is text: those that negative_text does not hold yet go after it. Connect the character to the prompt node too for its tags and description."),
            ],
            outputs=[io.Conditioning.Output("positive"), io.Conditioning.Output("negative"), io.String.Output("prompt")],
        )

    @classmethod
    def execute(cls, clip, text, negative_mode, negative_text, trigger_words=None, character=None):
        prompt = join_prompt(text, trigger_words or "")
        expanded = anima_expanded is not None and anima_expanded.is_expanded_clip(clip)
        positive = anima_expanded.encode_expanded(clip, prompt) if expanded else nodes.CLIPTextEncode().encode(clip, prompt)[0]
        if negative_mode == "zero out":
            # ConditioningZeroOut keeps what it does not know, so the Qwen3.5 part has to go first.
            negative = nodes.ConditioningZeroOut().zero_out(anima_expanded.native_conditioning(positive) if expanded else positive)[0]
        else:
            negative = nodes.CLIPTextEncode().encode(clip, added_negative(negative_text, character["negative"]) if character else negative_text)[0]
        if expanded and _free_encoders:
            anima_expanded.release(clip)
        return io.NodeOutput(positive, negative, prompt)


class MooBoxGroupsToggle(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxGroupsToggle",
            display_name="Groups Toggle (MooBox)",
            category="MooBox/Utility",
            description="One switch per group to bypass or mute all nodes in it. Frontend only; never runs.",
            inputs=[
                io.Combo.Input("action", options=["bypass", "mute"], tooltip="What switching a group off does to its nodes."),
                io.String.Input("match_title", default="", tooltip="Only show groups whose title matches this text or regular expression.", advanced=True),
                io.String.Input("match_colors", default="", tooltip="Only show groups with these colors: ComfyUI color names or hex values, comma separated.", advanced=True),
                io.Combo.Input("sort", options=["position", "alphanumeric"], advanced=True),
                io.Boolean.Input("root_graph", display_name="root graph", default=True, tooltip="On: list the groups of the graph this node is in. Off: list the groups inside subgraphs instead and choose one below."),
                io.Combo.Input("match_subgraph", display_name="subgraph", options=["(all)"], tooltip="Only list the groups of this subgraph and the subgraphs inside it. The list is filled in by the editor."),
            ],
            outputs=[],
        )

    @classmethod
    def execute(cls, action, match_title, match_colors, sort, root_graph, match_subgraph):
        return io.NodeOutput()


# Fixed IMAGE types: core's ComfySwitchNode resolves its "*" types on queue, which changes the saved workflow after every run.
class MooBoxImageSwitch(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxImageSwitch",
            display_name="Image Switch (MooBox)",
            category="MooBox/Utility",
            description="Passes on_true or on_false through. Only the selected branch runs.",
            inputs=[
                io.Boolean.Input("switch", default=False),
                io.Image.Input("on_false", lazy=True, optional=True),
                io.Image.Input("on_true", lazy=True, optional=True),
            ],
            outputs=[io.Image.Output()],
        )

    # ComfyUI passes None for a connected but not yet evaluated lazy input and leaves out an
    # unconnected one, so _MISSING means "not connected". Requesting an unconnected input fails the prompt.
    @classmethod
    def check_lazy_status(cls, switch, on_false=_MISSING, on_true=_MISSING):
        name, value = ("on_true", on_true) if switch else ("on_false", on_false)
        if value is None:
            return [name]
        return None

    @classmethod
    def execute(cls, switch, on_false=_MISSING, on_true=_MISSING):
        name, value = ("on_true", on_true) if switch else ("on_false", on_false)
        if value is _MISSING:
            raise ValueError(f"Image Switch: switch is {'on' if switch else 'off'} but {name} is not connected.")
        return io.NodeOutput(value)


class MooBoxImg2ImgPass(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxImg2ImgPass",
            display_name="Img2Img Pass (MooBox)",
            category="MooBox/Utility",
            description="VAE Encode, KSampler and VAE Decode in one node. When disabled the image passes through and model, conditioning and VAE are not evaluated.",
            inputs=[
                io.Image.Input("image"),
                io.Model.Input("model", lazy=True),
                io.Conditioning.Input("positive", lazy=True),
                io.Conditioning.Input("negative", lazy=True),
                io.Vae.Input("vae", lazy=True),
                io.Int.Input("seed", default=0, min=0, max=0xffffffffffffffff),
                io.Int.Input("steps", default=20, min=1, max=10000),
                io.Float.Input("cfg", default=8.0, min=0.0, max=100.0, step=0.1, round=0.01),
                io.Combo.Input("sampler_name", options=comfy.samplers.KSampler.SAMPLERS),
                io.Combo.Input("scheduler", options=comfy.samplers.KSampler.SCHEDULERS),
                io.Float.Input("denoise", default=1.0, min=0.0, max=1.0, step=0.01),
                io.Boolean.Input("enabled", default=True, tooltip="Off: the image passes through unchanged."),
            ],
            outputs=[io.Image.Output()],
        )

    @classmethod
    def check_lazy_status(cls, image, model, positive, negative, vae, seed, steps, cfg, sampler_name, scheduler, denoise, enabled):
        if not enabled:
            return None
        return [name for name, value in (("model", model), ("positive", positive), ("negative", negative), ("vae", vae)) if value is None] or None

    @classmethod
    def execute(cls, image, model, positive, negative, vae, seed, steps, cfg, sampler_name, scheduler, denoise, enabled):
        if not enabled:
            return io.NodeOutput(image)
        latent = nodes.VAEEncode().encode(vae, image)[0]
        latent = nodes.common_ksampler(model, seed, steps, cfg, sampler_name, scheduler, positive, negative, latent, denoise=denoise)[0]
        return io.NodeOutput(nodes.VAEDecode().decode(vae, latent)[0])


# Fixed slots: Autogrow repeats a single socket and forces widgets to sockets, so it cannot hold an image plus strength widgets per lock.
UNION_LOCKS = 4


def union_lock_inputs():
    return [
        io.Image.Input("image", optional=True, tooltip="Without an image this lock does nothing."),
        io.Float.Input("strength", default=1.0, min=0.0, max=10.0, step=0.01),
        io.Float.Input("start_percent", default=0.0, min=0.0, max=1.0, step=0.001),
        io.Float.Input("end_percent", default=1.0, min=0.0, max=1.0, step=0.001),
    ]


class MooBoxUnionControlNetStack(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        union_types = ["auto"] + list(UNION_CONTROLNET_TYPES)
        return io.Schema(
            node_id="MooBoxUnionControlNetStack",
            display_name="Union ControlNet Stack (MooBox)",
            category="MooBox/Utility",
            description="Applies up to four locks of one union ControlNet in order, each with Set Union ControlNet Type and Apply ControlNet.",
            inputs=[
                io.Conditioning.Input("positive"),
                io.Conditioning.Input("negative"),
                io.ControlNet.Input("control_net"),
                io.Vae.Input("vae", optional=True),
                *[io.DynamicCombo.Input(f"lock_{i}", options=[io.DynamicCombo.Option("off", [])] + [io.DynamicCombo.Option(name, union_lock_inputs()) for name in union_types],
                                        tooltip="The union ControlNet type of this lock, or off.") for i in range(1, UNION_LOCKS + 1)],
            ],
            outputs=[io.Conditioning.Output("positive"), io.Conditioning.Output("negative")],
        )

    @classmethod
    def execute(cls, positive, negative, control_net, vae=None, **locks):
        set_type = nodes.NODE_CLASS_MAPPINGS["SetUnionControlNetType"]
        for i in range(1, UNION_LOCKS + 1):
            lock = locks[f"lock_{i}"]
            if lock[f"lock_{i}"] == "off" or lock.get("image") is None:
                continue
            typed = set_type.execute(control_net, lock[f"lock_{i}"]).result[0]
            positive, negative = nodes.ControlNetApplyAdvanced().apply_controlnet(positive, negative, typed, lock["image"], lock["strength"], lock["start_percent"], lock["end_percent"], vae=vae)
        return io.NodeOutput(positive, negative)


class MooBoxUpscaleRefine(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxUpscaleRefine",
            display_name="Upscale Refine (MooBox)",
            category="MooBox/Utility",
            description="Upscale Image (using Model) and Upscale Image By, then optionally VAE Encode, Latent Multiply, KSampler and VAE Decode with an optional union ControlNet tile lock. Inputs that are not needed are not evaluated.",
            inputs=[
                io.Image.Input("image"),
                io.Boolean.Input("upscale", default=True, tooltip="Off: skips the upscale model and scale_by; refine still runs when it is on."),
                io.Combo.Input("upscale_model", options=folder_paths.get_filename_list("upscale_models")),
                io.Float.Input("scale_by", default=0.5, min=0.01, max=8.0, step=0.01, tooltip="Applied after the upscale model, for example 0.5 turns a 4x model into 2x."),
                io.Combo.Input("upscale_method", options=nodes.ImageScaleBy.upscale_methods, default="lanczos"),
                io.Boolean.Input("refine", default=True, tooltip="Off: only the model upscale and scaling run; model, conditioning, VAE and ControlNet are not evaluated."),
                io.Float.Input("latent_multiplier", default=1.0, min=-10.0, max=10.0, step=0.01, tooltip="Latent Multiply before sampling, to compensate brightness.", advanced=True),
                io.Model.Input("model", lazy=True),
                io.Conditioning.Input("positive", lazy=True),
                io.Conditioning.Input("negative", lazy=True),
                io.Vae.Input("vae", lazy=True),
                io.Int.Input("seed", default=0, min=0, max=0xffffffffffffffff),
                io.Int.Input("steps", default=20, min=1, max=10000),
                io.Float.Input("cfg", default=5.0, min=0.0, max=100.0, step=0.1, round=0.01),
                io.Combo.Input("sampler_name", options=comfy.samplers.KSampler.SAMPLERS, default="dpmpp_2m"),
                io.Combo.Input("scheduler", options=comfy.samplers.KSampler.SCHEDULERS, default="karras"),
                io.Float.Input("denoise", default=0.3, min=0.0, max=1.0, step=0.01),
                io.ControlNet.Input("control_net", lazy=True, optional=True, tooltip="A union ControlNet for the tile lock on the scaled image."),
                io.Float.Input("tile_strength", default=0.0, min=0.0, max=10.0, step=0.01, tooltip="0: no tile lock.", advanced=True),
                io.Float.Input("tile_start_percent", default=0.0, min=0.0, max=1.0, step=0.001, advanced=True),
                io.Float.Input("tile_end_percent", default=1.0, min=0.0, max=1.0, step=0.001, advanced=True),
            ],
            outputs=[io.Image.Output()],
        )

    @classmethod
    def check_lazy_status(cls, image, upscale, upscale_model, scale_by, upscale_method, refine, latent_multiplier, model, positive, negative, vae, seed, steps, cfg, sampler_name, scheduler, denoise,
                          tile_strength, tile_start_percent, tile_end_percent, control_net=_MISSING):
        if not refine:
            return None
        needed = [("model", model), ("positive", positive), ("negative", negative), ("vae", vae)]
        if tile_strength > 0:
            needed.append(("control_net", control_net))
        return [name for name, value in needed if value is None] or None

    @classmethod
    def execute(cls, image, upscale, upscale_model, scale_by, upscale_method, refine, latent_multiplier, model, positive, negative, vae, seed, steps, cfg, sampler_name, scheduler, denoise,
                tile_strength, tile_start_percent, tile_end_percent, control_net=_MISSING):
        if upscale:
            upscale_model = nodes.NODE_CLASS_MAPPINGS["UpscaleModelLoader"].execute(upscale_model).result[0]
            image = nodes.NODE_CLASS_MAPPINGS["ImageUpscaleWithModel"].execute(upscale_model, image).result[0]
            image = nodes.ImageScaleBy().upscale(image, upscale_method, scale_by)[0]
        if not refine:
            return io.NodeOutput(image)
        if control_net is not _MISSING and tile_strength > 0:
            tile = nodes.NODE_CLASS_MAPPINGS["SetUnionControlNetType"].execute(control_net, "tile").result[0]
            positive, negative = nodes.ControlNetApplyAdvanced().apply_controlnet(positive, negative, tile, image, tile_strength, tile_start_percent, tile_end_percent, vae=vae)
        latent = nodes.VAEEncode().encode(vae, image)[0]
        latent = nodes.NODE_CLASS_MAPPINGS["LatentMultiply"].execute(latent, latent_multiplier).result[0]
        latent = nodes.common_ksampler(model, seed, steps, cfg, sampler_name, scheduler, positive, negative, latent, denoise=denoise)[0]
        return io.NodeOutput(nodes.VAEDecode().decode(vae, latent)[0])


def sigma_schedule(model, steps, sampler_name, scheduler):
    return comfy.samplers.KSampler(model, steps, model.load_device, sampler_name, scheduler, 1.0, model.model_options).sigmas.tolist()


def zero_conditioning(conditioning):
    out = []
    for cond, extra in conditioning:
        extra = {key: torch.zeros_like(value) if key in ("pooled_output", "conditioning_lyrics") and value is not None else value for key, value in extra.items()}
        out.append([torch.zeros_like(cond), extra])
    return out


class MooBoxKrea2ModelSampling(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxKrea2ModelSampling",
            display_name="Krea 2 Model Sampling (MooBox)",
            category="MooBox/Utility",
            description="Sets the sampling shift of a Krea 2 model: raw follows the image size, turbo is fixed at 1.15, manual uses manual_shift.",
            inputs=[
                io.Model.Input("model"),
                io.DynamicCombo.Input("sampling_mode", options=[
                    io.DynamicCombo.Option("raw_dynamic", [io.Int.Input("width", default=1024, min=16, max=nodes.MAX_RESOLUTION, step=8), io.Int.Input("height", default=1024, min=16, max=nodes.MAX_RESOLUTION, step=8)]),
                    io.DynamicCombo.Option("turbo_fixed", []),
                    io.DynamicCombo.Option("manual", [io.Float.Input("manual_shift", default=1.15, min=0.0, max=100.0, step=0.01, round=False)]),
                ]),
            ],
            outputs=[io.Model.Output()],
        )

    @classmethod
    def execute(cls, model, sampling_mode):
        class ModelSamplingKrea2(comfy.model_sampling.ModelSamplingFlux, comfy.model_sampling.CONST):
            pass

        model_sampling = ModelSamplingKrea2(model.model.model_config)
        model_sampling.set_parameters(shift=krea2_shift(sampling_mode["sampling_mode"], sampling_mode.get("width", 0), sampling_mode.get("height", 0), sampling_mode.get("manual_shift", 0)))
        patched = model.clone()
        patched.add_object_patch("model_sampling", model_sampling)
        return io.NodeOutput(patched)


class MooBoxTwoStageSampler(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        samplers, schedulers = comfy.samplers.KSampler.SAMPLERS, comfy.samplers.KSampler.SCHEDULERS
        return io.Schema(
            node_id="MooBoxTwoStageSampler",
            display_name="Two-Stage Sampler (MooBox)",
            category="MooBox/Utility",
            description="Two models share one noise schedule: stage 1 (for example a raw model) denoises the first part, stage 2 (for example a turbo model) finishes it. The leftover noise is handed over at the same sigma, or the latent is resized and renoised.",
            inputs=[
                io.Model.Input("stage1_model"),
                io.Model.Input("stage2_model"),
                io.Conditioning.Input("positive"),
                io.Conditioning.Input("negative"),
                io.Latent.Input("latent_image"),
                io.Int.Input("seed", default=0, min=0, max=0xffffffffffffffff, control_after_generate=True),
                io.Float.Input("handoff_percent", default=16.67, min=0.0, max=100.0, step=0.01, tooltip="Share of stage 1 steps that stage 1 runs. 0: stage 2 does everything. 100: stage 1 does everything."),
                io.Int.Input("stage1_steps", default=52, min=1, max=10000),
                io.Float.Input("stage1_cfg", default=4.0, min=0.0, max=100.0, step=0.1, round=0.01),
                io.Combo.Input("stage1_sampler_name", options=samplers, default="euler"),
                io.Combo.Input("stage1_scheduler", options=schedulers, default="simple"),
                io.Int.Input("stage2_steps", default=12, min=1, max=10000),
                io.Float.Input("stage2_cfg", default=1.0, min=0.0, max=100.0, step=0.1, round=0.01),
                io.Combo.Input("stage2_sampler_name", options=samplers, default="euler"),
                io.Combo.Input("stage2_scheduler", options=schedulers, default="simple"),
                io.Float.Input("upscale_by", default=1.0, min=0.01, max=8.0, step=0.01, tooltip="Resizes the latent between the stages. Above or below 1, stage 1 ends fully denoised and stage 2 adds fresh noise."),
                io.Combo.Input("upscale_method", options=nodes.LatentUpscaleBy.upscale_methods, default="bislerp"),
                io.Conditioning.Input("stage2_positive", optional=True, tooltip="Defaults to positive."),
                io.Conditioning.Input("stage2_negative", optional=True, tooltip="Defaults to negative."),
            ],
            outputs=[io.Latent.Output()],
        )

    @classmethod
    def execute(cls, stage1_model, stage2_model, positive, negative, latent_image, seed, handoff_percent, stage1_steps, stage1_cfg, stage1_sampler_name, stage1_scheduler,
                stage2_steps, stage2_cfg, stage2_sampler_name, stage2_scheduler, upscale_by, upscale_method, stage2_positive=None, stage2_negative=None):
        mappings = nodes.NODE_CLASS_MAPPINGS
        sample = lambda model, noise, cfg, pos, neg, sampler_name, schedule, latent: mappings["SamplerCustom"].execute(
            model, noise, seed, cfg, pos, neg, mappings["KSamplerSelect"].execute(sampler_name).result[0], torch.tensor(schedule), latent).result[0]
        stage2_positive = positive if stage2_positive is None else stage2_positive
        stage2_negative = negative if stage2_negative is None else stage2_negative
        if stage2_cfg == 1.0:
            stage2_negative = zero_conditioning(stage2_negative)
        resize = upscale_by != 1.0
        stage1_sigmas = sigma_schedule(stage1_model, stage1_steps, stage1_sampler_name, stage1_scheduler)
        stage2_sigmas = sigma_schedule(stage2_model, stage2_steps, stage2_sampler_name, stage2_scheduler)
        if handoff_percent >= 100:
            return io.NodeOutput(sample(stage1_model, True, stage1_cfg, positive, negative, stage1_sampler_name, stage1_sigmas, latent_image))
        if handoff_percent <= 0:
            if resize:
                latent_image = nodes.LatentUpscaleBy().upscale(latent_image, upscale_method, upscale_by)[0]
            return io.NodeOutput(sample(stage2_model, True, stage2_cfg, stage2_positive, stage2_negative, stage2_sampler_name, stage2_sigmas, latent_image))
        stage1_sigmas, stage2_sigmas = split_sigmas(stage1_sigmas, stage2_sigmas, handoff_percent, resize)
        latent = sample(stage1_model, True, stage1_cfg, positive, negative, stage1_sampler_name, stage1_sigmas, latent_image)
        if resize:
            latent = nodes.LatentUpscaleBy().upscale(latent, upscale_method, upscale_by)[0]
        return io.NodeOutput(sample(stage2_model, resize, stage2_cfg, stage2_positive, stage2_negative, stage2_sampler_name, stage2_sigmas, latent))


class MooBoxIllustriousResolution(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxIllustriousResolution",
            display_name="Illustrious Resolution (MooBox)",
            category="MooBox/Utility",
            inputs=[io.Combo.Input("resolution", options=list(ILLUSTRIOUS_RESOLUTIONS), default="Portrait 832 x 1216 (13:19)")],
            outputs=[io.Int.Output("width"), io.Int.Output("height")],
        )

    @classmethod
    def execute(cls, resolution):
        return io.NodeOutput(*ILLUSTRIOUS_RESOLUTIONS[resolution])
