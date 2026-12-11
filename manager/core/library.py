"""Library roots, file discovery and model records. No ComfyUI imports."""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

from .listing import SFW_LIMIT
from .natural import letter_bucket, natural_key
from .sidecar import PREVIEW_SUFFIXES, SIDECAR_SUFFIX, Layout, mirror_of

LIBRARIES = ("loras", "checkpoints", "embeddings", "other", "workflows", "wildcards")
DISPLAY_WORDS = {"loras": "LoRAs", "checkpoints": "checkpoints", "embeddings": "embeddings", "other": "other models", "workflows": "workflows", "wildcards": "wildcards"}
MODEL_EXTENSIONS = (".safetensors", ".sft", ".ckpt", ".pt", ".pt2", ".pth", ".bin", ".pkl")
GGUF = ".gguf"
LORA_TYPES = ("lora", "locon", "dora")
HEX64 = re.compile(r"^[0-9a-f]{64}$")

# (library, sub_type, ComfyUI folder name, key of the extra roots in the settings, gguf allowed)
SOURCES = (
    ("loras", "lora", "loras", "loras", False),
    ("checkpoints", "checkpoint", "checkpoints", "checkpoints", False),
    ("checkpoints", "diffusion_model", "diffusion_models", "unet", True),
    ("embeddings", "embedding", "embeddings", "embeddings", False),
    ("other", "vae", "vae", "vae", False),
    ("other", "upscaler", "upscale_models", "upscaler", False),
    ("other", "text_encoder", "text_encoders", "text_encoder", True),
    ("other", "clip_vision", "clip_vision", "clip_vision", False),
    ("other", "controlnet", "controlnet", "controlnet", False),
)
# Libraries of plain files: library -> (sub_type, switch, folder setting).
FILE_LIBRARIES = {"workflows": ("workflow", "enable_workflows", "workflow_path"), "wildcards": ("wildcard", "enable_wildcards", "wildcard_path")}
FILE_TYPES = {"workflow": (".json",), "wildcard": (".txt", ".yaml", ".yml", ".json", ".zip")}


@dataclass(frozen=True)
class Root:
    path: str
    sub_type: str
    gguf: bool

    def holds(self, name: str) -> bool:
        """True for a file name this root lists as an item; a sidecar is never one."""
        lower = name.lower()
        if self.sub_type in FILE_TYPES:
            return lower.endswith(FILE_TYPES[self.sub_type]) and not lower.endswith(SIDECAR_SUFFIX)
        return is_model(name, self.gguf)


def normalise_path(path: str) -> str:
    path = os.path.abspath(path).replace("\\", "/")
    return path if len(path) <= 3 and path.endswith("/") else path.rstrip("/")


def path_key(path: str) -> str:
    return os.path.normcase(path).replace("\\", "/")


def enabled_libraries(settings: dict) -> list[str]:
    switches = {"other": "enable_other_models", **{name: entry[1] for name, entry in FILE_LIBRARIES.items()}}
    return [name for name in LIBRARIES if name not in switches or settings.get(switches[name])]


def compute_roots(folders: Callable[[str], list[str]], settings: dict) -> dict[str, list[Root]]:
    """Roots per library: ComfyUI's folders first, then the extra roots of the settings, without duplicates."""
    extra = settings.get("extra_folder_paths") or {}
    sub_types = settings.get("enabled_other_sub_types") or []
    roots: dict[str, list[Root]] = {name: [] for name in LIBRARIES}
    seen: dict[str, set[str]] = {name: set() for name in LIBRARIES}
    for library, sub_type, folder, extra_key, gguf in SOURCES:
        if library == "other" and sub_type not in sub_types:
            continue
        paths = list(folders(folder)) + list(extra.get(extra_key, []))
        for path in paths:
            normal = normalise_path(path)
            if path_key(normal) in seen[library]:
                continue
            seen[library].add(path_key(normal))
            roots[library].append(Root(normal, sub_type, gguf))
    # A path that is both a checkpoint and a diffusion model root counts as a checkpoint root.
    checkpoint_keys = {path_key(root.path) for root in roots["checkpoints"] if root.sub_type == "checkpoint"}
    roots["checkpoints"] = [root for root in roots["checkpoints"] if root.sub_type == "checkpoint" or path_key(root.path) not in checkpoint_keys]
    # The two file libraries have one root each: their folder setting when it is switched on and absolute.
    for library, (sub_type, switch, key) in FILE_LIBRARIES.items():
        path = (settings.get(key) or "").strip()
        if settings.get(switch) and os.path.isabs(path):
            roots[library].append(Root(normalise_path(path), sub_type, False))
    return roots


@dataclass
class FileInfo:
    path: str
    folder: str
    stem: str
    ext: str
    size: int
    mtime_ns: int
    sidecar: str | None
    sidecar_size: int
    sidecar_mtime_ns: int
    preview: str | None
    preview_mtime_ns: int


@dataclass
class DirListing:
    folder: str
    files: list[FileInfo]
    ok: bool = True


def is_model(name: str, gguf: bool) -> bool:
    lower = name.lower()
    return lower.endswith(MODEL_EXTENSIONS) or (gguf and lower.endswith(GGUF))


def walk(root: str, start_folder: str, holds: Callable[[str], bool], visited: set[str], layout: Layout, cancelled: Callable[[], bool] = lambda: False) -> Iterator[DirListing]:
    """Walk below root/start_folder, one DirListing per directory. Links are followed; real paths already in `visited` are skipped.
    In centralized mode each directory's mirror is listed once for the sidecars and previews of its files."""
    base = normalise_path(root)
    start = os.path.join(root, *start_folder.split("/")) if start_folder else root
    stack = [(start, start_folder)]
    while stack:
        if cancelled():
            return
        directory, folder = stack.pop()
        real = path_key(os.path.realpath(directory))
        if real in visited:
            continue
        visited.add(real)
        try:
            with os.scandir(directory) as scan:
                entries = list(scan)
        except OSError:
            yield DirListing(folder, [], ok=False)
            continue
        names = {entry.name.casefold(): entry for entry in entries}
        mirror: dict | None | bool = False
        files = []
        for entry in entries:
            name = entry.name
            if name.startswith("."):
                continue
            try:
                if entry.is_dir():
                    stack.append((entry.path, f"{folder}/{name}" if folder else name))
                    continue
                if not entry.is_file() or not holds(name):
                    continue
                stat = entry.stat()
            except OSError:
                continue
            if stat.st_size == 0:
                continue
            stem, ext = os.path.splitext(name)
            path = f"{base}/{folder}/{name}" if folder else f"{base}/{name}"
            if mirror is False:
                mirror = mirror_names(os.path.dirname(path), layout)
            files.append(make_info(path, folder, stem, ext, stat, names, mirror))
        yield DirListing(folder, files)


def mirror_names(directory: str, layout: Layout) -> dict | None:
    """The case-folded names of a model directory's mirror (an empty map when it does not exist); None when there is no mirror."""
    mirror = mirror_of(directory, layout)
    if mirror is None:
        return None
    try:
        with os.scandir(mirror) as scan:
            return {entry.name.casefold(): entry for entry in scan}
    except OSError:
        return {}


def make_info(path: str, folder: str, stem: str, ext: str, stat, names: dict, mirror: dict | None) -> FileInfo:
    """The FileInfo of a model file; `names` maps the case-folded names of its directory to DirEntry objects, `mirror` those of its mirror
    directory. A sidecar or preview is taken from the mirror first, then from next to the model."""
    places = (names,) if mirror is None else (mirror, names)
    key = f"{stem}{SIDECAR_SUFFIX}".casefold()
    sidecar = next((place[key] for place in places if key in place), None)
    keys = [f"{stem}{suffix}".casefold() for suffix in PREVIEW_SUFFIXES]
    preview = next((place[key] for place in places for key in keys if key in place), None)
    sidecar_stat = _stat(sidecar)
    preview_stat = _stat(preview)
    return FileInfo(
        path=path, folder=folder, stem=stem, ext=ext.lower(), size=stat.st_size, mtime_ns=stat.st_mtime_ns,
        sidecar=sidecar.path if sidecar_stat else None, sidecar_size=sidecar_stat.st_size if sidecar_stat else -1,
        sidecar_mtime_ns=sidecar_stat.st_mtime_ns if sidecar_stat else -1,
        preview=normalise_path(preview.path) if preview_stat else None, preview_mtime_ns=preview_stat.st_mtime_ns if preview_stat else -1)


def info_for(path: str, root: str, folder: str, layout: Layout) -> FileInfo | None:
    """The FileInfo of one model file as a scan would build it, or None when the file is gone or empty."""
    directory, name = os.path.split(path)
    stem, ext = os.path.splitext(name)
    try:
        stat = os.stat(path)
        with os.scandir(directory) as scan:
            names = {entry.name.casefold(): entry for entry in scan}
    except OSError:
        return None
    return make_info(path, folder, stem, ext, stat, names, mirror_names(directory, layout)) if stat.st_size else None


def _stat(entry):
    if entry is None:
        return None
    try:
        return entry.stat()
    except OSError:
        return None


def directories_below(root: str, visited: set[str]) -> Iterator[str]:
    """Relative folders that exist below root now (hidden ones skipped), for the trees with include_empty."""
    stack = [(root, "")]
    while stack:
        directory, folder = stack.pop()
        real = path_key(os.path.realpath(directory))
        if real in visited:
            continue
        visited.add(real)
        try:
            with os.scandir(directory) as scan:
                for entry in scan:
                    if not entry.name.startswith(".") and entry.is_dir():
                        child = f"{folder}/{entry.name}" if folder else entry.name
                        yield child
                        stack.append((entry.path, child))
        except OSError:
            continue


def read_sidecar(path: str | None) -> dict | None:
    if not path:
        return None
    try:
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def _text(data: dict, key: str, default: str = "") -> str:
    value = data.get(key)
    return value if isinstance(value, str) else default


def _flag(data: dict, key: str) -> bool:
    return data.get(key) is True


def _int(value: Any, default: int = 0) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _words(value: Any) -> list[str]:
    return [item for item in value if isinstance(item, str)] if isinstance(value, list) else []


def _civitai_summary(civitai: dict) -> dict:
    summary = {key: civitai[key] for key in ("id", "modelId", "name") if key in civitai and isinstance(civitai[key], (int, str)) and not isinstance(civitai[key], bool)}
    creator = civitai.get("creator")
    if isinstance(creator, dict):
        summary["creator"] = {key: creator[key] for key in ("username", "image") if isinstance(creator.get(key), str)}
    if isinstance(civitai.get("trainedWords"), list):
        summary["trainedWords"] = _words(civitai["trainedWords"])
    return summary


def nsfw_level(data: dict) -> int:
    """The level the NSFW filter compares: the highest of the preview level, the highest flag of the Civitai version level
    (a bit mask capped at 32, blocked) and SFW_LIMIT for a model Civitai marks NSFW. A model without any of them is 0."""
    civ = data.get("civitai") if isinstance(data.get("civitai"), dict) else {}
    civ_model = civ.get("model") if isinstance(civ.get("model"), dict) else {}
    version = _int(civ.get("nsfwLevel"))
    return max(_int(data.get("preview_nsfw_level")), min(1 << (version.bit_length() - 1), 32) if version > 0 else 0,
               SFW_LIMIT if civ_model.get("nsfw") is True else 0)


def build_row(info: FileInfo, library: str, root: str, sub_type: str, sidecar: dict | None, hashed: str = "") -> dict:
    """The database row of a model: queryable columns plus `item`, the stored part of the list item."""
    data = sidecar or {}
    civitai = data.get("civitai") if isinstance(data.get("civitai"), dict) else None
    civ = civitai or {}
    civ_model = civ.get("model") if isinstance(civ.get("model"), dict) else {}
    model_name = _text(data, "model_name") or info.stem
    base_model = _text(data, "base_model")
    tags = _words(data.get("tags"))
    tag_set = list(dict.fromkeys(tag.strip().casefold() for tag in tags if tag.strip()))
    sidecar_hash = _text(data, "sha256")
    if HEX64.match(sidecar_hash) and (not isinstance(data.get("size"), int) or data.get("size") == info.size):
        sha, status = sidecar_hash, _text(data, "hash_status") or "completed"
    elif hashed:
        sha, status = hashed, "completed"
    else:
        sha, status = "", "pending"
    if library == "loras":
        kind = str(civ_model.get("type", "")).lower()
        sub = kind if kind in LORA_TYPES else "lora"
    else:
        sub = sub_type
    trained = _words(civ.get("trainedWords"))
    creator = civ.get("creator") if isinstance(civ.get("creator"), dict) else {}
    commercial = civ_model.get("allowCommercialUse")
    allowed = commercial if isinstance(commercial, list) else [commercial] if isinstance(commercial, str) else None
    from_civitai = data["from_civitai"] if isinstance(data.get("from_civitai"), bool) else civ.get("id") is not None
    item = {
        "file_name": info.stem, "folder": info.folder, "model_name": model_name, "base_model": base_model,
        "preview_nsfw_level": _int(data.get("preview_nsfw_level")), "sha256": sha, "file_size": info.size,
        "modified": info.mtime_ns / 1e9, "tags": tags, "auto_tags": [], "from_civitai": from_civitai,
        "notes": _text(data, "notes"), "usage_tips": _text(data, "usage_tips", "{}"), "favorite": _flag(data, "favorite"),
        "exclude": _flag(data, "exclude"), "skip_metadata_refresh": _flag(data, "skip_metadata_refresh"),
        "quantization": data["quantization"] if isinstance(data.get("quantization"), str) else None, "sub_type": sub,
        "civitai": _civitai_summary(civitai) if civitai is not None else None,
    }
    for key in ("quantization_source", "source_url", "source_platform", "hf_url"):
        if isinstance(data.get(key), str):
            item[key] = data[key]
    source = data.get("metadata_source")
    has_source = civ.get("id") is not None or any(isinstance(data.get(key), str) and data[key] for key in ("source_url", "hf_url")) or (isinstance(source, str) and bool(source))
    published = civ.get("publishedAt")
    return {
        "library": library, "file_path": info.path, "root": root, "folder": info.folder, "stem": info.stem, "ext": info.ext,
        "size": info.size, "mtime_ns": info.mtime_ns, "sub_type": sub, "sub_lower": sub.lower(),
        "model_name": model_name, "base_model": base_model, "base_lower": base_model.strip().casefold(),
        "key_model": natural_key(model_name), "key_file": natural_key(info.stem),
        "key_folder": natural_key(info.folder), "key_base": natural_key(base_model.strip()),
        "letter_model": letter_bucket(model_name), "letter_file": letter_bucket(info.stem),
        "sha256": sha, "hash_status": status, "preview_path": info.preview or "", "preview_mtime_ns": info.preview_mtime_ns,
        "nsfw": nsfw_level(data), "favorite": int(item["favorite"]), "exclude": int(item["exclude"]),
        "skip_refresh": int(item["skip_metadata_refresh"]),
        "civ_id": civ.get("id") if isinstance(civ.get("id"), int) else None,
        "civ_model_id": civ.get("modelId") if isinstance(civ.get("modelId"), int) else None,
        "published": published if isinstance(published, str) else None,
        "creator": _text(creator, "username"),
        "allow_no_credit": int(civ_model["allowNoCredit"]) if isinstance(civ_model.get("allowNoCredit"), bool) else None,
        "sells": 1 if allowed is None else int("Image" in allowed),
        "meta_source": source if isinstance(source, str) else "", "has_source": int(has_source),
        "has_trigger": int(any(word.strip() for word in trained)),
        "sc_size": info.sidecar_size, "sc_mtime_ns": info.sidecar_mtime_ns, "path_lower": info.path.casefold(),
        "rel_lower": (info.path[len(root) + 1:]).casefold(), "key_rel": natural_key(info.path[len(root) + 1:]),
        "s_file": info.stem.casefold(), "s_model": model_name.casefold(), "s_tags": "\x1f".join(tag_set),
        "s_creator": _text(creator, "username").casefold(), "s_trigger": "\x1f".join(word.casefold() for word in trained),
        "item": json.dumps(item, ensure_ascii=False), "tag_list": tag_set,
        "last_checked": data["last_checked_at"] if isinstance(data.get("last_checked_at"), (int, float)) and not isinstance(data.get("last_checked_at"), bool) else None,
        "from_civ": int(from_civitai), "civ_deleted": int(data.get("civitai_deleted") is True), "autov3": _text(data, "autov3").lower(),
    }
