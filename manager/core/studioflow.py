"""The built-in workflows of the Studio: the JSON files of `manager/studio` in ComfyUI's API format, one per task and model family, filled in with the models,
the numbers and the text of one picture. The text of a draft and the instruction for an edit model are made here too. Nothing is queued here: the page sends
the answer to ComfyUI. Standard library imports only."""
from __future__ import annotations

import copy
import functools
import json
import math
import os
import re

from .characterbuild import BASES, LAYERS, minor_words, proportions_of
from .charactertext import bare, character_text, joined_tags, sentences, tag_key, tags_of

FOLDER = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "studio")
MAX_TEXT = 8000
MAX_NAME = 500
MAX_LORAS = 16
MAX_REFERENCES = 3
MAX_SEED = 2**53 - 1
ID = re.compile(r"[0-9a-f]{32}")
PICTURE = re.compile(r"[0-9a-f]{64}")
COUNT = re.compile(r"\d\+?(?:girl|boy|other)s?")
SIZES = {"body": (832, 1216), "face": (1024, 1024), "scene": (1216, 832)}

# A family is one built-in workflow: the task it does, the folder of each model it loads, the node that applies a LoRA, its numbers, and its words for quality.
# `prose` says that the model reads sentences beside tags, `figure` what it is told in place of the tag 1girl or 1boy, and `note` what the page
# tells about its numbers.
FAMILIES = {
    "sdxl": {"label": "Illustrious and other SDXL models", "task": "draft", "file": "draft_sdxl", "models": {"model": "checkpoints"}, "lora": "LoraLoader", "prose": False,
             "settings": {"steps": 26, "cfg": 5.0, "sampler": "euler_ancestral", "scheduler": "normal", "width": 832, "height": 1216},
             "positive": "masterpiece, best quality, amazing quality, very aesthetic, absurdres", "negative": "worst quality, low quality, bad anatomy, bad hands, extra digits"},
    "anima": {"label": "Anima", "task": "draft", "file": "draft_anima", "models": {"model": "diffusion_models", "text_encoder": "text_encoders", "vae": "vae"}, "lora": "LoraLoaderModelOnly",
              "prose": True, "settings": {"steps": 30, "cfg": 4.0, "sampler": "euler", "scheduler": "simple", "width": 832, "height": 1216},
              "positive": "masterpiece, best quality, score_9, score_8", "negative": "worst quality, low quality, score_1, score_2, score_3, blurry, jpeg artifacts, sepia"},
    # Without guidance a model does not read the negative text, so the prompt itself says that the person is an adult.
    "krea2": {"label": "Krea 2", "task": "draft", "file": "draft_krea2", "models": {"model": "diffusion_models", "text_encoder": "text_encoders", "vae": "vae"}, "lora": "LoraLoaderModelOnly",
              "prose": True, "figure": {"female": "an adult woman", "male": "an adult man"},
              "settings": {"steps": 8, "cfg": 1.0, "sampler": "euler", "scheduler": "simple", "width": 1024, "height": 1536}, "positive": "", "negative": "blurry, low quality",
              "note": "These numbers fit a Turbo model: 8 steps, cfg 1 and sides of 1024 to 2048. A RAW model takes about 52 steps, cfg 3.5 and sides of at most 1024.",
              "downloads": {"model": {"file": "krea2_turbo_fp8_scaled.safetensors", "url": "https://huggingface.co/Comfy-Org/Krea-2"},
                            "text_encoder": {"file": "qwen3vl_4b_fp8_scaled.safetensors", "url": "https://huggingface.co/Comfy-Org/Krea-2"},
                            "vae": {"file": "qwen_image_vae.safetensors", "url": "https://huggingface.co/Comfy-Org/Krea-2"}}},
    "qwen_edit": {"label": "Qwen Image Edit 2511", "task": "edit", "file": "edit_qwen", "models": {"model": "diffusion_models", "text_encoder": "text_encoders", "vae": "vae"},
                  "lora": "LoraLoaderModelOnly", "prose": True, "settings": {"steps": 10, "cfg": 3.0, "shift": 3.1, "sampler": "euler", "scheduler": "simple", "width": 832, "height": 1216},
                  "positive": "", "negative": "",
                  # Where the files come from: the page names them, and the download dialog of the app lists the files of such a page.
                  "downloads": {"model": {"file": "", "url": "https://huggingface.co/Comfy-Org/Qwen-Image-Edit_ComfyUI"},
                                "text_encoder": {"file": "qwen_2.5_vl_7b_fp8_scaled.safetensors", "url": "https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI"},
                                "vae": {"file": "qwen_image_vae.safetensors", "url": "https://huggingface.co/Comfy-Org/Qwen-Image_ComfyUI"}}},
}
# Where a model of a family goes: (node, input) per part.
LOADERS = {"checkpoints": ("model", "ckpt_name"), "diffusion_models": ("model", "unet_name"), "text_encoders": ("clip", "clip_name"), "vae": ("vae", "vae_name")}
# The numbers of a picture: (node, input, lowest, highest, whole).
NUMBERS = {"steps": ("sampler", "steps", 1, 150, True), "cfg": ("sampler", "cfg", 0, 30, False), "shift": ("shift", "shift", 0, 20, False), "width": ("latent", "width", 256, 4096, True),
           "height": ("latent", "height", 256, 4096, True), "batch": ("latent", "batch_size", 1, 8, True), "seed": ("sampler", "seed", 0, MAX_SEED, True)}
NAMES = {"sampler": ("sampler", "sampler_name"), "scheduler": ("sampler", "scheduler")}

# What the page offers without ComfyUI, as in the development server; else ComfyUI names its own (`sampling` in `manager/comfy.py`).
SAMPLERS = ["euler", "euler_ancestral", "heun", "dpm_2", "dpm_2_ancestral", "lms", "dpmpp_2s_ancestral", "dpmpp_sde", "dpmpp_2m", "dpmpp_2m_sde", "dpmpp_3m_sde", "ddim", "uni_pc", "lcm",
            "res_multistep"]
SCHEDULERS = ["normal", "simple", "karras", "exponential", "sgm_uniform", "ddim_uniform", "beta", "linear_quadratic", "kl_optimal"]

# What a draft always is, because the sheet is made from it.
DRAFT = "solo, full body, standing, straight-on, looking at viewer, arms at sides, simple background, white background"
DRAFT_TEXT = "One person alone, full body from head to feet, standing straight and seen from the front, arms at the sides, on a plain white background."
# `from behind` stands here because the words for large glutes turn the figure around.
DRAFT_NEGATIVE = "multiple views, multiple girls, multiple boys, from behind, cropped, out of frame, cropped legs, feet out of frame, head out of frame, text, watermark, signature, logo"
# A quick sheet is the whole sheet in one picture, straight from the tags: for a system without an edit model. It holds a character less firmly than views do.
QUICK = "solo, character sheet, reference sheet, turnaround, multiple views, front view, from side, from behind, full body, standing, simple background, white background"
QUICK_TEXT = ("A character reference sheet of one person on a plain white background: the same character drawn several times side by side, full body from head to feet, "
              "seen from the front, from the side and from behind.")
QUICK_NEGATIVE = "multiple girls, multiple boys, cropped, feet out of frame, text, watermark, signature"
# No young body is drawn: the words go into the negative text of every draft.
ADULT_NEGATIVE = "loli, shota, child, teenage, aged down"

# A view is (label, size, what the instruction asks for). The order is the order of the tiles.
VIEWS = {
    "front": ("Front", "body", "Show the same character in a full body front view, facing the viewer, standing straight with the arms at the sides, from head to feet."),
    "threequarter": ("Three-quarter", "body", "Show the same character in a full body three-quarter view, turned 45 degrees to the left, standing straight with the arms at the sides, from head to feet."),
    "side": ("Side", "body", "Show the same character in a full body side view, in profile facing left, standing straight with the arms at the sides, from head to feet."),
    "back": ("Back", "body", "Show the same character in a full body back view, seen from behind, facing away from the viewer, standing straight with the arms at the sides, from head to feet."),
    "face": ("Face", "face", "Show a close-up portrait of the same character's face and shoulders from the front, looking at the viewer with a neutral expression."),
    "smile": ("Smile", "face", "Show a close-up portrait of the same character's face and shoulders from the front, looking at the viewer with a warm happy smile."),
    "laugh": ("Laugh", "face", "Show a close-up portrait of the same character's face and shoulders from the front, laughing out loud with the mouth open and the eyes narrowed."),
    "angry": ("Angry", "face", "Show a close-up portrait of the same character's face and shoulders from the front, looking at the viewer with an angry expression and furrowed brows."),
    "sad": ("Sad", "face", "Show a close-up portrait of the same character's face and shoulders from the front, with a sad expression and downcast eyes."),
    "surprised": ("Surprised", "face", "Show a close-up portrait of the same character's face and shoulders from the front, with a surprised expression, raised eyebrows and a slightly open mouth."),
}
KEEP = "Keep the face, hair, skin tone, body build and clothes exactly the same, in the same art style."
KEEP_BODY = "Keep the face, hair, skin tone, body build and pose exactly the same, in the same art style."
KEEP_REST = "Keep everything else exactly the same, in the same art style."
BACKGROUND = "Use a plain flat pure white background, no floor, no cast shadow, no text."
# A close-up cuts the hair or a hat off without this.
FACE = "The whole head with all of the hair and any headwear is inside the picture, with some empty space above it."
NUDE_VIEW = "The character is an adult and completely nude, with the whole naked adult body visible, nothing covered."
UNDRESS = ("Show the same character completely nude: the whole naked adult body is visible from head to feet, with bare chest, nipples, navel, genitals, bare legs and bare feet. "
           "Nothing is covered, no clothing, no underwear, no accessories, and the hands are empty. The character is an adult.")
LAYER = "Replace all clothing, armour, headwear, gloves, shoes and accessories of the character with {layer}. Nothing of the old outfit remains and the hands are empty."
TRY = ("Use the character shown in the reference sheet and draw one single new picture: the character {scene} "
       "Keep the character's face, hair, skin tone, body build and clothes as in the sheet.")
TRY_END = "One person only, one view, a full background; do not copy the layout of the sheet."
TASKS = ("draft", "view", "base", "dress", "recolour", "change", "try")


class Refused(ValueError):
    """A picture that is not drawn; `code` names why."""

    def __init__(self, message: str, code: str):
        super().__init__(message)
        self.code = code


def text_of(value, key: str, limit: int = MAX_TEXT, required: bool = False) -> str:
    if not isinstance(value, str) or len(value) > limit or (required and not value.strip()):
        raise ValueError(f"{key} must be a text of {'1 to' if required else 'at most'} {limit} characters.")
    return value.strip()


def number_of(value, key: str, low: float, high: float, whole: bool) -> float:
    if isinstance(value, bool) or not isinstance(value, int if whole else (int, float)) or not math.isfinite(value) or not low <= value <= high:
        raise ValueError(f"{key} must be a {'whole ' if whole else ''}number from {low} to {high}.")
    return value


def look_of(value) -> dict:
    """The checked look of a character: its texts, proportions and base, and the outfit it wears or None."""
    if not isinstance(value, dict):
        raise ValueError("look must be an object.")
    outfit = value.get("outfit")
    if outfit is not None and not isinstance(outfit, dict):
        raise ValueError("The outfit of the look must be an object, or absent.")
    base = value.get("base", "")
    if base not in ("", *BASES):
        raise ValueError(f"The base of the look must be one of {', '.join(BASES)}, or empty.")
    return {**{key: text_of(value.get(key, ""), key) for key in ("name", "face", "body", "description", "negative")}, "proportions": proportions_of(value.get("proportions"), strict=False),
            "base": base, "outfit": outfit and {key: text_of(outfit.get(key, ""), f"outfit {key}") for key in ("tags", "description")}}


def drawn(look: dict, dressed: bool = True) -> dict[str, str]:
    """The tags, description and negative of the character as a picture shows it: in its outfit, or without one in its base. The grey base layer is named
    here, and only here: a picture of the base has to show it."""
    outfit = look["outfit"] if dressed else None
    text = character_text({**look, "outfits": [{"id": "worn", **outfit}] if outfit else []})["worn" if outfit else ""]
    layer = None if outfit else LAYERS.get(look["base"])
    return {"tags": joined_tags(text["tags"], layer[0]) if layer else text["tags"], "negative": text["negative"],
            "description": sentences(text["description"], f"The character wears {layer[1]}." if layer else "")}


def adult_only(look: dict, dressed: bool) -> None:
    """Refuse a nude picture of a character whose texts name someone who is no adult."""
    outfit = look["outfit"] or {}
    words = minor_words(*(look[key] for key in ("name", "face", "body", "description")), *outfit.values())
    if look["base"] == "nude" and not (dressed and look["outfit"]) and words:
        raise Refused(f"A character whose texts name someone who is no adult ({', '.join(words[:3])}) is not drawn nude. Choose a grey base layer, or change the texts.", "nude_base_refused")


def about(look: dict, dressed: bool) -> str:
    """What the character looks like, for an instruction: one view cannot tell what another shows, so the words go along every time.
    The weight of a tag, `(blue eyes:1.2)`, is for the text encoder of a draft and stays out of a sentence."""
    text = drawn(look, dressed)
    tags = ", ".join(bare(tag) for tag in tags_of(text["tags"]))
    return sentences(f"Details of the character: {tags}." if tags else "", text["description"])


def ended(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else f"{text}."


def fix_of(task: dict) -> str:
    fix = text_of(task.get("fix", ""), "fix", 500)
    return f"Correct this: {ended(fix)}" if fix else ""


def draft_text(family: dict, look: dict, positive: str, negative: str, sheet: bool = False) -> tuple[str, str]:
    """(prompt, negative prompt) of a draft, or of a quick sheet."""
    text = drawn(look)
    shown, said, never = (QUICK, QUICK_TEXT, QUICK_NEGATIVE) if sheet else (DRAFT, DRAFT_TEXT, DRAFT_NEGATIVE)
    count = family.get("figure", {"female": "1girl", "male": "1boy"}).get(look["proportions"]["figure"], "")
    count = "" if any(COUNT.fullmatch(tag_key(tag)) for tag in tags_of(text["tags"])) else count
    tags = joined_tags(positive, count, text["tags"], shown)
    return (sentences(tags + ".", text["description"], said) if family["prose"] else tags), joined_tags(negative, text["negative"], never, ADULT_NEGATIVE)


def instruction(task: dict, look: dict) -> tuple[str, str, bool]:
    """(instruction, size, whether the picture shows the outfit) of a task for an edit model."""
    kind, dressed = task["kind"], task.get("dressed", True) is not False and look["outfit"] is not None
    nude = look["base"] == "nude"
    if kind == "view":
        view = task.get("view")
        if view not in VIEWS:
            raise ValueError(f"view must be one of {', '.join(VIEWS)}.")
        face = FACE if VIEWS[view][1] == "face" else ""
        return sentences(VIEWS[view][2], KEEP, about(look, dressed), "" if dressed or not nude else NUDE_VIEW, face, fix_of(task), BACKGROUND), VIEWS[view][1], dressed
    if kind == "base":
        layer = LAYERS.get(look["base"])
        if not nude and not layer:
            raise ValueError("The look has no base: choose nude or a grey base layer first.")
        change = UNDRESS if nude else LAYER.format(layer=layer[1])
        return sentences(VIEWS["front"][2], change, KEEP_BODY, about(look, False), fix_of(task), BACKGROUND), "body", False
    if kind == "dress":
        wear = text_of(task.get("wear", ""), "wear", required=True)
        # The words of the base stay out: they would say that the body is nude, or name the grey clothes. The base needs no word of its own: it does not show through.
        return sentences(f"Dress the character in this outfit: {ended(wear)}", KEEP_BODY, about({**look, "base": ""}, False), fix_of(task), BACKGROUND), "body", True
    if kind == "recolour":
        part, colour = text_of(task.get("part", ""), "part", 60, True), text_of(task.get("colour", ""), "colour", 60, True)
        return sentences(f"Change only the colour of the {part} to {colour}.", KEEP_REST), task.get("size") if task.get("size") in SIZES else "body", dressed
    if kind == "change":
        sentence = text_of(task.get("sentence", ""), "sentence", 500, True)
        return sentences(f"Change this about the character: {ended(sentence)}", KEEP_REST, BACKGROUND), task.get("size") if task.get("size") in SIZES else "body", dressed
    scene = text_of(task.get("scene", ""), "scene", 1000, True)
    return sentences(TRY.format(scene=ended(scene)), about(look, dressed), TRY_END), "scene", dressed


@functools.cache
def template(name: str) -> dict:
    with open(os.path.join(FOLDER, f"{name}.json"), encoding="utf-8") as file:
        return json.load(file)


def loras_of(value) -> list[tuple[str, float]]:
    if not isinstance(value, list) or len(value) > MAX_LORAS or not all(isinstance(item, dict) for item in value):
        raise ValueError(f"loras must be a list of at most {MAX_LORAS} LoRAs.")
    return [(text_of(item.get("name"), "The name of a LoRA", MAX_NAME, True), number_of(item.get("strength", 1.0), "The strength of a LoRA", -10, 10, False)) for item in value]


def with_loras(prompt: dict, loras: list[tuple[str, float]], loader: str) -> None:
    """Put the LoRAs after the model, and after its text encoder when the loader takes one, and lead every node that used those to the last LoRA."""
    clip = loader == "LoraLoader"
    last = "model"
    for index, (name, strength) in enumerate(loras, 1):
        inputs = {"model": [last, 0], "lora_name": name, "strength_model": strength, **({"clip": [last, 1], "strength_clip": strength} if clip else {})}
        last = f"lora{index}"
        prompt[last] = {"class_type": loader, "inputs": inputs, "_meta": {"title": f"LoRA {index}"}}
    for node_id, node in prompt.items():
        for key, value in node["inputs"].items():
            if last != "model" and not node_id.startswith("lora") and isinstance(value, list) and value[0] == "model" and value[1] <= clip:
                node["inputs"][key] = [last, value[1]]


def with_references(prompt: dict, value) -> None:
    """The pictures an edit model looks at, the first one first. The nodes of the places that stay empty go, with the wires to them."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_REFERENCES or not all(isinstance(item, dict) for item in value):
        raise ValueError(f"references must name 1 to {MAX_REFERENCES} pictures of a design.")
    for index in range(1, MAX_REFERENCES + 1):
        node = f"image{index}"
        if index <= len(value):
            design, picture = value[index - 1].get("design"), value[index - 1].get("picture")
            if not isinstance(design, str) or not ID.fullmatch(design) or not isinstance(picture, str) or not PICTURE.fullmatch(picture):
                raise ValueError("A reference needs the id of a design and of one of its pictures.")
            prompt[node]["inputs"] = {"design": design, "picture": picture}
        else:
            del prompt[node]
            for other in prompt.values():
                other["inputs"] = {key: item for key, item in other["inputs"].items() if item != [node, 0]}


def catalog(sampling: dict | None = None) -> dict:
    """What the page needs to offer the engines: the families with their model parts and numbers, the views, the sizes, and the samplers and schedulers:
    those of `sampling`, which ComfyUI named, or the built-in lists."""
    return {"families": [{"id": name, **{key: family[key] for key in ("label", "task", "models", "settings", "positive", "negative", "note", "downloads") if key in family}}
                         for name, family in FAMILIES.items()],
            "views": [{"id": view, "label": label, "size": size} for view, (label, size, _) in VIEWS.items()], "sizes": {name: list(size) for name, size in SIZES.items()},
            "limits": {"loras": MAX_LORAS, "references": MAX_REFERENCES},
            **{key: list((sampling or {}).get(key) or names) for key, names in (("samplers", SAMPLERS), ("schedulers", SCHEDULERS))}}


def style_of(value) -> dict:
    """The checked settings of a family under which pictures are drawn: its model files, LoRAs, words for quality and numbers. What is not sent is that of
    the family."""
    family = FAMILIES.get(value.get("family")) if isinstance(value, dict) else None
    if family is None:
        raise ValueError(f"A style needs a model family: one of {', '.join(FAMILIES)}.")
    models = value.get("models")
    if not isinstance(models, dict):
        raise ValueError("models must name the model files.")
    settings = {key: value.get(key, default) for key, default in family["settings"].items()}
    return {"family": value["family"], "models": {part: text_of(models.get(part), f"The {part.replace('_', ' ')}", MAX_NAME, True) for part in family["models"]},
            "loras": [{"name": name, "strength": strength} for name, strength in loras_of(value.get("loras", []))],
            **{key: text_of(value.get(key, family[key]), key) for key in ("positive", "negative")},
            **{key: text_of(item, key, 60, True) if key in NAMES else number_of(item, key, *NUMBERS[key][2:]) for key, item in settings.items()}}


def prompt_of(body: dict) -> dict:
    """The filled-in workflow of one picture with its text: {prompt, text, negative, width, height}. `body` holds the style, the look, the task, the seed and,
    for an edit model, the pictures to look at. Raises ValueError for what cannot be drawn."""
    style = style_of(body.get("style"))
    family = FAMILIES[style["family"]]
    task = body.get("task")
    if not isinstance(task, dict) or task.get("kind") not in TASKS or (task["kind"] == "draft") != (family["task"] == "draft"):
        raise ValueError("Send a task that the model family of the style does.")
    look = look_of(body.get("look"))
    if family["task"] == "draft":
        adult_only(look, True)
        sheet = task.get("sheet") is True
        text, negative = draft_text(family, look, style["positive"], style["negative"], sheet)
        # A sheet lies on its side: the long side of the style becomes the width.
        sides = {"width": max(style["width"], style["height"]), "height": min(style["width"], style["height"])} if sheet else {}
        numbers = {**style, **sides, "batch": body.get("batch", 1)}
    else:
        text, size, dressed = instruction(task, look)
        adult_only(look, dressed)
        negative = style["negative"]
        numbers = {**style, "batch": 1, "width": SIZES[size][0], "height": SIZES[size][1]}
    prompt = copy.deepcopy(template(family["file"]))
    for part, folder in family["models"].items():
        node, key = LOADERS[folder]
        prompt[node]["inputs"][key] = style["models"][part]
    for key, value in {**numbers, "seed": body.get("seed")}.items():
        if key in NUMBERS:
            node, name, low, high, whole = NUMBERS[key]
            prompt[node]["inputs"][name] = number_of(value, key, low, high, whole)
        elif key in NAMES:
            node, name = NAMES[key]
            prompt[node]["inputs"][name] = value
    for node, value in (("positive", text), ("negative", negative)):
        prompt[node]["inputs"]["prompt" if "prompt" in prompt[node]["inputs"] else "text"] = value
    if family["task"] == "edit":
        with_references(prompt, body.get("references"))
    with_loras(prompt, [(lora["name"], lora["strength"]) for lora in style["loras"]], family["lora"])
    latent = prompt["latent"]["inputs"]
    latent["width"], latent["height"] = (latent[key] // 8 * 8 for key in ("width", "height"))
    return {"prompt": prompt, "text": text, "negative": negative, "width": latent["width"], "height": latent["height"]}
