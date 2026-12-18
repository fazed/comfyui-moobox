from __future__ import annotations

import json
import math
import os
import re


def split_words(text: str, groups: bool = False) -> list[str]:
    result = []
    current = []
    depth = 0
    escaped = False
    index = 0
    while index < len(text):
        char = text[index]
        if escaped:
            current.append(char)
            escaped = False
        elif char == "\\":
            current.append(char)
            escaped = True
        elif char == "(":
            depth += 1
            current.append(char)
        elif char == ")":
            depth = max(0, depth - 1)
            current.append(char)
        elif char == "," and depth == 0 and (not groups or text[index:index + 2] == ",,"):
            value = "".join(current).strip()
            if value:
                result.append(value)
            current = []
            while index + 1 < len(text) and text[index + 1] == ",":
                index += 1
        else:
            current.append(char)
        index += 1
    value = "".join(current).strip()
    if value:
        result.append(value)
    return result


def read_state(value: str | dict | list) -> dict | list:
    return json.loads(value) if isinstance(value, str) else value


def group_key(text: str) -> str:
    return text.strip(", \t\r\n")


def filter_words(source: str, selection: str | dict, default_active: bool) -> str:
    return ", ".join(filter_groups(source, selection, default_active))


def filter_groups(source: str, selection: str | dict, default_active: bool) -> list[str]:
    """The switched-on groups of `source` (groups split by ',,'), each with its switched-on words and weights."""
    state = read_state(selection)
    saved = {}
    for group in state.get("groups", []):
        saved.setdefault(group_key(group["text"]), []).append(group)
    output = []
    for text in split_words(source, groups=True):
        queue = saved.get(group_key(text), [])
        group = queue.pop(0) if queue else {"active": default_active, "items": [], "strength": 1}
        if not group.get("active", True):
            continue
        items = {}
        for item in group.get("items", []):
            items.setdefault(item["text"], []).append(item)
        active_words = []
        for word in split_words(text):
            queue = items.get(word, [])
            item = queue.pop(0) if queue else {"active": True}
            if item.get("active", True):
                strength = item.get("strength")
                active_words.append(word if strength is None or float(strength) == 1 else f"({word}:{float(strength):g})")
        if active_words:
            text = ", ".join(active_words)
            strength = float(group.get("strength", 1))
            output.append(text if strength == 1 else f"({text}:{strength:g})")
    return output


def format_tags(text: str) -> str:
    seen = set()
    tags = []
    for tag in split_words(text.replace("\r", "").replace("\n", ",")):
        tag = " ".join(tag.split())
        if tag.casefold() not in seen:
            seen.add(tag.casefold())
            tags.append(tag)
    return ", ".join(tags)


def join_prompt(first: str, second: str) -> str:
    parts = [part.strip() for part in (first, second) if part.strip()]
    if len(parts) == 2:
        return parts[0] + (" " if parts[0][-1] in ".!?" else ", ") + parts[1]
    return "".join(parts)


# The quality, aesthetic, resolution and period tags of Illustrious, NoobAI and Animagine.
QUALITY_TAGS = {
    "masterpiece", "best_quality", "amazing_quality", "great_quality", "good_quality", "average_quality", "normal_quality", "bad_quality", "low_quality", "worst_quality",
    "very_awa", "very_aesthetic", "aesthetic", "displeasing", "very_displeasing", "worst_aesthetic", "absurdres", "highres", "lowres",
    "newest", "recent", "modern", "mid", "early", "old", "oldest",
}
RATING_TAGS = {"general", "safe", "sensitive", "questionable", "nsfw", "explicit"}
COUNT_TAG = re.compile(r"\d+\+?(girls?|boys?|others?)|solo|no_humans|multiple_(girls|boys|others)")
YEAR_TAG = re.compile(r"year_\d{4}")
# Danbooru category ids from the tag list: 0 general, 1 artist, 3 copyright, 4 character, 5 meta.
CATEGORY_BUCKET = {1: 6, 3: 3, 4: 2, 5: 8}


def tag_key(tag: str) -> str:
    match = re.fullmatch(r"\(+(.*?)(?::[\d.]+)?\)+", tag)
    inner = match.group(1) if match else tag
    return inner.replace("\\(", "(").replace("\\)", ")").strip().casefold().replace(" ", "_")


def read_categories(text: str) -> dict[str, int]:
    categories = {}
    for line in text.splitlines():
        fields = line.split(",", 3)
        if len(fields) >= 3 and fields[1].strip().isdigit():
            categories[fields[0].strip().casefold()] = int(fields[1])
    return categories


def order_illustrious(text: str, categories: dict[str, int], quality_first: bool = True, unknown_early: bool = False, artist_last: bool = False) -> str:
    """Count, character, series, rating, artist, general, meta, as the Illustrious and NoobAI captions were ordered, with the quality and year tags in front or at the end.
    Tags missing from the tag list (LoRA trigger words) go after the meta tags, or before the artist with `unknown_early`.
    NoobAI had the artist before the general tags, Illustrious after them (`artist_last`)."""
    def bucket(tag: str) -> int:
        key = tag_key(tag)
        if key in QUALITY_TAGS or YEAR_TAG.fullmatch(key):
            return 0 if quality_first else 10
        if COUNT_TAG.fullmatch(key):
            return 1
        if key in RATING_TAGS:
            return 4
        if key not in categories:
            return 5 if unknown_early else 9
        return 7.5 if artist_last and categories[key] == 1 else CATEGORY_BUCKET.get(categories[key], 7)

    return ", ".join(sorted(split_words(format_tags(text)), key=bucket))


SCORE_TAG = re.compile(r"score_\d(_up)?")


def order_anima(text: str, categories: dict[str, int], unknown_early: bool = False, sort: bool = True) -> str:
    """The order of the Anima model card: quality, score, meta, year and rating, then count, character, series, artist and general tags.
    Anima only follows an artist written as `@name`, so artists of the tag list that lack the @ get it; a tag of the tag list that starts with @ (`@_@`) keeps its own place.
    Tags missing from the tag list (LoRA trigger words, sentences) go last, or before the artist with `unknown_early`."""
    def bucket(tag: str) -> int:
        key = tag_key(tag)
        if key.startswith("@") and key not in categories:
            return 5
        if key in QUALITY_TAGS or key in RATING_TAGS or YEAR_TAG.fullmatch(key) or SCORE_TAG.fullmatch(key):
            return 0
        if COUNT_TAG.fullmatch(key):
            return 1
        if key not in categories:
            return 4 if unknown_early else 7
        return {4: 2, 3: 3, 1: 5, 5: 0}.get(categories[key], 6)

    tags = split_words(format_tags(text))
    if sort:
        tags.sort(key=bucket)
    return ", ".join(re.sub(r"^\(*", r"\g<0>@", tag) if categories.get(tag_key(tag)) == 1 else tag for tag in tags)


def anima_to_illustrious(text: str, categories: dict[str, int], quality_first: bool = True, unknown_early: bool = False, artist_last: bool = False) -> str:
    """Anima tags in the notation and order of Illustrious: `@name` becomes `name` and still counts as an artist, `safe` becomes `general`, score tags go.
    A tag that has an @ of its own (`@_@`, or an artist such as `@shun` in the tag list) keeps it."""
    artists = {}

    def plain_artist(match) -> str:
        key = tag_key(re.sub(r"(:[\d.]+)?(?<!\\)\)+$", "", match[2]))
        if key == "@_@" or key in categories:
            return match[0]
        artists[key[1:]] = 1
        return match[1] + match[2][1:]

    tags = []
    for tag in split_words(format_tags(text)):
        key = tag_key(tag)
        if SCORE_TAG.fullmatch(key):
            continue
        tags.append(re.sub("safe", "general", tag, flags=re.IGNORECASE) if key == "safe" else re.sub(r"((?:^|,)[\s(]*)(@[^,]+)", plain_artist, tag))
    return order_illustrious(", ".join(tags), {**categories, **artists}, quality_first, unknown_early, artist_last)


# Checked in order: the specific layouts first, then the shared SD/SDXL UNet names.
LORA_FAMILY_KEYS = (
    ("Krea 2", re.compile(r"diffusion_model\.blocks\.\d+\.attn\.wq\.lora_A\.weight$"), 6144),
    ("MOSS", re.compile(r"lora_unet_layers_\d+_proj_q\.lora_down\.weight$"), 3072),
    ("Anima", re.compile(r"lora_unet_blocks_\d+_(self|cross)_attn_q_proj\.lora_down\.weight$"), 2048),
)
SD_UNET_PARTS = ("lora_unet_input_blocks", "lora_unet_middle_block", "lora_unet_output_blocks", "lora_unet_down_blocks", "lora_unet_up_blocks", "lora_unet_mid_block")


def lora_family(header: dict) -> str:
    for family, pattern, width in LORA_FAMILY_KEYS:
        for key, value in header.items():
            shape = value.get("shape") if isinstance(value, dict) else None
            if pattern.search(key) and isinstance(shape, list) and len(shape) > 1 and shape[1] == width:
                return family
    if any(part in key for key in header for part in SD_UNET_PARTS):
        return "SDXL"
    return "Unknown"


ANIMA_ADAPTER = "llm_adapter.blocks.0.cross_attn.q_proj.weight"


def is_anima(keys) -> bool:
    """Anima as comfy.model_detection reads it: a Cosmos Predict2 block plus the LLM adapter, under one key prefix such as `model.diffusion_model.` or `net.`."""
    keys = set(keys)
    for key in keys:
        if key.endswith(ANIMA_ADAPTER):
            prefix = key[:-len(ANIMA_ADAPTER)]
            if (not prefix or prefix.endswith(".")) and prefix + "blocks.0.mlp.layer1.weight" in keys:
                return True
    return False


# The key prefixes comfy/supported_models*.py read a bundled text encoder and VAE from (SD1.5, SDXL, SAM3, newer models).
TEXT_ENCODER_PREFIXES = ("text_encoders.", "text_encoder.", "cond_stage_model.", "conditioner.embedders.", "detector.backbone.language_backbone.")
VAE_PREFIXES = ("vae.", "first_stage_model.")


def checkpoint_parts(keys) -> dict[str, bool]:
    """Whether a checkpoint holds a text encoder and a VAE beside its diffusion model."""
    return {"text_encoder": any(key.startswith(TEXT_ENCODER_PREFIXES) for key in keys), "vae": any(key.startswith(VAE_PREFIXES) for key in keys)}


PREVIEW_SUFFIXES = (".preview.jpeg", ".preview.jpg", ".preview.png", ".preview.webp", ".jpeg", ".jpg", ".png", ".webp", ".poster.jpeg")


def preview_file(path: str, exists) -> str | None:
    """The first preview image beside a model file, by the suffixes MooBox LM writes."""
    base = os.path.splitext(path)[0]
    return next((base + suffix for suffix in PREVIEW_SUFFIXES if exists(base + suffix)), None)


def listed_name(name: str, names: list[str]) -> str:
    """A combo value from the browser, accepted only when ComfyUI lists it, so it cannot point outside the model folder."""
    if name not in names:
        raise ValueError(f"Not in the model list: {name}")
    return name


def resolution_label(width: int, height: int) -> str:
    shape = "Square" if width == height else "Portrait" if width < height else "Landscape"
    divisor = math.gcd(width, height)
    return f"{shape} {width} x {height} ({width // divisor}:{height // divisor})"


ILLUSTRIOUS_RESOLUTIONS = {
    resolution_label(width, height): (width, height)
    for width, height in ((1024, 1024), (832, 1216), (896, 1152), (768, 1344), (1216, 832), (1152, 896), (1344, 768))
}


def split_sigmas(sigmas1: list[float], sigmas2: list[float], percent: float, clean: bool) -> tuple[list[float], list[float]]:
    """Cut two sigma schedules at the sigma where stage 1 hands over to stage 2.

    Stage 1 stops at the step `percent` of its steps. Stage 2 starts at the step of its own
    schedule whose sigma is nearest that boundary and takes the boundary as its first sigma.
    `clean` ends stage 1 at 0 so a resize happens on a denoised latent."""
    steps = len(sigmas1) - 1
    end = min(max(round(steps * percent / 100), 1), max(steps - 1, 1))
    boundary = sigmas1[end]
    candidates = [i for i in range(1, len(sigmas2) - 1) if sigmas2[i - 1] > boundary]
    if not candidates:
        raise ValueError("Stage 2 has no step for this handoff; use more stage 2 steps or move the handoff.")
    start = min(candidates, key=lambda i: abs(sigmas2[i] - boundary))
    return sigmas1[:end] + [0.0 if clean else boundary], [boundary] + sigmas2[start + 1:]


def krea2_shift(mode: str, width: int, height: int, manual_shift: float) -> float:
    """Sampling shift of Krea 2: raw models follow the image size (0.5 at 256 tokens up to 1.15 at 6400), turbo models use 1.15."""
    if mode == "turbo_fixed":
        return 1.15
    if mode == "manual":
        return manual_shift
    tokens = math.ceil(width / 16) * math.ceil(height / 16)
    slope = (1.15 - 0.5) / (6400 - 256)
    return slope * (tokens - 256) + 0.5


LORA_EXTENSIONS = (".safetensors", ".ckpt", ".pt", ".bin")


def resolve_lora_name(name: str, files: list[str]) -> str:
    """Match a requested LoRA name to a ComfyUI LoRA file name: exact, then folder and base name, then base name only (extension ignored)."""
    if name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name) or ".." in name.replace("\\", "/").split("/"):
        raise ValueError("Choose a LoRA from ComfyUI's configured LoRA folders.")

    def base(path: str) -> str:
        path = path.replace("\\", "/")
        return path[:-len(os.path.splitext(path)[1])] if path.lower().endswith(LORA_EXTENSIONS) else path

    exact = name.replace("\\", "/")
    stem = base(name)
    steps = [(lambda f: f.replace("\\", "/"), exact), (base, stem)]
    if "/" not in stem:
        steps.append((lambda f: base(f).rsplit("/", 1)[-1], stem))
    for key, wanted in steps:
        for fold in (str, str.lower):
            found = [f for f in files if fold(key(f)) == fold(wanted)]
            if len(found) == 1:
                return found[0]
            if found:
                raise ValueError(f"LoRA '{name}' is ambiguous, use a folder-qualified name: {', '.join(found)}")
    raise ValueError(f"LoRA '{name}' not found in ComfyUI's LoRA folders.")


def clean_words(value) -> list[str]:
    if isinstance(value, str):
        value = [value]
    return [word.strip() for word in value if isinstance(word, str) and word.strip()] if isinstance(value, list) else []


def header_words(header: bytes | str | None) -> list[str]:
    metadata = json.loads(header).get("__metadata__", {}) if header else {}
    return clean_words(metadata.get("ss_trigger_words") or metadata.get("trigger_words") or metadata.get("trainedWords"))


def sidecar_words(text: str) -> list[str]:
    civitai = json.loads(text).get("civitai")
    return clean_words(civitai.get("trainedWords") if isinstance(civitai, dict) else None)


def merge_words(groups: list[list[str]]) -> str:
    """Join the words of all entries with ',, ', dropping repeats and keeping order."""
    return ",, ".join(dict.fromkeys(word for words in groups for word in clean_words(words)))


def stack_entries(stack: str | dict) -> list[dict]:
    """The LoRA entries of a Preset Stack snapshot {"id", "name", "revision", "loras"}; entries use the loader's keys (name, strength, clipStrength, active)."""
    state = read_state(stack)
    loras = state.get("loras") if isinstance(state, dict) else None
    return loras if isinstance(loras, list) else []


def stack_words(entry: dict, words: list[str]) -> list[str]:
    """The trigger words of a Preset Stack entry: all words of its file, or with a saved `selection` (the loader's shape) the groups and words it switches on.
    Groups the selection does not know start on."""
    return filter_groups(merge_words([words]), entry["selection"], True) if entry.get("selection") is not None else words


def stack_rows(entries: list[dict]) -> list[tuple[str, float, float, dict | None]]:
    """LORA_STACK rows (name, model strength, clip strength, word selection or None) of the active entries; MooBox nodes only pass them between each other."""
    rows = []
    for entry in entries:
        if entry.get("active", True):
            strength = float(entry.get("strength", 1))
            rows.append((entry["name"], strength, float(entry.get("clipStrength", strength)), entry.get("selection")))
    return rows


def chain_stack(incoming, rows: list[tuple[str, float, float, dict | None]]) -> list[tuple[str, float, float, dict | None]]:
    """An incoming LORA_STACK first, then the rows of this node."""
    return [*(incoming or []), *rows]


def lora_stack_entries(lora_stack) -> list[dict]:
    """Loader entries of the LORA_STACK rows connected to a loader."""
    return [{"name": name, "strength": strength, "clipStrength": clip_strength, "selection": selection} for name, strength, clip_strength, selection in lora_stack or []]


def format_strength(value: float) -> str:
    return f"{value:g}"


def lora_tag(name: str, strength: float, clip_strength: float) -> str:
    stem = os.path.basename(name.replace("\\", "/"))
    if stem.lower().endswith(LORA_EXTENSIONS):
        stem = os.path.splitext(stem)[0]
    parts = [stem, format_strength(strength)] + ([format_strength(clip_strength)] if clip_strength != strength else [])
    return f"<lora:{':'.join(parts)}>"
