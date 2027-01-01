"""The LoRA entries, names, tags and revisions that preset stacks and characters share: the checks of what is sent, the match with the library, adding and
the LoRA syntax. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import json
import math
import os
import re

from .detail import trigger_words_of
from .library import normalise_path
from .loraheader import file_text_encoder
from .recipes import Matcher, preview_link
from .sidecar import DetailError

MAX_ENTRIES = 64
MAX_NAME = 100
MAX_ADD = 1000
MAX_GROUPS = 500
MAX_WORD = 1000
MAX_TAGS = 20
MAX_TAG = 40
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def invalid(message: str, code: str = "invalid_parameter", status: int = 400) -> DetailError:
    return DetailError(code, message, status)


def name_of(value) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(name) <= MAX_NAME:
        raise invalid(f"name must be 1 to {MAX_NAME} characters.")
    return name


def tags_of(value, owner: str = "stack") -> list[str]:
    """The tags of a stack or character, trimmed; a tag that repeats an earlier one (whatever the case) is dropped."""
    if not isinstance(value, list) or not all(isinstance(tag, str) for tag in value):
        raise invalid("tags must be a list of texts.")
    tags, seen = [], set()
    for tag in value:
        tag = " ".join(tag.split())
        if tag and tag.casefold() not in seen:
            seen.add(tag.casefold())
            tags.append(tag)
    if len(tags) > MAX_TAGS or any(len(tag) > MAX_TAG for tag in tags):
        raise invalid(f"A {owner} takes at most {MAX_TAGS} tags of at most {MAX_TAG} characters.", "too_many_tags" if len(tags) > MAX_TAGS else "invalid_parameter")
    return tags


def pinned_of(value) -> bool:
    if not isinstance(value, bool):
        raise invalid("pinned must be true or false.")
    return value


def moment(value, key: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise invalid(f"{key} must be a finite number.")
    return float(value)


def strength(entry: dict, key: str) -> float:
    value = entry.get(key, 1.0)
    try:
        finite = not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value)
    except OverflowError:
        finite = False
    if not finite:
        raise invalid(f"{key} must be a finite number.")
    return float(value)


def flag(value: dict, key: str) -> bool:
    result = value.get(key, True)
    if not isinstance(result, bool):
        raise invalid(f"{key} must be true or false.")
    return result


def word_of(value: dict) -> dict:
    text = value.get("text")
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_WORD:
        raise invalid(f"Every trigger word needs a text of 1 to {MAX_WORD} characters.")
    return {"text": text, "active": flag(value, "active")}


def selection_of(value) -> dict:
    """The word choices of an entry in the loader's shape {"groups": [{"text", "active", "strength", "items": [{"text", "active", "strength"?}]}]};
    groups the file no longer has are kept, as the loaders keep them."""
    groups = value.get("groups") if isinstance(value, dict) else None
    if not isinstance(groups, list) or len(groups) > MAX_GROUPS or not all(isinstance(group, dict) for group in groups):
        raise invalid(f"selection must hold a list of at most {MAX_GROUPS} groups.")
    result = []
    for group in groups:
        items = group.get("items", [])
        if not isinstance(items, list) or len(items) > MAX_GROUPS or not all(isinstance(item, dict) for item in items):
            raise invalid(f"The items of a group must be a list of at most {MAX_GROUPS} words.")
        result.append({**word_of(group), "strength": strength(group, "strength"),
                       "items": [{**word_of(item), **({"strength": strength(item, "strength")} if "strength" in item else {})} for item in items]})
    return {"groups": result}


def entries_of(value, owner: str = "stack") -> list[dict]:
    """The stored form of a sent entry list; refuses more than 64 entries and the same LoRA twice."""
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        raise invalid("entries must be a list of objects.")
    if len(value) > MAX_ENTRIES:
        raise invalid(f"A {owner} holds at most {MAX_ENTRIES} LoRAs.", "too_many_entries")
    result, seen = [], set()
    for entry in value:
        name = entry.get("name").strip().replace("\\", "/").lstrip("/") if isinstance(entry.get("name"), str) else ""
        sha = entry.get("sha256", "")
        sha = sha.strip().lower() if isinstance(sha, str) else None
        if not name:
            raise invalid("Every entry needs a name.")
        if sha is None or (sha and not SHA256.match(sha)):
            raise invalid("sha256 must be 64 hex characters or empty.")
        active = flag(entry, "active")
        keys = {"n:" + name.casefold()} | ({sha} if sha else set())
        if keys & seen:
            raise invalid(f"{name} is in the {owner} twice.", "duplicate_entry")
        seen |= keys
        stored = {"sha256": sha, "name": name, "strength": strength(entry, "strength"), "clip_strength": strength(entry, "clip_strength"), "active": active}
        # Without a selection every trigger word of the LoRA is on.
        if entry.get("selection") is not None:
            stored["selection"] = selection_of(entry["selection"])
        result.append(stored)
    return result


def relative_name(row) -> str:
    """The ComfyUI name of a cached LoRA: library-relative, with / and the extension."""
    base = row["file_path"].rsplit("/", 1)[-1]
    return f"{row['folder']}/{base}" if row["folder"] else base


def resolve(matcher: Matcher, entry: dict):
    """The cached LoRA of an entry: by sha256, else by its stored name, else by its file name when one LoRA in any folder has it. The folder of a stored
    name can be one of another system."""
    found = matcher.find(entry["sha256"], 0)
    if found is None:
        key = ("name", entry["name"].casefold())
        if key not in matcher.memo:
            rows = matcher.one("rel_lower = ?", [key[1]])
            if not rows:
                same = matcher.one("s_file = ? AND ext = ?", list(os.path.splitext(key[1].rsplit("/", 1)[-1])))
                rows = same if len(same) == 1 else []
            matcher.memo[key] = rows[0] if rows else None
        found = matcher.memo[key]
    return found


def words_of(matcher: Matcher, found) -> list[str]:
    """The trigger words of a cached LoRA, as its sidecar stores them (`civitai.trainedWords`)."""
    row = matcher.connection.execute("SELECT item FROM models WHERE library = 'loras' AND file_path = ?", (found["file_path"],)).fetchone()
    return trigger_words_of(json.loads(row["item"])) if row else []


def details_of(entries: list[dict], matcher: Matcher) -> list[dict]:
    """The stored entries with what the library knows about them now."""
    result = []
    for entry in entries:
        found = resolve(matcher, entry)
        result.append({**entry, "missing": found is None, "file_path": found["file_path"] if found else None, "current_name": relative_name(found) if found else None,
                       "model_name": found["model_name"] if found else "", "base_model": found["base_model"] if found else "",
                       "preview_url": preview_link(found["preview_path"], found["preview_mtime_ns"]) if found else "",
                       "trigger_words": words_of(matcher, found) if found else [], "text_encoder": file_text_encoder(found["file_path"]) if found else None})
    return result


def paths_of(body: dict) -> list[str]:
    paths = body.get("file_paths")
    if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_ADD or not all(isinstance(path, str) and path.strip() for path in paths):
        raise invalid(f"file_paths must be a list of 1 to {MAX_ADD} paths.")
    return paths


def append_models(connection, entries: list[dict], paths: list[str]) -> tuple[list[str], list[dict]]:
    """Append library LoRAs by file path to `entries` at strength 1/1, switched on. Answers the added names and the skipped paths: duplicates, unknown
    paths and the ones past 64."""
    added: list[str] = []
    skipped: list[dict] = []
    seen = {entry["sha256"] for entry in entries if entry["sha256"]} | {"n:" + entry["name"].casefold() for entry in entries}
    for path in paths:
        found = connection.execute("SELECT file_path, folder, sha256 FROM models WHERE library = 'loras' AND file_path = ?", (normalise_path(path.strip()),)).fetchone()
        if found is None:
            skipped.append({"file_path": path, "reason": "not_found"})
            continue
        name = relative_name(found)
        if found["sha256"] in seen or "n:" + name.casefold() in seen:
            skipped.append({"file_path": path, "reason": "duplicate"})
            continue
        if len(entries) == MAX_ENTRIES:
            skipped.append({"file_path": path, "reason": "limit"})
            continue
        entries.append({"sha256": found["sha256"], "name": name, "strength": 1.0, "clip_strength": 1.0, "active": True})
        seen |= {found["sha256"], "n:" + name.casefold()} - {""}
        added.append(name)
    return added, skipped


def syntax_of(entries: list[dict]) -> dict:
    """`<lora:folder/name:model:clip>` of every switched-on LoRA in the library (`entries` as `details_of` gives them); the others are named in `skipped`."""
    tokens, skipped = [], []
    for entry in entries:
        if not entry["active"]:
            skipped.append({"name": entry["name"], "reason": "inactive"})
        elif entry["missing"]:
            skipped.append({"name": entry["name"], "reason": "missing"})
        else:
            tokens.append(f"<lora:{os.path.splitext(entry['current_name'])[0]}:{entry['strength']:g}:{entry['clip_strength']:g}>")
    return {"code": " ".join(tokens), "skipped": skipped}


def revision_of(body: dict) -> int:
    revision = body.get("revision")
    if isinstance(revision, bool) or not isinstance(revision, int):
        raise invalid("revision must be an integer.")
    return revision


def check_revision(revision: int, current: int, owner: str = "stack") -> None:
    if revision != current:
        error = invalid(f"The {owner} was changed elsewhere; reload it and try again.", "revision_conflict", 409)
        error.extra = {"revision": current}
        raise error


def copy_name(name: str, taken: set[str]) -> str:
    """`<name> (copy)`, `(copy 2)`, ... within the length limit; `taken` holds the casefolded names in use."""
    number = 1
    while True:
        suffix = " (copy)" if number == 1 else f" (copy {number})"
        result = name[: MAX_NAME - len(suffix)].rstrip() + suffix
        if result.casefold() not in taken:
            return result
        number += 1
