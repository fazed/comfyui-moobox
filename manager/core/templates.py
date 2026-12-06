"""Folder and file name templates. No ComfyUI imports."""
from __future__ import annotations

import re

from .fsops import valid_segment

TYPE_WORDS = {"loras": "lora", "checkpoints": "checkpoint", "embeddings": "embedding"}
PLACEHOLDER = re.compile(r"\{([^{}]*)\}")
UNSAFE = re.compile(r'[/\\:*?"<>|\x00-\x1f]')


def clean(value) -> str:
    return UNSAFE.sub("_", str(value)).strip().rstrip(". ")


def first_tag(tags: list[str], priority_text: str, settings: dict) -> str:
    lowered = {tag.casefold(): tag for tag in tags}
    for entry in re.split(r"[,\n\r]+", priority_text or ""):
        entry = entry.strip()
        if not entry:
            continue
        name, _, aliases = entry.partition("(")
        for candidate in [name.strip(), *[alias.strip() for alias in aliases.rstrip(") ").split("|")]]:
            if candidate and candidate.casefold() in lowered:
                return name.strip()
    if settings.get("unsorted_fallback_enabled"):
        return settings.get("unsorted_fallback_folder", "unsorted")
    return tags[0] if tags else ""


def raw_values(row, data: dict, settings: dict, library: str) -> dict[str, str]:
    """The placeholder values before clean(); the template preview shows what clean() changed."""
    civitai = data.get("civitai") if isinstance(data.get("civitai"), dict) else {}
    creator = civitai.get("creator") if isinstance(civitai.get("creator"), dict) else {}
    model = civitai.get("model") if isinstance(civitai.get("model"), dict) else {}
    word = TYPE_WORDS.get(library, "lora")
    base = row["base_model"]
    mapped = (settings.get("base_model_path_mappings") or {}).get(base, base)
    tags = [tag for tag in data.get("tags", []) if isinstance(tag, str)] if isinstance(data.get("tags"), list) else []
    return {
        "base_model": str(mapped), "author": str(creator.get("username") or ""), "first_tag": str(first_tag(tags, (settings.get("priority_tags") or {}).get(word, ""), settings)),
        "model_name": str(model.get("name") or row["model_name"]), "version_name": str(civitai.get("name") or ""),
        "hash_short": (row["sha256"] or "")[:10], "original_name": str(data.get("original_file_name") or row["stem"]),
    }


def values(row, data: dict, settings: dict, library: str) -> dict[str, str]:
    return {key: value if key == "hash_short" else clean(value) for key, value in raw_values(row, data, settings, library).items()}


def unfilled(template: str, found: dict[str, str], names: bool = False) -> list[str]:
    """The placeholders of a template that fill() cannot fill: unknown, or empty for this model."""
    allowed = set(found) if names else set(found) - {"hash_short", "original_name"}
    return [key for key in PLACEHOLDER.findall(template) if key not in allowed or not found[key]]


def fill(template: str, found: dict[str, str], names: bool = False) -> str | None:
    """The filled template, or None when a placeholder is unknown or yields nothing (unfillable)."""
    allowed = set(found) if names else set(found) - {"hash_short", "original_name"}
    failed = False

    def replace(match):
        nonlocal failed
        key = match.group(1)
        if key not in allowed or not found[key]:
            failed = True
            return ""
        return found[key]
    text = PLACEHOLDER.sub(replace, template)
    return None if failed else text


def folder_for(row, data: dict, settings: dict, library: str) -> str | None:
    """Relative folder of the download path template, "" for flat, None when unfillable or the library has no template."""
    word = TYPE_WORDS.get(library)
    if word is None:
        return None
    template = (settings.get("download_path_templates") or {}).get(word, "")
    if not template:
        return ""
    filled = fill(template, values(row, data, settings, library))
    if filled is None:
        return None
    parts = [part.strip().rstrip(". ") for part in filled.split("/")]
    return "/".join(parts) if parts and all(part and valid_segment(part) for part in parts) else None
