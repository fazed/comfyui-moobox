"""A character as a file: what an export holds and leaves out, the import of it, and archives made to mislead."""
import asyncio
import io
import json
import os
import struct
import unittest
import zipfile
from unittest import mock

from aiohttp import FormData
from PIL import Image, PngImagePlugin

from manager.core import characterarchive
from test_manager_characters import BLUE, FOREIGN, RED, SHA_A, SHA_B, CharacterCase, picture, sha


def tagged(color="red", orientation=6):
    info = PngImagePlugin.PngInfo()
    info.add_text("parameters", "a secret prompt")
    exif = Image.Exif()
    exif[0x0112] = orientation
    return picture(color, pnginfo=info, exif=exif)


def document(**character):
    return {"format": "moobox-character", "version": 1, "character": {"name": "Ayla", **character}}


def image(data, **fields):
    return {"id": sha(data), "role": "face", "outfit": "", "nsfw_level": 0, "width": 1, "height": 1, **fields}


def member(data, extension="png"):
    return f"images/{sha(data)[:16]}.{extension}"


def pack(record, members=(), compression=zipfile.ZIP_DEFLATED):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        if record is not None:
            archive.writestr("character.json", record if isinstance(record, (bytes, str)) else json.dumps(record))
        for name, data in members:
            archive.writestr(name, data)
    return buffer.getvalue()


class ArchiveCase(CharacterCase):
    async def export(self, character, query=""):
        response = await self.client.get(f"/api/lm/characters/{character['id']}/export{query}")
        data = await response.read()
        self.assertEqual(response.status, 200, data[:200])
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            members = {name: archive.read(name) for name in archive.namelist()}
        # The server removes its file after the last byte is sent, so the answer can be here first.
        for _ in range(200):
            if not os.listdir(self.context.detail.tmp_dir):
                break
            await asyncio.sleep(0.01)
        return response, data, members

    async def send(self, data, status=200, part="file", **kw):
        form = FormData()
        form.add_field(part, io.BytesIO(data), filename="a.character.zip", content_type="application/zip")
        response, body = await self.call("POST", "/api/lm/characters/import", data=form, **kw)
        self.assertEqual(response.status, status, body)
        return body

    def nothing_left(self, files=()):
        self.assertEqual(self.names(), sorted(files))
        self.assertEqual(os.listdir(self.context.detail.tmp_dir), [])


class Export(ArchiveCase):
    async def filled(self):
        character = await self.create(name="Ayla / Émilie", tags=["mage"], notes="n", face="silver hair", body="tail", description="Tall.", negative="hat",
                                      outfits=[{"name": "Robe", "tags": "robe", "description": "A robe."}],
                                      loras=[{"name": "styles/detail_tweaker.safetensors", "sha256": SHA_B, "strength": 0.8, "clip_strength": 0.5, "active": False,
                                              "selection": {"groups": [{"text": "a, b", "active": True, "strength": 1.0, "items": [{"text": "a", "active": False}]}]}},
                                             {"name": "other/detail_tweaker.safetensors"}])
        character = (await self.upload(character, [("a.png", tagged())], role="full_body", outfit=character["outfits"][0]["id"]))["character"]
        character = (await self.upload(character, [("b.webp", BLUE)]))["character"]
        images = [{**{key: item[key] for key in ("id", "role", "outfit")}, "nsfw_level": 4} for item in character["images"]]
        return await self.update(character, images=images, pinned=True)

    async def test_without_metadata(self):
        character = await self.filled()
        response, data, members = await self.export(character)
        self.assertEqual((response.headers["Content-Type"], response.headers["X-MooBox-Skipped"]), ("application/zip", "0"))
        self.assertEqual(response.headers["Content-Disposition"], "attachment; filename=\"Ayla _ _milie.character.zip\"; filename*=UTF-8''Ayla%20_%20%C3%89milie.character.zip")
        record = json.loads(members["character.json"])
        self.assertEqual((record["format"], record["version"], set(record)), ("moobox-character", 1, {"format", "version", "character"}))
        inside = record["character"]
        self.assertEqual(set(inside), {"name", "tags", "notes", "face", "body", "description", "negative", "figure_words", "proportions", "palette", "base", "outfits", "default_outfit", "loras", "images", "cover"})
        self.assertEqual({key: inside[key] for key in ("name", "tags", "notes", "face", "body", "description", "negative", "figure_words", "outfits", "default_outfit")},
                         {key: character[key] for key in ("name", "tags", "notes", "face", "body", "description", "negative", "figure_words", "outfits", "default_outfit")})
        self.assertEqual([entry["name"] for entry in inside["loras"]], ["detail_tweaker.safetensors", "detail_tweaker (2).safetensors"])
        self.assertEqual(set(inside["loras"][0]), {"sha256", "name", "strength", "clip_strength", "active", "selection"})
        first, second = inside["images"]
        self.assertEqual((first["role"], first["outfit"], first["nsfw_level"], first["width"], first["height"]), ("full_body", character["outfits"][0]["id"], 4, 8, 12))
        self.assertEqual(set(members), {"character.json", f"images/{first['id'][:16]}.png", f"images/{second['id'][:16]}.webp"})
        stripped = members[f"images/{first['id'][:16]}.png"]
        self.assertEqual((sha(stripped), inside["cover"], second["id"]), (first["id"], first["id"], sha(BLUE)))
        self.assertNotEqual(first["id"], sha(tagged()))
        self.assertNotIn(b"secret", stripped)
        for trace in (character["id"].encode(), b"styles/", self.T.encode(), b"revision", b"created", b"pinned"):
            self.assertNotIn(trace, data.replace(members["character.json"], b"") + members["character.json"])
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual({info.date_time for info in archive.infolist()}, {(1980, 1, 1, 0, 0, 0)})
        self.assertEqual(os.listdir(self.context.detail.tmp_dir), [])

    async def test_with_metadata_and_back_again(self):
        character = await self.filled()
        _, data, members = await self.export(character, "?metadata=1")
        self.assertEqual(members[member(tagged())], tagged())
        answer = await self.send(data)
        copy = answer["character"]
        self.assertEqual(answer["errors"], [])
        self.assertNotEqual(copy["id"], character["id"])
        self.assertEqual((copy["name"], copy["revision"], copy["pinned"], copy["missing"]), ("Ayla / Émilie (copy)", 1, False, 1))
        for key in ("tags", "notes", "face", "body", "description", "negative", "outfits", "default_outfit", "images", "cover", "text"):
            self.assertEqual(copy[key], character[key], key)
        self.assertEqual([(entry["file_path"], entry["strength"], entry["active"]) for entry in copy["loras"]], [(f"{self.L}/styles/detail_tweaker.safetensors", 0.8, False), (None, 1.0, True)])
        self.assertEqual(copy["loras"][0]["selection"], character["loras"][0]["selection"])
        self.assertEqual(await self.show(copy["id"]), copy)
        self.assertEqual(len(self.names()), 6)
        self.assertEqual(os.listdir(self.context.detail.tmp_dir), [])

    async def test_images_that_cannot_go_along(self):
        character = (await self.upload(await self.create(), [("a.png", tagged()), ("b.webp", BLUE), ("c.png", RED), ("d.jpg", picture("green", kind="JPEG"))]))["character"]
        files = {item["id"]: next(path for path in self.folder.iterdir() if f"_{item['id'][:16]}" in path.name) for item in character["images"]}
        files[sha(tagged())].write_bytes(tagged()[:-20])
        files[sha(BLUE)].unlink()
        secret = self.tmp / "secret.png"
        secret.write_bytes(RED)
        files[sha(RED)].unlink()
        files[sha(RED)].symlink_to(secret)
        response, _, members = await self.export(character)
        inside = json.loads(members["character.json"])["character"]
        self.assertEqual((response.headers["X-MooBox-Skipped"], len(inside["images"]), len(members)), ("3", 1, 2))
        self.assertEqual(inside["cover"], inside["images"][0]["id"])

    async def test_images_that_differ_in_metadata_only_are_one(self):
        character = (await self.upload(await self.create(), [("a.png", RED), ("b.png", tagged(orientation=1))]))["character"]
        character = await self.update(character, cover=sha(tagged(orientation=1)))
        response, data, members = await self.export(character)
        inside = json.loads(members["character.json"])["character"]
        self.assertEqual((response.headers["X-MooBox-Skipped"], [item["id"] for item in inside["images"]], inside["cover"]), ("0", [sha(RED)], sha(RED)))
        self.assertEqual((await self.send(data))["errors"], [])

    async def test_unknown_characters(self):
        for character_id in ("nope", "0" * 32):
            response, body = await self.get(f"characters/{character_id}/export")
            self.assertEqual((response.status, body["code"]), (404, "not_found"))
        self.assertEqual(os.listdir(self.context.detail.tmp_dir) if os.path.isdir(self.context.detail.tmp_dir) else [], [])

    def test_file_names(self):
        cases = {"Ayla": "Ayla", "a/b\\c:d*?\"<>|": "a_b_c_d______", "../..": "_", " .hidden. ": "hidden", "CON": "_CON", "nul.x": "_nul.x", "...": "character", "a\u202eb\n": "a_b_", "É" * 150: "É" * 100}
        for name, expected in cases.items():
            self.assertEqual(characterarchive.file_name(name), f"{expected}.character.zip", name)


class Import(ArchiveCase):
    async def test_only_known_fields_come_in(self):
        answer = await self.send(pack({**document(id="f" * 32, revision=9, pinned=True, later=1, face="silver hair", loras=[{"name": "C:\\x\\..\\film_grain.safetensors", "sha256": SHA_A, "extra": 1}]), "more": 1}))
        character = answer["character"]
        self.assertNotEqual(character["id"], "f" * 32)
        self.assertEqual((character["revision"], character["pinned"], character["created"], character["face"], character["cover"]), (1, False, self.now, "silver hair", ""))
        self.assertEqual([(entry["name"], entry["missing"]) for entry in character["loras"]], [("film_grain.safetensors", False)])
        stored = self.stored(character["id"])
        self.assertEqual(set(stored), {"format", "id", "revision", "name", "created", "modified", "pinned", "tags", "notes", "face", "body", "description", "negative", "figure_words", "proportions", "palette", "base", "design", "outfits",
                                       "default_outfit", "loras", "images", "cover"})
        self.assertEqual(set(stored["loras"][0]), {"sha256", "name", "strength", "clip_strength", "active"})
        self.assertEqual((await self.send(pack(document(name="AYLA"))))["character"]["name"], "AYLA (copy)")

    async def test_names_in_the_archive_are_no_paths(self):
        outside = [("../evil.png", RED), ("/evil.png", RED), ("images/../../evil.png", RED), (f"images/{'0' * 16}.exe", b"x"), ("images/", b""), ("__MACOSX/x", b"x"), ("..\\evil.png", RED)]
        opened = []
        real = zipfile.ZipFile.open
        with mock.patch.object(zipfile.ZipFile, "open", lambda archive, name, *args, **kw: (opened.append(getattr(name, "filename", name)), real(archive, name, *args, **kw))[1]):
            await self.send(pack(document(images=[image(RED)], cover=sha(RED)), [*outside, (member(RED), RED)]))
        # Every name is opened once to write the archive of this test.
        self.assertEqual(opened[len(outside) + 2:], ["character.json", member(RED)])
        self.assertEqual(len(self.names()), 2)
        self.assertEqual(list(self.tmp.rglob("evil*")), [])

    async def test_the_content_decides_about_an_image(self):
        text, cut = b"no image at all", tagged()[:60]
        record = document(images=[image(RED), image(BLUE), image(text), image(cut), image(picture("green"))], cover=sha(text))
        answer = await self.send(pack(record, [(member(RED), picture("yellow")), (member(BLUE), BLUE), (member(text), text), (member(cut), cut)]))
        character = answer["character"]
        # The id is the hash of what is there, whatever the archive says, and a WebP called .png is stored as a WebP.
        self.assertEqual([item["id"] for item in character["images"]], [sha(picture("yellow")), sha(BLUE)])
        self.assertEqual((character["cover"], character["images"][0]["width"], character["images"][0]["size"]), (sha(picture("yellow")), 12, len(picture("yellow"))))
        self.nothing_left([f"{character['id']}.character.json", f"{character['id']}_{sha(picture('yellow'))[:16]}.png", f"{character['id']}_{sha(BLUE)[:16]}.webp"])
        self.assertEqual(answer["errors"], [f"{member(text)[7:]}: only PNG, JPEG and WebP images can be added", f"{member(cut)[7:]}: the image cannot be read",
                                            f"{sha(picture('green'))[:16]}: the image is not in the file"])
        answer = await self.send(pack(document(name="B", images=[image(RED), image(BLUE)]), [(member(RED), RED), (member(BLUE), RED)]))
        self.assertEqual((len(answer["character"]["images"]), answer["errors"]), (1, [f"{member(BLUE)[7:]}: this image is already in the character"]))

    async def test_wrong_records(self):
        outfit = {"id": "0123abcd", "name": "Robe"}
        cases = ["{broken", "[]", "[" * 100_000, "{\"a\": NaN}", b"\xff\xfe", {}, {**document(), "format": "other"}, {**document(), "version": "1"}, {**document(), "version": 0}, {**document(), "version": True},
                 {**document(), "character": []}, document(name=""), document(name=None), document(name=["x"]), document(face=3), document(face="x" * 8001), document(notes="x" * 4001), document(tags="a"),
                 document(tags=[1]), document(outfits={}), document(outfits=[1]), document(outfits=[outfit, outfit]), document(outfits=[{**outfit, "id": "../x"}]), document(default_outfit="0123abcd"),
                 document(default_outfit=[]), document(loras={}), document(loras=[1]), document(loras=[{"name": 1}]), document(loras=[{"name": "x/"}]), document(loras=[{"name": "a", "sha256": "x"}]),
                 document(loras=[{"name": "a", "strength": "1"}]), document(loras=[{"name": "a", "strength": 10 ** 400}]), document(loras=[{"name": "x/a"}, {"name": "y/a"}]),
                 document(loras=[{"name": "a", "selection": 1}]), document(images={}), document(images=[1]), document(images=[{}]), document(images=[image(RED, id=1)]), document(images=[image(RED, id="../x")]),
                 document(images=[image(RED), image(RED)]), document(images=[image(RED, role="pose")]), document(images=[image(RED, role=[])]), document(images=[image(RED, outfit="0123abcd")]),
                 document(images=[image(RED, nsfw_level=3)]), document(images=[image(RED, nsfw_level="1")]), document(images=[image(RED)] * 51), document(cover=sha(RED)), document(cover=5)]
        for record in cases:
            with self.subTest(str(record)[:120]):
                await self.send(pack(record, [(member(RED), RED)]), 400)
                self.nothing_left()
        # Found out only when the record is written, with the image in place already.
        await self.send(pack(document(face="\ud800", images=[image(RED)]), [(member(RED), RED)]), 400)
        self.nothing_left()
        self.assertEqual((await self.send(pack({**document(), "version": 2}), 400))["code"], "character_too_new")

    async def test_archives_that_cannot_be_read(self):
        good = pack(document(images=[image(RED)]), [(member(RED), RED)], zipfile.ZIP_STORED)
        encrypted, other = bytearray(good), bytearray(good)
        at = good.index(b"PK\x01\x02")
        struct.pack_into("<H", encrypted, at + 8, 1)
        struct.pack_into("<H", other, at + 10, 97)
        twice = bytearray(pack(document(), [("character.jsom", b"{}")]))
        twice = bytes(twice).replace(b"character.jsom", b"character.json")
        damaged = good.replace(b'"Ayla"', b'"Ayl_"')
        cases = {"no zip": b"plain text", "empty": b"", "cut": good[:-30], "only an end": b"PK\x05\x06" + bytes(18), "no record": pack(None, [("a.json", b"{}")]), "encrypted": bytes(encrypted),
                 "compression": bytes(other), "lzma": pack(document(), compression=zipfile.ZIP_LZMA), "a name twice": twice, "wrong checksum": damaged, "wrong comment length": good[:-2] + b"\x05\x00",
                 "many files": pack(document(), [(f"{number}", b"") for number in range(characterarchive.MAX_MEMBERS)]), "a large table": good[:-10] + struct.pack("<I", 1 << 30) + good[-6:],
                 "a wrong offset": good[:-6] + struct.pack("<I", 1 << 30) + good[-2:]}
        for name, data in cases.items():
            with self.subTest(name):
                self.assertEqual((await self.send(data, 400))["code"], "invalid_character_file")
                self.nothing_left()

    async def test_bytes_that_change_on_the_way(self):
        good = pack(document(images=[image(RED)]), [(member(RED), RED)])
        for at in range(0, len(good), 3):
            data = bytearray(good)
            data[at] ^= 0xFF
            form = FormData()
            form.add_field("file", io.BytesIO(bytes(data)), filename="a.zip")
            response, body = await self.call("POST", "/api/lm/characters/import", data=form)
            self.assertIn(response.status, (200, 400), body)
            if response.status == 200:
                for path in self.folder.iterdir():
                    if path.is_file():
                        path.unlink()
            self.nothing_left()

    async def test_sizes_are_counted_and_not_believed(self):
        zeros = RED + bytes(3_000_000)
        bomb = pack(document(images=[image(zeros)]), [(member(zeros), zeros)])
        self.assertLess(len(bomb), 10_000)
        lying = bytearray(bomb)
        at = lying.rindex(b"PK\x01\x02")
        struct.pack_into("<I", lying, at + 24, 10)
        for data in (bomb, bytes(lying)):
            with mock.patch.object(characterarchive, "MAX_TOTAL", 1_000_000):
                if data is bomb:
                    self.assertEqual((await self.send(data, 413))["code"], "too_large")
                else:
                    # The zip module stops at the size the archive gives; the checksum is then wrong.
                    self.assertEqual(len((await self.send(data))["errors"]), 1)
                    for path in self.folder.iterdir():
                        path.unlink()
            self.nothing_left()
        written = []
        real = characterarchive.unpack
        with mock.patch.object(characterarchive, "IMAGE_LIMIT", 1000), mock.patch("manager.core.characters.IMAGE_LIMIT", 1000), \
                mock.patch.object(characterarchive, "unpack", lambda *args: written.append(real(*args)) or written[-1]):
            self.assertIn("larger than", (await self.send(bomb))["errors"][0])
        self.assertLessEqual(written[-1][0], 1000 + (1 << 20))
        for path in self.folder.iterdir():
            path.unlink()
        with mock.patch.object(characterarchive, "MAX_RECORD", 1000):
            self.assertEqual((await self.send(pack(document(later=" " * 5000)), 413))["code"], "too_large")
        with mock.patch.object(characterarchive, "MAX_UPLOAD", 1000):
            self.assertEqual((await self.send(bomb, 413))["code"], "too_large")
        self.nothing_left()

    async def test_a_disk_that_fails_leaves_nothing(self):
        data = pack(document(images=[image(RED), image(BLUE)]), [(member(RED), RED), (member(BLUE, "webp"), BLUE)])
        real, calls = characterarchive.previews.place, []

        def place(target, *rest):
            calls.append(target)
            if len(calls) == 2:
                raise OSError("disk full")
            real(target, *rest)
        with mock.patch.object(characterarchive.previews, "place", place):
            self.assertEqual((await self.send(data, 500))["code"], "storage_error")
        self.nothing_left()
        with mock.patch.object(self.service, "store", side_effect=OSError("disk full")):
            await self.send(data, 500)
        self.nothing_left()

    async def test_requests(self):
        data = pack(document())
        self.assertEqual((await self.send(data, 403, headers=FOREIGN))["code"], "csrf_blocked")
        await self.send(data, 400, part="other")
        await self.post("characters/import", {}, 400)
        self.nothing_left()


if __name__ == "__main__":
    unittest.main()
