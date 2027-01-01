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
    ("Anima", re.compile(r"(diffusion_model\.|lora_unet_)blocks[._]\d+[._](self|cross)_attn[._]q_proj\.(lora_A\.weight|lora_down\.weight|hada_w1_b|lokr_w1|lokr_w1_b)$"), 2048),
)
SD_UNET_PARTS = ("lora_unet_input_blocks", "lora_unet_middle_block", "lora_unet_output_blocks", "lora_unet_down_blocks", "lora_unet_up_blocks", "lora_unet_mid_block")
SD_FAMILY = "SD 1.x/2.x"
SD_CONTEXT_WIDTHS = {768, 1024}
# What tells SDXL from the older Stable Diffusion models under the shared names: the input of the cross-attention keys and values is 2048 wide, a block has
# more than one transformer, and there are two text encoders. Only the older models have attention at the highest resolution.
SD_CONTEXT = re.compile(r"lora_unet_\w+_attn2_to_[kv]\.(lora_down\.weight|hada_w1_b|lokr_w1|lokr_w1_b)$")
SDXL_LAYOUT = re.compile(r"lora_unet_\w+_transformer_blocks_[1-9]|lora_te[12]_")
SD_LAYOUT = re.compile(r"lora_unet_(input_blocks_[12]_1|output_blocks_(9|10|11)_1|down_blocks_0_attentions|up_blocks_3_attentions)_")


def input_width(header: dict, key: str) -> int:
    """The input width of the layer this LoRA tensor belongs to, 0 when unknown; LoKr splits it over its two factors."""
    value = header.get(key)
    shape = value.get("shape") if isinstance(value, dict) else None
    if not isinstance(shape, list) or len(shape) < 2:
        return 0
    layer, lokr, _ = key.partition(".lokr_w1")
    return shape[1] * (input_width(header, layer + ".lokr_w2") or input_width(header, layer + ".lokr_w2_b")) if lokr else shape[1]


def sd_family(header: dict) -> str:
    """SDXL or an older Stable Diffusion model, for a LoRA with their shared UNet names; SDXL when its tensors do not tell."""
    widths = {input_width(header, key) for key in header if SD_CONTEXT.match(key)}
    if 2048 in widths or any(SDXL_LAYOUT.match(key) for key in header):
        return "SDXL"
    return SD_FAMILY if widths & SD_CONTEXT_WIDTHS or any(SD_LAYOUT.match(key) for key in header) else "SDXL"


def lora_family(header: dict) -> str:
    for family, pattern, width in LORA_FAMILY_KEYS:
        if any(pattern.search(key) and input_width(header, key) == width for key in header):
            return family
    if any(part in key for key in header for part in SD_UNET_PARTS):
        return sd_family(header)
    return "Unknown"


ANIMA_ADAPTER = "llm_adapter.blocks.0.cross_attn.q_proj.weight"


def anima_model_blocks(keys) -> int | None:
    """The number of main blocks of an Anima model, None for other models. Anima as comfy.model_detection reads it:
    a Cosmos Predict2 block plus the LLM adapter, under one key prefix such as `model.diffusion_model.` or `net.`."""
    keys = set(keys)
    for key in keys:
        if key.endswith(ANIMA_ADAPTER):
            prefix = key[:-len(ANIMA_ADAPTER)]
            if (not prefix or prefix.endswith(".")) and prefix + "blocks.0.mlp.layer1.weight" in keys:
                block = re.compile(re.escape(prefix) + r"blocks\.(\d+)\.")
                return 1 + max(int(match[1]) for match in map(block.match, keys) if match)
    return None


def model_family(header: dict) -> str | None:
    """The family of a model in the terms of lora_family, None when its tensors do not say. SDXL is told from the older
    Stable Diffusion models, which share its layer names, by the width of its size and pooled text embedding; those have no such embedding, but attention
    in the first block. Their relatives with another embedding, such as Stable Video Diffusion, stay None."""
    if anima_model_blocks(header) is not None:
        return "Anima"
    if any(re.search(r"(^|\.)blocks\.0\.attn\.wq\.weight$", key) and input_width(header, key) == 6144 for key in header):
        return "Krea 2"
    if any(re.match(r"(model\.diffusion_model\.)?label_emb\.0\.0\.weight$", key) and input_width(header, key) == 2816 for key in header):
        return "SDXL"
    first = re.compile(r"(model\.diffusion_model\.)?input_blocks\.1\.1\.transformer_blocks\.0\.attn2\.to_k\.weight$")
    if any(first.match(key) and input_width(header, key) in SD_CONTEXT_WIDTHS for key in header) and not any("label_emb." in key for key in header):
        return SD_FAMILY
    return None


# Anima's sizes by their number of main blocks. Each bigger model was made by inserting new blocks between those of the smaller one.
ANIMA_SIZES = {28: "2B", 40: "2.9B", 52: "3.8B"}
# The place of each block of a size in the next bigger size.
ANIMA_NEXT_SIZE = {
    28: (0, 1, 3, 4, 6, 7, 9, 10, 12, 13, 15, 16, 18, 19, 20, 22, 23, 25, 26, 28, 29, 31, 32, 34, 35, 37, 38, 39),
    40: (0, 1, 2, 4, 5, 6, 8, 9, 10, 12, 13, 14, 16, 17, 18, 20, 21, 22, 24, 25, 26, 28, 29, 30, 32, 33, 34, 36, 37, 38, 40, 41, 42, 44, 45, 46, 48, 49, 50, 51),
}
# The main blocks of an Anima LoRA; those of the LLM adapter are numbered on their own and never move.
ANIMA_LORA_BLOCK = re.compile(r"((?:diffusion_model\.|lora_unet_)blocks[._])(\d+)(?=[._])")


def anima_lora_blocks(keys) -> set[int]:
    return {int(match[2]) for match in map(ANIMA_LORA_BLOCK.match, keys) if match}


def anima_lora_size(blocks: set[int]) -> int | None:
    """The smallest size, in blocks, that has every block the LoRA uses; None when even the biggest does not."""
    return next((size for size in ANIMA_SIZES if size > max(blocks)), None)


def anima_block_map(source: int, target: int) -> dict[int, int]:
    """The block numbers of one Anima size in another; to a smaller size, the blocks it does not have are missing."""
    if source > target:
        return {new: old for old, new in anima_block_map(target, source).items()}
    places = range(source)
    for size, following in ANIMA_NEXT_SIZE.items():
        if source <= size < target:
            places = [following[place] for place in places]
    return dict(enumerate(places))


def anima_lora_fit(blocks: set[int], model_blocks: int, auto_remap: bool) -> dict:
    """How a LoRA that uses `blocks` goes on an Anima model: same, remap, partial (some of its blocks have no place there) or mismatch (applied without
    remapping), with the number of its blocks that land on the model."""
    size = anima_lora_size(blocks)
    if size == model_blocks or not auto_remap or size is None or model_blocks not in ANIMA_SIZES:
        fit, applied = "same" if size == model_blocks else "mismatch", sum(block < model_blocks for block in blocks)
    else:
        applied = len(blocks & anima_block_map(size, model_blocks).keys())
        fit = "remap" if applied == len(blocks) else "partial"
    return {"fit": fit, "applied": applied, "used": len(blocks)}


def remap_anima_lora(lora: dict, source: int, target: int) -> dict:
    """The LoRA with its main blocks renumbered from one Anima size to another, without the blocks the target does not have."""
    places = anima_block_map(source, target)
    remapped = {}
    for key, value in lora.items():
        match = ANIMA_LORA_BLOCK.match(key)
        if match is None:
            remapped[key] = value
        elif int(match[2]) in places:
            remapped[f"{match[1]}{places[int(match[2])]}{key[match.end():]}"] = value
    return remapped


# The key prefixes comfy/supported_models*.py read a bundled text encoder and VAE from (SD1.5, SDXL, SAM3, newer models).
TEXT_ENCODER_PREFIXES = ("text_encoders.", "text_encoder.", "cond_stage_model.", "conditioner.embedders.", "detector.backbone.language_backbone.")
VAE_PREFIXES = ("vae.", "first_stage_model.")


def checkpoint_parts(keys) -> dict[str, bool]:
    """Whether a checkpoint holds a text encoder and a VAE beside its diffusion model."""
    return {"text_encoder": any(key.startswith(TEXT_ENCODER_PREFIXES) for key in keys), "vae": any(key.startswith(VAE_PREFIXES) for key in keys)}


ANIMA_CONNECTOR = "anima_v2_connector."
ANIMA_CONNECTOR_METADATA = {"architecture": "anima_3_8b_semantic_connector_v2_bundle", "anima_v2_bundle_format": "1"}


def anima_connector(header: dict) -> str | None:
    """The Qwen3.5 connector inside an Anima model, by its tensors: v2, quantised, unverified (without the metadata of a v2 bundle) or None."""
    dtypes = set()
    for key, value in header.items():
        prefix, found, _ = key.partition(ANIMA_CONNECTOR)
        if found and (not prefix or prefix.endswith(".")):
            dtypes.add(value.get("dtype"))
    if not dtypes:
        return None
    metadata = header.get("__metadata__", {})
    if any(metadata.get(name) != value for name, value in ANIMA_CONNECTOR_METADATA.items()):
        return "unverified"
    return "v2" if dtypes <= {"BF16", "F16", "F32"} else "quantised"


# Keys of other text encoders that comfy.sd.detect_te_model tests before Qwen3: Gemma, Qwen2.5 and Qwen3-VL.
NOT_QWEN3_KEYS = ("model.layers.0.post_feedforward_layernorm.weight", "model.layers.0.self_attn.k_proj.bias",
                  "model.visual.deepstack_merger_list.0.norm.weight", "visual.deepstack_merger_list.0.norm.weight")


def first_dimension(header: dict, key: str) -> int | None:
    shape = header.get(key, {}).get("shape")
    return shape[0] if shape else None


def component_kind(header: dict) -> str:
    """What a file is as a separate text encoder or VAE: qwen3_06b, qwen35_4b, qwen35_08b, wan21_vae (also the Qwen Image VAE) or other."""
    if "model.layers.0.self_attn.q_norm.weight" in header and not any(key in header for key in NOT_QWEN3_KEYS):
        if first_dimension(header, "model.layers.0.post_attention_layernorm.weight") == 1024:
            return "qwen3_06b"
    # Qwen3.5 as made for Anima: bare keys and a projection head. The full models have a `model.` prefix and no head.
    if "layers.0.linear_attn.A_log" in header and "norm.0.weight" in header:
        return {2560: "qwen35_4b", 1024: "qwen35_08b"}.get(first_dimension(header, "layers.0.input_layernorm.weight"), "other")
    # The last key is the Wan 2.2 layout.
    if "decoder.middle.0.residual.0.gamma" in header and first_dimension(header, "conv2.weight") == 16 and "decoder.upsamples.0.upsamples.0.residual.2.weight" not in header:
        return "wan21_vae"
    return "other"


# A word of a comfy.sd.TEModel name that is written another way than capitalised.
TE_WORDS = {"CLIP": "CLIP", "GPT": "GPT", "OSS": "OSS", "VL": "VL", "XL": "XL", "XXL": "XXL", "BYT5": "ByT5"}


def text_encoder_label(name: str | None) -> str | None:
    """The name to show for a comfy.sd.TEModel member: QWEN35_08B is Qwen3.5 0.8B. The rules also give a readable name to a member ComfyUI adds later."""
    if name is None:
        return None
    if name == "LLAMA3_8":  # the one member whose size has no B
        return "Llama 3 8B"
    words = []
    for word in name.split("_"):
        if match := re.fullmatch(r"QWEN(\d)(\d?)(VL)?", word):
            words.append(f"Qwen{match[1]}{match[2] and '.' + match[2]}{match[3] and '-VL' or ''}")
        elif match := re.fullmatch(r"0(\d+)B", word):
            words.append(f"0.{match[1]}B")
        elif word in TE_WORDS or re.fullmatch(r"[A-Z]?\d+[A-Z]?", word):  # sizes and versions: 24B, E4B, T5, 3
            words.append(TE_WORDS.get(word, word))
        else:
            words.append(re.sub(r"(?<=[a-z])(?=\d)", " ", word.capitalize()))
    return re.sub(r"^CLIP (?=[A-Z]$)", "CLIP-", " ".join(words))


def vae_label(header: dict) -> str | None:
    """The name to show for a VAE whose layout says what it is, by the keys comfy.sd.VAE tells them apart with; None for any other file.
    SD 1.5 and SDXL have the same layout, and so have Flux and SD3."""
    if component_kind(header) == "wan21_vae":
        return "Qwen Image / Wan 2.1"
    if "decoder.upsamples.0.upsamples.0.residual.2.weight" in header and first_dimension(header, "conv2.weight") == 48:
        return "Wan 2.2"
    shape = header.get("decoder.conv_in.weight", {}).get("shape", [])
    # The key of Stable Video Diffusion's decoder, which is the SD layout for the rest.
    if len(shape) != 4 or "decoder.mid.block_1.mix_factor" in header:
        return None
    if shape[1] == 32:
        return "Flux.2"
    # Another width is another VAE: the 2D export of the Qwen Image VAE has 384 and 16.
    return {(512, 16): "Flux / SD3", (512, 4): "SD / SDXL"}.get((shape[0], shape[1]))


PRECISIONS = {"F32": "fp32", "F16": "fp16", "BF16": "bf16", "F8_E4M3": "fp8", "F8_E5M2": "fp8", "I8": "int8"}


def header_precision(header: dict) -> str | None:
    """The dtype that holds most elements of a file; a scaled file has many small tensors of another one."""
    elements = {}
    for value in header.values():
        if "dtype" in value and "shape" in value:
            elements[value["dtype"]] = elements.get(value["dtype"], 0) + math.prod(value["shape"])
    if not elements:
        return None
    dtype = max(elements, key=elements.get)
    return PRECISIONS.get(dtype, dtype.lower())


# The files each model family needs, and the encoder for the connector that some Anima models have: component_kind and the name to show.
COMPONENTS = {"Anima": {"text_encoder": ("qwen3_06b", "Qwen3 0.6B"), "vae": ("wan21_vae", "Qwen Image VAE"), "connector_encoder": ("qwen35_4b", "Qwen3.5 4B")}}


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


def slashes(path: str) -> str:
    return path.replace("\\", "/")


def match_name(kind: str, name: str, files: list[str], keys: list) -> str:
    """The one file that has the same key as the name; the first key that finds any file decides. A workflow made on another system can name a folder
    that does not exist here, so the last key is the file name alone."""
    if name.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", name) or ".." in slashes(name).split("/"):
        raise ValueError(f"Choose a {kind} from ComfyUI's configured {kind} folders.")
    for key in keys:
        for fold in (str, str.lower):
            found = [f for f in files if fold(key(f)) == fold(key(name))]
            if len(found) == 1:
                return found[0]
            if found:
                raise ValueError(f"{kind} '{name}' is ambiguous, use a folder-qualified name: {', '.join(found)}")
    raise ValueError(f"{kind} '{name}' not found in ComfyUI's {kind} folders.")


def resolve_lora_name(name: str, files: list[str]) -> str:
    """Match a requested LoRA name to a ComfyUI LoRA file name: exact, then folder and base name, then base name in any folder (extension ignored)."""
    def base(path: str) -> str:
        path = slashes(path)
        return path[:-len(os.path.splitext(path)[1])] if path.lower().endswith(LORA_EXTENSIONS) else path

    return match_name("LoRA", name, files, [slashes, base, lambda f: base(f).rsplit("/", 1)[-1]])


def resolve_model_name(name: str, names: list[str]) -> str:
    """Match a saved model name to one that ComfyUI lists: exact, then with the other slashes, then the file name in any folder."""
    return name if name in names else match_name("model", name, names, [slashes, lambda f: slashes(f).rsplit("/", 1)[-1]])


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


def family_match(found: str, family: str) -> bool:
    """Whether a loader of `family` takes a file of the family `found`. SDXL has always taken the older Stable Diffusion LoRAs too, and saved workflows rely on it."""
    return found == family or (family == "SDXL" and found == SD_FAMILY)


def family_entries(entries: list[dict], family: str, file_family) -> list[dict]:
    """The entries of an incoming LORA_STACK a loader of this family applies: with a family chosen, those of that family and files of no known family."""
    return entries if family == "Any" else [entry for entry in entries if family_match(found := file_family(entry["name"]), family) or found == "Unknown"]


# The trigger_words outputs. Each entry comes with the words found for it; those of an incoming LORA_STACK go first and follow the word choices of the stack.
def loader_words(stacked: list[tuple[dict, list[str]]], own: list[tuple[dict, list[str]]]) -> str:
    """All words of the loader's own list."""
    return merge_words([stack_words(entry, words) for entry, words in stacked] + [words for _, words in own])


def chosen_words(stacked: list[tuple[dict, list[str]]], own: list[tuple[dict, list[str]]], default_active: bool) -> str:
    """The words switched on for each entry of the loader's own list. Groups without a choice start on in the stack and as `default_active` in the list."""
    parts = [filter_words(merge_words([words]), entry.get("selection") or {"groups": []}, active)
             for entries, active in ((stacked, True), (own, default_active)) for entry, words in entries]
    return ", ".join(part for part in parts if part)


def format_strength(value: float) -> str:
    return f"{value:g}"


def lora_tag(name: str, strength: float, clip_strength: float) -> str:
    stem = os.path.basename(name.replace("\\", "/"))
    if stem.lower().endswith(LORA_EXTENSIONS):
        stem = os.path.splitext(stem)[0]
    parts = [stem, format_strength(strength)] + ([format_strength(clip_strength)] if clip_strength != strength else [])
    return f"<lora:{':'.join(parts)}>"
