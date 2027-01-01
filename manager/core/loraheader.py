"""What the header of a LoRA file says about its text encoder part. Used by the nodes and the manager. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import os
import re

from .editing import read_header
from .sidecar import DetailError

# The names ComfyUI gives the layers of a text encoder (comfy.lora.model_lora_keys_clip).
TEXT_ENCODER_KEY = re.compile(r"text_encoders\.|text_encoder(_2)?\.|lora_te\d?_|lora_prior_te_")
# The names with a prefix that ComfyUI only gives the layers of a diffusion model (comfy.lora.model_lora_keys_unet, after comfy.lora_convert).
# It also takes names without a prefix; those do not say by themselves what they belong to.
DIFFUSION_KEY = re.compile(r"lora_unet_|lora_prior_unet_|lora_transformer_|lycoris_|diffusion_model\.|unet\.|transformer\.|base_model\.model\.")
# A trainer's name for a text encoder behind one of those prefixes.
TEXT_NAME = re.compile(r"text_model|text_encoder|^lycoris_te\d?_")


def text_encoder_part(keys) -> bool | None:
    """Whether the tensors of a LoRA hold a part for the text encoder, which its CLIP strength works on. False only when every tensor is known to belong
    to the diffusion model; None when the names do not tell."""
    keys = [key for key in keys if key != "__metadata__"]
    if any(TEXT_ENCODER_KEY.match(key) for key in keys):
        return True
    return False if keys and all(DIFFUSION_KEY.match(key) and not TEXT_NAME.search(key) for key in keys) else None


# Answers by path, valid while size and mtime are unchanged; memory only.
_parts: dict[str, tuple[tuple[int, int], bool | None]] = {}


def file_text_encoder(path: str) -> bool | None:
    """text_encoder_part of a file; None when it cannot be read or is no safetensors file."""
    if not path.lower().endswith(".safetensors"):
        return None
    try:
        stat = os.stat(path)
        key = (stat.st_size, stat.st_mtime_ns)
        cached = _parts.get(path)
        if cached is None or cached[0] != key:
            cached = _parts[path] = (key, text_encoder_part(read_header(path)))
    except (OSError, DetailError):
        return None
    return cached[1]
