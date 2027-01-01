"""Taking the metadata out of images that Pillow wrote: what goes, what stays, and files that are cut off or lie about their lengths."""
import io
import random
import struct
import unittest
import zlib

from PIL import Image, ImageCms, PngImagePlugin

from manager.core.imagemeta import Unreadable, orientation_of, strip

SECRET = "a secret prompt"
ICC = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
XMP = f"<x:xmpmeta xmlns:x='adobe:ns:meta/'>{SECRET}</x:xmpmeta>".encode()


def drawing(mode="RGB", size=(31, 17)):
    noise = random.Random(4)
    image = Image.new(mode, size)
    image.putdata([tuple(noise.randrange(256) for _ in image.getbands()) if len(image.getbands()) > 1 else noise.randrange(256) for _ in range(size[0] * size[1])])
    return image


def exif(orientation):
    data = Image.Exif()
    data[0x010E] = SECRET
    data.get_ifd(0x8769)[0x9286] = b"ASCII\x00\x00\x00" + SECRET.encode()
    if orientation:
        data[0x0112] = orientation
    return data


def made(kind, orientation=6, mode="RGB", image=None, **options):
    if kind == "PNG":
        info = PngImagePlugin.PngInfo()
        info.add_text("parameters", SECRET)
        info.add_text("workflow", SECRET, zip=True)
        info.add_itxt("XML:com.adobe.xmp", XMP.decode())
        info.add(b"tIME", struct.pack(">HBBBBB", 2024, 1, 2, 3, 4, 5))
        info.add(b"prVt", SECRET.encode())
        options["pnginfo"] = info
    else:
        options["xmp"] = XMP
        if kind == "JPEG":
            options["comment"] = SECRET
    buffer = io.BytesIO()
    (image or drawing(mode)).save(buffer, kind, exif=exif(orientation), icc_profile=ICC, **options)
    return buffer.getvalue()


def pixels(data):
    frames = []
    with Image.open(io.BytesIO(data)) as image:
        for number in range(getattr(image, "n_frames", 1)):
            image.seek(number)
            frames.append((image.mode, image.size, image.tobytes()))
    return frames


def png_names(data):
    names, at = [], 8
    while at < len(data):
        size = struct.unpack_from(">I", data, at)[0]
        names.append(data[at + 4:at + 8])
        at += 12 + size
    return names


CASES = {
    "png": lambda orientation=6: made("PNG", orientation),
    "png with alpha": lambda orientation=6: made("PNG", orientation, "RGBA"),
    "animated png": lambda orientation=6: made("PNG", orientation, save_all=True, append_images=[drawing(size=(31, 17)).rotate(180)]),
    "jpeg": lambda orientation=6: made("JPEG", orientation),
    "progressive jpeg": lambda orientation=6: made("JPEG", orientation, progressive=True, quality=95),
    "jpeg with restarts": lambda orientation=6: made("JPEG", orientation, restart_marker_blocks=1),
    "cmyk jpeg": lambda orientation=6: made("JPEG", orientation, "CMYK"),
    "lossy webp": lambda orientation=6: made("WEBP", orientation),
    "lossless webp": lambda orientation=6: made("WEBP", orientation, lossless=True),
    "lossy webp with alpha": lambda orientation=6: made("WEBP", orientation, "RGBA", quality=60),
    "lossless webp with alpha": lambda orientation=6: made("WEBP", orientation, "RGBA", lossless=True),
    "animated webp": lambda orientation=6: made("WEBP", orientation, save_all=True, append_images=[drawing().rotate(180)], duration=100),
}


class Strip(unittest.TestCase):
    def test_metadata_goes_and_the_picture_stays(self):
        for name, make in CASES.items():
            for orientation in (0, 1, 6, 8):
                with self.subTest(name, orientation=orientation):
                    data = make(orientation)
                    result = strip(data)
                    self.assertEqual(pixels(result), pixels(data))
                    self.assertLess(len(result), len(data))
                    for trace in (b"secret", b"xmpmeta", b"parameters", b"workflow"):
                        self.assertNotIn(trace, result)
                    with Image.open(io.BytesIO(result)) as image:
                        image.load()
                        self.assertEqual(image.info.get("icc_profile"), ICC)
                        self.assertEqual(dict(image.getexif()), {0x0112: orientation} if orientation > 1 else {})
                    self.assertEqual(strip(result), result)

    def test_the_parts_that_are_left(self):
        names = png_names(strip(CASES["png"]()))
        self.assertEqual(set(names), {b"IHDR", b"iCCP", b"eXIf", b"IDAT", b"IEND"})
        result = strip(CASES["lossy webp"](1))
        self.assertEqual((result[12:16], result[20] & 0x0C), (b"VP8X", 0))
        self.assertEqual(strip(CASES["lossy webp"]())[20] & 0x0C, 0x08)

    def test_transparency_and_gamma_of_a_png_stay(self):
        buffer = io.BytesIO()
        info = PngImagePlugin.PngInfo()
        info.add(b"gAMA", struct.pack(">I", 45455))
        drawing("L").convert("P").save(buffer, "PNG", transparency=3, pnginfo=info)
        self.assertEqual(strip(buffer.getvalue()), buffer.getvalue())

    def test_what_comes_after_the_picture_goes(self):
        for name, make in CASES.items():
            with self.subTest(name):
                data = make()
                self.assertEqual(strip(data + b"PK\x03\x04 secret"), strip(data))

    def test_a_small_copy_inside_a_jpeg_goes(self):
        data = CASES["jpeg"]()
        at = data.index(b"JFIF\x00")
        size = struct.unpack_from(">H", data, at - 2)[0]
        small = data[:at - 2] + struct.pack(">H", size + 3) + data[at:at + 12] + b"\x01\x01" + b"abc" + data[at - 2 + size:]
        self.assertEqual(strip(small), strip(data))

    def test_a_cut_file_is_refused(self):
        for name, make in CASES.items():
            data = make()
            for end in {*range(0, 80), *range(80, len(data), 97), len(data) - 1}:
                with self.subTest(name, end=end), self.assertRaises(Unreadable):
                    strip(data[:end])

    def test_damaged_bytes_never_raise_anything_else(self):
        noise = random.Random(7)
        for name, make in CASES.items():
            data = make()
            for _ in range(300):
                broken = bytearray(data)
                for _ in range(noise.randrange(1, 5)):
                    broken[noise.randrange(min(len(broken), 1500))] = noise.choice((0, 1, 0x7F, 0xFF, noise.randrange(256)))
                try:
                    strip(bytes(broken))
                except Unreadable:
                    pass

    def test_lengths_that_lie(self):
        png, jpeg, webp = CASES["png"](), CASES["jpeg"](), CASES["lossy webp"]()
        cases = {"png": png[:8] + b"\xff\xff\xff\xff" + png[12:], "jpeg, past the end": jpeg[:4] + b"\xff\xff" + jpeg[6:200], "jpeg, no length": jpeg[:4] + b"\x00\x00" + jpeg[6:],
                 "webp, outer": webp[:4] + b"\xff\xff\xff\xff" + webp[8:], "webp, chunk": webp[:16] + b"\xff\xff\xff\x7f" + webp[20:], "webp, nothing": webp[:4] + bytes(4) + webp[8:],
                 "webp, short header": b"RIFF" + struct.pack("<I", 22) + b"WEBPVP8X" + struct.pack("<I", 1) + b"\x00\x00VP8 " + bytes(4)}
        for name, data in cases.items():
            with self.subTest(name), self.assertRaises(Unreadable):
                strip(data)
        for data in (b"", b"GIF89a" + bytes(40), b"plain text", png[:8], b"\xff\xd8\xff\xd9", b"RIFF\x04\x00\x00\x00WEBP",
                     png[:8] + b"".join(struct.pack(">I", len(body)) + name + body + struct.pack(">I", zlib.crc32(name + body)) for name, body in ((b"IHDR", bytes(13)), (b"IEND", b"")))):
            with self.subTest(data[:12]), self.assertRaises(Unreadable):
                strip(data)

    def test_orientation(self):
        def tiff(order, start, *entries):
            body = b"".join(struct.pack(f"{order}HHIHH", *entry, 0) for entry in entries)
            return (b"II*\x00" if order == "<" else b"MM\x00*") + struct.pack(f"{order}IH", start, len(entries)) + body
        good = (0x0112, 3, 1, 5)
        self.assertEqual([orientation_of(tiff(order, 8, (0x0100, 3, 1, 9), good)) for order in "<>"], [5, 5])
        self.assertEqual(orientation_of(b"Exif\x00\x00" + tiff("<", 8, good)), 5)
        for data in (b"", b"II*\x00", tiff("<", 0xFFFFFFFF, good), tiff("<", 8, good)[:15], tiff("<", 8, (0x0112, 3, 1, 9)), tiff("<", 8, (0x0112, 3, 1, 1)), tiff("<", 8, (0x0112, 2, 1, 5))):
            self.assertEqual(orientation_of(data), 0, data)


if __name__ == "__main__":
    unittest.main()
