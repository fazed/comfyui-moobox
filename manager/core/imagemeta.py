"""Taking the metadata out of a PNG, JPEG or WebP without encoding the picture again. Only the parts that decide how the picture looks are kept, so a kind of
metadata we do not know goes too. Pure bytes; every length in the file is checked against what is there."""
from __future__ import annotations

import re
import struct
import zlib
from collections.abc import Iterator

from .previews import sniff

PNG_KEPT = {b"IHDR", b"PLTE", b"IDAT", b"IEND", b"tRNS", b"cHRM", b"gAMA", b"iCCP", b"sBIT", b"sRGB", b"cICP", b"mDCV", b"cLLI", b"bKGD", b"hIST", b"pHYs", b"sPLT", b"acTL", b"fcTL", b"fdAT"}
WEBP_KEPT = {b"VP8 ", b"VP8L", b"VP8X", b"ALPH", b"ANIM", b"ANMF", b"ICCP"}
WEBP_PICTURES = {b"VP8 ", b"VP8L", b"ANMF"}
WEBP_EXIF, WEBP_XMP = 0x08, 0x04
# Inside the data of a scan FF00 is a byte of the picture, FFD0 to FFD7 are restart marks and a repeated FF is filling.
NEXT_MARKER = re.compile(rb"\xff[^\x00\xd0-\xd7\xff]")


class Unreadable(ValueError):
    """The file is cut off, its lengths are wrong or it is no image of these kinds."""


def strip(data: bytes) -> bytes:
    """The same picture without its metadata; the colour profile and the orientation stay. Raises Unreadable."""
    work = {"png": strip_png, "jpeg": strip_jpeg, "webp": strip_webp}.get(sniff(data[:16]))
    if work is None:
        raise Unreadable("This is no PNG, JPEG or WebP.")
    return work(data)


# ---------------------------------------------------------------------------- the orientation

def orientation_of(exif: bytes) -> int:
    """The orientation in EXIF data when it turns or mirrors the picture (2 to 8), else 0."""
    exif = exif.removeprefix(b"Exif\x00\x00")
    order = {b"II*\x00": "<", b"MM\x00*": ">"}.get(exif[:4])
    if order is None or len(exif) < 8:
        return 0
    start = struct.unpack_from(f"{order}I", exif, 4)[0]
    if start + 2 > len(exif):
        return 0
    for at in range(start + 2, start + 2 + 12 * struct.unpack_from(f"{order}H", exif, start)[0], 12):
        if at + 12 > len(exif):
            return 0
        tag, kind, count, value = struct.unpack_from(f"{order}HHIH", exif, at)
        if tag == 0x0112:
            return value if (kind, count) == (3, 1) and 2 <= value <= 8 else 0
    return 0


def turned_only(exif: bytes) -> bytes:
    """EXIF data that holds the orientation of `exif` and nothing else; empty when the picture is not turned."""
    value = orientation_of(exif)
    return b"MM\x00*" + struct.pack(">IHHHIHHI", 8, 1, 0x0112, 3, 1, value, 0, 0) if value else b""


# ---------------------------------------------------------------------------- PNG

def png_chunk(name: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body))


def strip_png(data: bytes) -> bytes:
    parts, at, name, seen, turned = [data[:8]], 8, b"", set(), False
    while name != b"IEND":
        if at + 12 > len(data):
            raise Unreadable("The PNG is cut off.")
        size, name = struct.unpack_from(">I4s", data, at)
        end = at + 12 + size
        if end > len(data) or not name.isalpha() or struct.unpack_from(">I", data, end - 4)[0] != zlib.crc32(data[at + 4:end - 4]):
            raise Unreadable("The PNG is damaged.")
        if not seen and (name != b"IHDR" or size != 13):
            raise Unreadable("The PNG does not start with its header.")
        seen.add(name)
        if name in PNG_KEPT:
            parts.append(data[at:end])
        elif name == b"eXIf" and not turned and (exif := turned_only(data[at + 8:end - 4])):
            parts.append(png_chunk(b"eXIf", exif))
            turned = True
        at = end
    if b"IDAT" not in seen:
        raise Unreadable("The PNG holds no picture.")
    return b"".join(parts)


# ---------------------------------------------------------------------------- JPEG

def jpeg_segment(marker: int, body: bytes) -> bytes:
    return struct.pack(">BBH", 0xFF, marker, len(body) + 2) + body


def strip_jpeg(data: bytes) -> bytes:
    parts, at, scanned, turned = [data[:2]], 2, False, False
    while True:
        while data[at:at + 2] == b"\xff\xff":
            at += 1
        if at + 2 > len(data) or data[at] != 0xFF:
            raise Unreadable("The JPEG is damaged or cut off.")
        marker = data[at + 1]
        if marker == 0xD9:
            if not scanned:
                raise Unreadable("The JPEG holds no picture.")
            # What comes after the end is no part of the picture.
            return b"".join([*parts, b"\xff\xd9"])
        if marker <= 0x01 or 0xD0 <= marker <= 0xD8 or at + 4 > len(data):
            raise Unreadable("The JPEG is damaged or cut off.")
        size = struct.unpack_from(">H", data, at + 2)[0]
        end = at + 2 + size
        if size < 2 or end > len(data):
            raise Unreadable("The JPEG is damaged or cut off.")
        body = data[at + 4:end]
        if marker == 0xE0:
            if body.startswith(b"JFIF\x00") and len(body) >= 14:
                # The last two bytes are the size of a small copy of the picture, which goes.
                parts.append(jpeg_segment(marker, body[:12] + b"\x00\x00"))
        elif marker == 0xE1:
            if body.startswith(b"Exif\x00\x00") and not turned and (exif := turned_only(body)):
                parts.append(jpeg_segment(marker, b"Exif\x00\x00" + exif))
                turned = True
        # Of the application segments only the colour profile and the Adobe colour mark say how to show the picture.
        elif not (0xE2 <= marker <= 0xEF or marker == 0xFE) or marker == 0xE2 and body.startswith(b"ICC_PROFILE\x00") or marker == 0xEE and body.startswith(b"Adobe"):
            parts.append(jpeg_segment(marker, body))
        at = end
        if marker == 0xDA:
            found = NEXT_MARKER.search(data, at)
            if found is None:
                raise Unreadable("The JPEG is cut off.")
            parts.append(data[at:found.start()])
            at, scanned = found.start(), True


# ---------------------------------------------------------------------------- WebP

def webp_chunks(data: bytes) -> Iterator[tuple[bytes, bytes]]:
    at = 0
    while at < len(data):
        if at + 8 > len(data):
            raise Unreadable("The WebP is damaged.")
        name, size = struct.unpack_from("<4sI", data, at)
        if at + 8 + size > len(data):
            raise Unreadable("The WebP is damaged.")
        yield name, data[at + 8:at + 8 + size]
        at += 8 + size + (size & 1)


def webp_chunk(name: bytes, body: bytes) -> bytes:
    return name + struct.pack("<I", len(body)) + body + b"\x00" * (len(body) & 1)


def strip_webp(data: bytes) -> bytes:
    end = 8 + struct.unpack_from("<I", data, 4)[0]
    if end > len(data) or end < 12:
        raise Unreadable("The WebP is cut off.")
    chunks = list(webp_chunks(data[12:end]))
    names = [name for name, _ in chunks]
    if not WEBP_PICTURES & set(names):
        raise Unreadable("The WebP holds no picture.")
    extended = names[0] == b"VP8X"
    if b"VP8X" in names[1:] or extended and len(chunks[0][1]) < 10:
        raise Unreadable("The WebP is damaged.")
    # Only the extended form has a place for EXIF data.
    exif = next((turned_only(body) for name, body in chunks if name == b"EXIF"), b"") if extended else b""
    parts = []
    for name, body in chunks:
        if name == b"VP8X":
            flags = body[0] & ~(WEBP_EXIF | WEBP_XMP) | (WEBP_EXIF if exif else 0)
            body = bytes([flags]) + body[1:10]
        elif name == b"ANMF":
            if len(body) < 16:
                raise Unreadable("The WebP is damaged.")
            # A frame holds chunks of its own.
            body = body[:16] + b"".join(webp_chunk(*inner) for inner in webp_chunks(body[16:]) if inner[0] in WEBP_KEPT)
        if name in WEBP_KEPT:
            parts.append(webp_chunk(name, body))
    if exif:
        parts.append(webp_chunk(b"EXIF", exif))
    content = b"WEBP" + b"".join(parts)
    return b"RIFF" + struct.pack("<I", len(content)) + content
