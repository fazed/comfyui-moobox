"""One character as a file to keep or give away: a zip with `character.json` and its images. The import takes such a file from anyone, so everything in it is checked
before anything is written. No aiohttp or ComfyUI imports."""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import os
import re
import secrets
import shutil
import zipfile

from . import previews
from .backupfiles import BROKEN, refuse, unpack
from .characterfiles import TYPES
from .characters import ENTRY_KEYS, MAX_IMAGES, TEXTS, CharacterService, apply, blank, check_image, discard, ids_of, item_of, level_of, no_constant, objects, reference, role_of
from .entries import SHA256, copy_name, invalid
from .examples import IMAGE_LIMIT
from .fsops import BAD_NAME, DEVICE
from .imagemeta import Unreadable, strip
from .sidecar import DetailError

FORMAT = "moobox-character"
VERSION = 1
RECORD = "character.json"
ENDING = ".character.zip"
IMAGE = re.compile(r"images/([0-9a-f]{16})\.(?:png|jpg|webp)")
FIELDS = ("name", "tags", "notes", *TEXTS, "proportions", "palette", "base", "outfits", "default_outfit", "loras")
MAX_UPLOAD = 1 << 30
MAX_TOTAL = 1 << 30
MAX_RECORD = 8 << 20
MAX_MEMBERS = 200
MAX_DIRECTORY = 1 << 20
MAX_FILE_NAME = 200


def broken(message: str, code: str = "invalid_character_file", status: int = 400) -> DetailError:
    return refuse(message, code, status)


def cover_of(cover: str, renamed: dict[str, str], images: list[dict]) -> str:
    """The cover under its new id; the first image when it was left out."""
    return cover and (renamed.get(cover) or (images[0]["id"] if images else ""))


# ---------------------------------------------------------------------------- export

def file_name(name: str) -> str:
    """The name of the zip: the name of the character without what some system refuses in a file name."""
    name = "".join(char if char.isprintable() else "_" for char in BAD_NAME.sub("_", name)).strip(" .")
    name = name.encode("utf-8")[:MAX_FILE_NAME].decode("utf-8", "ignore").rstrip(" .")
    return f"{'_' if DEVICE.match(name) else ''}{name or 'character'}{ENDING}"


def exported_loras(entries: list[dict]) -> list[dict]:
    """The LoRAs by file name only. Two of the same name from different folders stay two, because an import knows a LoRA by its name as well."""
    result, taken = [], set()
    for entry in entries:
        stem, extension = os.path.splitext(entry["name"].rsplit("/", 1)[-1])
        name, number = stem + extension, 2
        while name.casefold() in taken:
            name, number = f"{stem} ({number}){extension}", number + 1
        taken.add(name.casefold())
        result.append({key: entry[key] for key in ENTRY_KEYS if key in entry} | {"name": name})
    return result


def exported_image(path: str, metadata: bool) -> bytes | None:
    """The bytes of an image for the zip; None when it is missing, or its metadata cannot be taken out."""
    try:
        if os.path.islink(path) or os.path.getsize(path) > IMAGE_LIMIT:
            return None
        with open(path, "rb") as file:
            data = file.read(IMAGE_LIMIT + 1)
        if not metadata:
            data = strip(data)
    except (OSError, Unreadable):
        return None
    return data if len(data) <= IMAGE_LIMIT and previews.sniff(data[:16]) in TYPES else None


def write_archive(record: dict, folder: str, target: str, metadata: bool) -> int:
    """Write the zip and answer the number of images left out."""
    images, renamed, skipped, room = [], {}, 0, MAX_TOTAL - MAX_RECORD
    with zipfile.ZipFile(target, "w") as archive:
        for image in record["images"]:
            data = exported_image(f"{folder}/{image['file']}", metadata)
            if data is None or len(data) > room:
                skipped += 1
                continue
            sha = hashlib.sha256(data).hexdigest()
            renamed[image["id"]] = sha
            # Two images that differ in their metadata only are one image without it.
            if sha in ids_of(images):
                continue
            room -= len(data)
            # A ZipInfo of its own holds no time.
            archive.writestr(zipfile.ZipInfo(f"images/{sha[:16]}.{TYPES[previews.sniff(data[:16])]}"), data)
            images.append({"id": sha, **{key: image[key] for key in ("role", "outfit", "nsfw_level", "width", "height")}})
        character = {**{key: record[key] for key in FIELDS}, "loras": exported_loras(record["loras"]),
                     "outfits": [{key: outfit[key] for key in ("id", "name", "tags", "description", "palette")} for outfit in record["outfits"]],
                     "images": images, "cover": cover_of(record["cover"], renamed, images)}
        content = json.dumps({"format": FORMAT, "version": VERSION, "character": character}, ensure_ascii=False, indent=2)
        archive.writestr(zipfile.ZipInfo(RECORD), content.encode("utf-8"), zipfile.ZIP_DEFLATED)
    return skipped


async def export(service: CharacterService, character_id: str, metadata: bool) -> tuple[str, str, int]:
    """(temporary zip, its file name, number of images left out); the caller removes the zip."""
    target = service.fileops.detail.temp_path("character")

    def work(connection, folder):
        record = service.load(folder, character_id)
        try:
            return file_name(record["name"]), write_archive(record, folder, target, metadata)
        except BaseException:
            discard(target)
            raise
    return target, *await service.run(work, write=False)


# ---------------------------------------------------------------------------- import

def check_directory(path: str) -> None:
    """Refuse a zip whose table of contents is large before the zip module reads it into memory whole."""
    with open(path, "rb") as file:
        file.seek(max(0, os.path.getsize(path) - (1 << 16) - 22))
        tail = file.read()
    at = tail.rfind(b"PK\x05\x06")
    end = tail[at:] if at >= 0 else b""
    if len(end) < 22 or len(end) != 22 + int.from_bytes(end[20:22], "little"):
        raise broken("The file is not a zip archive.")
    # The signature is that of the form for very large archives, which gives its sizes elsewhere.
    if int.from_bytes(end[12:16], "little") > MAX_DIRECTORY or tail[max(0, at - 20):at][:4] == b"PK\x06\x07":
        raise broken("The archive holds too many files.")


def members_of(archive: zipfile.ZipFile) -> dict[str, zipfile.ZipInfo]:
    """The members an import may read, by their exact names; anything else in the archive is never opened."""
    infos = archive.infolist()
    if len(infos) > MAX_MEMBERS:
        raise broken("The archive holds too many files.")
    if any(info.flag_bits & 0x1 for info in infos):
        raise broken("The archive is encrypted.")
    found = [info for info in infos if info.filename == RECORD or IMAGE.fullmatch(info.filename)]
    if any(info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED) for info in found):
        raise broken("The archive is compressed in a way that is not supported.")
    if len({info.filename for info in found}) != len(found):
        raise broken("The archive holds a file twice.")
    return {info.filename: info for info in found}


def parse(content: bytes) -> dict:
    """The character in character.json."""
    try:
        data = json.loads(content.decode("utf-8"), parse_constant=no_constant)
    except (ValueError, RecursionError):
        raise broken(f"{RECORD} is not valid JSON.") from None
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise broken("This file holds no MooBox character.")
    version = data.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1 or not isinstance(data.get("character"), dict):
        raise broken("The character file is damaged.")
    if version > VERSION:
        raise broken("This character was made by a newer version of MooBox LM.", "character_too_new")
    return data["character"]


def read_fields(character: dict) -> tuple[dict, list[dict]]:
    """A record with the checked fields, and the images as listed with theirs: id, role, outfit, nsfw_level and cover."""
    body = {key: character[key] for key in FIELDS if key in character}
    if isinstance(body.get("loras"), list):
        # A folder in a name is one of another system.
        body["loras"] = [{**entry, "name": entry["name"].replace("\\", "/").rsplit("/", 1)[-1]} if isinstance(entry, dict) and isinstance(entry.get("name"), str) else entry
                         for entry in body["loras"]]
    record = blank("", 0.0)
    apply(record, {**body, "name": body.get("name")})
    images = []
    for image in objects(character.get("images", []), "images", MAX_IMAGES):
        if not isinstance(image.get("id"), str) or not SHA256.fullmatch(image["id"]):
            raise invalid("The id of an image must be 64 hex characters.")
        images.append({"id": image["id"], "role": role_of(image.get("role", "other")), "outfit": reference(image.get("outfit"), "outfit", ids_of(record["outfits"])),
                       "nsfw_level": level_of(image.get("nsfw_level", 0))})
    if len(ids_of(images)) != len(images):
        raise invalid("images must name every image of the character once.")
    record["cover"] = reference(character.get("cover"), "cover", ids_of(images))
    return record, images


def read_archive(path: str, staging: str) -> tuple[dict, list[tuple[dict, str, str]], list[str]]:
    """(record, (image, extension, its file in `staging`) each, the images left out with the reason). Only bytes that were really read count for the limits."""
    check_directory(path)
    os.makedirs(staging)
    try:
        archive = zipfile.ZipFile(path)
    except (*BROKEN, OSError):
        raise broken("The file is not a zip archive.") from None
    with archive:
        members = members_of(archive)
        if RECORD not in members:
            raise broken("This file holds no MooBox character.")
        target = f"{staging}/record"
        try:
            total, _ = unpack(archive, members[RECORD], target, MAX_RECORD)
        except BROKEN:
            raise broken(f"{RECORD} cannot be read.") from None
        if total > MAX_RECORD:
            raise broken(f"{RECORD} is too large.", "too_large", 413)
        with open(target, "rb") as file:
            record, listed = read_fields(parse(file.read()))
        names = {IMAGE.fullmatch(name)[1]: name for name in members if name != RECORD}
        images, errors, renamed = [], [], {}
        for number, image in enumerate(listed):
            name = names.get(image["id"][:16])
            if name is None:
                errors.append(f"{image['id'][:16]}: the image is not in the file")
                continue
            label, target = name.partition("/")[2], f"{staging}/{number}"
            try:
                size, sha = unpack(archive, members[name], target, min(IMAGE_LIMIT, MAX_TOTAL - total))
            except BROKEN:
                size, sha = 0, ""
            # A member that broke off halfway counts for what came out of it.
            total += os.path.getsize(target) if os.path.exists(target) else 0
            if total > MAX_TOTAL:
                raise broken("The character file is larger than 1 GiB.", "too_large", 413)
            try:
                if not sha:
                    raise invalid("the image cannot be read")
                # One that is too large was cut off above the limit, so its size still says so.
                extension, width, height = check_image(target)
            except DetailError as error:
                errors.append(f"{label}: {error}")
                discard(target)
                continue
            renamed[image["id"]] = sha
            # The file name holds the first 16 characters, so two images may not share those either.
            if any(other["id"][:16] == sha[:16] for other, _, _ in images):
                errors.append(f"{label}: this image is already in the character")
                continue
            images.append(({**image, "id": sha, "width": width, "height": height, "size": size}, extension, target))
    record["cover"] = cover_of(record["cover"], renamed, [image for image, _, _ in images])
    return record, images, errors


async def import_archive(service: CharacterService, path: str) -> dict:
    """Make a new character of an uploaded zip. After a failure nothing of it is left."""
    staging = service.fileops.detail.temp_path("character-import")
    try:
        try:
            read, images, errors = await asyncio.to_thread(read_archive, path, staging)
        except OSError as error:
            raise invalid(f"The character file could not be unpacked: {error}", "storage_error", 500) from None

        def work(connection, folder):
            names = {record["name"].casefold() for record in service.read_all(folder)[0]}
            record = {**read, "id": secrets.token_hex(16), "created": service.clock(), "modified": service.clock(), "name": copy_name(read["name"], names) if read["name"].casefold() in names else read["name"]}
            made: list[str] = []
            try:
                for image, extension, source in images:
                    file = f"{record['id']}_{image['id'][:16]}.{extension}"
                    os.makedirs(folder, exist_ok=True)
                    made.append(f"{folder}/{file}")
                    previews.place(made[-1], source, None)
                    record["images"].append({**image, "file": file})
                item = item_of(record, connection)
                service.store(folder, record)
            except BaseException:
                discard(*made)
                raise
            return {"character": item, "errors": errors}
        return await service.run(work)
    finally:
        with contextlib.suppress(OSError):
            await asyncio.to_thread(shutil.rmtree, staging)
