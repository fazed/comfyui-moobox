"""Preset stacks: named lists of LoRAs with model and CLIP strength, an on/off flag and optional trigger word choices, plus a pin, tags and the time of the
last use per stack, kept in manager.db. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import json
import re
import secrets
from collections.abc import Callable

from .entries import append_models, check_revision, copy_name, details_of, entries_of, invalid, moment, name_of, paths_of, pinned_of, resolve, revision_of, syntax_of, tags_of
from .recipes import Matcher, preview_link
from .service import LibraryService
from .sidecar import DetailError

MAX_PREVIEWS = 3
ID = re.compile(r"^[0-9a-f]{32}$")


def not_found() -> DetailError:
    return DetailError("not_found", "Stack not found", 404)


def item_of(row, matcher: Matcher) -> dict:
    entries = details_of(json.loads(row["entries"]), matcher)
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
        revision = revision_of(body)
        name = name_of(body["name"]) if "name" in body else None
        entries = entries_of(body["entries"]) if "entries" in body else None
        pinned = pinned_of(body["pinned"]) if "pinned" in body else None
        tags = tags_of(body["tags"]) if "tags" in body else None

        def work(connection):
            row = self.row(connection, stack_id)
            check_revision(revision, row["revision"])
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
        paths = paths_of(body)
        added: list[str] = []
        skipped: list[dict] = []

        def work(connection):
            entries = json.loads(self.row(connection, stack_id)["entries"])
            added[:], skipped[:] = append_models(connection, entries, paths)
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
            name = copy_name(row["name"], taken)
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
        return syntax_of((await self.detail(stack_id))["entries"])
