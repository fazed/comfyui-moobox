"""Preset stacks: named lists of LoRAs with model and CLIP strength, an on/off flag and optional trigger word choices, plus a pin, tags and the time of the
last use per stack, kept in manager.db. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import json
import math
import os
import re
import secrets
from collections.abc import Callable

from .detail import trigger_words_of
from .library import normalise_path
from .recipes import Matcher, preview_link
from .service import LibraryService
from .sidecar import DetailError

MAX_ENTRIES = 64
MAX_NAME = 100
MAX_ADD = 1000
MAX_GROUPS = 500
MAX_WORD = 1000
MAX_TAGS = 20
MAX_TAG = 40
MAX_PREVIEWS = 3
ID = re.compile(r"^[0-9a-f]{32}$")
SHA256 = re.compile(r"^[0-9a-f]{64}$")


def invalid(message: str, code: str = "invalid_parameter", status: int = 400) -> DetailError:
    return DetailError(code, message, status)


def not_found() -> DetailError:
    return DetailError("not_found", "Stack not found", 404)


def name_of(value) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not 1 <= len(name) <= MAX_NAME:
        raise invalid(f"name must be 1 to {MAX_NAME} characters.")
    return name


def tags_of(value) -> list[str]:
    """The tags of a stack, trimmed; a tag that repeats an earlier one (whatever the case) is dropped."""
    if not isinstance(value, list) or not all(isinstance(tag, str) for tag in value):
        raise invalid("tags must be a list of texts.")
    tags, seen = [], set()
    for tag in value:
        tag = " ".join(tag.split())
        if tag and tag.casefold() not in seen:
            seen.add(tag.casefold())
            tags.append(tag)
    if len(tags) > MAX_TAGS or any(len(tag) > MAX_TAG for tag in tags):
        raise invalid(f"A stack takes at most {MAX_TAGS} tags of at most {MAX_TAG} characters.", "too_many_tags" if len(tags) > MAX_TAGS else "invalid_parameter")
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
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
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


def entries_of(value) -> list[dict]:
    """The stored form of a sent entry list; refuses more than 64 entries and the same LoRA twice."""
    if not isinstance(value, list) or not all(isinstance(entry, dict) for entry in value):
        raise invalid("entries must be a list of objects.")
    if len(value) > MAX_ENTRIES:
        raise invalid(f"A stack holds at most {MAX_ENTRIES} LoRAs.", "too_many_entries")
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
            raise invalid(f"{name} is in the stack twice.", "duplicate_entry")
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


def item_of(row, matcher: Matcher) -> dict:
    entries = []
    for entry in json.loads(row["entries"]):
        found = resolve(matcher, entry)
        entries.append({**entry, "missing": found is None, "file_path": found["file_path"] if found else None, "current_name": relative_name(found) if found else None,
                        "model_name": found["model_name"] if found else "", "base_model": found["base_model"] if found else "",
                        "preview_url": preview_link(found["preview_path"], found["preview_mtime_ns"]) if found else "",
                        "trigger_words": words_of(matcher, found) if found else []})
    return {"id": row["id"], "name": row["name"], "created": row["created"], "modified": row["modified"], "revision": row["revision"], **extras(row),
            "previews": previews_of(matcher, entries), "entries": entries}


def extras(row) -> dict:
    return {"pinned": bool(row["pinned"]), "tags": json.loads(row["tags"]), "last_used": row["last_used"]}


def previews_of(matcher: Matcher, entries: list[dict]) -> list[dict]:
    """The previews of the first switched-on LoRAs that are in the library, for the stack list: the link ('' without a preview) and the levels the
    lists hide (`nsfw`) and blur (`nsfw_level`) by."""
    previews = []
    for entry in entries:
        found = resolve(matcher, entry) if entry["active"] else None
        if found is None:
            continue
        levels = matcher.connection.execute("SELECT nsfw, json_extract(item, '$.preview_nsfw_level') AS level FROM models WHERE library = 'loras' AND file_path = ?",
                                            (found["file_path"],)).fetchone()
        previews.append({"url": preview_link(found["preview_path"], found["preview_mtime_ns"]), "nsfw": levels["nsfw"] if levels else 0,
                         "nsfw_level": (levels["level"] if levels else 0) or 0})
        if len(previews) == MAX_PREVIEWS:
            break
    return previews


class StackService:
    def __init__(self, library: LibraryService, clock: Callable[[], float]):
        self.library, self.clock = library, clock
        self.lock = asyncio.Lock()

    async def list(self) -> list[dict]:
        def work(connection):
            matcher = Matcher(connection, "loras")
            stacks = []
            for row in connection.execute("SELECT * FROM lora_stacks ORDER BY key_name, id"):
                entries = json.loads(row["entries"])
                stacks.append({"id": row["id"], "name": row["name"], "count": len(entries), "missing": sum(resolve(matcher, entry) is None for entry in entries),
                               "revision": row["revision"], "modified": row["modified"], **extras(row), "previews": previews_of(matcher, entries)})
            return stacks
        return await self.library.read(work)

    async def detail(self, stack_id: str) -> dict:
        def work(connection):
            return item_of(self.row(connection, stack_id), Matcher(connection, "loras"))
        return await self.library.read(work)

    @staticmethod
    def row(connection, stack_id: str):
        row = connection.execute("SELECT * FROM lora_stacks WHERE id = ?", (stack_id,)).fetchone() if isinstance(stack_id, str) and ID.match(stack_id) else None
        if row is None:
            raise not_found()
        return row

    @staticmethod
    def check_name(connection, name: str, stack_id: str | None = None) -> None:
        if connection.execute("SELECT 1 FROM lora_stacks WHERE key_name = ? AND id != ?", (name.casefold(), stack_id or "")).fetchone():
            raise invalid(f"A stack named {name} already exists.", "name_taken", 409)

    async def write(self, work) -> dict:
        """Run `work(connection)` under the write lock and answer the stack id it returns."""
        def run(connection):
            stack_id = work(connection)
            connection.commit()
            return item_of(self.row(connection, stack_id), Matcher(connection, "loras"))
        async with self.lock:
            return await self.library.read(run)

    async def create(self, body: dict) -> dict:
        """A new stack; `id`, `created` and `last_used` are given back by the delete answer, so an undone delete keeps the stack's identity and history."""
        name, entries = name_of(body.get("name")), entries_of(body.get("entries", []))
        pinned, tags = pinned_of(body.get("pinned", False)), tags_of(body.get("tags", []))
        stack_id, now = body.get("id"), self.clock()
        if stack_id is not None and not (isinstance(stack_id, str) and ID.match(stack_id)):
            raise invalid("id must be 32 hex characters.")
        created = moment(body.get("created", now), "created")
        last_used = moment(body["last_used"], "last_used") if body.get("last_used") is not None else None

        def work(connection):
            new_id = stack_id or secrets.token_hex(16)
            if connection.execute("SELECT 1 FROM lora_stacks WHERE id = ?", (new_id,)).fetchone():
                raise invalid("A stack with this id already exists.", "id_taken", 409)
            self.check_name(connection, name)
            connection.execute("INSERT INTO lora_stacks (id, name, key_name, created, modified, revision, entries, pinned, tags, last_used) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?)",
                               (new_id, name, name.casefold(), created, now, json.dumps(entries, ensure_ascii=False), int(pinned), json.dumps(tags, ensure_ascii=False), last_used))
            return new_id
        return await self.write(work)

    async def update(self, stack_id: str, body: dict) -> dict:
        revision = body.get("revision")
        if isinstance(revision, bool) or not isinstance(revision, int):
            raise invalid("revision must be an integer.")
        name = name_of(body["name"]) if "name" in body else None
        entries = entries_of(body["entries"]) if "entries" in body else None
        pinned = pinned_of(body["pinned"]) if "pinned" in body else None
        tags = tags_of(body["tags"]) if "tags" in body else None

        def work(connection):
            row = self.row(connection, stack_id)
            if row["revision"] != revision:
                error = invalid("The stack was changed elsewhere; reload it and try again.", "revision_conflict", 409)
                error.extra = {"revision": row["revision"]}
                raise error
            new_name = row["name"] if name is None else name
            self.check_name(connection, new_name, stack_id)
            # A pin or a tag is not an edit of the stack: the revision stays, so no Load LoRA Stack node reports "changed in library" for it.
            edited = name is not None or entries is not None
            connection.execute("UPDATE lora_stacks SET name = ?, key_name = ?, entries = ?, pinned = ?, tags = ?, modified = ?, revision = revision + ? WHERE id = ?",
                               (new_name, new_name.casefold(), row["entries"] if entries is None else json.dumps(entries, ensure_ascii=False),
                                row["pinned"] if pinned is None else int(pinned), row["tags"] if tags is None else json.dumps(tags, ensure_ascii=False),
                                self.clock() if edited else row["modified"], int(edited), stack_id))
            return stack_id
        return await self.write(work)

    async def used(self, stack_id: str) -> dict:
        """Note that the stack was used now (sent to ComfyUI, or taken into a Load LoRA Stack node). Not an edit: the revision and `modified` stay, so an
        open editor never gets a conflict from it."""
        def work(connection):
            self.row(connection, stack_id)
            now = self.clock()
            connection.execute("UPDATE lora_stacks SET last_used = ? WHERE id = ?", (now, stack_id))
            connection.commit()
            return {"last_used": now}
        async with self.lock:
            return await self.library.read(work)

    async def add(self, stack_id: str, body: dict) -> dict:
        """Append library LoRAs by file path at strength 1/1, switched on; duplicates, unknown paths and the ones past 64 are skipped and named."""
        paths = body.get("file_paths")
        if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_ADD or not all(isinstance(path, str) and path.strip() for path in paths):
            raise invalid(f"file_paths must be a list of 1 to {MAX_ADD} paths.")
        added: list[str] = []
        skipped: list[dict] = []

        def work(connection):
            row = self.row(connection, stack_id)
            entries = json.loads(row["entries"])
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
            if added:
                connection.execute("UPDATE lora_stacks SET entries = ?, modified = ?, revision = revision + 1 WHERE id = ?", (json.dumps(entries, ensure_ascii=False), self.clock(), stack_id))
            return stack_id
        stack = await self.write(work)
        return {"stack": stack, "added": added, "skipped": skipped}

    async def duplicate(self, stack_id: str) -> dict:
        """A copy with the LoRAs and tags; it starts not pinned and never used."""
        def work(connection):
            row = self.row(connection, stack_id)
            taken = {key for (key,) in connection.execute("SELECT key_name FROM lora_stacks")}
            number = 1
            while True:
                suffix = " (copy)" if number == 1 else f" (copy {number})"
                name = row["name"][: MAX_NAME - len(suffix)].rstrip() + suffix
                if name.casefold() not in taken:
                    break
                number += 1
            new_id, now = secrets.token_hex(16), self.clock()
            connection.execute("INSERT INTO lora_stacks (id, name, key_name, created, modified, revision, entries, tags) VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
                               (new_id, name, name.casefold(), now, now, row["entries"], row["tags"]))
            return new_id
        return await self.write(work)

    async def delete(self, stack_id: str) -> dict:
        """Remove a stack and answer what `create` needs to put it back (id, name, created, entries, pin, tags, last use)."""
        def work(connection):
            row = self.row(connection, stack_id)
            connection.execute("DELETE FROM lora_stacks WHERE id = ?", (stack_id,))
            connection.commit()
            return {"id": row["id"], "name": row["name"], "created": row["created"], "entries": json.loads(row["entries"]), **extras(row)}
        async with self.lock:
            return await self.library.read(work)

    async def syntax(self, stack_id: str) -> dict:
        """`<lora:folder/name:model:clip>` of every switched-on LoRA in the library; the others are named in `skipped`."""
        stack = await self.detail(stack_id)
        tokens, skipped = [], []
        for entry in stack["entries"]:
            if not entry["active"]:
                skipped.append({"name": entry["name"], "reason": "inactive"})
            elif entry["missing"]:
                skipped.append({"name": entry["name"], "reason": "missing"})
            else:
                tokens.append(f"<lora:{os.path.splitext(entry['current_name'])[0]}:{entry['strength']:g}:{entry['clip_strength']:g}>")
        return {"code": " ".join(tokens), "skipped": skipped}
