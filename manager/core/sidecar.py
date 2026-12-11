"""Where a model's sidecar and preview live and reading and atomically writing `<stem>.metadata.json`.
This is the only module that knows the layout. No ComfyUI imports."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import threading
import time
from dataclasses import dataclass, field

RENAME_RETRY_SECONDS = 1.0
WINDOWS = sys.platform == "win32"
SIDECAR_SUFFIX = ".metadata.json"
# The still of a video preview, for the <img> of the node pickers; last, so the manager keeps showing the video.
POSTER_SUFFIX = ".poster.jpeg"
PREVIEW_SUFFIXES = (".preview.jpeg", ".preview.jpg", ".preview.png", ".preview.webp", ".jpeg", ".jpg", ".png", ".webp",
                    ".preview.gif", ".gif", ".preview.mp4", ".mp4", ".preview.webm", ".webm", POSTER_SUFFIX)
VIDEO_SUFFIXES = (".mp4", ".webm")
MODES = ("alongside", "centralized")
MARKER = "moobox-sidecars.json"
MARKER_APP = "moobox-lm"
# In a model root: the key of its mirror folder, so that every OS that reaches the root by another path finds the same mirror.
ROOT_FILE = ".moobox-root.json"
KEY_PATTERN = r"(?!\.\.?$)[A-Za-z0-9._-]{1,49}"
PORTABLE_KEY = re.compile(KEY_PATTERN)
DEFAULT_FOLDER = "sidecars"
PACK_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONTROL = re.compile(r"[\x00-\x1f\x7f]")
KEY_CHARACTER = re.compile(r"[^A-Za-z0-9._-]")
MARKER_LOCK = threading.Lock()


class DetailError(Exception):
    """An error that becomes a JSON answer: code, message and HTTP status."""

    def __init__(self, code: str, message: str, status: int = 400):
        super().__init__(message)
        self.code = code
        self.status = status


# ---------------------------------------------------------------------------- layout

@dataclass(frozen=True)
class Layout:
    """The effective mode, the central folder and the (library, root) pairs; built from the settings and roots by the caller and passed down.
    `keys` maps a (library, root) pair to the key of its root file; a pair without one uses `root_key`."""
    mode: str
    central: str
    roots: tuple[tuple[str, str], ...] = ()
    folded: bool = WINDOWS
    keys: dict[tuple[str, str], str] = field(default_factory=dict, hash=False)

    @property
    def centralized(self) -> bool:
        return self.mode == "centralized"


def comparison_key(path: str, folded: bool = WINDOWS) -> str:
    key = path.replace("\\", "/")
    return key.lower() if folded else key


def root_key(root: str, folded: bool = WINDOWS) -> str:
    """`<last segment, cleaned, at most 40 characters>-<8 hex of the SHA-256 of the root's comparison key>`."""
    name = KEY_CHARACTER.sub("_", root.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1])[:40]
    return f"{name}-{hashlib.sha256(comparison_key(root, folded).encode('utf-8')).hexdigest()[:8]}"


def inside(path: str, folder: str, folded: bool = WINDOWS) -> bool:
    key, base = comparison_key(path, folded).rstrip("/"), comparison_key(folder, folded).rstrip("/")
    return key == base or key.startswith(base + "/")


def owner(path: str, layout: Layout) -> tuple[str, str] | None:
    """(library, root) of the longest root that the path equals or lies below."""
    found = None
    for library, root in layout.roots:
        if inside(path, root, layout.folded) and (found is None or len(root) > len(found[1])):
            found = (library, root)
    return found


def mirror_key(library: str, root: str, layout: Layout) -> str:
    return layout.keys.get((library, root)) or root_key(root, layout.folded)


def mirror_base(library: str, root: str, layout: Layout) -> str:
    return f"{layout.central}/{library}/{mirror_key(library, root, layout)}"


def mirror_of(directory: str, layout: Layout) -> str | None:
    """The mirror directory of a model directory in centralized mode; None in alongside mode or outside every root."""
    if not layout.centralized:
        return None
    found = owner(directory, layout)
    if found is None:
        return None
    library, root = found
    below = directory.replace("\\", "/")[len(root.rstrip("/")):].strip("/")
    base = mirror_base(library, root, layout)
    return f"{base}/{below}" if below else base


def mirror_root(directory: str, layout: Layout) -> str | None:
    """`<central>/<library>/<root key>` of a model directory in centralized mode, the folder an emptied mirror is removed up to."""
    found = owner(directory, layout) if layout.centralized else None
    return mirror_base(*found, layout) if found else None


def companion_dir(model_path: str, layout: Layout) -> str:
    directory = os.path.dirname(model_path)
    return mirror_of(directory, layout) or directory


def companion_dirs(model_path: str, layout: Layout) -> list[str]:
    """Where the owned companions of a model are looked for: the companion directory, then in centralized mode the model's own."""
    directory = os.path.dirname(model_path)
    mirror = mirror_of(directory, layout)
    return [mirror, directory] if mirror else [directory]


def fallback_dir(model_path: str, layout: Layout) -> str | None:
    """The directory read when the mirror lacks a file; None in alongside mode."""
    directory = os.path.dirname(model_path)
    return directory if mirror_of(directory, layout) else None


def model_dir_of(mirror: str, layout: Layout) -> str | None:
    """The model directory a mirror directory belongs to; None for a path outside the mirror tree of the current roots."""
    for library, root in layout.roots:
        base = mirror_base(library, root, layout)
        if inside(mirror, base, layout.folded):
            below = mirror.replace("\\", "/").rstrip("/")[len(base):].strip("/")
            return f"{root}/{below}" if below else root
    return None


def companion_path(model_path: str, suffix: str, layout: Layout) -> str:
    mirror = mirror_of(os.path.dirname(model_path), layout)
    if mirror is None:
        return os.path.splitext(model_path)[0] + suffix
    return f"{mirror}/{os.path.splitext(os.path.basename(model_path))[0]}{suffix}"


def sidecar_path(model_path: str, layout: Layout) -> str:
    """Where the sidecar of a model is written."""
    return companion_path(model_path, SIDECAR_SUFFIX, layout)


def sidecar_source(model_path: str, layout: Layout) -> str:
    """Where the sidecar of a model is read: the written place, else in centralized mode the file still next to the model."""
    path = sidecar_path(model_path, layout)
    if fallback_dir(model_path, layout) and not os.path.exists(path):
        beside = os.path.splitext(model_path)[0] + SIDECAR_SUFFIX
        if os.path.exists(beside):
            return beside
    return path


def preview_target(model_path: str, extension: str, layout: Layout) -> str:
    return companion_path(model_path, extension, layout)


def has_poster(model_path: str, layout: Layout) -> bool:
    name = os.path.splitext(os.path.basename(model_path))[0] + POSTER_SUFFIX
    return any(os.path.isfile(os.path.join(directory, name)) for directory in companion_dirs(model_path, layout))


def preview_names(stem: str) -> list[str]:
    return [f"{stem}{suffix}" for suffix in PREVIEW_SUFFIXES]


def owned_names(stem: str) -> list[str]:
    return [f"{stem}{SIDECAR_SUFFIX}", *preview_names(stem)]


def is_sidecar_name(name: str) -> bool:
    return name.lower().endswith(SIDECAR_SUFFIX)


def is_companion_name(name: str) -> bool:
    lower = name.lower()
    return lower.endswith(SIDECAR_SUFFIX) or lower.endswith(PREVIEW_SUFFIXES)


def companion_stem(name: str) -> str | None:
    """The model stem an owned companion name belongs to (the longest matching suffix); None for any other name."""
    lower = name.lower()
    return next((name[: -len(suffix)] for suffix in sorted((SIDECAR_SUFFIX, *PREVIEW_SUFFIXES), key=len, reverse=True) if lower.endswith(suffix)), None)


def prepare(model_path: str, layout: Layout) -> str:
    """The companion directory of a model, ready to be written: in centralized mode created, with its root in the marker."""
    directory = os.path.dirname(model_path)
    mirror = mirror_of(directory, layout)
    if mirror is None:
        return directory
    if not os.path.isdir(mirror):
        if not os.path.isdir(layout.central):
            # An offline drive or share: writing next to the model instead would leave two diverging sets when it returns.
            raise OSError(f"The central metadata folder {layout.central} cannot be reached.")
        library, root = owner(directory, layout)
        key = mirror_key(library, root, layout)
        register(layout.central, {f"{library}/{key}": {"library": library}})
        if read_root_key(root) is None:
            write_root_file(root, key)
        os.makedirs(mirror, exist_ok=True)
    return mirror


# ---------------------------------------------------------------------------- central folder and marker

def normalise_folder(path: str) -> str:
    path = path.replace("\\", "/")
    return path if re.match(r"^([A-Za-z]:)?/$", path) else path.rstrip("/")


def central_folder(settings: dict, home: str) -> tuple[str, bool]:
    """(the resolved central folder, True when it is the default `<user dir>/moobox/sidecars`); `home` is `<user dir>/moobox`."""
    stored = settings["sidecar_storage_path"]
    return normalise_folder(stored or os.path.join(home, DEFAULT_FOLDER)), not stored


def unmarked(central: str) -> bool:
    """A central folder that exists without the marker. A folder that cannot be reached is not unmarked. Blocking."""
    return os.path.isdir(central) and not os.path.isfile(os.path.join(central, MARKER))


def build_layout(settings: dict, roots: dict[str, list], home: str, without_marker: bool, files: dict[str, str | None]) -> Layout:
    """A stored centralized mode whose central folder exists without the marker reads as alongside; `without_marker` is
    `unmarked` of that folder and `files` the `read_root_key` of every root, which the caller keeps so that no layout touches the disk."""
    central, _ = central_folder(settings, home)
    mode = settings["sidecar_storage_mode"]
    if mode == "centralized" and without_marker:
        mode = "alongside"
    return Layout(mode, central, tuple((library, root.path) for library, group in roots.items() for root in group), keys=portable_keys(roots, files))


def portable_keys(roots: dict[str, list], files: dict[str, str | None], folded: bool = WINDOWS) -> dict[tuple[str, str], str]:
    """The root file keys that differ from the root's own `root_key`. A key that an earlier root of the library or the `root_key` of another
    root has (a root folder copied with its file) is dropped, so that two roots never share a mirror."""
    keys = {}
    for library, group in roots.items():
        claimed = {root_key(root.path, folded).casefold() for root in group}
        for root in group:
            key = files.get(root.path)
            if key is not None and key.casefold() not in claimed:
                claimed.add(key.casefold())
                keys[(library, root.path)] = key
    return keys


def read_root_key(root: str) -> str | None:
    """The key in the root file of a root, or None when there is no valid one. Blocking."""
    try:
        with open(os.path.join(root, ROOT_FILE), encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return None
    key = data.get("key") if isinstance(data, dict) and data.get("app") == MARKER_APP else None
    return key if isinstance(key, str) and PORTABLE_KEY.fullmatch(key) else None


def write_root_file(root: str, key: str) -> bool:
    """Record the key of a root in the root; False for a root that cannot be written (read-only, offline), which keeps its `root_key`."""
    try:
        atomic_write(os.path.join(root, ROOT_FILE), dumps({"app": MARKER_APP, "key": key}))
    except OSError:
        return False
    return True


def absorb(central: str, library: str, old_key: str, key: str) -> None:
    """Move what the mirror under a root's own `root_key` holds into the mirror its root file names, then drop the emptied folder and its
    marker entry. Of two files with one name the newer one stays. Blocking."""
    old, new = f"{central}/{library}/{old_key}", f"{central}/{library}/{key}"
    for directory, _, names in os.walk(old, topdown=False):
        target_dir = new + directory.replace("\\", "/")[len(old):]
        if names:
            os.makedirs(target_dir, exist_ok=True)
        for name in names:
            source, target = f"{directory}/{name}", f"{target_dir}/{name}"
            if os.path.exists(target) and os.stat(target).st_mtime_ns >= os.stat(source).st_mtime_ns:
                os.remove(source)
            else:
                replace(source, target)
        os.rmdir(directory)
    with MARKER_LOCK:
        current = read_marker(central)
        if current and f"{library}/{old_key}" in current["roots"]:
            roots = {entry: value for entry, value in current["roots"].items() if entry != f"{library}/{old_key}"}
            write_marker(central, {f"{library}/{key}": {"library": library}, **roots})


def check_central(value: str, blocked: list[str], home: str, windows: bool = WINDOWS) -> str:
    """The rule for a stored central folder: the normalised path, or ValueError naming the reason."""
    path = value.replace("\\", "/")
    if CONTROL.search(path):
        raise ValueError("it holds control characters")
    absolute = (re.match(r"^[A-Za-z]:/", path) or (path.startswith("//") and not path.startswith(("//?/", "//./")))) if windows else path.startswith("/")
    if not absolute:
        raise ValueError("it is not an absolute path")
    if any(part in (".", "..") for part in path.split("/")):
        raise ValueError("it holds . or .. segments")
    path = normalise_folder(path)
    for folder in blocked:
        if inside(path, folder, windows) or inside(folder, path, windows):
            raise ValueError(f"it overlaps {folder}")
    own = normalise_folder(home)
    if inside(own, path, windows) or (inside(path, own, windows) and not inside(path, f"{own}/{DEFAULT_FOLDER}", windows)):
        raise ValueError("it overlaps the folder of MooBox LM itself")
    return path


def read_marker(central: str) -> dict | None:
    """The marker of a central folder of this manager, or None."""
    try:
        with open(os.path.join(central, MARKER), encoding="utf-8") as file:
            data = json.load(file)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("app") == MARKER_APP and isinstance(data.get("roots"), dict) else None


def write_marker(central: str, roots: dict[str, dict]) -> None:
    os.makedirs(central, exist_ok=True)
    atomic_write(os.path.join(central, MARKER), dumps({"version": 1, "app": MARKER_APP, "roots": roots}))


def register(central: str, entries: dict[str, dict]) -> None:
    """Add mirror roots to the marker, creating the central folder and the marker when needed; written only when something is new."""
    with MARKER_LOCK:
        current = read_marker(central)
        roots = dict(current["roots"]) if current else {}
        if current is not None and all(key in roots for key in entries):
            return
        write_marker(central, {**entries, **roots})


# ---------------------------------------------------------------------------- reading and writing

def read_strict(path: str) -> dict:
    """The sidecar object; `{}` when the file is missing or empty. Anything unreadable raises sidecar_unreadable (W3)."""
    try:
        with open(path, "rb") as file:
            raw = file.read()
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise DetailError("sidecar_unreadable", f"The metadata file of this model cannot be read: {error}", 409) from None
    if not raw:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        data = None
    if not isinstance(data, dict):
        raise DetailError("sidecar_unreadable", "The metadata file of this model is not valid JSON; fix or delete it first.", 409)
    return data


def dumps(data: dict) -> bytes:
    """W7: UTF-8, 2-space indent, non-ASCII as is, \\n line ends, no trailing newline."""
    return json.dumps(data, indent=2, ensure_ascii=False).encode("utf-8")


def atomic_write(path: str, content: bytes) -> None:
    """W8: temporary dot file in the same directory, flushed and synced, then one rename; the old file stays intact on failure."""
    directory = os.path.dirname(path)
    handle, temp = tempfile.mkstemp(dir=directory, prefix=".", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        replace(temp, path)
    except BaseException:
        try:
            os.remove(temp)
        except OSError:
            pass
        raise


def replace(source: str, target: str) -> None:
    """os.replace with a retry of up to one second for a sharing violation (Windows)."""
    deadline = time.monotonic() + RENAME_RETRY_SECONDS
    while True:
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.02)
