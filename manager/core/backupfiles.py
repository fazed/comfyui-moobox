"""The recipe, character and Studio files in a backup: which files go in, the check of their names in an archive of unknown origin, and putting them back.
No aiohttp or ComfyUI imports."""
from __future__ import annotations

import hashlib
import json
import os
import struct
import zipfile
import zlib
from collections.abc import Callable
from dataclasses import dataclass

from . import previews
from .characterfiles import ID as ID_32
from .characters import IMAGE_FILE, RECORD_FILE, no_constant, parse_record
from .entries import moment
from .fsops import fold, listing, valid_segment
from .recipes import ID, MEDIA, SUFFIX, find_media, read_object
from .sidecar import DetailError, atomic_write, dumps
from .studio import MAX_STYLES, PICTURE_FILE, STYLE_FILE, style_record, unused
from .studio import parse_record as parse_design
from .studiofiles import RECORD

RECIPES, CHARACTERS, DESIGNS, STYLES = "recipes/", "characters/", "designs/", "styles/"
MAX_RECORD = 32 << 20
MAX_PATH = 1000
BLOCK = 1 << 20
# What the zip module raises on an archive that is damaged or made to mislead.
BROKEN = (zipfile.BadZipFile, zlib.error, struct.error, EOFError, ValueError, RuntimeError)


def refuse(message: str, code: str = "invalid_backup", status: int = 400) -> DetailError:
    return DetailError(code, message, status)


@dataclass(frozen=True)
class Member:
    """A file for a backup, or one taken out of it: its name in the archive and where it is on disk."""
    path: str
    kind: str
    source: str
    size: int = 0

    @property
    def is_record(self) -> bool:
        return self.path.endswith(".json")


def unpack(archive: zipfile.ZipFile, info: zipfile.ZipInfo, target: str, limit: int) -> tuple[int, str]:
    """Copy one member in blocks and answer its real size and sha256. Above `limit` bytes it stops, and the size it answers is larger than that. Raises BROKEN."""
    digest, size = hashlib.sha256(), 0
    try:
        member = archive.open(info)
    except OSError as error:
        # An offset before the start of the file, not a disk that fails.
        raise zipfile.BadZipFile(str(error)) from None
    with member as source, open(target, "wb") as out:
        while size <= limit and (block := source.read(BLOCK)):
            size += len(block)
            digest.update(block)
            out.write(block)
    return size, digest.hexdigest()


# ---------------------------------------------------------------------------- names

def recipe_name(path: str) -> tuple[str, str] | None:
    """(folder below the recipes root, file name) of a member, None unless every part may be used as a name on any system."""
    if not path.startswith(RECIPES):
        return None
    folder, _, name = path[len(RECIPES):].rpartition("/")
    try:
        fits = len(path) <= MAX_PATH and all(len(part.encode("utf-8")) <= 255 for part in path.split("/"))
    except UnicodeEncodeError:
        return None
    return (folder, name) if fits and all(part == part.strip() and valid_segment(part) for part in path.split("/")) else None


def recipe_id(name: str) -> str | None:
    """The id in the name of a recipe file or of its media file."""
    if name.endswith(SUFFIX):
        stem = name[:-len(SUFFIX)]
    else:
        stem, extension = os.path.splitext(name)
        if extension.casefold() not in MEDIA:
            return None
    return stem if ID.fullmatch(stem) else None


def design_name(path: str) -> tuple[str, str] | None:
    """(design id, file name) of a member of a design: its record or one of its pictures."""
    parts = path.split("/")
    if len(parts) != 3 or parts[0] != DESIGNS[:-1] or not ID_32.fullmatch(parts[1]) or not (parts[2] == RECORD or PICTURE_FILE.fullmatch(parts[2])):
        return None
    return parts[1], parts[2]


def style_id(path: str) -> str | None:
    match = STYLE_FILE.fullmatch(path[len(STYLES):]) if path.startswith(STYLES) else None
    return match[1] if match else None


def check_members(files: list[dict]) -> None:
    """Refuse a manifest with a recipe, character, design or style member under a name of another shape, or a picture without its record."""
    records: dict[str, set] = {"recipe": set(), "character": set(), "design": set(), "style": set()}
    belong: dict[str, list] = {"recipe": [], "character": [], "design": []}
    for entry in files:
        path, kind = entry["path"], entry["kind"]
        if kind == "recipe":
            parts = recipe_name(path)
            found = recipe_id(parts[1]) if parts else None
            owner = (parts[0], found.casefold()) if found else None
        elif kind == "character":
            name = path[len(CHARACTERS):] if path.startswith(CHARACTERS) else ""
            match = RECORD_FILE.fullmatch(name) or IMAGE_FILE.fullmatch(name)
            owner = match[1] if match else None
        elif kind == "design":
            owner = (design_name(path) or (None,))[0]
        elif kind == "style":
            owner = style_id(path)
        else:
            continue
        if not own_image(path, entry["sha256"]):
            raise refuse(f"{path} holds another image than its name says.")
        if owner is None:
            raise refuse(f"{path} is not a valid name for a {kind} member.")
        if path.endswith(".json"):
            records[kind].add(owner)
        else:
            belong[kind].append(owner)
    if any(not set(owners) <= records[kind] for kind, owners in belong.items()):
        raise refuse("The backup holds a picture without its recipe, character or design.")
    if len(records["style"]) > MAX_STYLES:
        raise refuse(f"The backup holds more than {MAX_STYLES} styles.")
    count = sum(entry["kind"] == "recipe" and entry["path"].endswith(SUFFIX) for entry in files)
    if len({owner[1] for owner in records["recipe"]}) != count or len(set(belong["recipe"])) != len(belong["recipe"]):
        raise refuse("The backup holds a recipe twice.")


def valid_record(member: Member, content: bytes) -> bool:
    """False for a record that would be listed as damaged once it is put back."""
    if member.kind == "character":
        return parse_record(content, member.path[len(CHARACTERS):][:32]) is not None
    if member.kind == "design":
        return parse_design(content, design_name(member.path)[0]) is not None
    if member.kind == "style":
        return valid_style(content, style_id(member.path))
    try:
        return isinstance(json.loads(content.decode("utf-8")), dict)
    except (ValueError, RecursionError):
        return False


def valid_style(content: bytes, found: str) -> bool:
    """True for a style file that the Studio lists."""
    try:
        data = json.loads(content.decode("utf-8"), parse_constant=no_constant)
        style_record(data, found, moment(data["created"], "created"), moment(data["modified"], "modified"))
    except (ValueError, KeyError, TypeError, RecursionError, DetailError):
        return False
    return True


def own_image(path: str, sha256: str) -> bool:
    """The name of a character image or of a picture of a design holds the start of the image's hash; True for every other file."""
    name = path.rpartition("/")[2]
    if path.startswith(DESIGNS):
        match = PICTURE_FILE.fullmatch(name)
        return match is None or sha256.startswith(match[1])
    match = IMAGE_FILE.fullmatch(name) if path.startswith(CHARACTERS) else None
    return match is None or sha256.startswith(match[2])


def packed(content: bytes, design_id: str) -> bytes | None:
    """The record of a design as it goes into a backup: without the drafts that were not picked, whose pictures stay out. None for a record the Studio cannot read."""
    record = parse_design(content, design_id)
    if record is None:
        return None
    left = unused(record)
    if not left:
        return content
    return dumps({**record, "pictures": [picture for picture in record["pictures"] if picture not in left]})


# ---------------------------------------------------------------------------- what goes in

def size_of(path: str) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def collect(recipes_root: str | None, characters_root: str, walk: Callable) -> tuple[list[Member], list[Member], int]:
    """The records of every recipe and character, their pictures, and the number of files whose names cannot go into an archive that
    any system can restore. Every image of a character goes in, also one that only an older workflow names. Of a recipe id that is there twice the first counts, as in the recipe scan."""
    records, media, unusable, seen = [], [], 0, set()

    def add(target: list, path: str, kind: str, source: str) -> None:
        target.append(Member(path, kind, source, size_of(source)))
    names = listing(characters_root)
    present = {match[1] for name in names if (match := RECORD_FILE.fullmatch(name))}
    for name in sorted(names):
        match = RECORD_FILE.fullmatch(name) or IMAGE_FILE.fullmatch(name)
        if match and match[1] in present:
            add(records if match.re is RECORD_FILE else media, CHARACTERS + name, "character", f"{characters_root}/{name}")
    for directory, folder, names in walk(recipes_root) if recipes_root and os.path.isdir(recipes_root) else ():
        for name in names:
            found = recipe_id(name) if name.endswith(SUFFIX) else None
            if found is None or found.casefold() in seen or not os.path.isfile(f"{directory}/{name}"):
                continue
            base = f"{RECIPES}{folder}/" if folder else RECIPES
            if recipe_name(base + name) is None:
                unusable += 1
                continue
            seen.add(found.casefold())
            add(records, base + name, "recipe", f"{directory}/{name}")
            picture = find_media(directory, found, names)
            if picture:
                add(media, base + os.path.basename(picture), "recipe", picture)
    return records, media, unusable


def regular(path: str) -> bool:
    return os.path.isfile(path) and not os.path.islink(path)


def collect_studio(designs_root: str, styles_root: str) -> tuple[list[Member], list[Member]]:
    """The records of every design and style of the Studio and the pictures the designs name, without the drafts that were not picked. A link is never followed."""
    records, media = [], []
    for name in sorted(listing(designs_root)):
        folder = f"{designs_root}/{name}"
        if not ID_32.fullmatch(name) or os.path.islink(folder) or not regular(f"{folder}/{RECORD}"):
            continue
        try:
            with open(f"{folder}/{RECORD}", "rb") as file:
                content = packed(file.read(MAX_RECORD + 1), name)
        except OSError:
            content = None
        # A record that cannot be read is counted as left out when the backup is made.
        record = parse_design(content, name) if content else None
        records.append(Member(f"{DESIGNS}{name}/{RECORD}", "design", f"{folder}/{RECORD}", len(content) if content else size_of(f"{folder}/{RECORD}")))
        for picture in record["pictures"] if record else ():
            if regular(f"{folder}/{picture['file']}"):
                media.append(Member(f"{DESIGNS}{name}/{picture['file']}", "design", f"{folder}/{picture['file']}", size_of(f"{folder}/{picture['file']}")))
    for name in sorted(listing(styles_root)):
        if STYLE_FILE.fullmatch(name) and regular(f"{styles_root}/{name}"):
            records.append(Member(STYLES + name, "style", f"{styles_root}/{name}", size_of(f"{styles_root}/{name}")))
    return records, media


# ---------------------------------------------------------------------------- putting back

@dataclass
class Restored:
    recipes: int = 0
    characters: int = 0
    designs: int = 0
    styles: int = 0
    files: int = 0
    skipped: int = 0


def usable(root: str | None) -> bool:
    """True when the folder is there or could be made."""
    if not root:
        return False
    try:
        os.makedirs(root, exist_ok=True)
    except OSError:
        return False
    return True


def below(root: str, directory: str) -> bool:
    """True when the directory lies in the root, also after following the links in its path; a part that does not exist yet counts as written."""
    real_root, real = (os.path.normcase(os.path.realpath(path)) for path in (root, directory))
    return real == real_root or real.startswith(real_root.rstrip(os.sep) + os.sep)


def restore_recipes(members: list[Member], root: str | None, walk: Callable, done: Restored) -> None:
    """Put the recipes back in their folders; one that is now in another folder is replaced there. A recipe that is not in the backup stays."""
    if not members:
        return
    if not usable(root):
        done.skipped += len(members)
        return
    places: dict[str, str] = {}
    for directory, folder, names in walk(root):
        for name in names:
            found = recipe_id(name) if name.endswith(SUFFIX) else None
            if found:
                places.setdefault(found.casefold(), folder)
    groups: dict[str, list[Member]] = {}
    for member in members:
        groups.setdefault(recipe_id(member.path.rpartition("/")[2]).casefold(), []).append(member)
    for key, group in groups.items():
        listed = recipe_name(group[0].path)[0]
        folder = places.get(key, listed)
        directory = f"{root}/{folder}" if folder else root
        if not below(root, directory):
            done.skipped += len(group)
            continue
        os.makedirs(directory, exist_ok=True)
        # The picture first: a record never names one that is still to come.
        for member in sorted(group, key=lambda item: item.is_record):
            name = member.path.rpartition("/")[2]
            if member.is_record:
                record = read_object(member.source)
                if folder != listed and "folder" in record:
                    atomic_write(f"{directory}/{name}", json.dumps({**record, "folder": folder}, indent=2).encode())
                else:
                    previews.place(f"{directory}/{name}", member.source, None)
            else:
                previews.place(f"{directory}/{name}", member.source, None)
                # A recipe has one picture; the one it had under another extension would be found before this one.
                for other in listing(directory):
                    if not other.endswith(SUFFIX) and (recipe_id(other) or "").casefold() == key and fold(other) != fold(name):
                        os.remove(f"{directory}/{other}")
            done.files += 1
        done.recipes += 1


def restore_characters(members: list[Member], root: str, done: Restored) -> None:
    """Put the characters back, the images before the record that names them. A character that is not in the backup stays, and so do the other images of one that is."""
    if not members:
        return
    if not usable(root):
        done.skipped += len(members)
        return
    for member in sorted(members, key=lambda item: item.is_record):
        previews.place(f"{root}/{member.path[len(CHARACTERS):]}", member.source, None)
        done.files += 1
        done.characters += member.is_record


def restore_designs(members: list[Member], root: str, done: Restored) -> None:
    """Put the designs back, each in its folder and the pictures before the record. A design that is not in the backup stays, and so do the other pictures of one that is.
    The record names only pictures that are there: one that had no place in the backup is taken out of it."""
    groups: dict[str, list[Member]] = {}
    for member in members:
        groups.setdefault(design_name(member.path)[0], []).append(member)
    if groups and not usable(root):
        done.skipped += len(members)
        return
    for design_id, group in groups.items():
        folder = f"{root}/{design_id}"
        if os.path.islink(folder) or not below(root, folder):
            done.skipped += len(group)
            continue
        os.makedirs(folder, exist_ok=True)
        for member in sorted(group, key=lambda item: item.is_record):
            target = f"{folder}/{member.path.rpartition('/')[2]}"
            if member.is_record:
                with open(member.source, "rb") as file:
                    record = parse_design(file.read(), design_id)
                present = [picture for picture in record["pictures"] if regular(f"{folder}/{picture['file']}")]
                if len(present) != len(record["pictures"]):
                    picked = record["picked"] if any(picture["id"] == record["picked"] for picture in present) else ""
                    atomic_write(target, dumps({**record, "pictures": present, "picked": picked}))
                else:
                    previews.place(target, member.source, None)
            else:
                previews.place(target, member.source, None)
            done.files += 1
        done.designs += 1


def restore_styles(members: list[Member], root: str, done: Restored) -> None:
    """Put the styles back. A style that is not in the backup stays."""
    if not members:
        return
    if not usable(root):
        done.skipped += len(members)
        return
    for member in members:
        previews.place(f"{root}/{member.path[len(STYLES):]}", member.source, None)
        done.files += 1
        done.styles += 1
