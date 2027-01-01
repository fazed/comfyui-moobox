"""Characters: appearance, outfits, LoRAs and reference images of a person, one JSON file each with its images beside it. The files are the truth and another
system may change them; what is kept in memory is read again when the size or time of a file changed. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import contextlib
import copy
import hashlib
import json
import math
import os
import re
import secrets
import shutil
from collections.abc import Callable

from PIL import Image

from . import previews
from .characterdraft import divide, from_image, read
from .characterbuild import base_of, minor_words, palette_of, proportions_of
from .characterfiles import ID, ROLES, TYPES, characters_folder
from .charactertext import build_fields, character_text, tag_key
from .entries import (MAX_ENTRIES, MAX_NAME, SHA256, append_models, check_revision, copy_name, details_of, entries_of, invalid, moment, name_of, paths_of, pinned_of,
                      relative_name, resolve, revision_of, syntax_of, tags_of)
from .examples import IMAGE_LIMIT
from .fsops import STAGING, listing
from .recipes import LEVELS, Matcher, RecipeService, strength_of
from .service import LibraryService
from .sidecar import DetailError, atomic_write, dumps
from .tagcatalog import TagCatalog

FORMAT = 1
SUFFIX = ".character.json"
OUTFIT_ID = re.compile(r"[0-9a-f]{8}")
RECORD_FILE = re.compile(r"([0-9a-f]{32})\.character\.json")
IMAGE_FILE = re.compile(r"([0-9a-f]{32})_([0-9a-f]{16})\.(?:png|jpg|webp)")
TEXTS = ("face", "body", "description", "negative")
MAX_TEXT = 8000
MAX_NOTES = 4000
MAX_OUTFITS = 50
MAX_IMAGES = 50
MAX_PROMPT = 50_000
EDITABLE = ("name", "pinned", "tags", "notes", *TEXTS, "proportions", "palette", "base", "design", "outfits", "default_outfit", "loras", "images", "cover")
# Changes that no prompt, LoRA or image follows from: the revision stays, so no open editor or node reports a changed character. The colours of an outfit are
# such a change too (`compared`).
MARKS = ("pinned", "tags", "notes", "cover", "palette", "design")
ENTRY_KEYS = ("sha256", "name", "strength", "clip_strength", "active", "selection")


def not_found(what: str = "Character") -> DetailError:
    return DetailError("not_found", f"{what} not found", 404)


def text_of(value, key: str, limit: int = MAX_TEXT) -> str:
    if not isinstance(value, str) or len(value) > limit:
        raise invalid(f"{key} must be a text of at most {limit} characters.")
    return value


def whole(value, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise invalid(f"{key} must be a whole number.")
    return value


def role_of(value) -> str:
    if value not in ROLES:
        raise invalid(f"role must be one of {', '.join(ROLES)}.")
    return value


def level_of(value) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value not in LEVELS:
        raise invalid("nsfw_level must be one of 0, 1, 2, 4, 8, 16, 32.")
    return value


def design_of(value) -> str:
    """The id of the design of the Studio a character was saved from, for **Continue in the Studio**; "" for none. The design may be gone."""
    if value != "" and (not isinstance(value, str) or not ID.fullmatch(value)):
        raise invalid("design must be the id of a design, or empty.")
    return value


def built(check, value):
    """The answer of a check of `characterbuild`, which knows no HTTP errors."""
    try:
        return check(value)
    except ValueError as error:
        raise invalid(str(error)) from None


def objects(value, key: str, limit: int) -> list[dict]:
    if not isinstance(value, list) or not all(isinstance(item, dict) for item in value):
        raise invalid(f"{key} must be a list of objects.")
    if len(value) > limit:
        raise invalid(f"A character takes at most {limit} {key}.", f"too_many_{key}")
    return value


def outfits_of(value, old: list[dict]) -> list[dict]:
    """The stored form of a sent outfit list; an outfit without an id gets one, keys of `old` we do not know are kept."""
    known = {outfit["id"]: outfit for outfit in old}
    result, taken = [], {item.get("id") for item in objects(value, "outfits", MAX_OUTFITS) if isinstance(item.get("id"), str)}
    for item in value:
        outfit_id = item.get("id") or next(new for new in iter(lambda: secrets.token_hex(4), None) if new not in taken)
        if not isinstance(outfit_id, str) or not OUTFIT_ID.fullmatch(outfit_id):
            raise invalid("The id of an outfit must be 8 hex characters.")
        if any(outfit["id"] == outfit_id for outfit in result):
            raise invalid("An outfit is in the list twice.")
        taken.add(outfit_id)
        old_outfit = known.get(outfit_id, {})
        result.append({**old_outfit, "id": outfit_id, "name": name_of(item.get("name")), "tags": text_of(item.get("tags", ""), "tags"),
                       "description": text_of(item.get("description", ""), "description"), "palette": built(palette_of, item.get("palette", old_outfit.get("palette", {})))})
    return result


def loras_of(value, old: list[dict]) -> list[dict]:
    extra = {entry["name"].casefold(): {key: item for key, item in entry.items() if key not in ENTRY_KEYS} for entry in old}
    return [{**extra.get(entry["name"].casefold(), {}), **entry} for entry in entries_of(value, "character")]


def reference(value, key: str, present: set[str], before: set[str] = frozenset()) -> str:
    """An id in a field that points to an outfit or image, "" for none. One that was there before this change has just been removed and becomes ""."""
    if value in (None, ""):
        return ""
    if not isinstance(value, str) or value not in present | before:
        raise invalid(f"{key} names nothing in this character.")
    return value if value in present else ""


def ids_of(items: list[dict]) -> set[str]:
    return {item["id"] for item in items}


def images_of(value, old: list[dict], outfits: set[str], before: set[str]) -> list[dict]:
    """The images in the wanted order with their role, outfit and level; the list must name exactly the present ones."""
    present = {image["id"]: image for image in old}
    sent = [item.get("id") for item in objects(value, "images", MAX_IMAGES)]
    if not all(isinstance(image_id, str) for image_id in sent) or len(set(sent)) != len(sent) or set(sent) != set(present):
        raise invalid("images must name every image of the character once.")
    return [{**present[item["id"]], "role": role_of(item.get("role", present[item["id"]]["role"])),
             "outfit": reference(item.get("outfit", present[item["id"]]["outfit"]), "outfit", outfits, before),
             "nsfw_level": level_of(item.get("nsfw_level", present[item["id"]]["nsfw_level"]))} for item in value]


def blank(character_id: str, now: float) -> dict:
    return {"format": FORMAT, "id": character_id, "revision": 1, "name": "", "created": now, "modified": now, "pinned": False, "tags": [], "notes": "", "face": "", "body": "",
            "description": "", "negative": "", "proportions": {"figure": "", "measures": {}}, "palette": {}, "base": "", "design": "", "outfits": [], "default_outfit": "", "loras": [],
            "images": [], "cover": ""}


def minors_of(record: dict) -> list[str]:
    """The words in the texts of a character that say it is no adult."""
    return minor_words(record["name"], *record["tags"], *(record[key] for key in (*TEXTS, "notes")), *(outfit[key] for outfit in record["outfits"] for key in ("name", "tags", "description")))


def apply(record: dict, body: dict) -> bool:
    """Check the editable fields of `body` and put them in `record`. Answers whether more changed than the marks and the levels of the images."""
    before = copy.deepcopy(record)
    checks = {"name": name_of, "pinned": pinned_of, "tags": lambda value: tags_of(value, "character"), "notes": lambda value: text_of(value, "notes", MAX_NOTES),
              **{key: lambda value, key=key: text_of(value, key) for key in TEXTS}, "proportions": lambda value: built(proportions_of, value),
              "palette": lambda value: built(palette_of, value), "base": lambda value: built(base_of, value), "design": design_of, "outfits": lambda value: outfits_of(value, before["outfits"]),
              "loras": lambda value: loras_of(value, before["loras"])}
    for key, check in checks.items():
        if key in body:
            record[key] = check(body[key])
    outfits, old = ids_of(record["outfits"]), ids_of(before["outfits"])
    record["default_outfit"] = reference(body.get("default_outfit", record["default_outfit"]), "default_outfit", outfits, old)
    record["images"] = images_of(body.get("images", before["images"]), before["images"], outfits, old)
    record["cover"] = reference(body.get("cover", record["cover"]), "cover", ids_of(record["images"]))
    if record["base"] == "nude" and (words := minors_of(record)):
        raise invalid(f"A character whose texts name someone who is no adult ({', '.join(words[:3])}) cannot have a nude base. Choose a grey base layer, or change the texts.", "nude_base_refused")
    return compared(record) != compared(before)


def compared(record: dict) -> dict:
    return {**{key: record[key] for key in EDITABLE if key not in MARKS}, "outfits": [{key: value for key, value in outfit.items() if key != "palette"} for outfit in record["outfits"]],
            "images": [{key: value for key, value in image.items() if key != "nsfw_level"} for image in record["images"]]}


def no_constant(name: str):
    raise ValueError(f"{name} is no JSON.")


def read_record(path: str, character_id: str) -> dict | None:
    try:
        with open(path, "rb") as file:
            return parse_record(file.read(), character_id)
    except OSError:
        return None


def parse_record(content: bytes, character_id: str) -> dict | None:
    """The record in the content of a character file, with the keys it lacks filled in and the ones we do not know kept; None when it is not one this version can write."""
    try:
        data = json.loads(content.decode("utf-8"), parse_constant=no_constant)
        if not isinstance(data, dict) or whole(data["format"], "format") != FORMAT or data["id"] != character_id:
            return None
        record = {**blank(character_id, 0.0), **data}
        whole(record["revision"], "revision")
        moment(record["created"], "created"), moment(record["modified"], "modified")
        images = []
        for image in objects(record["images"], "images", MAX_IMAGES):
            match = IMAGE_FILE.fullmatch(image["file"])
            if not SHA256.fullmatch(image["id"]) or not match or match.groups() != (character_id, image["id"][:16]):
                return None
            images.append({"role": "other", "outfit": "", "nsfw_level": 0, **image, **{key: whole(image.get(key, 0), key) for key in ("width", "height", "size")}})
        outfits = ids_of(outfits_of(record["outfits"], []))
        # A reference to something that is gone says nothing; it does not make the file unreadable.
        record["images"] = [{**image, "outfit": image["outfit"] if image["outfit"] in outfits else ""} for image in images]
        record["default_outfit"] = record["default_outfit"] if record["default_outfit"] in outfits else ""
        record["cover"] = record["cover"] if record["cover"] in ids_of(images) else ""
        # entries_of fills in what an entry lacks and leaves its unknown keys out, which the file keeps.
        record["loras"] = [{**kept, **entry} for kept, entry in zip(record["loras"], entries_of(record["loras"], "character"))]
        # A file another system wrote keeps its texts; a nude base they rule out is not taken over.
        base = built(base_of, record["base"])
        apply(record, {**{key: record[key] for key in EDITABLE if key != "loras"}, "base": ""})
        record["base"] = "" if base == "nude" and minors_of(record) else base
        return record
    except (ValueError, KeyError, TypeError, RecursionError, DetailError):
        return None


def check_image(path: str) -> tuple[str, int, int]:
    """(extension, width, height as shown) of an uploaded image, by its content."""
    with open(path, "rb") as file:
        kind = previews.sniff(file.read(16))
    if kind not in TYPES:
        raise invalid("only PNG, JPEG and WebP images can be added")
    if os.path.getsize(path) > IMAGE_LIMIT:
        raise invalid(f"the image is larger than {IMAGE_LIMIT // 1_000_000} MB")
    try:
        with Image.open(path, formats=(kind.upper(),)) as image:
            width, height = image.size
            if width * height > previews.MAX_PIXELS:
                raise invalid(f"the image has more than {previews.MAX_PIXELS // 1_000_000} megapixels")
            turned = image.getexif().get(0x0112) in (5, 6, 7, 8)
            image.load()
    except DetailError:
        raise
    except Exception:
        raise invalid("the image cannot be read") from None
    return (TYPES[kind], height, width) if turned else (TYPES[kind], width, height)


def digest_of(path: str) -> str:
    with open(path, "rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def discard(*paths: str) -> None:
    for path in paths:
        with contextlib.suppress(OSError):
            os.remove(path)


def summary_of(record: dict, missing: int) -> dict:
    cover = next((image for image in record["images"] if image["id"] == record["cover"]), None)
    return {**{key: record[key] for key in ("id", "name", "revision", "created", "modified", "pinned", "tags")}, "outfits": len(record["outfits"]), "loras": len(record["loras"]),
            "missing": missing, "images": len(record["images"]), "cover": {"id": cover["id"], "nsfw_level": cover["nsfw_level"]} if cover else None}


def item_of(record: dict, connection) -> dict:
    loras = details_of(record["loras"], Matcher(connection, "loras"))
    return {**{key: record[key] for key in blank("", 0.0)}, "loras": loras, "images": [{key: value for key, value in image.items() if key != "file"} for image in record["images"]],
            "missing": sum(entry["missing"] for entry in loras), "text": character_text(record), "words": build_fields(record)}


def recipe_entries(loras: list[dict], matcher: Matcher) -> list[dict]:
    """The LoRAs of a recipe as entries: the library LoRA by hash or version, else the name the recipe knows. Each LoRA once, at most as many as a character holds."""
    entries, seen = [], set()
    for lora in loras:
        found = matcher.find(lora["hash"], lora["modelVersionId"])
        sha = found["sha256"] if found else lora["hash"] if SHA256.fullmatch(lora["hash"]) else ""
        stem = lora["file_name"].strip().replace("\\", "/").lstrip("/") or lora["modelName"].strip()
        entry = {"sha256": sha or "", "name": relative_name(found) if found else f"{stem.removesuffix('.safetensors')}.safetensors" if stem else ""}
        found = found or (resolve(matcher, entry) if stem else None)
        if found:
            entry = {"sha256": found["sha256"] or "", "name": relative_name(found)}
        keys = {"n:" + entry["name"].casefold(), entry["sha256"]} - {""}
        if not entry["name"] or keys & seen or len(entries) == MAX_ENTRIES:
            continue
        seen |= keys
        strength = strength_of(lora["strength"])
        strength = strength if math.isfinite(strength) else 1.0
        entries.append({**entry, "strength": strength, "clip_strength": strength, "active": not lora["exclude"]})
    return entries_of(entries, "character")


class CharacterService:
    def __init__(self, library: LibraryService, fileops, recipes: RecipeService, tags: TagCatalog):
        self.library, self.fileops, self.recipes, self.tags = library, fileops, recipes, tags
        self.clock: Callable[[], float] = lambda: fileops.clock()
        self.lock = asyncio.Lock()
        # A thumbnail of a large image takes some 200 MB for a moment, and a page asks for many at once.
        self.shrinking = asyncio.Semaphore(2)
        self.thumbs = os.path.join(library.home, "thumbs", "characters")
        self.cache: dict[str, tuple[tuple, dict | None]] = {}
        fileops.characters = self

    # ------------------------------------------------------------------ the folder

    def root_of(self, settings: dict) -> str:
        return characters_folder(settings["characters_path"], self.library.home)

    async def folder(self) -> str:
        return self.root_of(await self.library.settings.get())

    async def adopt_staged(self) -> None:
        """Know the deletes an earlier run of ComfyUI kept, so they are listed in the trash and removed in time."""
        folder = await self.folder()

        def work() -> None:
            for name in listing(f"{folder}/{STAGING}"):
                self.fileops.batches.adopt(f"{folder}/{STAGING}/{name}", [folder])
        await asyncio.to_thread(work)

    def read_file(self, path: str, character_id: str) -> dict | None:
        """The record of a file, from memory while the file is the same. Not to be changed by the caller. Raises FileNotFoundError."""
        stat = os.stat(path)
        key = (stat.st_size, stat.st_mtime_ns, stat.st_ino)
        kept = self.cache.get(path)
        if kept is None or kept[0] != key:
            kept = self.cache[path] = (key, read_record(path, character_id))
        return kept[1]

    def read_all(self, folder: str) -> tuple[list[dict], list[str]]:
        """Every record and the names of the files that are not readable ones."""
        records, unreadable, seen = [], [], set()
        for name in sorted(listing(folder)):
            path = f"{folder}/{name}"
            if not name.endswith(SUFFIX) or name.startswith("."):
                continue
            seen.add(path)
            match = RECORD_FILE.fullmatch(name)
            try:
                record = self.read_file(path, match[1]) if match else None
            except OSError:
                # Gone since the folder was listed, or not to be read now.
                if not os.path.lexists(path):
                    continue
                record = None
            if record is None:
                unreadable.append(name)
            else:
                records.append(record)
        for path in [path for path in self.cache if path not in seen]:
            self.cache.pop(path, None)
        return records, unreadable

    def load(self, folder: str, character_id) -> dict:
        """A copy of a record, to be changed."""
        if not isinstance(character_id, str) or not ID.fullmatch(character_id):
            raise not_found()
        try:
            record = self.read_file(f"{folder}/{character_id}{SUFFIX}", character_id)
        except (FileNotFoundError, NotADirectoryError):
            raise not_found() from None
        if record is None:
            raise invalid("This character file is damaged or from a newer version of MooBox LM; it is left as it is.", "character_unreadable", 409)
        return copy.deepcopy(record)

    def store(self, folder: str, record: dict) -> None:
        path = f"{folder}/{record['id']}{SUFFIX}"
        try:
            content = dumps(record)
        except UnicodeEncodeError:
            raise invalid("The character holds text that is no valid Unicode.") from None
        os.makedirs(folder, exist_ok=True)
        atomic_write(path, content)
        self.cache.pop(path, None)

    def check_name(self, folder: str, name: str, character_id: str) -> None:
        if any(record["name"].casefold() == name.casefold() and record["id"] != character_id for record in self.read_all(folder)[0]):
            raise invalid(f"A character named {name} already exists.", "name_taken", 409)

    async def run(self, work, write: bool = True):
        """`work(connection, folder)` in a thread, a change under the write lock."""
        folder = await self.folder()

        def guarded(connection):
            try:
                return work(connection, folder)
            except OSError as error:
                raise invalid(f"The characters folder cannot be used: {error}", "storage_error", 500) from None
        async with self.lock if write else contextlib.nullcontext():
            return await self.library.read(guarded)

    # ------------------------------------------------------------------ reading

    async def list(self) -> dict:
        def work(connection, folder):
            found, unreadable = self.matched(connection, folder)
            return {"characters": [summary_of(record, models.count(None)) for record, models in found], "unreadable": unreadable, "folder": folder}
        return await self.run(work, write=False)

    def matched(self, connection, folder: str) -> tuple[list[tuple[dict, list]], list[str]]:
        """Every record by name, each with the library LoRA of its entries or None, and the unreadable files."""
        matcher = Matcher(connection, "loras")
        records, unreadable = self.read_all(folder)
        return [(record, [resolve(matcher, entry) for entry in record["loras"]]) for record in sorted(records, key=lambda item: (item["name"].casefold(), item["id"]))], unreadable

    async def by_lora(self, file_path) -> dict:
        """The characters that use a library LoRA."""
        path = (await self.fileops.detail.lookup("loras", file_path))["file_path"]

        def work(connection, folder):
            return {"characters": [summary_of(record, models.count(None)) for record, models in self.matched(connection, folder)[0] if any(model and model["file_path"] == path for model in models)]}
        return await self.run(work, write=False)

    async def detail(self, character_id: str) -> dict:
        return await self.run(lambda connection, folder: item_of(self.load(folder, character_id), connection), write=False)

    async def syntax(self, character_id: str) -> dict:
        return syntax_of((await self.detail(character_id))["loras"])

    # ------------------------------------------------------------------ changes

    async def create(self, body: dict) -> dict:
        def work(connection, folder):
            record = blank(secrets.token_hex(16), self.clock())
            apply(record, {**body, "name": body.get("name")})
            # A character that starts with clothes wears them until the user chooses otherwise.
            if "default_outfit" not in body and record["outfits"]:
                record["default_outfit"] = record["outfits"][0]["id"]
            self.check_name(folder, record["name"], record["id"])
            self.store(folder, record)
            return item_of(record, connection)
        return await self.run(work)

    def edited(self, folder: str, record: dict) -> None:
        """Store a change that counts as a new revision."""
        record["revision"] += 1
        record["modified"] = self.clock()
        self.store(folder, record)

    async def update(self, character_id: str, body: dict) -> dict:
        revision = revision_of(body)

        def work(connection, folder):
            before = self.load(folder, character_id)
            check_revision(revision, before["revision"], "character")
            record = copy.deepcopy(before)
            changed = apply(record, body)
            if record["name"] != before["name"]:
                self.check_name(folder, record["name"], character_id)
            if changed:
                self.edited(folder, record)
            elif record != before:
                self.store(folder, record)
            return item_of(record, connection)
        return await self.run(work)

    async def add(self, character_id: str, body: dict) -> dict:
        """Append library LoRAs by file path, as the stacks do."""
        paths = paths_of(body)

        def work(connection, folder):
            record = self.load(folder, character_id)
            added, skipped = append_models(connection, record["loras"], paths)
            if added:
                self.edited(folder, record)
            return {"character": item_of(record, connection), "added": added, "skipped": skipped}
        return await self.run(work)

    async def duplicate(self, character_id: str) -> dict:
        """A copy with its own image files, not pinned. An image whose file is missing is left out of the copy."""
        def work(connection, folder):
            source = self.load(folder, character_id)
            record = {**source, "id": secrets.token_hex(16), "revision": 1, "created": self.clock(), "modified": self.clock(), "pinned": False, "images": [],
                      "name": copy_name(source["name"], {other["name"].casefold() for other in self.read_all(folder)[0]})}
            made: list[str] = []
            try:
                for image in source["images"]:
                    name = image["file"].replace(character_id, record["id"], 1)
                    if os.path.isfile(f"{folder}/{image['file']}"):
                        made.append(f"{folder}/{name}")
                        shutil.copyfile(f"{folder}/{image['file']}", made[-1])
                        record["images"].append({**image, "file": name})
                record["cover"] = record["cover"] if record["cover"] in ids_of(record["images"]) else ""
                self.store(folder, record)
            except BaseException:
                discard(*made)
                raise
            return item_of(record, connection)
        return await self.run(work)

    async def delete(self, character_id: str) -> dict:
        """Stage the record with every image file of its id, as the recipes do; the undo route of the file operations brings them back."""
        settings = await self.library.settings.get()

        def work(connection, folder):
            record = self.load(folder, character_id)
            images = [f"{folder}/{name}" for name in listing(folder) if (match := IMAGE_FILE.fullmatch(name)) and match[1] == character_id]
            item = {"path": f"{folder}/{character_id}{SUFFIX}", "name": record["name"], "file_name": character_id, "base_model": "", "folder": "", "owned": images}
            batch_id, (result,) = self.fileops.batches.stage(None, settings["trash_retention_days"], [item], [folder], kind="character")
            if not result["ok"]:
                raise invalid(result["error"], "io_error", 500)
            discard(*(self.thumb_path(image["id"]) for image in record["images"]))
            return {"batch_id": batch_id}
        answer = await self.run(work)
        self.fileops.schedule_purge(settings)
        return answer

    # ------------------------------------------------------------------ images

    def thumb_path(self, image_id: str) -> str:
        return os.path.join(self.thumbs, f"{image_id}.webp")

    async def add_images(self, character_id: str, fields: dict, uploads: list[tuple[str, str]]) -> dict:
        """Add uploaded files, (name, temporary path) each. One that cannot be added is named in `errors`; the others are added."""
        try:
            revision = int(fields.get("revision", ""))
        except ValueError:
            raise invalid("revision must be an integer.") from None
        role = role_of(fields.get("role") or "other")
        if not uploads:
            raise invalid("files is required.")

        def check() -> list[tuple]:
            checked = []
            for name, temp in uploads:
                try:
                    checked.append((name, temp, digest_of(temp), check_image(temp)))
                except DetailError as error:
                    checked.append((name, temp, str(error), None))
            return checked
        checked = await asyncio.to_thread(check)

        def work(connection, folder):
            record = self.load(folder, character_id)
            check_revision(revision, record["revision"], "character")
            outfit = reference(fields.get("outfit"), "outfit", ids_of(record["outfits"]))
            errors, added, made = [], [], []
            try:
                for name, temp, sha, facts in checked:
                    if facts is None:
                        errors.append(f"{name}: {sha}")
                        continue
                    # The file name holds the first 16 characters, so two images may not share those either.
                    if any(image["id"][:16] == sha[:16] for image in record["images"]):
                        errors.append(f"{name}: this image is already in the character")
                        continue
                    if len(record["images"]) == MAX_IMAGES:
                        errors.append(f"{name}: a character takes at most {MAX_IMAGES} images")
                        continue
                    extension, width, height = facts
                    file = f"{character_id}_{sha[:16]}.{extension}"
                    target = f"{folder}/{file}"
                    # A file left behind under this name holds the same image, or it is not ours to overwrite.
                    if not os.path.lexists(target):
                        made.append(target)
                        previews.place(target, temp, None)
                    elif not os.path.isfile(target) or digest_of(target) != sha:
                        errors.append(f"{name}: another file has the name {file}")
                        continue
                    record["images"].append({"id": sha, "file": file, "role": role, "outfit": outfit, "nsfw_level": 0, "width": width, "height": height, "size": os.path.getsize(target)})
                    added.append(sha)
                if added:
                    record["cover"] = record["cover"] or (record["images"][0]["id"] if len(record["images"]) == len(added) else "")
                    self.edited(folder, record)
            except BaseException:
                discard(*made)
                raise
            return {"character": item_of(record, connection), "errors": errors, "added": added}
        return await self.run(work)

    async def delete_image(self, character_id: str, image_id: str, body: dict) -> dict:
        """Remove an image for good; when it was the cover, the first image left takes its place."""
        revision = revision_of(body)

        def work(connection, folder):
            record = self.load(folder, character_id)
            check_revision(revision, record["revision"], "character")
            image = self.image_in(record, image_id)
            record["images"].remove(image)
            if record["cover"] == image_id:
                record["cover"] = record["images"][0]["id"] if record["images"] else ""
            self.edited(folder, record)
            discard(f"{folder}/{image['file']}", self.thumb_path(image_id))
            return item_of(record, connection)
        return await self.run(work)

    @staticmethod
    def image_in(record: dict, image_id) -> dict:
        found = next((image for image in record["images"] if image["id"] == image_id), None)
        if found is None:
            raise not_found("Image")
        return found

    async def image_file(self, character_id: str, image_id: str, thumb: bool) -> str:
        """The path of an image, or of its thumbnail, which is made when it is not there. The id only looks up the record, which knows the file name."""
        def work(connection, folder):
            path = f"{folder}/{self.image_in(self.load(folder, character_id), image_id)['file']}"
            if os.path.islink(path) or not os.path.isfile(path):
                raise not_found("Image")
            return path
        path = await self.run(work, write=False)
        if not thumb:
            return path
        target = self.thumb_path(image_id)

        def shrink() -> None:
            if not os.path.isfile(target):
                data = previews.shrink(path)
                os.makedirs(self.thumbs, exist_ok=True)
                atomic_write(target, data)
        async with self.shrinking:
            try:
                await asyncio.to_thread(shrink)
            except OSError as error:
                raise invalid(f"The thumbnail could not be written: {error}", "storage_error", 500) from None
        return target

    # ------------------------------------------------------------------ draft

    async def draft(self, body: dict) -> dict:
        """The fields of a new character from a prompt, a recipe or a library LoRA; nothing is stored."""
        text, recipe_id, file_path = (body.get(key) for key in ("text", "recipe_id", "file_path"))
        if sum(value is not None for value in (text, recipe_id, file_path)) != 1:
            raise invalid("Send one of text, recipe_id and file_path.")
        name, negative, loras = "", "", []
        if file_path is not None:
            model = await self.fileops.detail.lookup("loras", file_path)
            text, name = "", (model["model_name"] or model["stem"])[:MAX_NAME].strip()
            loras = await self.library.read(lambda connection: self.model_entry(connection, model["file_path"]))
        elif recipe_id is not None:
            recipe = await self.recipes.detail(recipe_id)
            params = recipe["gen_params"]
            text, negative = (params[key] if isinstance(params.get(key), str) else "" for key in ("prompt", "negative_prompt"))
            name = recipe["title"][:MAX_NAME].strip()
            loras = await self.library.read(lambda connection: self.recipe_loras(connection, recipe["loras"]))
        elif not isinstance(text, str) or not text.strip() or len(text) > MAX_PROMPT:
            raise invalid(f"text must be 1 to {MAX_PROMPT} characters.")
        return await self.proposal(text, name, negative, loras)

    async def draft_image(self, path: str) -> dict:
        """The same from the prompt inside an uploaded image; `found` is false and the draft empty when it holds none."""
        try:
            await asyncio.to_thread(check_image, path)
        except DetailError as error:
            text = str(error)
            raise invalid(f"{text[0].upper()}{text[1:]}.") from None
        text, negative, loras = await asyncio.to_thread(from_image, path)
        if len(text) > MAX_PROMPT:
            raise invalid(f"The prompt in the image is longer than {MAX_PROMPT} characters.")
        return await self.proposal(text, "", negative, await self.library.read(lambda connection: self.recipe_loras(connection, loras)), bool(text))

    async def proposal(self, text: str, name: str, negative: str, loras: list[dict], found: bool = True) -> dict:
        tags, prose = await asyncio.to_thread(read, text)
        known = await self.tags.places([tag_key(tag) for tag in tags])
        return {"draft": {"name": name, **divide(tags, prose, known or {}), "negative": negative.strip(), "loras": loras}, "catalog": known is not None, "found": found}

    @staticmethod
    def recipe_loras(connection, loras: list[dict]) -> list[dict]:
        matcher = Matcher(connection, "loras")
        return details_of(recipe_entries(loras, matcher), matcher)

    @staticmethod
    def model_entry(connection, path: str) -> list[dict]:
        entries: list[dict] = []
        append_models(connection, entries, [path])
        return details_of(entries, Matcher(connection, "loras"))
