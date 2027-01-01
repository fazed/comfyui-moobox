"""Preview content: type from the bytes, re-encoding and placing where the layout keeps it. No ComfyUI imports."""
from __future__ import annotations

import io
import os
import struct

from PIL import Image, ImageOps

from .sidecar import DetailError, Layout, companion_dirs, preview_names, replace

IMAGE_LIMIT = 20_000_000
VIDEO_LIMIT = 100_000_000
MAX_PIXELS = 50_000_000
PREVIEW_WIDTH = 480
WEBP_QUALITY = 85
MEDIA_ERROR = "Use a JPEG, PNG, WebP or GIF image or an MP4 or WebM video."

# kind -> (limit in bytes, extension of the stored file, kept byte for byte)
KINDS = {
    "jpeg": (IMAGE_LIMIT, ".webp", False), "png": (IMAGE_LIMIT, ".webp", False), "webp": (IMAGE_LIMIT, ".webp", False),
    "gif": (IMAGE_LIMIT, ".gif", True), "mp4": (VIDEO_LIMIT, ".mp4", True), "webm": (VIDEO_LIMIT, ".webm", True),
}


def sniff(head: bytes) -> str | None:
    """The kind of a content from its first bytes; None when it is not accepted."""
    if head[:3] == b"\xff\xd8\xff":
        return "jpeg"
    if head[:8] == b"\x89PNG\r\n\x1a\n":
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if head[4:8] == b"ftyp":
        return "mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm"
    return None


def limit_for(head: bytes) -> int:
    kind = sniff(head)
    return KINDS[kind][0] if kind else VIDEO_LIMIT


def unsupported() -> DetailError:
    return DetailError("unsupported_media", MEDIA_ERROR, 400)


def is_animated_webp(path: str) -> bool:
    with open(path, "rb") as file:
        header = file.read(12)
        if len(header) < 12:
            return False
        while True:
            chunk = file.read(8)
            if len(chunk) < 8:
                return False
            name, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
            if name == b"ANIM":
                return True
            if name == b"VP8X":
                flags = file.read(1)
                if flags and flags[0] & 0x02:
                    return True
                file.seek(size - 1 + (size & 1), os.SEEK_CUR)
            else:
                file.seek(size + (size & 1), os.SEEK_CUR)


def prepare(path: str) -> tuple[str, bytes | None]:
    """(extension of the stored preview, new bytes or None to keep the upload byte for byte). Raises unsupported_media."""
    with open(path, "rb") as file:
        head = file.read(16)
    kind = sniff(head)
    if kind is None:
        raise unsupported()
    _, extension, keep = KINDS[kind]
    if keep or (kind == "webp" and is_animated_webp(path)):
        return extension, None
    return extension, shrink(path)


def shrink(path: str) -> bytes:
    """An image as a WebP of at most PREVIEW_WIDTH wide, turned as its EXIF says; the first frame of an animation. Raises unsupported_media."""
    try:
        with Image.open(path) as image:
            if image.width * image.height > MAX_PIXELS:
                raise unsupported()
            image.load()
            image = ImageOps.exif_transpose(image)
            if image.mode not in ("RGB", "RGBA"):
                image = image.convert("RGBA" if "A" in image.mode or image.info.get("transparency") is not None else "RGB")
            if image.width > PREVIEW_WIDTH:
                image = image.resize((PREVIEW_WIDTH, max(1, round(image.height * PREVIEW_WIDTH / image.width))), Image.LANCZOS)
            buffer = io.BytesIO()
            image.save(buffer, "WEBP", quality=WEBP_QUALITY)
    except DetailError:
        raise
    except Exception:
        raise unsupported() from None
    return buffer.getvalue()


def place(target: str, temp: str, data: bytes | None) -> None:
    """Atomically put the preview at `target`: a dot file in the same directory, then one rename."""
    staging = os.path.join(os.path.dirname(target), f".{os.path.basename(target)}.new.tmp")
    try:
        with open(staging, "wb") as file:
            if data is None:
                with open(temp, "rb") as source:
                    while block := source.read(1 << 20):
                        file.write(block)
            else:
                file.write(data)
            file.flush()
            os.fsync(file.fileno())
        replace(staging, target)
    except BaseException:
        try:
            os.remove(staging)
        except OSError:
            pass
        raise


def remove_others(model_path: str, target: str, layout: Layout) -> None:
    """Delete every other preview file of the model: `<stem>` plus a preview suffix, case-insensitive; files only. In centralized mode in the
    mirror directory and next to the model."""
    stem = os.path.splitext(os.path.basename(model_path))[0]
    wanted = {name.casefold() for name in preview_names(stem)}
    keep_dir, keep = os.path.dirname(target), os.path.basename(target).casefold()
    for directory in companion_dirs(model_path, layout):
        try:
            entries = list(os.scandir(directory))
        except FileNotFoundError:
            continue
        for entry in entries:
            lower = entry.name.casefold()
            if lower in wanted and not (directory == keep_dir and lower == keep) and entry.is_file(follow_symlinks=False):
                try:
                    os.remove(entry.path)
                except OSError as error:
                    raise DetailError("storage_error", f"Could not remove the old preview {entry.name}: {error}", 500) from None
