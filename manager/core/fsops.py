"""Path validation, companions and safe renames for the file operations. No ComfyUI imports."""
from __future__ import annotations

import os
import re
import shutil
import sys
from collections.abc import Callable
from dataclasses import dataclass, field

from .library import MODEL_EXTENSIONS, is_model
from .sidecar import DetailError, Layout, companion_dir, owned_names

WINDOWS = sys.platform == "win32"
STAGING = ".lm-pending-delete"
STAGED_SUFFIX = ".lmtrash"
PART_SUFFIX = ".moobox-part"
DEVICE = re.compile(r"^(con|prn|aux|nul|com[1-9]|lpt[1-9])(\..*)?$", re.I)
BAD_NAME = re.compile(r'[/\\:*?"<>|\x00-\x1f\x7f]')
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
MAX_WINDOWS_PATH = 260

# Called before every rename of a model or companion; tests use it to create a clash between check and rename.
rename_hook: Callable[[str, str], None] | None = None


def error(code: str, message: str, status: int = 400) -> DetailError:
    return DetailError(code, message, status)


def fold(text: str) -> str:
    return text.casefold() if WINDOWS else text


def validate_path(value, roots: list[str], *, strict: bool = True, model: bool = False, windows: bool = WINDOWS) -> tuple[str, str]:
    """(normalised path, the root it lies below). Steps 1-4, are pure string work; nothing touches the file system."""
    if not isinstance(value, str):
        raise error("invalid_parameter", "A path must be text.")
    if not value or CONTROL.search(value):
        raise error("invalid_path", "The path is empty or holds control characters.")
    path = value.replace("\\", "/")
    if path.startswith(("//?/", "//./")):
        raise error("invalid_path", "Device paths are not accepted.")
    unc = path.startswith("//")
    drive = re.match(r"^[A-Za-z]:(?=/)", path)
    if ":" in path.replace(drive.group(0), "", 1) if drive else ":" in path:
        raise error("invalid_path", "The path holds a colon or is relative to a drive.")
    if windows:
        if not (drive or unc):
            raise error("invalid_path", "The path must be absolute.")
    elif not path.startswith("/"):
        raise error("invalid_path", "The path must be absolute.")
    path = re.sub(r"(?<!^)/{2,}", "/", path) if unc else re.sub(r"/{2,}", "/", path)
    if len(path) > 1:
        path = path.rstrip("/") or "/"
    segments = [part for part in path.split("/") if part]
    for part in segments:
        if part in (".", ".."):
            raise error("invalid_path", "Dot segments are not accepted.")
        if part.endswith((" ", ".")):
            raise error("invalid_path", "A name must not end in a space or a dot.")
    key = path.casefold() if windows else path
    for root in roots:
        root_key = root.casefold() if windows else root
        if key == root_key or key.startswith(root_key.rstrip("/") + "/"):
            if strict and key == root_key:
                continue
            below = path[len(root.rstrip("/")) + 1:]
            if any(part.startswith(".") for part in below.split("/") if part):
                raise error("invalid_path", "Hidden names are not accepted.")
            return path, root
    raise error("outside_roots", "The path is not inside a library folder.")


def validate_model_path(value, roots: list[str]) -> tuple[str, str]:
    path, root = validate_path(value, roots, model=True)
    if not is_model(os.path.basename(path), True):
        raise error("invalid_extension", "Only model files can be handled here.")
    return path, root


def validate_name(value) -> str:
    """A request-supplied name: 1-200 characters, no reserved characters, not hidden, not a device name."""
    if not isinstance(value, str):
        raise error("invalid_parameter", "The name must be text.")
    name = value.strip()
    if not 1 <= len(name) <= 200 or BAD_NAME.search(name) or name.startswith(".") or name.endswith((".", " ")) or name in (".", "..") or DEVICE.match(name):
        raise error("invalid_name", "This name is not allowed.")
    return name


def valid_segment(name: str) -> bool:
    try:
        validate_name(name)
        return True
    except DetailError:
        return False


# ---------------------------------------------------------------------------- companions

@dataclass
class Companions:
    owned: list[str] = field(default_factory=list)
    foreign: list[str] = field(default_factory=list)


def listing(directory: str) -> list[str]:
    try:
        return os.listdir(directory)
    except OSError:
        return []


def owned_among(names: list[str], stem: str) -> list[str]:
    """The owned companions of a stem among `names`: the stem as the file system compares it, the suffix in any case (`b.PREVIEW.PNG`)."""
    return [entry for candidate in owned_names(stem) for entry in names
            if len(entry) == len(candidate) and fold(entry[:len(stem)]) == fold(stem) and entry[len(stem):].casefold() == candidate[len(stem):].casefold()]


def companions(model_path: str, names: list[str] | None = None, holds: Callable[[str], bool] | None = None) -> Companions:
    """Owned and foreign companions that exist next to a model; a file belongs to the model with the longest stem.
    `holds` names the files that are items themselves and never companions: model files unless a file library passes its own test."""
    directory, name = os.path.split(model_path)
    stem = os.path.splitext(name)[0]
    names = listing(directory) if names is None else names
    holds = holds or (lambda entry: is_model(entry, True))
    stems = {os.path.splitext(entry)[0] for entry in names if holds(entry)}
    longer = [other for other in stems if len(other) > len(stem) and fold(other).startswith(fold(stem) + ".")]
    taken = {fold(entry) for other in longer for entry in [*owned_among(names, other), f"{other}.civitai.info"]}
    result = Companions()
    owned = set(owned_among(names, stem))
    result.owned = [entry for entry in owned_among(names, stem) if fold(entry) not in taken]
    prefix = fold(stem) + "."
    for entry in names:
        lower = fold(entry)
        if entry in owned or fold(entry) in taken or not lower.startswith(prefix) or holds(entry) or entry == name:
            continue
        extension = entry[len(stem) + 1:]
        if "." not in extension or lower == fold(f"{stem}.civitai.info"):
            result.foreign.append(entry)
    return result


def owned_in(directory: str, model_path: str, holds: Callable[[str], bool] | None = None) -> list[str]:
    """Names of the owned companions of a model in `directory`, its own or its mirror directory. A mirror holds no item files,
    so the longest-stem rule takes the items of the model's own directory."""
    model_dir, name = os.path.split(model_path)
    names = listing(directory)
    if fold(directory) != fold(model_dir):
        test = holds or (lambda entry: is_model(entry, True))
        names += [entry for entry in listing(model_dir) if test(entry)]
    return companions(f"{directory}/{name}", names, holds).owned


def owned_paths(model_path: str, layout: Layout, holds: Callable[[str], bool] | None = None) -> list[str]:
    """Full paths of the owned companions of a model where the layout keeps them; in centralized mode also those still next to the model that
    the mirror lacks."""
    directory = os.path.dirname(model_path)
    mirror = companion_dir(model_path, layout)
    if mirror == directory:
        return [f"{directory}/{entry}" for entry in companions(model_path, holds=holds).owned]
    found = [f"{mirror}/{entry}" for entry in owned_in(mirror, model_path, holds)]
    have = {fold(os.path.basename(path)) for path in found}
    return found + [f"{directory}/{entry}" for entry in owned_in(directory, model_path, holds) if fold(entry) not in have]


def remove_empty(directory: str, stop: str) -> None:
    """Remove a directory and its parents while they are empty, up to and not including `stop`."""
    while fold(directory).startswith(fold(stop).rstrip("/") + "/"):
        try:
            os.rmdir(directory)
        except OSError:
            return
        directory = os.path.dirname(directory)


# ---------------------------------------------------------------------------- renames

def exists_fold(directory: str, name: str, names: list[str] | None = None) -> bool:
    names = listing(directory) if names is None else names
    return fold(name) in {fold(entry) for entry in names}


def rename_noreplace(source: str, target: str) -> None:
    """Rename without ever replacing an existing target."""
    if rename_hook:
        rename_hook(source, target)
    if WINDOWS or os.path.isdir(source):
        if os.path.lexists(target) and fold(source) != fold(target):
            raise error("target_exists", "The target name is taken.", 409)
        os.rename(source, target)
        return
    try:
        os.link(source, target, follow_symlinks=False)
    except FileExistsError:
        raise error("target_exists", "The target name is taken.", 409) from None
    except OSError:
        if os.path.lexists(target):
            raise error("target_exists", "The target name is taken.", 409) from None
        os.rename(source, target)
        return
    os.unlink(source)


def is_cross_device(exc: OSError) -> bool:
    return getattr(exc, "winerror", None) == 17 or exc.errno == 18


def move_file(source: str, target: str) -> None:
    """Rename; across volumes copy to a hidden part file, verify the byte count, keep the modification time, rename, then unlink."""
    try:
        rename_noreplace(source, target)
        return
    except DetailError:
        raise
    except OSError as exc:
        if not is_cross_device(exc):
            raise
    if os.path.islink(source):
        raise error("symlink", "A link cannot be moved across volumes.")
    part = os.path.join(os.path.dirname(target), f".{os.path.basename(target)}{PART_SUFFIX}")
    stat = os.stat(source)
    try:
        shutil.copyfile(source, part)
        with open(part, "rb+") as file:
            file.flush()
            os.fsync(file.fileno())
        if os.path.getsize(part) != stat.st_size:
            raise OSError("The copy has a different size.")
        os.utime(part, ns=(stat.st_atime_ns, stat.st_mtime_ns))
        rename_noreplace(part, target)
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise
    os.unlink(source)


def long_path(path: str) -> bool:
    return WINDOWS and len(path) >= MAX_WINDOWS_PATH


def lstat_size(path: str) -> int:
    try:
        return os.lstat(path).st_size
    except OSError:
        return 0


def reference(roots: dict[str, list[str]], path: str) -> str | None:
    """`<library>:<relative path>` of an absolute path below a root, or None."""
    folded = path.replace("\\", "/").casefold()
    for name, group in roots.items():
        for root in group:
            if folded.startswith(root.casefold().rstrip("/") + "/"):
                return f"{name}:{path.replace(chr(92), '/')[len(root.rstrip('/')) + 1:]}"
    return None


def resolve_reference(roots: dict[str, list[str]], value: str) -> str:
    """The absolute path of a `<library>:<relative path>`, below the root that holds the file (else the first root); any other value
    comes back unchanged."""
    library, colon, relative = value.partition(":")
    if not colon or not roots.get(library) or "\\" in relative or any(part in ("", ".", "..") for part in relative.split("/")):
        return value
    paths = [f"{root.rstrip('/')}/{relative}" for root in roots[library]]
    return next((path for path in paths if os.path.isfile(path)), paths[0])
