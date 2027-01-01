"""Designs and styles of the Studio. A design is a character in the making: one folder each with a JSON file and its pictures beside it. The manager keeps
the files and what names them; the page keeps what they mean in `state`. A style is the model, the LoRAs and the numbers under which pictures are drawn,
one JSON file each. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import os
import re
import secrets
import shutil
from collections.abc import Callable

from . import previews
from .characterfiles import ID
from .characters import check_image, digest_of, discard, no_constant, not_found, objects, whole
from .entries import SHA256, check_revision, invalid, moment, name_of, revision_of
from .fsops import listing
from .sidecar import DetailError, atomic_write, dumps
from .studiofiles import RECORD, designs_folder, styles_folder
from .studioflow import style_of

FORMAT = 1
KINDS = ("source", "draft", "view", "sheet", "try", "other")
PICTURE_FILE = re.compile(r"([0-9a-f]{16})\.(?:png|jpg|webp)")
MAX_STATE = 400_000
MAX_NOTE = 4_000
MAX_PICTURES = 400
MAX_STYLES = 200
STYLE_FILE = re.compile(r"([0-9a-f]{32})\.json")
EDITABLE = ("name", "character", "picked", "state")


def blank(design_id: str, now: float) -> dict:
    return {"format": FORMAT, "id": design_id, "revision": 1, "name": "", "created": now, "modified": now, "character": "", "picked": "", "state": {}, "pictures": []}


def data_of(value, key: str, limit: int) -> dict:
    """An object of the page that is kept as it is: JSON of at most `limit` characters."""
    try:
        fits = isinstance(value, dict) and len(json.dumps(value, ensure_ascii=False, allow_nan=False)) <= limit
    except (ValueError, TypeError, RecursionError):
        fits = False
    if not fits:
        raise invalid(f"{key} must be a JSON object of at most {limit} characters.")
    return value


def character_of(value) -> str:
    if value != "" and (not isinstance(value, str) or not ID.fullmatch(value)):
        raise invalid("character must be the id of a character, or empty.")
    return value


def kind_of(value) -> str:
    if value not in KINDS:
        raise invalid(f"kind must be one of {', '.join(KINDS)}.")
    return value


def picked_of(value, pictures: list[dict]) -> str:
    if value != "" and not any(picture["id"] == value for picture in pictures):
        raise invalid("picked names no picture of this design.")
    return value


def apply(record: dict, body: dict) -> None:
    """Check the editable fields of `body` and put them in `record`."""
    checks = {"name": name_of, "character": character_of, "picked": lambda value: picked_of(value, record["pictures"]), "state": lambda value: data_of(value, "state", MAX_STATE)}
    for key, check in checks.items():
        if key in body:
            record[key] = check(body[key])


def parse_record(content: bytes, design_id: str) -> dict | None:
    """The record in the content of a design file, with the keys it lacks filled in; None when it is not one this version can write."""
    try:
        data = json.loads(content.decode("utf-8"), parse_constant=no_constant)
        if not isinstance(data, dict) or whole(data["format"], "format") != FORMAT or data["id"] != design_id:
            return None
        record = {**blank(design_id, 0.0), **data}
        whole(record["revision"], "revision")
        moment(record["created"], "created"), moment(record["modified"], "modified")
        pictures = []
        for picture in objects(record["pictures"], "pictures", MAX_PICTURES):
            match = PICTURE_FILE.fullmatch(picture["file"])
            if not SHA256.fullmatch(picture["id"]) or not match or match[1] != picture["id"][:16]:
                return None
            pictures.append({**picture, "kind": kind_of(picture.get("kind", "other")), "note": data_of(picture.get("note", {}), "note", MAX_NOTE), "created": moment(picture.get("created", 0.0), "created"),
                             **{key: whole(picture.get(key, 0), key) for key in ("width", "height", "size")}})
        record["pictures"] = pictures
        # A picture that is gone says nothing; it does not make the file unreadable.
        record["picked"] = record["picked"] if any(picture["id"] == record["picked"] for picture in pictures) else ""
        apply(record, {key: record[key] for key in EDITABLE})
        return record
    except (ValueError, KeyError, TypeError, RecursionError, DetailError):
        return None


def size_of(record: dict) -> int:
    return sum(picture["size"] for picture in record["pictures"])


def unused(record: dict) -> list[dict]:
    """The drafts that were not picked: what **Remove unused drafts** removes and a backup leaves out."""
    return [picture for picture in record["pictures"] if picture["kind"] == "draft" and picture["id"] != record["picked"]]


def summary_of(record: dict) -> dict:
    shown = next((picture for picture in record["pictures"] if picture["id"] == record["picked"]), record["pictures"][-1] if record["pictures"] else None)
    return {**{key: record[key] for key in ("id", "name", "revision", "created", "modified", "character", "picked")}, "pictures": len(record["pictures"]), "size": size_of(record),
            "unused": sum(picture["size"] for picture in unused(record)), "cover": shown["id"] if shown else ""}


def item_of(record: dict) -> dict:
    return {**record, "pictures": [{key: value for key, value in picture.items() if key != "file"} for picture in record["pictures"]], "size": size_of(record)}


def style_record(value, style_id: str, created: float, modified: float) -> dict:
    """The stored form of a sent style."""
    try:
        return {"format": FORMAT, "id": style_id, "name": name_of(value.get("name") if isinstance(value, dict) else None), "created": created, "modified": modified, **style_of(value)}
    except ValueError as error:
        raise invalid(str(error)) from None


class StudioService:
    def __init__(self, home: str, characters, clock: Callable[[], float]):
        self.folder, self.styles, self.characters, self.clock = designs_folder(home), styles_folder(home), characters, clock
        self.thumbs = os.path.join(home, "thumbs", "studio")
        self.lock = asyncio.Lock()
        self.shrinking = asyncio.Semaphore(2)

    # ------------------------------------------------------------------ the folder

    def path_of(self, design_id) -> str:
        if not isinstance(design_id, str) or not ID.fullmatch(design_id):
            raise not_found("Design")
        return f"{self.folder}/{design_id}"

    def load(self, design_id) -> dict:
        path = f"{self.path_of(design_id)}/{RECORD}"
        try:
            with open(path, "rb") as file:
                record = parse_record(file.read(), design_id)
        except (FileNotFoundError, NotADirectoryError):
            raise not_found("Design") from None
        if record is None:
            raise invalid("This design file is damaged or from a newer version of MooBox LM; it is left as it is.", "design_unreadable", 409)
        return record

    def store(self, record: dict) -> None:
        folder = self.path_of(record["id"])
        try:
            content = dumps(record)
        except UnicodeEncodeError:
            raise invalid("The design holds text that is no valid Unicode.") from None
        os.makedirs(folder, exist_ok=True)
        atomic_write(f"{folder}/{RECORD}", content)

    def changed(self, record: dict, revision: bool = True) -> None:
        record["revision"] += revision
        record["modified"] = self.clock()
        self.store(record)

    async def run(self, work, write: bool = True):
        """`work()` in a thread, a change under the write lock."""
        def guarded():
            try:
                return work()
            except OSError as error:
                raise invalid(f"The folder of the Studio cannot be used: {error}", "storage_error", 500) from None
        async with self.lock if write else contextlib.nullcontext():
            return await asyncio.to_thread(guarded)

    # ------------------------------------------------------------------ designs

    async def list(self) -> dict:
        def work():
            designs, unreadable = [], []
            for name in sorted(listing(self.folder)):
                if not ID.fullmatch(name) or not os.path.isfile(f"{self.folder}/{name}/{RECORD}"):
                    continue
                try:
                    designs.append(summary_of(self.load(name)))
                except DetailError:
                    unreadable.append(name)
            return {"designs": sorted(designs, key=lambda item: -item["modified"]), "unreadable": unreadable, "folder": self.folder}
        return await self.run(work, write=False)

    async def detail(self, design_id: str) -> dict:
        return await self.run(lambda: item_of(self.load(design_id)), write=False)

    async def create(self, body: dict) -> dict:
        """A new design; with `image` of `character` it starts with a copy of that picture as the picked one."""
        source = None
        if body.get("image") is not None:
            source = await self.characters.image_file(character_of(body.get("character", "")), body["image"], False)

        def work():
            record = blank(secrets.token_hex(16), self.clock())
            apply(record, {**body, "name": body.get("name"), "picked": ""})
            try:
                if source:
                    picture = self.place(record, source, "source", {})
                    record["picked"] = picture["id"]
                self.store(record)
            except BaseException:
                shutil.rmtree(self.path_of(record["id"]), ignore_errors=True)
                raise
            return item_of(record)
        return await self.run(work)

    async def update(self, design_id: str, body: dict) -> dict:
        revision = revision_of(body)

        def work():
            record = self.load(design_id)
            check_revision(revision, record["revision"], "design")
            before = copy.deepcopy(record)
            apply(record, body)
            if record != before:
                self.changed(record)
            return item_of(record)
        return await self.run(work)

    async def delete(self, design_id: str) -> dict:
        """Remove a design with its pictures for good. A character that was saved from it keeps its own copies."""
        def work():
            record = self.load(design_id)
            path = self.path_of(design_id)
            if os.path.islink(path):
                raise invalid("The folder of this design is a link; it is left as it is.", "storage_error", 409)
            shutil.rmtree(path)
            discard(*(self.thumb_path(picture["id"]) for picture in record["pictures"]))
            return {"deleted": design_id}
        return await self.run(work)

    # ------------------------------------------------------------------ pictures

    def thumb_path(self, picture_id: str) -> str:
        return os.path.join(self.thumbs, f"{picture_id}.webp")

    def place(self, record: dict, temp: str, kind: str, note: dict) -> dict:
        """Put the image file `temp` in the design as a picture and answer it; a picture that is there already is answered as it is."""
        sha = digest_of(temp)
        try:
            extension, width, height = check_image(temp)
        except DetailError as error:
            text = str(error)
            raise invalid(f"{text[0].upper()}{text[1:]}.") from None
        if found := next((picture for picture in record["pictures"] if picture["id"][:16] == sha[:16]), None):
            return found
        if len(record["pictures"]) == MAX_PICTURES:
            raise invalid(f"A design takes at most {MAX_PICTURES} pictures; remove the drafts that are not used.", "too_many_pictures")
        folder = self.path_of(record["id"])
        os.makedirs(folder, exist_ok=True)
        file = f"{sha[:16]}.{extension}"
        previews.place(f"{folder}/{file}", temp, None)
        picture = {"id": sha, "file": file, "kind": kind, "width": width, "height": height, "size": os.path.getsize(f"{folder}/{file}"), "created": self.clock(), "note": note}
        record["pictures"].append(picture)
        return picture

    async def add_picture(self, design_id: str, fields: dict, temp: str) -> dict:
        """Add one uploaded picture. The revision stays: a picture changes nothing the page has open."""
        kind = kind_of(fields.get("kind") or "other")
        try:
            note = data_of(json.loads(fields.get("note") or "{}", parse_constant=no_constant), "note", MAX_NOTE)
        except ValueError:
            raise invalid("note must be a JSON object.") from None

        def work():
            record = self.load(design_id)
            picture = self.place(record, temp, kind, note)
            self.changed(record, revision=False)
            return {"design": item_of(record), "picture": picture["id"]}
        return await self.run(work)

    async def delete_pictures(self, design_id: str, body: dict) -> dict:
        """Remove pictures for good: the ones named in `ids`, or with `unused` every draft that was not picked."""
        ids = body.get("ids", [])
        if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids) or not isinstance(body.get("unused", False), bool):
            raise invalid("Send ids as a list of picture ids, or unused as true.")

        def work():
            record = self.load(design_id)
            gone = [picture for picture in record["pictures"] if picture["id"] in ids] + (unused(record) if body.get("unused") else [])
            if gone:
                record["pictures"] = [picture for picture in record["pictures"] if picture not in gone]
                record["picked"] = "" if any(picture["id"] == record["picked"] for picture in gone) else record["picked"]
                self.changed(record, revision=False)
                folder = self.path_of(design_id)
                discard(*(f"{folder}/{picture['file']}" for picture in gone), *(self.thumb_path(picture["id"]) for picture in gone))
            return {"design": item_of(record), "removed": [picture["id"] for picture in gone]}
        return await self.run(work)

    async def picture_file(self, design_id: str, picture_id: str, thumb: bool) -> str:
        """The path of a picture, or of its thumbnail, which is made when it is not there."""
        def work():
            found = next((picture for picture in self.load(design_id)["pictures"] if picture["id"] == picture_id), None)
            path = f"{self.path_of(design_id)}/{found['file']}" if found else ""
            if not found or os.path.islink(path) or not os.path.isfile(path):
                raise not_found("Picture")
            return path
        path = await self.run(work, write=False)
        if not thumb:
            return path
        target = self.thumb_path(picture_id)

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

    # ------------------------------------------------------------------ styles

    def read_style(self, style_id) -> dict:
        if not isinstance(style_id, str) or not ID.fullmatch(style_id):
            raise not_found("Style")
        try:
            with open(f"{self.styles}/{style_id}.json", "rb") as file:
                data = json.loads(file.read().decode("utf-8"), parse_constant=no_constant)
            return style_record(data, style_id, moment(data["created"], "created"), moment(data["modified"], "modified"))
        except (FileNotFoundError, NotADirectoryError):
            raise not_found("Style") from None
        except (ValueError, KeyError, TypeError, RecursionError, DetailError):
            raise invalid("This style file is damaged or from a newer version of MooBox LM; it is left as it is.", "style_unreadable", 409) from None

    def read_styles(self) -> tuple[list[dict], list[str]]:
        styles, unreadable = [], []
        for name in sorted(listing(self.styles)):
            if match := STYLE_FILE.fullmatch(name):
                try:
                    styles.append(self.read_style(match[1]))
                except DetailError:
                    unreadable.append(name)
        return sorted(styles, key=lambda style: (style["name"].casefold(), style["id"])), unreadable

    async def list_styles(self) -> dict:
        def work():
            styles, unreadable = self.read_styles()
            return {"styles": styles, "unreadable": unreadable}
        return await self.run(work, write=False)

    async def save_style(self, style_id: str | None, body: dict) -> dict:
        """Store a new style, or a changed one under its id. Two styles may not share a name."""
        def work():
            styles = self.read_styles()[0]
            before = self.read_style(style_id) if style_id else None
            if not before and len(styles) >= MAX_STYLES:
                raise invalid(f"The Studio keeps at most {MAX_STYLES} styles.", "too_many_styles")
            now = self.clock()
            record = style_record(body, before["id"] if before else secrets.token_hex(16), before["created"] if before else now, now)
            if any(style["name"].casefold() == record["name"].casefold() and style["id"] != record["id"] for style in styles):
                raise invalid(f"A style named {record['name']} already exists.", "name_taken", 409)
            os.makedirs(self.styles, exist_ok=True)
            atomic_write(f"{self.styles}/{record['id']}.json", dumps(record))
            return record
        return await self.run(work)

    async def delete_style(self, style_id: str) -> dict:
        """Remove a style for good. A design that used it keeps its pictures and asks for another style."""
        def work():
            self.read_style(style_id)
            os.remove(f"{self.styles}/{style_id}.json")
            return {"deleted": style_id}
        return await self.run(work)
