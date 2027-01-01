"""Generation data of an image: the containers, the A1111 text, the recipe block, the ComfyUI graph and Civitai's `meta`.

The graph reader of the pack (`image_metadata.py`, no ComfyUI imports) is reused: inside ComfyUI the pack is the package above
`manager`; the dev server runs `manager` as a top-level package and loads the file under a stand-in package. No ComfyUI imports here.
"""
from __future__ import annotations

import importlib
import json
import os
import re
import sys
import types

from PIL import Image

PACK = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SEED_LIMIT = 9007199254740991


def load_pack_metadata():
    try:
        from ... import image_metadata  # ComfyUI: <pack>.manager.core.genmeta -> <pack>.image_metadata
        return image_metadata
    except ImportError:
        name = "moobox_pack_for_manager"
        if name not in sys.modules:
            package = types.ModuleType(name)
            package.__path__ = [PACK]
            sys.modules[name] = package
        return importlib.import_module(f"{name}.image_metadata")


meta = load_pack_metadata()

# Which source counts first where several say something.
SOURCE_ORDER = ("recipe", "a1111", "civitai", "comfyui")
LORA_TYPES = ("lora", "lycoris", "locon", "dora")
CHECKPOINT_TYPES = ("checkpoint", "diffusionmodel")
SETTING_KEYS = ("steps", "sampler", "cfg scale", "seed", "size", "model", "model hash", "clip skip", "schedule type", "denoising strength", "vae", "hashes", "lora hashes",
                "civitai resources", "version", "engine")
AIR = re.compile(r"^urn:air:[^:]*:([^:]*):([^:]*):([^:@+.]*)(?:@([^:+.]*))?", re.I)


# ---------------------------------------------------------------------------- containers

def decode_user_comment(raw: bytes) -> str:
    code, body = raw[:8], raw[8:]
    if code.startswith(b"UNICODE"):
        if body[:2] == b"\xff\xfe":
            return body[2:].decode("utf-16-le", "replace")
        if body[:2] == b"\xfe\xff":
            return body[2:].decode("utf-16-be", "replace")
        big, little = body.decode("utf-16-be", "replace"), body.decode("utf-16-le", "replace")
        low = lambda text: sum(1 for char in text if ord(char) < 0x100)
        return little if low(little) > low(big) else big
    return body.decode("utf-8", "replace").strip("\x00")


def json_object(text) -> dict | None:
    try:
        value = json.loads(text)
    except (TypeError, ValueError):
        return None
    return value if isinstance(value, dict) else None


def read_image(path: str) -> dict:
    """{parameters: str | None, prompt: dict | None, workflow: dict | None, width, height} of a PNG, JPEG or WebP file."""
    found = {"parameters": None, "prompt": None, "workflow": None, "width": 0, "height": 0}
    with Image.open(path) as image:
        found["width"], found["height"] = image.size
        if image.format == "PNG":
            image.load()
            texts = getattr(image, "text", {}) or {}
            if isinstance(texts.get("parameters"), str) and texts["parameters"].strip():
                found["parameters"] = texts["parameters"]
            found["prompt"], found["workflow"] = json_object(texts.get("prompt")), json_object(texts.get("workflow"))
        else:
            exif = image.getexif()
            try:
                comment = exif.get_ifd(0x8769).get(0x9286)
            except (KeyError, ValueError, TypeError):
                comment = None
            if isinstance(comment, (bytes, bytearray)) and comment:
                text = decode_user_comment(bytes(comment))
                found["parameters"] = text if text.strip() else None
            elif isinstance(comment, str) and comment.strip():
                found["parameters"] = comment
            for tag, value in sorted(exif.items()):
                if not isinstance(value, str):
                    continue
                key, _, rest = value.partition(":")
                if key == "prompt" and found["prompt"] is None:
                    found["prompt"] = json_object(rest)
                elif key == "workflow" and found["workflow"] is None:
                    found["workflow"] = json_object(rest)
    return found


# ---------------------------------------------------------------------------- the parameters text

def split_pairs(line: str) -> list[tuple[str, str]]:
    """`Key: value, Key: value` with separators inside quotes, braces or brackets kept."""
    parts, depth, quoted, current = [], 0, False, ""
    index = 0
    while index < len(line):
        char = line[index]
        if char == '"':
            quoted = not quoted
        elif not quoted and char in "{[":
            depth += 1
        elif not quoted and char in "}]":
            depth = max(depth - 1, 0)
        if char == "," and line[index + 1:index + 2] == " " and not quoted and depth == 0:
            parts.append(current)
            current, index = "", index + 2
            continue
        current += char
        index += 1
    parts.append(current)
    pairs = []
    for part in parts:
        key, separator, value = part.partition(": ")
        if separator:
            pairs.append((key.strip(), value.strip()))
    return pairs


def split_recipe_block(text: str) -> tuple[str, dict | None]:
    marker = "Recipe metadata: "
    index = text.rfind(marker)
    if index < 0:
        return text, None
    end = text.rfind("}")
    block = text[index + len(marker):end + 1] if end > index else ""
    return text[:index].rstrip(" \n"), json_object(block)


def number(text: str):
    try:
        value = float(text)
    except ValueError:
        return None
    return int(value) if value == int(value) and "." not in text else value


def seed_value(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, float) and value == int(value):
        value = int(value)
    if isinstance(value, str):
        value = int(value) if value.strip().lstrip("-").isdigit() else None
    if isinstance(value, int):
        return value if abs(value) <= SEED_LIMIT else str(value)
    return None


def parse_parameters(text: str) -> dict:
    """{prompt, negative_prompt, settings: {lower key: value}, tags: [(name, strength)], pairs} of an A1111 text."""
    lines = text.replace("\r\n", "\n").split("\n")
    settings_at = next((index for index in range(len(lines) - 1, -1, -1) if lines[index].lstrip().startswith("Steps:")), None)
    if settings_at is None:
        for index in range(len(lines) - 1, -1, -1):
            if sum(1 for key, _ in split_pairs(lines[index]) if key.lower() in SETTING_KEYS) >= 3:
                settings_at = index
                break
    body = lines[:settings_at] if settings_at is not None else lines
    pairs = split_pairs(lines[settings_at]) if settings_at is not None else []
    prompt, negative, in_negative = [], [], False
    for line in body:
        if line.startswith("Negative prompt:"):
            in_negative, line = True, line[len("Negative prompt:"):].lstrip()
        (negative if in_negative else prompt).append(line)
    settings = {key.lower(): value for key, value in pairs}
    return {"prompt": "\n".join(prompt).strip(), "negative_prompt": "\n".join(negative).strip(), "settings": settings}


def reference(name=None, strength=None, hash=None, version_id=None, version_name=None, model_name=None) -> dict:
    return {"name": name or "", "strength": strength, "hash": (hash or "").lower(), "version_id": version_id, "version_name": version_name or "", "model_name": model_name or ""}


def stem(name: str) -> str:
    return meta.model_stem(name.strip())


def air_parts(air) -> tuple[str, int | None, int | None]:
    found = AIR.match(air) if isinstance(air, str) else None
    if not found:
        return "", None, None
    model_id = int(found.group(3)) if found.group(3).isdigit() and found.group(2).lower() == "civitai" else None
    version = int(found.group(4)) if found.group(4) and found.group(4).isdigit() and found.group(2).lower() == "civitai" else None
    return found.group(1).lower(), model_id, version


def resource_references(items) -> tuple[list[dict], dict | None]:
    loras, checkpoint = [], None
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict):
            continue
        kind, _, air_version = air_parts(item.get("air"))
        kind = str(item.get("type") or kind).lower()
        version = item.get("modelVersionId") if isinstance(item.get("modelVersionId"), int) and not isinstance(item.get("modelVersionId"), bool) else air_version
        weight = item.get("weight")
        weight = float(weight) if isinstance(weight, (int, float)) and not isinstance(weight, bool) else None
        ref = reference(item.get("name"), weight, item.get("hash"), version, item.get("modelVersionName") or item.get("versionName"), item.get("modelName"))
        if kind in LORA_TYPES:
            loras.append(ref)
        elif kind in CHECKPOINT_TYPES and checkpoint is None:
            checkpoint = ref
    return loras, checkpoint


def merge_references(groups: list[list[dict]]) -> list[dict]:
    """References of one source: those with the same name (as stems, case-insensitive) are one reference."""
    merged: list[dict] = []
    for ref in (ref for group in groups for ref in group):
        same = next((item for item in merged if ref["name"] and item["name"] and stem(item["name"]).casefold() == stem(ref["name"]).casefold()), None)
        if same is None and ref["version_id"]:
            same = next((item for item in merged if item["version_id"] == ref["version_id"]), None)
        if same is None:
            merged.append(dict(ref))
            continue
        for key, value in ref.items():
            if value not in (None, "", 0) and same.get(key) in (None, "", 0):
                same[key] = value
    return merged


def a1111_source(text: str) -> dict:
    """What the parameters text says: gen_params keys, LoRA references and the checkpoint reference."""
    text, _ = split_recipe_block(text)
    parsed = parse_parameters(text)
    settings = parsed["settings"]
    gen: dict = {}
    if parsed["prompt"]:
        gen["prompt"] = meta.strip_lora_tags(parsed["prompt"])
    if parsed["negative_prompt"]:
        gen["negative_prompt"] = parsed["negative_prompt"]
    for key, name, integer in (("steps", "steps", True), ("cfg scale", "cfg_scale", False), ("clip skip", "clip_skip", True), ("denoising strength", "denoising_strength", False)):
        value = number(settings.get(key, ""))
        if value is not None:
            gen[name] = int(value) if integer else value
    if "seed" in settings and seed_value(settings["seed"]) is not None:
        gen["seed"] = seed_value(settings["seed"])
    for key, name in (("sampler", "sampler"), ("schedule type", "scheduler"), ("size", "size"), ("model", "model"), ("vae", "vae")):
        if settings.get(key, "").strip():
            gen[name] = settings[key].strip()
    tagged = [reference(name, strength) for name, strength in meta.parse_lora_tags(parsed["prompt"])]
    hashed = []
    for pair in re.findall(r"([^:,]+):\s*([0-9A-Fa-f]{10,64})", settings.get("lora hashes", "").strip('"')):
        hashed.append(reference(pair[0].strip(), None, pair[1]))
    hashes = json_object(settings.get("hashes")) or {}
    from_hashes = [reference(key.split(":", 1)[1], None, value) for key, value in hashes.items() if key.lower().startswith("lora:") and isinstance(value, str)]
    try:
        resources = json.loads(settings.get("civitai resources", "null"))
    except ValueError:
        resources = None
    from_resources, resource_checkpoint = resource_references(resources)
    loras = merge_references([tagged, hashed, from_hashes, from_resources])
    checkpoint = None
    model_hash = settings.get("model hash") or (hashes.get("model") if isinstance(hashes.get("model"), str) else "")
    if model_hash or gen.get("model") or resource_checkpoint:
        checkpoint = merge_references([[reference(gen.get("model"), None, model_hash)], [resource_checkpoint] if resource_checkpoint else []])[0]
    return {"gen": gen, "loras": loras, "checkpoint": checkpoint}


def recipe_source(block: dict) -> dict:
    loras = []
    for entry in block.get("loras") if isinstance(block.get("loras"), list) else []:
        if isinstance(entry, dict):
            strength = entry.get("strength")
            loras.append(reference(entry.get("file_name"), float(strength) if isinstance(strength, (int, float)) and not isinstance(strength, bool) else None, entry.get("hash"),
                                   entry.get("modelVersionId") if isinstance(entry.get("modelVersionId"), int) and entry.get("modelVersionId") else None, entry.get("modelVersionName"), entry.get("modelName")))
    checkpoint = block.get("checkpoint") if isinstance(block.get("checkpoint"), dict) else None
    ref = reference(checkpoint.get("file_name") or checkpoint.get("name"), None, checkpoint.get("hash"), checkpoint.get("modelVersionId") or None, checkpoint.get("modelVersionName"),
                    checkpoint.get("modelName")) if checkpoint else None
    gen = dict(block.get("gen_params")) if isinstance(block.get("gen_params"), dict) else {}
    return {"gen": gen, "loras": loras, "checkpoint": ref, "base_model": block.get("base_model") if isinstance(block.get("base_model"), str) else ""}


# ---------------------------------------------------------------------------- the ComfyUI graph and Civitai's meta

def graph_source(graph: dict) -> dict:
    links = {str(value[0]) for node in graph.values() if isinstance(node, dict) for value in (node.get("inputs") or {}).values() if isinstance(value, list) and len(value) == 2}
    outputs = [node_id for node_id, node in graph.items() if isinstance(node, dict) and isinstance((node.get("inputs") or {}).get("images"), list) and str(node_id) not in links]
    best, best_id = {}, None
    for node_id in sorted(outputs, key=lambda item: (0, int(item)) if str(item).isdigit() else (1, str(item))):
        try:
            result = meta.extract_generation(graph, str(node_id), {})
        except (KeyError, TypeError, ValueError, RecursionError):
            result = {}
        if len(result) > len(best):
            best, best_id = result, node_id
    gen = {}
    for key, name in (("prompt", "prompt"), ("negative_prompt", "negative_prompt"), ("steps", "steps"), ("seed", "seed"), ("clip_skip", "clip_skip"), ("cfg", "cfg_scale"), ("denoise", "denoising_strength"),
                      ("sampler", "sampler"), ("scheduler", "scheduler")):
        if best.get(key) is not None:
            gen[name] = seed_value(best[key]) if key == "seed" else best[key]
    checkpoint = reference(best["checkpoint"][0]) if best.get("checkpoint") else None
    loras = [reference(name, float(strength) if isinstance(strength, (int, float)) else None) for name, strength in best.get("loras", [])]
    del best_id
    return {"gen": gen, "loras": loras, "checkpoint": checkpoint}


def civitai_source(data: dict) -> dict:
    gen = {}
    for key, name in (("prompt", "prompt"), ("negativePrompt", "negative_prompt"), ("sampler", "sampler"), ("Size", "size"), ("Model", "model")):
        if isinstance(data.get(key), str) and data[key].strip():
            gen[name] = data[key].strip()
    for key, name, integer in (("steps", "steps", True), ("cfgScale", "cfg_scale", False), ("clipSkip", "clip_skip", True)):
        if isinstance(data.get(key), (int, float)) and not isinstance(data.get(key), bool):
            gen[name] = int(data[key]) if integer else data[key]
    if seed_value(data.get("seed")) is not None:
        gen["seed"] = seed_value(data["seed"])
    resources = data.get("resources") if isinstance(data.get("resources"), list) else []
    loras, checkpoint = resource_references(resources)
    more_loras, more_checkpoint = resource_references(data.get("civitaiResources"))
    hashes = data.get("hashes") if isinstance(data.get("hashes"), dict) else {}
    loras = merge_references([loras, more_loras, [reference(key.split(":", 1)[1], None, value) for key, value in hashes.items() if key.lower().startswith("lora:") and isinstance(value, str)]])
    model_hash = data.get("Model hash") or hashes.get("model")
    checkpoint = merge_references([[reference(data.get("Model"), None, model_hash)] if data.get("Model") or model_hash else [], [checkpoint] if checkpoint else [], [more_checkpoint] if more_checkpoint else []])
    return {"gen": gen, "loras": loras, "checkpoint": checkpoint[0] if checkpoint else None}


def collect(found: dict, civitai: dict | None = None) -> dict:
    """{sources: {name: source}, raw: {...}, workflow} from what read_image found (and Civitai's meta); sources hold gen, loras, checkpoint."""
    sources, raw = {}, {}
    text = found.get("parameters")
    if text:
        _, block = split_recipe_block(text)
        if block:
            sources["recipe"] = recipe_source(block)
        sources["a1111"] = a1111_source(text)
        raw["parameters"] = text
    if civitai:
        sources["civitai"] = civitai_source(civitai)
        raw["civitai"] = civitai
    if found.get("prompt"):
        sources["comfyui"] = graph_source(found["prompt"])
        raw["prompt"] = found["prompt"]
    return {"sources": sources, "raw": raw, "workflow": found.get("workflow")}
