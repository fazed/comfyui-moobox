"""What kind of model a file is, read from its own header, and whether that fits the folder it is in. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import os
import re
import struct

from .editing import read_header
from .library import GGUF, Root, enabled_libraries
from .sidecar import DetailError

KINDS = {"lora": "LoRA", "checkpoint": "checkpoint", "diffusion_model": "diffusion model", "text_encoder": "text encoder", "vae": "VAE"}
LIBRARY_OF_KIND = {"lora": "loras", "checkpoint": "checkpoints", "diffusion_model": "checkpoints", "text_encoder": "other", "vae": "other"}
DEFAULT_ROOT_OF_KIND = {"lora": "default_lora_root", "checkpoint": "default_checkpoint_root", "diffusion_model": "default_unet_root"}
# The folders whose content is judged. Upscalers, CLIP Vision and ControlNet files have layouts that overlap too much with the others.
JUDGED = ("text_encoder", "vae")
# The Civitai file types that name one kind. "Model" and "Pruned Model" say nothing: uploaders also use them for text encoders.
KIND_OF_FILE_TYPE = {"text encoder": "text_encoder", "vae": "vae", "unet": "diffusion_model", "diffusion model": "diffusion_model"}

LORA_KEY = re.compile(r"\.(lora_[AB]|lora_down|lora_up|lora\.(down|up)|alpha|dora_scale|diff|diff_b|(hada|lokr|oft|boft|glora)_?\w*)(\.|$)")
LORA_PART = re.compile(r"lora|hada_|lokr_|\.diff(_b)?$|oft_|glora")
CONTROL_KEY = re.compile(r"(^|\.)(control_model|controlnet\w*|control_\w+|input_hint_block|ip_adapter|image_proj)\.|lora_controlnet")
DIFFUSION_PREFIX = re.compile(r"(model\.)?diffusion_model\.")
# Every diffusion model embeds the timestep; text encoders and VAEs (apart from the decoder of one video VAE, tested first) do not.
TIME_KEY = re.compile(r"(^|[._])(time_embed|time_embedding|time_embedder|time_in|time_projection|time_text_embed|t_embedder|timestep_embedder)\.")
# The attention layer name only Krea 2 uses.
MODEL_KEY = re.compile(r"^(model\.diffusion_model\.|diffusion_model\.)?blocks\.\d+\.attn\.wq\.weight$")
BUNDLED_KEY = re.compile(r"(text_encoders?|cond_stage_model|conditioner\.embedders|vae|first_stage_model)\.")
ENCODER_KEY = re.compile(r"((transformer|model|language_model)\.)*(layers\.\d+\.(self_attn|linear_attn|input_layernorm|post_attention_layernorm)\.|text_model\.encoder\.layers\.\d+\.)"
                         r"|(transformer\.|text_encoder\.)?encoder\.block\.\d+\.layer\.\d+\.")
VISION_KEY = re.compile(r"(vision_model|visual\.transformer)\.")
VAE_DECODER = re.compile(r"(vae\.|first_stage_model\.)?decoder\.(conv_in|conv1|mid|middle|up|up_blocks|upsamples)\.")
VAE_KEY = re.compile(r"(vae\.|first_stage_model\.)?(encoder|decoder|conv1|conv2|quant_conv|post_quant_conv|quantize|per_channel_statistics|bn|loss|model_ema)(\.|$)|scaled_fp8$")

# `general.architecture` of a GGUF file, as the converters for ComfyUI write it.
GGUF_KINDS = {**dict.fromkeys(("flux", "sd1", "sdxl", "sd3", "aura", "hidream", "cosmos", "ltxv", "hyvid", "wan", "lumina2", "qwen_image"), "diffusion_model"),
              **dict.fromkeys(("t5", "t5encoder", "llama", "qwen2vl", "qwen3", "qwen3vl", "gemma2", "gemma3"), "text_encoder")}
GGUF_HEAD = 4096


def kind_of_keys(keys) -> str | None:
    """The kind of a safetensors file by its tensor names, None when they do not say it clearly."""
    keys = [key for key in keys if key != "__metadata__"]
    if not keys or any(CONTROL_KEY.search(key) for key in keys):
        return None
    parts = sum(1 for key in keys if LORA_KEY.search(key))
    if any(LORA_PART.search(key) for key in keys):
        return "lora" if parts * 2 >= len(keys) else None
    if any(VAE_DECODER.match(key) for key in keys) and all(VAE_KEY.match(key) for key in keys):
        return "vae"
    if any(DIFFUSION_PREFIX.match(key) or TIME_KEY.search(key) or MODEL_KEY.match(key) for key in keys):
        return "checkpoint" if any(BUNDLED_KEY.match(key) for key in keys) else "diffusion_model"
    if any(ENCODER_KEY.match(key) for key in keys):
        # A whole CLIP model is used both as a text encoder and as CLIP Vision.
        return None if any(VISION_KEY.match(key) for key in keys) else "text_encoder"
    return None


def gguf_kind(path: str) -> str | None:
    """The kind of a GGUF file by its architecture, which the format stores among the first values."""
    with open(path, "rb") as file:
        head = file.read(GGUF_HEAD)
    name = b"general.architecture"
    marker = struct.pack("<Q", len(name)) + name + struct.pack("<I", 8)
    at = head.find(marker)
    if head[:4] != b"GGUF" or at < 0 or len(head) < at + len(marker) + 8:
        return None
    start = at + len(marker) + 8
    (length,) = struct.unpack("<Q", head[start - 8:start])
    return GGUF_KINDS.get(head[start:start + length].decode("utf-8", "replace")) if length <= 64 else None


# Answers by path, valid while size and mtime are unchanged; memory only.
_kinds: dict[str, tuple[tuple[int, int], str | None]] = {}


def file_kind(path: str) -> str | None:
    """The kind of a model file by its content; None when it cannot be read, is of another format or does not say."""
    lower = path.lower()
    if not lower.endswith((".safetensors", ".sft", GGUF)):
        return None
    try:
        stat = os.stat(path)
        key = (stat.st_size, stat.st_mtime_ns)
        cached = _kinds.get(path)
        if cached is None or cached[0] != key:
            cached = _kinds[path] = (key, gguf_kind(path) if lower.endswith(GGUF) else kind_of_keys(read_header(path)))
    except (OSError, DetailError):
        return None
    return cached[1]


def civitai_kind(data: dict | None, sha: str) -> str | None:
    """The kind Civitai gives this very file (found by its SHA-256) in the stored version record, for a file whose content does not say."""
    civitai = (data or {}).get("civitai")
    for file in (civitai.get("files") if isinstance(civitai, dict) else None) or []:
        hashes = file.get("hashes") if isinstance(file, dict) else None
        digest = hashes.get("SHA256") if isinstance(hashes, dict) else None
        if sha and isinstance(digest, str) and digest.lower() == sha.lower():
            return KIND_OF_FILE_TYPE.get(str(file.get("type") or "").lower())
    return None


def judged(library: str, sub_type: str) -> bool:
    return library in ("loras", "checkpoints") or (library == "other" and sub_type in JUDGED)


def fits(kind: str, library: str, sub_type: str) -> bool:
    """Whether a folder is right for a kind. A diffusion model may be in a checkpoints folder and the other way round: Load Combined reads both and
    saved workflows name the folder."""
    return LIBRARY_OF_KIND[kind] == library and (library != "other" or sub_type == kind)


def inside_root(path: str, root: str) -> bool:
    return os.path.normcase(path).replace("\\", "/").startswith(os.path.normcase(root).replace("\\", "/").rstrip("/") + "/")


def misplaced(kind: str | None, path: str, library: str, sub_type: str, roots: dict[str, list[Root]]) -> bool:
    """True when the folder is wrong for the kind and no right folder holds the file either (one folder may serve two libraries)."""
    return kind is not None and judged(library, sub_type) and not any(
        fits(kind, name, root.sub_type) and inside_root(path, root.path) for name, group in roots.items() for root in group)


def home_root(kind: str, name: str, roots: dict[str, list[Root]], settings: dict) -> Root | None:
    """The folder a file of this kind belongs in: the default one of the settings, else the first; None without a folder that
    exists and takes it, or when its library is switched off (the model would vanish from the pages)."""
    if LIBRARY_OF_KIND[kind] not in enabled_libraries(settings):
        return None
    group = [root for root in roots[LIBRARY_OF_KIND[kind]] if root.sub_type == kind and root.holds(name) and os.path.isdir(root.path)]
    preferred = (settings.get("default_other_roots") or {}).get(kind) if kind in JUDGED else settings.get(DEFAULT_ROOT_OF_KIND[kind])
    wanted = os.path.normcase(os.path.abspath(preferred)) if preferred else None
    return next((root for root in group if os.path.normcase(os.path.abspath(root.path)) == wanted), group[0] if group else None)
