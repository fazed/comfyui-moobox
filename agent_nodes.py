"""What an agent has to know about the MooBox nodes, for the tools get_nodes, make_lora_value, make_character_value and check_moobox_nodes of
the MCP server.

Types, defaults, options and outputs come from the registered node classes at the moment of the question; only what a schema cannot say is written here
(`TEXTS`). `NodeGuide` is handed to the manager when the pack loads, so the manager itself imports nothing of the pack. Its methods read files and block:
call them in a thread. They load no model, write nothing and answer names relative to ComfyUI's folders only.
"""
from __future__ import annotations

import difflib
import inspect
import json
import logging
import math
import os
import re
import struct
from dataclasses import dataclass, field
from functools import cached_property

import comfy.utils
import folder_paths
import nodes
from comfy_api.latest import io
from comfy_execution.validation import validate_node_input

from .loaders import CHECKPOINT_ENTRY, MODEL_FOLDERS, misfits, model_name, model_path, unet_path
from .logic import family_entries, group_key, merge_words, model_family, read_state, resolve_lora_name, split_words, stack_entries
from .manager.core.characterfiles import ROLES, image_file
from .manager.core.charactertext import WORDS as BUILD_WORDS, added_negative, chosen_image, chosen_text, saved_character
from .nodes import MAX_SEEDS, file_family, file_fit, file_words, resolve_lora
from .routes import family_info

logger = logging.getLogger(__name__)

LOADER, TRIGGERS, STACK, WORDS = "MooBoxLoraLoader", "MooBoxLoraTriggers", "MooBoxLoraStackLoader", "MooBoxTriggerWords"
CHARACTER, CHARACTER_IMAGE, ENCODE = "MooBoxCharacter", "MooBoxCharacterImage", "MooBoxPromptEncode"
LORA_NODES = (LOADER, TRIGGERS, STACK)
# The nodes that add their LoRAs to a LORA_STACK; a character applies none itself.
STACK_NODES = (STACK, CHARACTER)
# The input of each of these nodes that holds its LoRAs, and the output with the trigger words.
LORA_INPUT = {LOADER: "loras", TRIGGERS: "loras", STACK: "stack", CHARACTER: "character_data"}
WORDS_OUTPUT = {LOADER: 2, TRIGGERS: 2, STACK: 3, WORDS: 0}
# The inputs through which the text of a prompt passes, from Prompt Encode back to a character.
PROMPT_INPUTS = ("text", "tags", "natural_text", "extra_tags", "character")
CORE_LORA_NODES = ("LoraLoader", "LoraLoaderModelOnly")
# The loaders a model can be followed back to: the folder of their list (None: the list of Load Combined) and the input with the name.
MODEL_LOADERS = {"MooBoxCheckpointLoader": ("checkpoints", "ckpt_name"), "CheckpointLoaderSimple": ("checkpoints", "ckpt_name"), "MooBoxCombinedLoader": (None, "unet_name"),
                 "MooBoxDiffusionModelLoader": ("diffusion_models", "unet_name"), "UNETLoader": ("diffusion_models", "unet_name")}
WIDGET_TYPES = ("STRING", "INT", "FLOAT", "BOOLEAN", "COMBO")
# A longer list of options is not written out.
OPTIONS_SHOWN = 12
CLOSE_NAMES = 3
MAX_NODES = 1000
MAX_LORAS = 100
SHOWN = 120

RULES = [
    "Give every required input, also one with a default: only the editor fills defaults in. An optional input may be left out.",
    "A link is [\"<node id>\", <output index>]; node ids are text and outputs count from 0.",
    "The API format has no bypass or mute: leave a node out and link around it.",
    "An input with a JSON value takes that JSON as text, not as a list or object. A link to a text output works too, but its content cannot be checked before the run.",
    "File names in the examples are made up.",
]


# ---------------------------------------------------------------- texts

@dataclass(frozen=True)
class Text:
    """The handwritten part about one node. Keys of `inputs`, `values`, `json` and `outputs` are names of the live schema; tests check that."""
    purpose: str
    use_when: str
    # About an input, next to its tooltip.
    inputs: dict = field(default_factory=dict)
    # How to get a value of an input whose options are files or too many to show.
    values: dict = field(default_factory=dict)
    # Per input that holds JSON: its format and an example value.
    json: dict = field(default_factory=dict)
    outputs: dict = field(default_factory=dict)
    notes: tuple = ()
    # Inputs of the snippet that the schema does not give: file names and optional inputs worth connecting.
    example: dict = field(default_factory=dict)


# The nodes that the links of the snippets name, by the type of an input.
SOURCES = {"MODEL": ["loader", 0], "CLIP": ["loader", 1], "VAE": ["loader", 2], "IMAGE": ["decode", 0], "LATENT": ["latent", 0], "CONTROL_NET": ["controlnet", 0],
           "CONDITIONING": ["prompt", 0], "STRING": ["loras", 2], "LORA_STACK": ["stack", 2], "MOOBOX_CHARACTER": ["character", 0]}
NEGATIVE = ["prompt", 1]

LORA_KEYS = ("A list of objects, applied in order. name: loader_name of search_models. strength: on the model, 1 when left out. clipStrength: on the text encoder, equal to strength "
             "when left out. active: false skips the LoRA. words: its trigger words; left out or empty, they are read from the file. ")
SELECTION = ("groups has one group per entry of words (one entry can hold several words with commas): text, exactly that entry; active; strength, the weight of the group; items, one per "
             "word with text, active and optionally strength. Words that are not named are on in a group that is on. ")
INK_WORDS = ["inksketch", "pen lines, hatching"]
INK_SELECTION = {"groups": [{"text": "inksketch", "active": True, "strength": 1, "items": [{"text": "inksketch", "active": True}]},
                            {"text": "pen lines, hatching", "active": True, "strength": 1, "items": [{"text": "pen lines", "active": True, "strength": 1.2}, {"text": "hatching", "active": False}]}]}
INK = {"name": "styles/ink_sketch.safetensors", "strength": 0.75, "clipStrength": 0.75, "linked": True, "active": True}
LORA_NAME = "make_lora_value writes this value."
LORA_NOTES = (
    "Connect clip as well, unless the LoRA has no text encoder part; without clip the CLIP output is empty.",
    "trigger_words does nothing until it is connected to the prompt node (trigger_words of Prompt Encode) or the words are typed in the prompt.",
    "LoRAs of lora_stack are applied first. Connect LORA_STACK from a Character node, or from a Load LoRA Stack without model and clip, or its LoRAs are applied twice.",
    "The same LoRA may be in the list only once.",
)
FAMILY = "Leave it out, or Any, unless one lora_stack serves two models."
CHARACTER_TEXTS = "Of a Character node (output 0): its tags go before tags, its description before natural_text. Connect it to Prompt Encode too, for the negative tags."
SAMPLERS = "An option of ComfyUI's KSampler (nodes of comfy-mcp lists them). Take the value of the recipe or the model notes."
CHECKPOINT = "search_models with library checkpoints and sub_type checkpoint -> loader_name."
DIFFUSION = "search_models with library checkpoints and sub_type diffusion_model -> loader_name."
OTHER = "search_models with library other -> loader_name."
TAG_LIST = "The order needs the tag list of the user; tags it does not know count as unknown_tags."
JOINED = "Parts are joined with a comma, or with a space after a sentence."

TEXTS = {
    LOADER: Text(
        "Applies a list of LoRAs to one model and outputs all their trigger words.",
        "Instead of a chain of LoraLoader nodes, when every trigger word may be used. For a choice of words take LoRA Loader + Triggers.",
        inputs={"family": FAMILY, "loras": LORA_NAME}, json={"loras": (LORA_KEYS + "Word choices do not exist here.", [{**INK, "words": INK_WORDS}])},
        outputs={"trigger_words": "All words of the active LoRAs, groups split by ',, '.", "loaded_loras": "<lora:name:strength> tags of the applied LoRAs."},
        notes=LORA_NOTES, example={"clip": SOURCES["CLIP"]}),
    TRIGGERS: Text(
        "Applies a list of LoRAs and outputs the trigger words that are switched on per LoRA.",
        "The usual choice when a workflow has LoRAs with trigger words and the user goes on working in ComfyUI.",
        inputs={"family": FAMILY, "loras": LORA_NAME, "default_active": "false switches off every word group that selection does not name, so a LoRA without selection gives no trigger words."},
        json={"loras": (LORA_KEYS + "selection: which words are on. " + SELECTION + "A group that is not named, and a LoRA without selection, follows default_active.",
                        [{**INK, "words": INK_WORDS, "selection": INK_SELECTION}])},
        outputs={"trigger_words": "The words that are on, joined with commas, weights as (word:1.2).", "loaded_loras": "<lora:name:strength> tags of the applied LoRAs."},
        notes=LORA_NOTES, example={"clip": SOURCES["CLIP"]}),
    STACK: Text(
        "Applies or passes on a Preset Stack: a saved set of LoRAs with strengths and word choices.",
        "When the user names a Preset Stack, or one set of LoRAs goes to several loaders.",
        inputs={"stack": "make_lora_value with stack_id writes this value."},
        json={"stack": ("An object with the id, name and revision of the stack and loras, a list like that of LoRA Loader without words. selection (optional): which words are on. " + SELECTION +
                        "A group that is not named, and a LoRA without selection, is on.",
                        {"id": "0123456789abcdef0123456789abcdef", "name": "Sketchbook", "revision": 1,
                         "loras": [{"name": INK["name"], "strength": 0.75, "clipStrength": 0.75, "active": True, "selection": INK_SELECTION}]})},
        outputs={"MODEL": "Empty without model.", "CLIP": "Empty without clip.", "LORA_STACK": "The LoRAs of this stack after those of lora_stack, for lora_stack of a MooBox loader.",
                 "trigger_words": "The words that are on for this stack."},
        notes=("Use one of two ways. A: connect model and clip, use MODEL and CLIP, leave LORA_STACK alone. B: leave model and clip out and connect LORA_STACK to lora_stack of LoRA Loader or "
               "LoRA Loader + Triggers. Both together apply the LoRAs twice.",
               "In way B the trigger_words of the loader already hold the words of the stack.",
               "lora_stack is passed on, never applied here.",
               "The node runs from the copy in stack, not from the library."),
        example={"model": SOURCES["MODEL"], "clip": SOURCES["CLIP"]}),
    WORDS: Text(
        "Switches trigger words on or off after a LoRA Loader.",
        "Only behind LoRA Loader or Load LoRA Stack; LoRA Loader + Triggers has this built in.",
        inputs={"trigger_words": "trigger_words of LoRA Loader (index 2) or Load LoRA Stack (index 3).", "default_active": "false switches off every group that selection does not name."},
        json={"selection": ("An object with source, the words to use when trigger_words is not connected (groups split by ',, '), and groups. " + SELECTION + "A group that is not named follows default_active.",
                            {"source": "", **INK_SELECTION})},
        notes=("For all words: selection {\"source\":\"\",\"groups\":[]} with default_active true.",), example={"trigger_words": SOURCES["STRING"]}),
    "MooBoxImageCompare": Text(
        "Shows two or more images to compare them in the editor.", "For the user in the editor; an agent reads images from a save node.",
        notes=("It saves previews in the temp folder only.",)),
    CHARACTER: Text(
        "Puts a character of the library in a prompt: its tags, description, negative tags and LoRAs in one outfit.",
        "When the user names one of their characters, or wants the same person in several pictures.",
        inputs={"character_data": "make_character_value writes this value.", "lora_stack": "Only to pass on LoRAs of an earlier stack or character."},
        json={"character_data": ("An object. id, name and revision of the character; outfit, the id of the outfit that is worn, empty for none; face, body, description and negative, texts; build_tags "
                                 "and build_text, the words of its proportions, and base_tags and base_text, those of a nude base, which go in without an outfit only; outfits, objects with "
                                 "id, name, tags and description; loras, a list like that of LoRA Loader without words, with an optional selection as in Load LoRA Stack; images, objects with id, role (sheet, "
                                 "face, full_body or other), outfit (an id, or empty) and nsfw_level; cover, null or the id and nsfw_level of an image.",
                                 {"id": "0123456789abcdef0123456789abcdef", "name": "Mira Vale", "revision": 1, "outfit": "11111111", "cover": None, "face": "red hair, green eyes", "body": "tall",
                                  "description": "A tall woman.", "negative": "hat", "outfits": [{"id": "11111111", "name": "Raincoat", "tags": "yellow raincoat, boots", "description": "She wears a raincoat."}],
                                  "loras": [{"name": INK["name"], "strength": 0.75, "clipStrength": 0.75, "active": True}],
                                  "images": [{"id": "0123456789abcdef" * 4, "role": "sheet", "outfit": "", "nsfw_level": 0}]})},
        outputs={"character": "Connect it to the character input of the prompt node (Illustrious Tags, Anima Prompt, Tag + Text Prompt) and to that of Prompt Encode.",
                 "tags": "For other nodes. Do not connect it to a prompt that already gets character."},
        notes=("Connect character twice: the prompt node adds the tags and the description, Prompt Encode only the negative tags, with negative_mode text.",
               "The node loads no LoRA. Connect LORA_STACK to lora_stack of LoRA Loader or LoRA Loader + Triggers, whose trigger_words then hold the words of these LoRAs; do not put the same LoRAs in that loader.",
               "A value that cannot be read, or an outfit the character does not have, gives no error: the prompt then lacks those tags.",
               "The node runs from the copy in character_data, not from the library.")),
    CHARACTER_IMAGE: Text(
        "Loads a reference image of a character.", "For an IP-Adapter, ControlNet or edit node that needs a picture of the character.",
        inputs={"character": "Of a Character node (output 0).", "role": "make_character_value lists in image_roles which ones the character has."},
        notes=("The run stops when the character has no image with this role for the outfit that is worn and none without an outfit.",
               "The image comes from the library of this computer; it is not in the workflow.")),
    "MooBoxStudioImage": Text(
        "Loads a picture of a design of the Studio of MooBox LM.", "Only in a workflow that the Studio made; for a picture of a character use Character Image.",
        notes=("The Studio fills in design and picture; no tool gives these ids.", "The run stops when the design or the picture is no longer on this computer.")),
    "MooBoxTagPrompt": Text(
        "Tidies a list of tags: spaces, empty and double tags.", "When the user wants the tag field of the editor; else write the tags in Prompt Encode.",
        inputs={"tags": "Tags with commas."}),
    "MooBoxTagTextPrompt": Text(
        "Joins tags and natural language into one prompt.", "When the user wants both parts as separate fields, or for a character on a model that is not Anima or Illustrious.",
        inputs={"character": CHARACTER_TEXTS}, notes=(JOINED,),
        example={"tags": "1girl, lighthouse", "natural_text": "A quiet evening at sea."}),
    "MooBoxIllustriousTags": Text(
        "Puts tags in the order Illustrious and NoobAI models were trained with.", "For a tag prompt on an Illustrious or NoobAI checkpoint.",
        inputs={"trigger_words": "Sorted along. Then do not connect them to Prompt Encode too.",
                "character": "Of a Character node (output 0): its tags go before tags; its description is not used here. Connect it to Prompt Encode too, for the negative tags."},
        notes=(TAG_LIST,), example={"tags": "lighthouse, 1girl, masterpiece"}),
    "MooBoxAnimaPrompt": Text(
        "Writes a prompt for Anima: tags in the order of its model card, artists as @name, then sentences.", "For a prompt on an Anima model.",
        inputs={"tags": "Tags only: a sentence here is split at its commas.", "trigger_words": "Sorted along. Then do not connect them to Prompt Encode too.", "character": CHARACTER_TEXTS},
        notes=(TAG_LIST,), example={"tags": "1girl, lighthouse, masterpiece", "natural_text": "A quiet evening at sea."}),
    "MooBoxAnimaToIllustrious": Text(
        "Rewrites Anima tags for an Illustrious model.", "When an Illustrious model refines an Anima picture with the same prompt.",
        notes=(TAG_LIST,), example={"tags": "safe, 1girl, lighthouse", "extra_tags": "masterpiece, best quality"}),
    ENCODE: Text(
        "Encodes the positive prompt with its trigger words and the negative prompt in one node.",
        "Instead of two CLIPTextEncode nodes; needed when Load Combined uses a Qwen3.5 encoder.",
        inputs={"trigger_words": "trigger_words of a LoRA node; added after text.", "negative_mode": "Take text, except for models without a negative prompt.", "negative_text": "Required, may be empty.",
                "character": "Of a Character node (output 0). Its tags do not go into text here: connect it to the prompt node before this one as well."},
        outputs={"prompt": "The positive text as it was encoded."}, notes=("Use the CLIP of the last LoRA node.", JOINED),
        example={"text": "a lighthouse on a cliff, pen drawing", "negative_text": "lowres", "trigger_words": SOURCES["STRING"]}),
    "MooBoxSeeds": Text(
        "Holds 1 to 16 seeds, one output each.", "When several nodes share or need their own seed; else write the seed in the sampler.",
        json={"seeds": ("A list of 1 to 16 whole numbers from 0 up; -1 is a random seed.", [123456789, 42])},
        outputs={"seed_1": "The first seed; seed_N is the Nth number of the list. An output without a number gives 0."},
        notes=("Over the API -1 gives a new random seed on every run. Images saved in that run record the seed that was used; /history keeps the -1. To repeat a picture, write its seed as a number.",)),
    "MooBoxGroupsToggle": Text(
        "Switches groups of nodes on or off in the editor.", "Never in an API workflow.", notes=("It never runs and has no outputs. Leave the nodes you do not need out of the workflow.",)),
    "MooBoxImageSwitch": Text(
        "Passes one of two images on; only the chosen branch runs.", "To choose between two image branches with one setting.",
        notes=("switch false takes on_false, true takes on_true. The chosen input must be connected.",), example={"on_false": SOURCES["IMAGE"]}),
    "MooBoxImg2ImgPass": Text(
        "VAE Encode, KSampler and VAE Decode in one node.", "For a second pass over an image with the same or another model.",
        inputs={"denoise": "1 makes a new picture; 0.2 to 0.5 refines.", "enabled": "false passes the image on."}, values={"sampler_name": SAMPLERS, "scheduler": SAMPLERS},
        example={"negative": NEGATIVE, "denoise": 0.35}),
    "MooBoxUnionControlNetStack": Text(
        "Applies up to four control images of one union ControlNet.", "Instead of a chain of Set Union ControlNet Type and Apply ControlNet.",
        inputs={"control_net": "From ControlNetLoader with a union ControlNet."}, notes=("Every lock is required: off for one that is not used. A lock without an image does nothing.",),
        example={"negative": NEGATIVE, "lock_1": "tile", "lock_1.image": SOURCES["IMAGE"]}),
    "MooBoxUpscaleRefine": Text(
        "Upscales an image with an upscale model and optionally refines it with a sampler.", "Instead of a chain of upscale, VAE and KSampler nodes.",
        inputs={"upscale_model": "Required, also with upscale false.", "scale_by": "4x model and 0.5 make the image twice as large."},
        values={"upscale_model": OTHER, "sampler_name": SAMPLERS, "scheduler": SAMPLERS},
        notes=("model, positive, negative and vae are required links, also with refine false; they are then not run.",),
        example={"negative": NEGATIVE, "upscale_model": "upscaler_4x.safetensors"}),
    "MooBoxKrea2ModelSampling": Text(
        "Sets the sampling shift of a Krea 2 model.", "Between a Krea 2 model and its sampler.",
        inputs={"sampling_mode": "raw_dynamic for the raw model with the size of the picture, turbo_fixed for the turbo model."}),
    "MooBoxTwoStageSampler": Text(
        "Samples with two models on one noise schedule, such as Krea 2 raw and then turbo.", "When the user wants a raw model finished by a turbo model.",
        values={"stage1_sampler_name": SAMPLERS, "stage1_scheduler": SAMPLERS, "stage2_sampler_name": SAMPLERS, "stage2_scheduler": SAMPLERS},
        notes=("Put a model sampling node in front of each model that needs one.", "With stage2_cfg 1 the negative of stage 2 is not used."), example={"negative": NEGATIVE}),
    "MooBoxPreviewImages": Text(
        "Shows the images of several inputs in the editor.", "For the user in the editor; use a save node for a result to keep.", notes=("It saves previews in the temp folder only.",)),
    "MooBoxPreviewImage": Text(
        "Shows an image or a batch in the editor.", "Instead of PreviewImage, for a batch or the resolution.", notes=("It saves previews in the temp folder only.",)),
    "MooBoxIllustriousResolution": Text(
        "Gives width and height of a size that suits Illustrious and SDXL.", "When the user wants to choose the size from a list; else write the numbers in EmptyLatentImage."),
    "MooBoxSaveImage": Text(
        "Saves images with generation settings, a recipe and the workflow; every option can be set.", "When Save Image (MooBox) lacks an option: workflow in the file, caption file, own file names.",
        inputs={"images": "From VAE Decode or an image node."}, outputs={"images": "The same images.", "parameters": "The A1111 text that was saved."},
        notes=("It reads models, prompt, seed and LoRAs back from the workflow; connect positive, negative, loras or checkpoint only to correct that.",
               "Options of other formats than file_format are required too; give their defaults.")),
    "MooBoxSaveImageSimple": Text(
        "Saves images with generation settings and a recipe that MooBox LM can import.", "Instead of SaveImage, so that models, strengths and prompt stay with the picture.",
        notes=("The workflow is not saved in the image. The file goes to the output folder with a counter.",
               "Options of a format are inputs of their own with the name of their choice in front: \"file_format\": \"png\", \"file_format.compress_level\": 4."),
        example={"filename_prefix": "moobox/image"}),
    "MooBoxWildcards": Text(
        "Replaces __key__ with a value of the user's wildcard packs and {a|b} with one option.", "When the user wants random variation from their wildcard packs.",
        notes=("An unknown key stays in the text as written. With the manager of MooBox switched off the text passes through unchanged, {a|b} included.", "The same seed gives the same text."),
        example={"text": "a lighthouse in {spring|winter}"}),
    "MooBoxCheckpointLoader": Text(
        "Loads a checkpoint: model, text encoder and VAE.", "Instead of CheckpointLoaderSimple, for the previews in the editor; the result is the same.",
        values={"ckpt_name": CHECKPOINT}, notes=("Only checkpoints with a text encoder and a VAE are accepted; use Load Combined for the others.",), example={"ckpt_name": "base_xl.safetensors"}),
    "MooBoxDiffusionModelLoader": Text(
        "Loads a diffusion model without text encoder and VAE.", "Instead of UNETLoader; Load Combined also loads the text encoder and VAE.",
        values={"unet_name": DIFFUSION}, inputs={"weight_dtype": "default, unless memory is short."}, example={"unet_name": "anima_base.safetensors"}),
    "MooBoxCombinedLoader": Text(
        "Loads a diffusion model, a text encoder and a VAE in one node, with the sampling shift Anima needs.",
        "For a model with sub_type diffusion_model, and for a checkpoint that holds only a diffusion model.",
        inputs={"unet_name": f"A file of the checkpoints folder that holds only a diffusion model is written as {CHECKPOINT_ENTRY}<loader_name>.", "weight_dtype": "default, unless memory is short.",
                "clip_name": "Anima needs Qwen3 0.6B.", "vae_name": "Anima needs the Qwen Image VAE.", "type": "The architecture of the model, as in Load CLIP."},
        values={"unet_name": DIFFUSION, "clip_name": OTHER, "vae_name": OTHER, "qwen35_name": "none, or: " + OTHER, "type": "An option of ComfyUI's CLIPLoader (nodes of comfy-mcp lists them)."},
        notes=("shift and sampling do nothing for a model that is not Anima. Do not add a ModelSamplingAuraFlow node for Anima.",),
        example={"unet_name": "anima_base.safetensors", "clip_name": "qwen3_06b.safetensors", "vae_name": "qwen_image_vae.safetensors"}),
}


# ---------------------------------------------------------------- schemas

def is_widget(kind: str) -> bool:
    return kind in WIDGET_TYPES


def numbered(template: dict) -> tuple[list[str], tuple, int]:
    """The input names of an autogrow template, the (type, options) they share and how many of them are required."""
    [(group, inner)] = [(group, inner) for group, inner in template["input"].items() if inner]
    return [f"{template['prefix']}{index}" for index in range(template["max"])], next(iter(inner.values())), template["min"] if group == "required" else 0


def live_fields(inputs: dict, values: dict, prefix: str = "") -> dict[str, tuple[str, dict, bool]]:
    """{name: (type, options, required)} of the inputs a node has with these values: a dynamic combo adds the inputs of its choice under its own name."""
    found = {}
    for group in ("required", "optional"):
        for name, (kind, options) in inputs.get(group, {}).items():
            name = prefix + name
            if kind == io.Autogrow.io_type:
                names, (kind, options), required = numbered(options["template"])
                found.update({f"{name}.{item}": (kind, options, index < required) for index, item in enumerate(names)})
            elif kind == io.DynamicCombo.io_type:
                choices = {option["key"]: option["inputs"] for option in options["options"]}
                found[name] = ("COMBO", {**options, "options": list(choices)}, group == "required")
                chosen = values.get(name)
                if isinstance(chosen, str) and chosen in choices:
                    found.update(live_fields(choices[chosen], values, name + "."))
            else:
                found[name] = (kind, options, group == "required")
    return found


def described(inputs: dict, text: Text, prefix: str = "") -> list[dict]:
    """The inputs of a live schema as the agent reads them; inputs that differ in name only are one entry."""
    entries = []
    for group in ("required", "optional"):
        for name, (kind, options) in inputs.get(group, {}).items():
            name, extra = prefix + name, {}
            if kind == io.Autogrow.io_type:
                names, (kind, _), required = numbered(options["template"])
                extra = {"up_to": f"{name}.{names[-1]}", "required_count": required}
                name = f"{name}.{names[0]}"
            elif kind == io.DynamicCombo.io_type:
                kind, choices = "COMBO", []
                for option in options["options"]:
                    inner = described(option["inputs"], text, name + ".")
                    if choices and choices[-1]["inputs"] == inner:
                        choices[-1]["when"].append(option["key"])
                    else:
                        choices.append({"when": [option["key"]], "inputs": inner})
                extra = {"options": [option["key"] for option in options["options"]], "adds": [choice for choice in choices if choice["inputs"]]}
            elif name in text.values:
                extra = {"options_count": len(options["options"]), "value_from": text.values[name]}
            elif kind == "COMBO":
                extra = {"options": options["options"]} if len(options["options"]) <= OPTIONS_SHOWN else {"options_count": len(options["options"])}
            widget = is_widget(kind) and not options.get("forceInput")
            entry = {"name": name, "type": kind, "required": group == "required", "given_as": "value" if widget else "link", **{key: options[key] for key in ("default", "min", "max") if key in options}, **extra}
            about = " ".join(part for part in (options.get("tooltip"), text.inputs.get(name)) if part)
            if about:
                entry["about"] = about
            if name in text.json:
                entry["json_format"] = text.json[name][0] + " The example has a valid value."
            # The names inside a dynamic combo start with its own name.
            shape = as_json(entry).replace(name, "*")
            if entries and shape == last:
                entries[-1].setdefault("also", []).append(name)
            else:
                entries.append(entry)
                last = shape
    return entries


def as_json(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def snippet_inputs(inputs: dict, text: Text) -> dict:
    """The inputs of the smallest snippet: what the text gives, and for the other required inputs a link, the default or the first option."""
    given = {**text.example, **{name: as_json(example) for name, (_, example) in text.json.items()}}
    result = {}
    # A choice of a dynamic combo brings new inputs, so look again until nothing is added.
    while True:
        fields = live_fields(inputs, result)
        new = {name: entry for name, entry in fields.items() if name not in result and (entry[2] or name in given)}
        if not new:
            return result
        for name, (kind, options, _) in new.items():
            if name in given:
                result[name] = given[name]
            elif is_widget(kind):
                result[name] = options["default"] if "default" in options else options["options"][0]
            else:
                result[name] = SOURCES[kind]


def output_index(cls: type | None, kind: str) -> int | None:
    """The index of the output of a type; None for a node without one."""
    return cls.RETURN_TYPES.index(kind) if cls and kind in cls.RETURN_TYPES else None


# ---------------------------------------------------------------- files

def close_names(name: str, names: list[str]) -> str:
    """The names that look like a wrong one, as the end of a message; empty when none does."""
    def stem(path: str) -> str:
        return path.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0].casefold()

    stems = {}
    for candidate in names:
        stems.setdefault(stem(candidate), candidate)
    wanted = stem(name)
    found = difflib.get_close_matches(wanted, stems, CLOSE_NAMES, 0.5)
    found += [key for key in stems if len(wanted) > 2 and wanted in key and key not in found]
    return f" Close names: {', '.join(stems[key] for key in found[:CLOSE_NAMES])}." if found else ""


def find_lora(name: str) -> str:
    """The file that the LoRA nodes load for a name; a ValueError with close names when there is none or more than one."""
    files = folder_paths.get_filename_list("loras")
    try:
        return resolve_lora_name(name, files)
    except ValueError as problem:
        raise ValueError(f"{problem}{close_names(name, files)}") from None


def model_info(folder: str | None, name: str) -> dict:
    """{file, family, size, blocks} of a model of a loader's list, by its header; None for what that does not say."""
    info = family_info(folder, name)
    family = info["family"]
    path = unet_path(info["file"]) if folder is None else model_path(folder, info["file"])
    if family is None and path.lower().endswith(".safetensors"):
        try:
            header = comfy.utils.safetensors_header(path)
            family = model_family(json.loads(header)) if header else None
        except (OSError, struct.error, ValueError):
            pass
    return {"file": info["file"], "family": family, "size": info["size"], "blocks": info["blocks"]}


def find_model(name: str) -> dict:
    """model_info and the folder of a checkpoint or diffusion model by its loader name."""
    name = name.removeprefix(CHECKPOINT_ENTRY)
    names = []
    for folder in MODEL_FOLDERS:
        names += folder_paths.get_filename_list(folder)
        try:
            return {"folder": folder, **model_info(folder, model_name(folder, name))}
        except (ValueError, FileNotFoundError):
            continue
    raise ValueError(f"model: no checkpoint or diffusion model has the name {shown(name)}.{close_names(name, names)}")


def lora_fit(file: str, model: dict | None, auto_remap: bool = True) -> dict:
    """Family and size of a LoRA file, and with a model whether it fits: `fits` is true, false or None when the headers do not tell, `why` says more
    and `warn` whether the user has to know."""
    info = file_fit(file, model and model["blocks"], auto_remap)
    result = {"family": info["family"], "size": info["size"], "fits": None, "why": "", "warn": False}
    if model is None or info["family"] == "Unknown" or model["family"] is None:
        return result
    if info["family"] != model["family"]:
        return {**result, "fits": False, "warn": True, "why": f"made for {info['family']}, while the model is {model['family']}: it does nothing or spoils the picture"}
    if info["fit"] == "partial":
        return {**result, "fits": True, "warn": True, "why": f"made for another Anima size: only {info['applied']} of its {info['used']} blocks have a place on this model"}
    if info["fit"] == "mismatch":
        return {**result, "fits": False, "warn": True, "why": "made for another Anima size and not renumbered" + ("" if auto_remap else " because auto_remap is false")}
    return {**result, "fits": True, "why": "made for another Anima size; auto_remap renumbers it while loading" if info["fit"] == "remap" else ""}


# ---------------------------------------------------------------- word choices

WEIGHTED = re.compile(r"\((.+):(\d+(?:\.\d+)?)\)")


def word_groups(words: list[str], saved: dict | None = None) -> list[dict]:
    """The word groups of a LoRA as the editor keeps them: those of `saved`, and a new group with every word on for the rest."""
    known = {group_key(group["text"]): group for group in reversed((saved or {}).get("groups", []))}
    return [known.get(group_key(text)) or {"text": text, "active": True, "strength": 1, "items": [{"text": word, "active": True} for word in split_words(text)]}
            for text in split_words(merge_words([words]), groups=True)]


def find_part(groups: list[dict], text: str) -> tuple[dict, dict] | None:
    """(group, part) for a text that is a whole group or, else, one word of a group."""
    key = group_key(text).casefold()
    parts = [(group, group) for group in groups] + [(group, item) for group in groups for item in group["items"]]
    return next(((group, part) for group, part in parts if group_key(part["text"]).casefold() == key), None)


def chosen_groups(words: list[str], wanted: list[str]) -> list[dict]:
    """The word groups with only the wanted words on; `(word:1.2)` also sets a weight."""
    groups = [{**group, "active": False, "items": [{**item, "active": False} for item in group["items"]]} for group in word_groups(words)]
    for text in wanted:
        found, weight = find_part(groups, text), None
        if found is None and (match := WEIGHTED.fullmatch(text.strip())):
            found, weight = find_part(groups, match[1]), float(match[2])
        if found is None:
            raise ValueError(f"{shown(text)} is not one of its trigger words. They are: {'; '.join(words) or 'none'}.")
        group, part = found
        if weight is not None:
            part["strength"] = weight
        group["active"] = True
        for item in group["items"] if part is group else [part]:
            item["active"] = True
    return groups


def words_on(groups: list[dict]) -> tuple[list[str], list[str]]:
    """The single words that are on and off."""
    on, off = [], []
    for group in groups:
        for item in group["items"] or [{"text": word, "active": True} for word in split_words(group["text"])]:
            (on if group["active"] and item["active"] else off).append(item["text"])
    return on, off


# ---------------------------------------------------------------- the guide

class NodeGuide:
    rules = RULES

    def __init__(self, classes: list):
        self.registered = classes

    @cached_property
    def classes(self) -> dict[str, type]:
        return {cls.GET_SCHEMA().node_id: cls for cls in self.registered}

    @staticmethod
    def text(node_id: str) -> Text:
        return TEXTS[node_id]

    def overview(self) -> list[dict]:
        return [{"node": node_id, "title": cls.GET_SCHEMA().display_name, "purpose": self.text(node_id).purpose, "use_when": self.text(node_id).use_when}
                for node_id, cls in self.classes.items()]

    def describe(self, names: list[str]) -> list[dict]:
        titles = {}
        for node_id, cls in self.classes.items():
            title = cls.GET_SCHEMA().display_name.casefold()
            titles.update({node_id.casefold(): node_id, title: node_id, title.removesuffix(" (moobox)"): node_id})
        answers = {}
        for name in names:
            node_id = titles.get(name.strip().casefold())
            if node_id is None:
                close = list(dict.fromkeys(titles[key] for key in difflib.get_close_matches(name.strip().casefold(), titles, CLOSE_NAMES, 0.5)))
                answers[name] = {"node": name, "error": f"MooBox has no such node.{' Close names: ' + ', '.join(close) + '.' if close else ''} Nodes of ComfyUI and other packs: nodes of comfy-mcp."}
            else:
                answers[node_id] = self.node(node_id)
        return list(answers.values())

    def node(self, node_id: str) -> dict:
        schema, text = self.classes[node_id].GET_SCHEMA(), self.text(node_id)
        inputs = schema.get_v1_info(self.classes[node_id]).input
        outputs = []
        for index, output in enumerate(schema.outputs):
            name = output.display_name or output.io_type
            about = text.outputs.get(name) or output.tooltip
            entry = {"index": index, "name": name, "type": output.io_type, **({"about": about} if about else {})}
            # The seeds: the same output sixteen times.
            if outputs and re.fullmatch(r"(.+_)\d+", name) and not about and name.rsplit("_", 1)[0] == outputs[-1]["name"].rsplit("_", 1)[0]:
                outputs[-1]["up_to"] = {"index": index, "name": name}
            else:
                outputs.append(entry)
        return {"node": node_id, "title": schema.display_name, "purpose": text.purpose, "use_when": text.use_when, "inputs": described(inputs, text), "outputs": outputs,
                **({"ends_a_workflow": True} if schema.is_output_node else {}), **({"notes": list(text.notes)} if text.notes else {}),
                "example": {"class_type": node_id, "inputs": snippet_inputs(inputs, text)}}

    # ------------------------------------------------------------ values

    @staticmethod
    def lora_files(names: list[str]) -> dict[str, str | None]:
        """The file of each name, None for a name without one."""
        found = {}
        for name in names:
            try:
                found[name] = find_lora(name)
            except ValueError:
                found[name] = None
        return found

    def find_model(self, name: str) -> dict:
        return find_model(name)

    def lora_value(self, node_id: str, loras: list[dict], model: dict | None, stack: dict | None) -> dict:
        """The widget value of a LoRA node. `loras` holds {name, strength, clip_strength, active, words or selection}; `stack` the id, name and revision of a saved stack."""
        entries, reports, errors, warnings, seen = [], [], [], [], set()
        for lora in loras:
            report = {"name": lora["name"], "strength": lora["strength"], "clip_strength": lora["clip_strength"], "active": lora["active"]}
            reports.append(report)
            entry = {"name": lora["name"], "strength": lora["strength"], "clipStrength": lora["clip_strength"], "active": lora["active"]}
            try:
                file = entry["name"] = report["file"] = find_lora(lora["name"])
                words = file_words(resolve_lora(file))
                groups = word_groups(words, lora.get("selection")) if lora.get("words") is None else chosen_groups(words, lora["words"])
                if file in seen:
                    raise ValueError("This LoRA is in the list twice; give it once.")
                seen.add(file)
            except (ValueError, FileNotFoundError) as problem:
                report["error"] = str(problem) if isinstance(problem, ValueError) else "The file is gone."
                # A stack keeps a LoRA that is off, also without its file: no node loads it.
                (warnings if stack and not lora["active"] else errors).append(f"{lora['name']}: {report['error']}")
                entries.append(entry)
                continue
            on, off = words_on(groups)
            fit = lora_fit(file, model)
            report.update({"family": fit["family"], "size": fit["size"], "fits_model": fit["fits"], "fit_note": fit["why"], "words_on": on, "words_off": off})
            if model is not None and fit["fits"] is None:
                report["fit_note"] = "The files do not say whether it fits; compare the base models."
            if fit["warn"]:
                warnings.append(f"{file}: {fit['why']}.")
            chosen = bool(off) or any(part.get("strength", 1) != 1 for group in groups for part in (group, *group["items"]))
            if node_id == LOADER:
                if chosen and lora["active"]:
                    problem = "LoRA Loader always gives all trigger words. Use MooBoxLoraTriggers for a choice, or leave words out."
                    (warnings if stack else errors).append(f"{file}: {problem}")
                entry.update({"linked": entry["strength"] == entry["clipStrength"], "words": words})
            elif node_id == TRIGGERS:
                entry.update({"linked": entry["strength"] == entry["clipStrength"], "words": words, "selection": {"groups": groups}})
            elif chosen:
                entry["selection"] = {"groups": groups}
            entries.append(entry)
        answer = {"node": node_id, "input": LORA_INPUT[node_id], "loras": reports, "warnings": warnings}
        if errors:
            return {**answer, "errors": errors, "hint": "No value was made. Correct these LoRAs or leave them out, and ask again."}
        value = as_json({**(stack or {"id": "", "name": "", "revision": 0}), "loras": entries} if node_id == STACK else entries)
        output = self.classes[node_id].execute(**{"model": None, LORA_INPUT[node_id]: value}).result
        return {**answer, "value": value, "trigger_words_output": output[WORDS_OUTPUT[node_id]]}

    def character_value(self, snapshot: dict) -> dict:
        """The widget value of a Character node for the snapshot of a character, and what the agent has to do with it."""
        character, cls = chosen_text(snapshot), self.classes[CHARACTER]
        files = self.lora_files([entry["name"] for entry in snapshot["loras"]])
        active = [entry["name"] for entry in snapshot["loras"] if entry["active"]]
        connect = [f"character (output {output_index(cls, 'MOOBOX_CHARACTER')}) to character of the prompt node (MooBoxIllustriousTags, MooBoxAnimaPrompt or MooBoxTagTextPrompt), and also to character of "
                   f"{ENCODE}, which adds only the negative tags, with negative_mode text. Do not connect tags or description to the same prompt as well."]
        if active:
            connect.append(f"LORA_STACK (output {output_index(cls, 'LORA_STACK')}) to lora_stack of {TRIGGERS} or {LOADER}: this node loads no LoRA. Connect trigger_words of that loader to the prompt.")
        warnings = [f"No file was found for {shown(name)}, and ComfyUI refuses a workflow with an active LoRA that is missing. Tell the user." for name in active if files[name] is None]
        return {"node": CHARACTER, "input": LORA_INPUT[CHARACTER], "name": character["name"], "outfit": character["outfit_name"] or "no outfit", "outfit_id": character["outfit"],
                "missing_loras": [name for name, file in files.items() if file is None], "image_roles": [role.replace("_", " ") for role in ROLES if chosen_image(character, role)],
                "connect": connect, "warnings": warnings, "value": json.dumps(snapshot, ensure_ascii=False, separators=(",", ":"))}

    def check(self, workflow: dict) -> dict:
        return WorkflowCheck(self.classes, workflow).run()


# ---------------------------------------------------------------- the check

def cut(value) -> str:
    """A value of the workflow for a message, shortened when it is long."""
    text = value if isinstance(value, str) else type(value).__name__ if isinstance(value, (list, dict)) else repr(value)
    return text if len(text) <= SHOWN else text[:SHOWN] + "..."


def shown(value) -> str:
    return repr(cut(value))


def is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def selection_problem(selection) -> str | None:
    """What is wrong with the shape of saved word choices; None when a node can read them."""
    groups = selection.get("groups", []) if isinstance(selection, dict) else None
    if not isinstance(groups, list):
        return "must be an object with a list groups"
    for group in groups:
        items = group.get("items", []) if isinstance(group, dict) else None
        if not isinstance(items, list) or not all(isinstance(part, dict) and isinstance(part.get("text"), str) for part in (group, *items)):
            return "needs a text in every group and item"
        if not all(is_number(part.get("strength", 1)) and isinstance(part.get("active", True), bool) for part in (group, *items)):
            return "needs a number as strength and true or false as active"
    return None


def character_problem(value) -> str | None:
    """What is wrong with the shape of a saved character; the node would count such a part as empty."""
    if not isinstance(value, dict):
        return "must be an object that holds a character. make_character_value writes it."
    wrong = [key for key in ("id", "name", "outfit", "face", "body", "description", "negative", *BUILD_WORDS) if not isinstance(value.get(key, ""), str)]
    if wrong:
        return f"needs a text as {', '.join(wrong)}."
    for key, texts in (("outfits", ("name", "tags", "description")), ("images", ("role", "outfit"))):
        rows = value.get(key, [])
        if not isinstance(rows, list) or not all(isinstance(row, dict) and row.get("id") and all(isinstance(row.get(text, ""), str) for text in ("id", *texts)) for row in rows):
            return f"needs a list of objects as {key}, each with an id and texts as {', '.join(texts)}."
    return None


ENTRY_KEYS = {"name", "strength", "clipStrength", "active", "linked", "words", "wordsHidden", "selection"}


class WorkflowCheck:
    """One check of an API-format workflow. An error is what ComfyUI refuses or a node fails on; a warning is what runs but is probably not meant."""

    def __init__(self, classes: dict[str, type], workflow: dict):
        self.classes, self.workflow = classes, workflow
        self.errors: list[dict] = []
        self.warnings: list[dict] = []
        self.schemas: dict[str, dict] = {}
        self.names: dict[str, str | ValueError] = {}
        self.models: dict[tuple, dict | None] = {}
        self.results: dict[str, tuple | None] = {}
        # (node id, output index) -> whether something uses it.
        self.used: set[tuple[str, int]] = set()

    def add(self, found: list[dict], node_id: str, problem: str, name: str = "") -> None:
        found.append({"level": "error" if found is self.errors else "warning", "node": node_id, "class_type": cut(self.kind(node_id)), **({"input": name} if name else {}), "problem": problem})

    def kind(self, node_id: str) -> str:
        node = self.workflow.get(node_id)
        kind = node.get("class_type") if isinstance(node, dict) else None
        return kind if isinstance(kind, str) else ""

    def inputs(self, node_id: str) -> dict:
        node = self.workflow.get(node_id)
        inputs = node.get("inputs") if isinstance(node, dict) else None
        return inputs if isinstance(inputs, dict) else {}

    def link(self, node_id: str, name: str) -> tuple[str, int] | None:
        """The node and output index an input is linked to."""
        value = self.inputs(node_id).get(name)
        if isinstance(value, list) and len(value) == 2 and isinstance(value[0], str) and isinstance(value[1], int) and not isinstance(value[1], bool):
            return value[0], value[1]
        return None

    def literal(self, node_id: str, name: str, default=None):
        """The value of an input that is not a link; `default` for a link or an absent input."""
        value = self.inputs(node_id).get(name, default)
        if isinstance(value, list):
            return default
        return value["__value__"] if isinstance(value, dict) and "__value__" in value else value

    # ------------------------------------------------------------ whole workflow

    def refusal(self) -> str | None:
        """Why the object is no API-format workflow, if so."""
        if isinstance(self.workflow.get("nodes"), list):
            return ("This is a workflow in the format of the editor (UI format), with a list of nodes and links. It cannot be checked. Export it with File > Export (API) in ComfyUI, "
                    "or build the API format: {\"<node id>\": {\"class_type\": ..., \"inputs\": {...}}}.")
        if isinstance(self.workflow.get("prompt"), dict) and "class_type" not in self.workflow["prompt"]:
            return "This is the body of a request to /prompt. Pass the object under prompt."
        if not any(self.kind(node_id) for node_id in self.workflow):
            return "This is not a workflow in API format: no entry has a class_type. The format is {\"<node id>\": {\"class_type\": ..., \"inputs\": {...}}}."
        if len(self.workflow) > MAX_NODES:
            return f"The workflow has more than {MAX_NODES} nodes; pass the part with the MooBox nodes."
        return None

    def run(self) -> dict:
        refusal = self.refusal()
        if refusal:
            raise ValueError(refusal)
        ours = [node_id for node_id in self.workflow if self.kind(node_id) in self.classes]
        titles = {cls.GET_SCHEMA().display_name: name for name, cls in self.classes.items()}
        for node_id in self.workflow:
            kind = self.kind(node_id)
            if kind not in self.classes and (kind in titles or kind.startswith("MooBox")):
                close = [titles[kind]] if kind in titles else difflib.get_close_matches(kind, self.classes, CLOSE_NAMES, 0.5)
                self.add(self.errors, node_id, "There is no MooBox node with this class_type." + (f" Use the node id: {', '.join(close)}." if close else ""))
            for name in self.inputs(node_id):
                self.check_source(node_id, name)
        for node_id in ours:
            self.check_node(node_id)
        loras = [node_id for node_id in ours if self.kind(node_id) in LORA_NODES]
        for node_id in loras:
            self.check_loras(node_id)
        self.check_twice([node_id for node_id in self.workflow if self.kind(node_id) in (*LORA_NODES, *CORE_LORA_NODES)])
        for node_id in ours:
            self.check_words(node_id)
            self.check_character(node_id)
        problems = self.errors + self.warnings
        others = len(self.workflow) - len(ours)
        if len(self.names) >= MAX_LORAS:
            problems.append({"level": "warning", "problem": f"The workflow names more than {MAX_LORAS} LoRAs; the rest was not looked up."})
        return {"status": "errors" if self.errors else "warnings" if problems else "ok", "checked": len(ours), "problems": problems, "not_checked": others,
                "note": "Only the MooBox nodes were checked" + (f", not the {others} other{'' if others == 1 else 's'}" if others else "") +
                        ". Next: validate_workflow of comfy-mcp, which checks the whole workflow."}

    def check_source(self, node_id: str, name: str) -> None:
        """A link to a MooBox node, or from one: the node and its output must exist."""
        source = self.link(node_id, name)
        if source is None:
            return
        self.used.add(source)
        origin, index = source
        if origin not in self.workflow:
            if self.kind(node_id) in self.classes:
                self.add(self.errors, node_id, f"is linked to node {shown(origin)}, which is not in the workflow.", name)
            return
        kind = self.kind(origin)
        cls = self.classes.get(kind) or nodes.NODE_CLASS_MAPPINGS.get(kind)
        if cls is None or (kind not in self.classes and self.kind(node_id) not in self.classes):
            return
        types = cls.RETURN_TYPES
        if not 0 <= index < len(types):
            self.add(self.errors, node_id, f"is linked to output {index} of node {shown(origin)} ({kind}), which " + (f"has outputs 0 to {len(types) - 1}." if types else "has no outputs."), name)

    # ------------------------------------------------------------ one node

    def check_node(self, node_id: str) -> None:
        kind = self.kind(node_id)
        cls, inputs = self.classes[kind], self.inputs(node_id)
        if kind not in self.schemas:
            self.schemas[kind] = cls.INPUT_TYPES()
        fields = live_fields(self.schemas[kind], inputs)
        for name in inputs:
            if name not in fields:
                close = difflib.get_close_matches(name, fields, CLOSE_NAMES, 0.5)
                self.add(self.warnings, node_id, "The node has no such input with these settings, so the value does nothing." + (f" Close names: {', '.join(close)}." if close else ""), cut(name))
        for name, (type_name, options, required) in fields.items():
            if name in inputs:
                problem = self.value_problem(node_id, name, type_name, options)
                if problem:
                    self.add(self.errors, node_id, problem, name)
            elif required:
                default = f" The default of the editor is {as_json(options['default'])}." if "default" in options else ""
                self.add(self.errors, node_id, f"Required input is missing ({type_name}).{default}", name)
        self.check_settings(node_id, kind)

    def validated_fields(self, cls: type) -> list[str]:
        """The inputs that the node checks itself, for which ComfyUI skips its own check of the list."""
        return inspect.getfullargspec(cls.validate_inputs).args[1:] if "validate_inputs" in vars(cls) else []

    def value_problem(self, node_id: str, name: str, kind: str, options: dict) -> str | None:
        value, cls = self.inputs(node_id)[name], self.classes[self.kind(node_id)]
        is_json = name in TEXTS[self.kind(node_id)].json
        if isinstance(value, list):
            return self.link_problem(node_id, name, kind, is_json)
        if not is_widget(kind):
            return f"needs a link [\"<node id>\", <output index>] to an output of type {kind}."
        value = self.literal(node_id, name)
        if isinstance(value, (dict, list)):
            return "Give the JSON as text: JSON-encode it." if is_json else f"needs a {kind} value; inputs of a choice are written as \"{name}.<input>\"."
        if kind in ("INT", "FLOAT"):
            try:
                value = int(value) if kind == "INT" else float(value)
            except (TypeError, ValueError, OverflowError):
                return f"needs a number, not {shown(value)}."
            if not options.get("min", value) <= value <= options.get("max", value):
                return f"{cut(value)} is out of range: {options.get('min', 'any')} to {options.get('max', 'any')}."
        elif kind == "BOOLEAN" and not isinstance(value, bool):
            return f"needs true or false, not {shown(value)}."
        elif kind == "STRING" and not isinstance(value, str):
            return f"needs text, not {shown(value)}."
        elif name in self.validated_fields(cls) and not is_json:
            found = cls.validate_inputs(**{name: value}) if isinstance(value, str) else "needs a file name."
            if found is not True:
                return f"{found.removeprefix(name + ': ')}{close_names(str(value), options['options'])}"
        elif kind == "COMBO" and value not in options["options"]:
            choices = options["options"]
            how = TEXTS[self.kind(node_id)].values.get(name)
            return f"{shown(value)} is not an option." + (close_names(str(value), choices) if how or len(choices) > OPTIONS_SHOWN else f" Options: {', '.join(map(str, choices))}.")
        return self.json_problem(node_id, name, value) if is_json else None

    def link_problem(self, node_id: str, name: str, kind: str, is_json: bool) -> str | None:
        source = self.link(node_id, name)
        if source is None:
            return "A list is read as a link. Give the JSON as text: JSON-encode it." if is_json else "A link must be [\"<node id>\", <output index>] with the id as text and the index as a whole number."
        if is_json:
            self.add(self.warnings, node_id, "comes through a link, so its content was not checked. Write the JSON text in the workflow when you know it.", name)
        cls = self.classes.get(self.kind(source[0])) or nodes.NODE_CLASS_MAPPINGS.get(self.kind(source[0]))
        types = cls.RETURN_TYPES if cls else ()
        if 0 <= source[1] < len(types) and not validate_node_input(types[source[1]], kind):
            return f"needs {kind}, but output {source[1]} of node {shown(source[0])} is {types[source[1]]}."
        return None

    def check_settings(self, node_id: str, kind: str) -> None:
        """What the values of one node mean together."""
        if kind == "MooBoxGroupsToggle":
            self.add(self.warnings, node_id, "This node only works in the editor and never runs; leave it out of an API workflow.")
        elif kind == "MooBoxImageSwitch":
            chosen = "on_true" if self.literal(node_id, "switch") else "on_false"
            if isinstance(self.literal(node_id, "switch"), bool) and chosen not in self.inputs(node_id):
                self.add(self.errors, node_id, f"switch chooses {chosen}, which is not connected.", chosen)
        elif kind == "MooBoxCombinedLoader":
            names = [self.literal(node_id, name) for name in ("unet_name", "clip_name", "vae_name")]
            model = self.model_of(None, names[0])
            if model and model["family"] == "Anima" and all(isinstance(name, str) for name in names):
                for misfit in misfits("Anima", *names[1:]):
                    self.add(self.warnings, node_id, f"does not fit an Anima model: {misfit}.")

    # ------------------------------------------------------------ JSON values

    def json_problem(self, node_id: str, name: str, text: str) -> str | None:
        try:
            value = json.loads(text)
        except (ValueError, RecursionError) as problem:
            return f"is not valid JSON: {problem}."
        if name == "seeds":
            if not isinstance(value, list) or not 1 <= len(value) <= MAX_SEEDS or not all(isinstance(seed, int) and not isinstance(seed, bool) and seed >= -1 for seed in value):
                return f"must be a list of 1 to {MAX_SEEDS} whole numbers; -1 is random."
            for index in range(len(value), MAX_SEEDS):
                if (node_id, index) in self.used:
                    self.add(self.warnings, node_id, f"Output {index} (seed_{index + 1}) is used, but there are {len(value)} seeds: it gives 0.", name)
            return None
        if name == "selection":
            problem = selection_problem(value) or ("needs a text as source" if not isinstance(value.get("source", ""), str) else None)
            return problem and f"{problem}."
        if name == "stack" and (not isinstance(value, dict) or not isinstance(value.get("loras"), list)):
            return "must be an object with a list loras."
        if name == "character_data":
            problem = character_problem(value)
            if problem:
                return problem
            outfits = {outfit["id"]: outfit.get("name") for outfit in value.get("outfits", [])}
            if not any(value.get(key) for key in ("face", "body", "description", "negative", "outfits", "loras", "images")):
                self.add(self.warnings, node_id, "holds no character, so the node gives nothing. make_character_value writes this value.", name)
            elif value.get("outfit") and value["outfit"] not in outfits:
                known = ", ".join(f"{cut(outfit)} ({cut(key)})" for key, outfit in list(outfits.items())[:OPTIONS_SHOWN])
                self.add(self.warnings, node_id, f"outfit {shown(value['outfit'])} is no outfit of this character, so none is worn." + (f" Use the id of one: {known}." if known else ""), name)
            return self.entries_problem(node_id, name, value.get("loras", []))
        return self.entries_problem(node_id, name, value["loras"] if name == "stack" else value)

    def entries_problem(self, node_id: str, name: str, entries) -> str | None:
        if not isinstance(entries, list):
            return "must be a list of LoRAs."
        problems, files = [], set()
        for number, entry in enumerate(entries, 1):
            if not isinstance(entry, dict) or not isinstance(entry.get("name"), str) or not entry["name"]:
                return f"LoRA {number} must be an object with a name."
            label = shown(entry["name"])
            if not all(is_number(entry.get(key, 1)) for key in ("strength", "clipStrength")):
                return f"{label} needs numbers as strength and clipStrength."
            if not isinstance(entry.get("active", True), bool):
                return f"{label} needs true or false as active."
            words = entry.get("words") or []
            if not isinstance(words, list) or not all(isinstance(word, str) for word in words):
                return f"{label} needs a list of texts as words."
            if entry.get("selection") is not None and (problem := selection_problem(entry["selection"])):
                return f"selection of {label} {problem}."
            unknown = [key for key in entry if key not in ENTRY_KEYS]
            if unknown:
                self.add(self.warnings, node_id, f"{label} has keys that do nothing: {', '.join(cut(key) for key in unknown[:CLOSE_NAMES])}.", name)
            if not entry.get("active", True):
                continue
            try:
                file = self.lora(entry["name"])
            except ValueError as problem:
                problems.append(str(problem))
                continue
            if file is not None and file in files:
                self.add(self.warnings, node_id, f"{file} is in the list twice and is applied twice.", name)
            files.add(file)
        return " ".join(problems) or None

    def lora(self, name: str) -> str | None:
        """The file of a LoRA name; None once the workflow named more than MAX_LORAS."""
        if name not in self.names:
            if len(self.names) >= MAX_LORAS:
                return None
            try:
                self.names[name] = find_lora(name)
            except ValueError as problem:
                self.names[name] = problem
        found = self.names[name]
        if isinstance(found, ValueError):
            raise found
        return found

    # ------------------------------------------------------------ LoRAs through the workflow

    def wrong(self, node_id: str, name: str) -> bool:
        """Whether an error was found in an input."""
        return any(found["node"] == node_id and found.get("input") == name for found in self.errors)

    def own_files(self, node_id: str) -> list[tuple[str, str]]:
        """(file, node id) of the active LoRAs in the value of a LoRA or Character node; empty when the value is wrong."""
        kind = self.kind(node_id)
        if kind in CORE_LORA_NODES:
            names = [self.literal(node_id, "lora_name")]
        else:
            name = LORA_INPUT[kind]
            if self.wrong(node_id, name) or not isinstance(self.literal(node_id, name), str):
                return []
            value = read_state(self.literal(node_id, name))
            names = [entry["name"] for entry in (stack_entries(value) if kind in STACK_NODES else value) if entry.get("active", True)]
        files = []
        for name in names:
            try:
                if isinstance(name, str) and (file := self.lora(name)):
                    files.append((file, node_id))
            except ValueError:
                continue
        return files

    def stack_output(self, node_id: str) -> int | None:
        return output_index(self.classes.get(self.kind(node_id)), "LORA_STACK")

    def stacks(self, node_id: str, name: str = "lora_stack"):
        """The stack and character nodes whose LORA_STACK arrives at an input, nearest first."""
        seen, source = {node_id}, self.link(node_id, name)
        while source and source[0] not in seen and source[1] == self.stack_output(source[0]):
            seen.add(source[0])
            yield source[0]
            source = self.link(source[0], "lora_stack")

    def stacked_files(self, node_id: str) -> list[tuple[str, str]]:
        """(file, id of its stack or character node) of the LoRAs that arrive at lora_stack, in the order they are applied."""
        return [found for source in reversed(list(self.stacks(node_id))) for found in self.own_files(source)]

    @cached_property
    def delivered(self) -> set[str]:
        """The stack and character nodes whose LORA_STACK ends at another kind of node, such as a loader."""
        return {source for node_id in self.workflow if self.stack_output(node_id) is None for name in self.inputs(node_id) for source in self.stacks(node_id, name)}

    def applied(self, node_id: str) -> list[tuple[str, str]]:
        """(file, node id it comes from) of the LoRAs a node puts on its model and clip."""
        if self.kind(node_id) not in (LOADER, TRIGGERS):
            return self.own_files(node_id)
        family = self.literal(node_id, "family", "Any")
        stacked = [{"name": file, "node": source} for file, source in self.stacked_files(node_id)]
        return [(entry["name"], entry["node"]) for entry in family_entries(stacked, family if isinstance(family, str) else "Any", file_family)] + self.own_files(node_id)

    def upstream(self, node_id: str, name: str):
        """The nodes a model or clip comes through, nearest first."""
        seen, source = {node_id}, self.link(node_id, name)
        while source and source[0] not in seen and source[0] in self.workflow:
            seen.add(source[0])
            yield source[0]
            source = self.link(source[0], name)

    def model_of(self, folder: str | None, name) -> dict | None:
        """model_info of a loader's value; None for a linked, missing or wrong one."""
        if not isinstance(name, str):
            return None
        if (folder, name) not in self.models:
            try:
                self.models[folder, name] = model_info(folder, name)
            except (ValueError, OSError):
                self.models[folder, name] = None
        return self.models[folder, name]

    def check_loras(self, node_id: str) -> None:
        for index, name in ((0, "model"), (1, "clip")):
            if (node_id, index) in self.used and name not in self.inputs(node_id):
                self.add(self.errors, node_id, f"Output {index} is used, but {name} is not connected, so it is empty.", name)
        loader = next((source for source in self.upstream(node_id, "model") if self.kind(source) in MODEL_LOADERS), None)
        if loader is None:
            return
        folder, name = MODEL_LOADERS[self.kind(loader)]
        model = self.model_of(folder, self.literal(loader, name))
        for file, _ in dict.fromkeys(self.applied(node_id)) if model else ():
            fit = lora_fit(file, model, self.literal(node_id, "auto_remap", True) is not False)
            if fit["warn"]:
                self.add(self.warnings, node_id, f"{file}: {fit['why']} ({model['file']}).")

    def check_twice(self, loras: list[str]) -> None:
        """A LoRA that is put on the same model or clip twice: by two nodes, or by one that gets it from several."""
        applied = {node_id: self.applied(node_id) for node_id in loras}
        told = set()
        for node_id in loras:
            origins = {}
            for file, origin in applied[node_id]:
                origins.setdefault(file, set()).add(origin)
            several = [file for file, nodes_with in origins.items() if len(nodes_with) > 1]
            if several:
                givers = ", ".join(shown(origin) for origin in dict.fromkeys(origin for file, origin in applied[node_id] if file in several))
                self.add(self.warnings, node_id, f"These LoRAs are applied twice, because nodes {givers} each name them: {', '.join(several)}.", "lora_stack")
            for name in ("model", "clip"):
                for other in self.upstream(node_id, name):
                    if other not in applied or (node_id, other) in told or not {self.kind(node_id), self.kind(other)} & set(LORA_NODES):
                        continue
                    earlier = {file for file, _ in applied[other]}
                    both = [(file, origin) for file, origin in applied[node_id] if file in earlier]
                    if not both:
                        continue
                    told.add((node_id, other))
                    files = ", ".join(dict.fromkeys(file for file, _ in both))
                    if any(origin == other for _, origin in both):
                        self.add(self.warnings, node_id, f"The stack of node {shown(other)} is applied twice ({files}): that node applies it to its model or clip and also sends it here through LORA_STACK. "
                                                         "Remove the link to lora_stack, or leave model and clip of the stack node out.", "lora_stack")
                    else:
                        self.add(self.warnings, node_id, f"These LoRAs are applied twice, here and by node {shown(other)}: {files}.")

    # ------------------------------------------------------------ trigger words

    def result(self, node_id: str) -> tuple | None:
        """What a LoRA node, Character or Trigger Words outputs, from the node itself run without a model, so nothing is loaded; None when its values do not allow that."""
        if node_id in self.results:
            return self.results[node_id]
        self.results[node_id] = None
        cls = self.classes[self.kind(node_id)]
        names = [name for name in inspect.getfullargspec(cls.execute).args[1:] if name != "clip"]
        values = {name: value for name in names if (value := self.literal(node_id, name)) is not None}
        if "model" in names:
            values["model"] = None
        for name, kinds in (("lora_stack", STACK_NODES), ("trigger_words", WORDS_OUTPUT)):
            source = self.link(node_id, name)
            if source is None or name not in names:
                continue
            found = self.result(source[0]) if self.kind(source[0]) in kinds else None
            if found is None or source[1] >= len(found):
                return None
            values[name] = found[source[1]]
        if not any(found["node"] == node_id for found in self.errors):
            try:
                self.results[node_id] = cls.execute(**values).result
            except (KeyError, TypeError, ValueError, OSError):
                logger.debug("MooBox: node %s could not be tried out", node_id, exc_info=True)
        return self.results[node_id]

    def words(self, node_id: str, index: int) -> str | None:
        """The trigger words at an output, None when they are not known."""
        if WORDS_OUTPUT.get(self.kind(node_id)) != index:
            return None
        result = self.result(node_id)
        return result[index] if result else None

    def check_words(self, node_id: str) -> None:
        kind = self.kind(node_id)
        if kind not in WORDS_OUTPUT:
            return
        words, index = self.words(node_id, WORDS_OUTPUT[kind]), WORDS_OUTPUT[kind]
        passed_on = (node_id, self.stack_output(node_id)) in self.used
        if words and (node_id, index) not in self.used and not passed_on:
            texts = [value for other in self.workflow for name, value in self.inputs(other).items() if isinstance(value, str) and name not in getattr(TEXTS.get(self.kind(other)), "json", ())]
            texts += [character[key] for other in self.workflow if (character := self.character(other)) for key in ("tags", "description")]
            written = " ".join(texts).casefold()
            left = [word for group in split_words(words, groups=True) for word in split_words(group) if word.strip("()").split(":")[0].casefold() not in written]
            if left:
                self.add(self.warnings, node_id, f"Trigger words are on, but output {index} is not connected and they are not in a prompt: {', '.join(left)[:SHOWN * 2]}. Connect it to trigger_words of the prompt node.")
        if kind == TRIGGERS and self.result(node_id) is not None and not self.literal(node_id, "default_active", False):
            for entry in read_state(self.literal(node_id, "loras")):
                if entry.get("active", True) and not entry.get("selection") and (entry.get("words") or self.stored_words(entry["name"])):
                    self.add(self.warnings, node_id, f"All trigger words of {shown(entry['name'])} are off: it has no selection and default_active is false. make_lora_value writes the selection.", "loras")
        elif kind == WORDS and words == "" and (source := self.link(node_id, "trigger_words")) and self.words(*source):
            self.add(self.warnings, node_id, "All trigger words are off: selection does not name them and default_active is false.", "selection")

    def stored_words(self, name: str) -> list[str]:
        file = self.lora(name)
        return file_words(resolve_lora(file)) if file else []

    # ------------------------------------------------------------ characters

    def character(self, node_id: str) -> dict | None:
        """What the character output of a Character node carries; None for another node and for a linked or wrong value."""
        data = self.literal(node_id, LORA_INPUT[CHARACTER])
        if self.kind(node_id) != CHARACTER or not isinstance(data, str) or self.wrong(node_id, LORA_INPUT[CHARACTER]):
            return None
        return chosen_text(saved_character(data))

    def prompt_characters(self, node_id: str) -> list[str]:
        """The Character nodes whose texts reach the text of a Prompt Encode."""
        found, seen, waiting = [], set(), [self.link(node_id, "text")]
        while waiting:
            source = waiting.pop()
            if source is None or source[0] in seen:
                continue
            seen.add(source[0])
            if self.kind(source[0]) == CHARACTER:
                found.append(source[0])
            else:
                waiting += [self.link(source[0], name) for name in PROMPT_INPUTS]
        return found

    def check_character(self, node_id: str) -> None:
        kind = self.kind(node_id)
        if kind == CHARACTER:
            if not any(origin == node_id for origin, _ in self.used):
                self.add(self.warnings, node_id, "No output of this character is connected, so it does nothing. Connect character to the prompt node and to Prompt Encode.")
            elif node_id not in self.delivered and (files := self.own_files(node_id)):
                self.add(self.warnings, node_id, f"The LoRAs of this character are not loaded ({', '.join(file for file, _ in files)[:SHOWN * 2]}): output {self.stack_output(node_id)} (LORA_STACK) "
                                                 "does not reach a LoRA loader. Connect it to lora_stack of one.")
        elif kind == CHARACTER_IMAGE and not self.wrong(node_id, "role"):
            source, role = self.link(node_id, "character"), self.literal(node_id, "role")
            character = self.character(source[0]) if source else None
            if character is None or not isinstance(role, str):
                return
            image = chosen_image(character, role.replace(" ", "_"))
            if image is None:
                roles = [name.replace("_", " ") for name in ROLES if chosen_image(character, name)]
                outfit = f" for the outfit {shown(character['outfit_name'] or character['outfit'])} or without an outfit" if character["outfit"] else " without an outfit"
                self.add(self.errors, node_id, f"The run stops here: {shown(character['name'])} has no image with this role{outfit}. Roles it has an image for: {', '.join(roles) or 'none'}.", "role")
            elif image_file(os.path.join(folder_paths.get_user_directory(), "moobox"), character["id"], image["id"]) is None:
                self.add(self.errors, node_id, f"The run stops here: the image of {shown(character['name'])} with this role is not in the library of this computer.", "role")
        elif kind == ENCODE and "character" not in self.inputs(node_id) and self.literal(node_id, "negative_mode") == "text":
            negative = self.literal(node_id, "negative_text")
            for source in self.prompt_characters(node_id):
                character = self.character(source)
                if character and isinstance(negative, str) and added_negative(negative, character["negative"]) != negative:
                    self.add(self.warnings, node_id, f"The prompt holds the character of node {shown(source)}, but its negative tags are left out: connect character of that node here too.", "character")
