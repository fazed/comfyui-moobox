"""Characters: the record files and what an outside change does to them, revisions, LoRAs, images and thumbnails, delete with Undo and trash, the text of a
character and the division of a prompt. The library is the one of stacks_tree.json; the tag catalog is built from a few made-up rows."""
import csv
import hashlib
import io
import json
import os
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

from aiohttp import FormData
from PIL import Image, PngImagePlugin

from library_support import fixture
from recipes_support import RecipeCase
from manager.core import characters, tagcatalog
from manager.core.characterdraft import divide, read
from manager.core.charactertext import character_text, tag_key, tags_of
from manager.http import character_routes, example_routes

SHA_A, SHA_B = "a" * 64, "b" * 64
FOREIGN = {"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site", "X-LM-Client": ""}


def picture(color, size=(12, 8), kind="PNG", **options):
    buffer = io.BytesIO()
    Image.new("RGB", size, color).save(buffer, kind, **options)
    return buffer.getvalue()


def sha(data):
    return hashlib.sha256(data).hexdigest()


RED, BLUE = picture("red"), picture("blue", kind="WEBP")


class CharacterCase(RecipeCase):
    spec = fixture("stacks_tree.json", "stacks")

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.service = self.context.characters
        self.folder = Path(self.context.library.home, "characters")

    async def post(self, path, body=None, status=200, **kw):
        response, answer = await self.call("POST", f"/api/lm/{path}", json=body if body is not None else {}, **kw)
        self.assertEqual(response.status, status, answer)
        return answer

    async def create(self, **fields):
        return (await self.post("characters", {"name": "Ayla", **fields}))["character"]

    async def update(self, character, status=200, **fields):
        answer = await self.post(f"characters/{character['id']}/update", {"revision": character["revision"], **fields}, status)
        return answer["character"] if status == 200 else answer

    async def show(self, character_id):
        response, body = await self.get(f"characters/{character_id}")
        return body["character"] if response.status == 200 else (response.status, body["code"])

    async def upload(self, character, files, status=200, **fields):
        form = FormData()
        for key, value in {"revision": character["revision"], **fields}.items():
            form.add_field(key, str(value))
        for name, data in files:
            form.add_field("files", data, filename=name, content_type="application/octet-stream")
        response, body = await self.call("POST", f"/api/lm/characters/{character['id']}/images", data=form)
        self.assertEqual(response.status, status, body)
        return body

    def file(self, character_id):
        return self.folder / f"{character_id}.character.json"

    def stored(self, character_id):
        return json.loads(self.file(character_id).read_text(encoding="utf-8"))

    def names(self):
        return sorted(path.name for path in self.folder.iterdir() if path.is_file()) if self.folder.is_dir() else []


class Records(CharacterCase):
    async def test_create_read_list_update(self):
        _, body = await self.get("characters")
        self.assertEqual((body["characters"], body["unreadable"], body["folder"]), ([], [], self.folder.as_posix()))
        character = await self.create(name="  Ayla ", face="silver hair, red_eyes", body="tail", tags=["Mage", "mage"], outfits=[{"name": "Robe", "tags": "robe", "description": "A long robe."}],
                                      loras=[{"name": "film_grain.safetensors", "sha256": SHA_A, "strength": 0.8}, {"name": "gone.safetensors"}])
        self.assertRegex(character["id"], r"^[0-9a-f]{32}$")
        self.assertEqual((character["name"], character["revision"], character["created"], character["modified"], character["tags"], character["missing"]), ("Ayla", 1, self.now, self.now, ["Mage"], 1))
        self.assertEqual([(entry["name"], entry["missing"], entry["model_name"]) for entry in character["loras"]], [("film_grain.safetensors", False, "Film Grain"), ("gone.safetensors", True, "")])
        outfit = character["outfits"][0]
        self.assertRegex(outfit["id"], r"^[0-9a-f]{8}$")
        self.assertEqual(character["text"][outfit["id"]], {"tags": "silver hair, red_eyes, tail, robe", "face_tags": "silver hair, red_eyes", "description": "A long robe.", "negative": ""})
        self.assertEqual(await self.show(character["id"]), character)
        self.assertEqual(set(self.stored(character["id"])), {"format", "id", "revision", "name", "created", "modified", "pinned", "tags", "notes", "face", "body", "description", "negative", "figure_words",
                                                            "proportions", "palette", "base", "design", "outfits", "default_outfit", "loras", "images", "cover"})
        await self.create(name="abel")
        _, body = await self.get("characters")
        self.assertEqual(body["characters"][1], {"id": character["id"], "name": "Ayla", "revision": 1, "created": self.now, "modified": self.now, "pinned": False, "tags": ["Mage"],
                                                 "outfits": 1, "loras": 2, "missing": 1, "images": 0, "cover": None})
        self.assertEqual(body["characters"][0]["name"], "abel")

    async def test_names_are_taken_in_any_case(self):
        first, second = await self.create(), await self.create(name="Bram")
        self.assertEqual((await self.post("characters", {"name": "AYLA"}, 409))["code"], "name_taken")
        self.assertEqual((await self.update(second, 409, name="ayla"))["code"], "name_taken")
        self.assertEqual((await self.update(first, name="AYLA"))["name"], "AYLA")

    async def test_which_changes_raise_the_revision(self):
        character = await self.create(outfits=[{"name": "Robe"}])
        character = (await self.upload(character, [("a.png", RED), ("b.webp", BLUE)]))["character"]
        self.assertEqual(character["revision"], 2)
        self.now += 10
        images = [{key: image[key] for key in ("id", "role", "outfit", "nsfw_level")} for image in character["images"]]
        marks = [{"pinned": True}, {"tags": ["x"]}, {"notes": "n"}, {"cover": images[1]["id"]}, {"images": [{**images[0], "nsfw_level": 8}, images[1]]}, {"name": "Ayla"}, {"face": ""}]
        for fields in marks:
            updated = await self.update(character, **fields)
            self.assertEqual((updated["revision"], updated["modified"]), (2, character["modified"]), fields)
        self.assertEqual((updated["pinned"], updated["notes"], updated["cover"], updated["images"][0]["nsfw_level"]), (True, "n", images[1]["id"], 8))
        edits = [{"name": "Ayla B"}, {"face": "a"}, {"body": "b"}, {"description": "c"}, {"negative": "d"}, {"outfits": [{"name": "Armor"}]}, {"loras": [{"name": "x.safetensors"}]},
                 {"images": images[::-1]}, {"images": [{**images[0], "role": "face"}, images[1]]}]
        for number, fields in enumerate(edits, 3):
            character = await self.update(character, **fields)
            self.assertEqual((character["revision"], character["modified"]), (number, self.now), fields)
        character = await self.update(character, default_outfit=character["outfits"][0]["id"])
        self.assertEqual(character["revision"], 12)
        answer = await self.post(f"characters/{character['id']}/update", {"revision": 4, "face": "z"}, 409)
        self.assertEqual((answer["code"], answer["revision"]), ("revision_conflict", 12))

    async def test_the_first_outfit_of_a_new_character_is_the_default(self):
        character = await self.create(outfits=[{"name": "Robe"}, {"name": "Armor"}])
        self.assertEqual(character["default_outfit"], character["outfits"][0]["id"])
        self.assertEqual((await self.create(name="B", outfits=[{"name": "Robe"}], default_outfit=""))["default_outfit"], "")
        self.assertEqual((await self.create(name="C"))["default_outfit"], "")

    async def test_a_removed_outfit_leaves_no_reference(self):
        character = await self.create(outfits=[{"name": "Robe"}, {"name": "Armor", "id": "0123abcd"}])
        character = await self.update(character, default_outfit="0123abcd")
        character = (await self.upload(character, [("a.png", RED)], outfit="0123abcd", role="sheet"))["character"]
        self.assertEqual([(image["role"], image["outfit"]) for image in character["images"]], [("sheet", "0123abcd")])
        character = await self.update(character, outfits=character["outfits"][:1])
        self.assertEqual((character["default_outfit"], character["images"][0]["outfit"], len(character["outfits"])), ("", "", 1))

    async def test_invalid_fields(self):
        character = await self.create()
        cases = [{"name": " "}, {"name": "x" * 101}, {"pinned": 1}, {"tags": "a"}, {"notes": "x" * 4001}, {"face": "x" * 8001}, {"body": 3}, {"outfits": {}}, {"outfits": [{"name": ""}]},
                 {"outfits": [{"name": "a", "id": "../x"}]}, {"outfits": [{"name": "a", "id": "0123abcd"}, {"name": "b", "id": "0123abcd"}]}, {"outfits": [{"name": str(n)} for n in range(51)]},
                 {"default_outfit": "0123abcd"}, {"cover": SHA_A}, {"images": [{"id": SHA_A}]}, {"loras": [{"name": ""}]}, {"loras": [{"name": f"{n}.safetensors"} for n in range(65)]}, {"face": "\ud800"}]
        for fields in cases:
            await self.update(character, 400, **fields)
        await self.post(f"characters/{character['id']}/update", {"face": "a"}, 400)
        self.assertEqual(await self.show(character["id"]), character)
        for method, path in (("GET", "characters/nope"), ("GET", f"characters/{'0' * 32}"), ("POST", f"characters/{'0' * 32}/delete"), ("POST", "characters/nope/duplicate"), ("GET", "characters/nope/syntax")):
            response, body = await self.call(method, f"/api/lm/{path}", **({"json": {}} if method == "POST" else {}))
            self.assertEqual((response.status, body["code"]), (404, "not_found"), path)
        self.assertEqual((await self.post("characters", {"name": "B"}, 403, headers=FOREIGN))["code"], "csrf_blocked")

    async def test_an_outside_change_shows(self):
        character = await self.create()
        data = self.stored(character["id"])
        self.file(character["id"]).write_text(json.dumps({**data, "name": "Edited", "revision": 7}), encoding="utf-8")
        _, body = await self.get("characters")
        self.assertEqual([(item["name"], item["revision"]) for item in body["characters"]], [("Edited", 7)])
        self.assertEqual((await self.update(character, 409, face="a"))["revision"], 7)
        other = "c" * 32
        self.file(other).write_text(json.dumps({"format": 1, "id": other, "revision": 1, "name": "Synced"}), encoding="utf-8")
        self.assertEqual((await self.show(other))["text"][""]["tags"], "")
        self.file(character["id"]).unlink()
        _, body = await self.get("characters")
        self.assertEqual([item["name"] for item in body["characters"]], ["Synced"])
        self.assertEqual(len(self.service.cache), 1)

    async def test_unreadable_files_are_listed_and_never_written(self):
        good = await self.create()
        base = self.stored(good["id"])
        contents = {"1": "{broken", "2": json.dumps([]), "3": json.dumps({**base, "id": "3" * 32, "format": 2}), "4": json.dumps({**base, "id": "5" * 32}), "6": json.dumps({**base, "id": "6" * 32, "face": 3}),
                    "7": json.dumps({**base, "id": "7" * 32, "images": [{"id": SHA_A, "file": "../../secret.png"}]}), "8": json.dumps({**base, "id": "8" * 32, "created": float("nan")}), "9": "[" * 100_000}
        for digit, text in contents.items():
            self.file(digit * 32).write_text(text, encoding="utf-8")
        (self.folder / "copy of a.character.json").write_text("{}", encoding="utf-8")
        _, body = await self.get("characters")
        self.assertEqual([item["id"] for item in body["characters"]], [good["id"]])
        self.assertEqual(body["unreadable"], [*(f"{digit * 32}.character.json" for digit in contents), "copy of a.character.json"])
        for digit, text in contents.items():
            self.assertEqual((await self.post(f"characters/{digit * 32}/update", {"revision": 1, "name": "X"}, 409))["code"], "character_unreadable")
            self.assertEqual((await self.post(f"characters/{digit * 32}/delete", {}, 409))["code"], "character_unreadable")
            self.assertEqual(self.file(digit * 32).read_text(encoding="utf-8"), text)

    async def test_unknown_keys_survive(self):
        character = await self.create(outfits=[{"name": "Robe"}], loras=[{"name": "film_grain.safetensors"}])
        character = (await self.upload(character, [("a.png", RED)]))["character"]
        data = self.stored(character["id"])
        data["later"] = {"a": 1}
        for key in ("outfits", "loras", "images"):
            data[key][0]["extra"] = key
        self.file(character["id"]).write_text(json.dumps(data), encoding="utf-8")
        character = await self.update(character, face="x", outfits=[{**character["outfits"][0], "tags": "robe"}, {"name": "New"}], loras=[{"name": "film_grain.safetensors", "strength": 0.5}],
                                      images=[{"id": character["images"][0]["id"], "role": "face", "outfit": "", "nsfw_level": 1}])
        data = self.stored(character["id"])
        self.assertEqual((data["later"], data["face"], [data[key][0]["extra"] for key in ("outfits", "loras", "images")]), ({"a": 1}, "x", ["outfits", "loras", "images"]))
        self.assertEqual((data["outfits"][0]["tags"], data["loras"][0]["strength"], data["images"][0]["role"]), ("robe", 0.5, "face"))

    async def test_the_folder_setting(self):
        other = self.T + "/shared"
        await self.create()
        await self.post("settings", {"characters_path": other})
        _, body = await self.get("characters")
        self.assertEqual((body["folder"], body["characters"]), (other, []))
        await self.create(name="Elsewhere")
        self.assertEqual((len(os.listdir(other)), len(self.names())), (1, 1))
        await self.post("settings", {"characters_path": self.T + "/gone"})
        report = self.context.doctor.library_folders(await self.context.settings.get())
        self.assertIn(f"The characters folder {self.T}/gone does not exist.", report["details"])


class Loras(CharacterCase):
    async def test_add_and_syntax(self):
        character = await self.create(loras=[{"name": "film_grain.safetensors", "sha256": SHA_A, "strength": 0.8, "clip_strength": 0.5}, {"name": "gone.safetensors"}])
        answer = await self.post(f"characters/{character['id']}/add", {"file_paths": [f"{self.L}/styles/detail_tweaker.safetensors", f"{self.L}/film_grain.safetensors", f"{self.L}/no.safetensors"]})
        self.assertEqual((answer["added"], [item["reason"] for item in answer["skipped"]], answer["character"]["revision"]), (["styles/detail_tweaker.safetensors"], ["duplicate", "not_found"], 2))
        _, body = await self.get(f"characters/{character['id']}/syntax")
        self.assertEqual((body["code"], body["skipped"]), ("<lora:film_grain:0.8:0.5> <lora:styles/detail_tweaker:1:1>", [{"name": "gone.safetensors", "reason": "missing"}]))
        answer = await self.post(f"characters/{character['id']}/add", {"file_paths": [f"{self.L}/film_grain.safetensors"]})
        self.assertEqual(answer["character"]["revision"], 2)


    async def test_the_characters_of_a_lora(self):
        await self.create(name="bram", loras=[{"name": "other system/film_grain.safetensors"}, {"name": "gone.safetensors"}])
        await self.create(name="Ayla", loras=[{"name": "renamed.safetensors", "sha256": SHA_A, "active": False}])
        await self.create(name="Cleo", loras=[{"name": "styles/detail_tweaker.safetensors"}])
        _, everyone = await self.get("characters")
        _, body = await self.get(f"characters/by-lora?file_path={quote(self.L)}/film_grain.safetensors")
        self.assertEqual(body["characters"], everyone["characters"][:2])
        self.assertEqual([item["name"] for item in body["characters"]], ["Ayla", "bram"])
        _, body = await self.get(f"characters/by-lora?file_path={quote(self.L)}/styles/ink_wash.safetensors")
        self.assertEqual(body["characters"], [])
        for query, status, code in (("", 400, "invalid_parameter"), (f"?file_path={quote(self.L)}/no.safetensors", 404, "not_found")):
            response, body = await self.get(f"characters/by-lora{query}")
            self.assertEqual((response.status, body["code"]), (status, code))


class Images(CharacterCase):
    async def test_upload_serve_and_delete(self):
        character = await self.create()
        turned = picture("green", (20, 10), "JPEG", exif=(exif := Image.Exif()).__setitem__(0x0112, 6) or exif)
        body = await self.upload(character, [("red.png", RED), ("again.png", RED), ("notes.png", b"no image at all, just text"), ("cut.png", RED[:40]), ("turned.jpg", turned)], role="face")
        added = body["character"]
        self.assertEqual((body["added"], added["revision"], added["cover"]), ([sha(RED), sha(turned)], 2, sha(RED)))
        self.assertEqual([error.split(":")[0] for error in body["errors"]], ["again.png", "notes.png", "cut.png"])
        self.assertEqual(added["images"], [{"id": sha(RED), "role": "face", "outfit": "", "nsfw_level": 0, "width": 12, "height": 8, "size": len(RED)},
                                           {"id": sha(turned), "role": "face", "outfit": "", "nsfw_level": 0, "width": 10, "height": 20, "size": len(turned)}])
        self.assertEqual(self.names(), sorted([f"{added['id']}.character.json", f"{added['id']}_{sha(RED)[:16]}.png", f"{added['id']}_{sha(turned)[:16]}.jpg"]))
        response = await self.client.get(f"/api/lm/characters/{added['id']}/images/{sha(RED)}")
        self.assertEqual((await response.read(), response.headers["Content-Type"], response.headers["X-Content-Type-Options"]), (RED, "image/png", "nosniff"))
        self.assertIn("immutable", response.headers["Cache-Control"])
        again = await self.upload(added, [("red.png", RED)])
        self.assertEqual((again["added"], len(again["errors"]), again["character"]["revision"]), ([], 1, 2))
        self.assertEqual((await self.post(f"characters/{added['id']}/images/{sha(RED)}/delete", {"revision": 1}, 409))["code"], "revision_conflict")
        left = (await self.post(f"characters/{added['id']}/images/{sha(RED)}/delete", {"revision": 2}))["character"]
        self.assertEqual((left["revision"], left["cover"], len(left["images"]), len(self.names())), (3, sha(turned), 1, 2))
        self.assertEqual(os.listdir(self.context.detail.tmp_dir), [])

    async def test_refused_uploads(self):
        character = await self.create()
        for fields in ({"role": "pose"}, {"outfit": "0123abcd"}, {"revision": "x"}):
            await self.upload(character, [("a.png", RED)], 400, **fields)
        await self.upload(character, [], 400)
        self.assertEqual((await self.upload(character, [("a.png", RED)], 409, revision=5))["code"], "revision_conflict")
        with mock.patch.object(example_routes, "limit_of", return_value=10):
            self.assertEqual((await self.upload(character, [("a.png", RED)], 413))["code"], "too_large")
        with mock.patch.object(characters.previews, "MAX_PIXELS", 10):
            self.assertIn("megapixels", (await self.upload(character, [("a.png", RED)]))["errors"][0])
        with mock.patch.object(characters, "MAX_IMAGES", 1):
            self.assertEqual(len((await self.upload(character, [("a.png", RED), ("b.webp", BLUE)]))["errors"]), 1)
        self.assertEqual(len(self.names()), 2)
        self.assertEqual(os.listdir(self.context.detail.tmp_dir), [])

    async def test_image_ids_are_no_paths(self):
        character = (await self.upload(await self.create(), [("a.png", RED)]))["character"]
        for image in ("..%2F..%2Fsettings.json", "..", sha(RED)[:16], f"{character['id']}_{sha(RED)[:16]}.png", sha(BLUE), sha(RED).upper()):
            for query in ("", "?thumb=1"):
                response = await self.client.get(f"/api/lm/characters/{character['id']}/images/{image}{query}")
                self.assertIn(response.status, (404, 405), image)
        target = self.folder / f"{character['id']}_{sha(RED)[:16]}.png"
        target.unlink()
        self.assertEqual((await self.get(f"characters/{character['id']}/images/{sha(RED)}"))[0].status, 404)
        secret = self.tmp / "secret.png"
        secret.write_bytes(RED)
        target.symlink_to(secret)
        self.assertEqual((await self.get(f"characters/{character['id']}/images/{sha(RED)}"))[0].status, 404)

    async def test_thumbnails_are_a_cache(self):
        large = picture("red", (1000, 500))
        character = (await self.upload(await self.create(), [("large.png", large)]))["character"]
        url = f"/api/lm/characters/{character['id']}/images/{sha(large)}?thumb=1"
        for _ in range(2):
            response = await self.client.get(url)
            with Image.open(io.BytesIO(await response.read())) as image:
                self.assertEqual((image.format, image.size, response.headers["Content-Type"]), ("WEBP", (480, 240), "image/webp"))
            thumbs = Path(self.context.library.home, "thumbs", "characters")
            (thumbs / f"{sha(large)}.webp").unlink()
        await self.client.get(url)
        await self.post(f"characters/{character['id']}/images/{sha(large)}/delete", {"revision": 2})
        self.assertEqual(os.listdir(thumbs), [])

    async def test_duplicate_copies_the_images(self):
        character = (await self.upload(await self.create(face="silver hair", outfits=[{"name": "Robe"}]), [("a.png", RED), ("b.webp", BLUE)]))["character"]
        await self.update(character, pinned=True, notes="n")
        copy = (await self.post(f"characters/{character['id']}/duplicate"))["character"]
        self.assertNotEqual(copy["id"], character["id"])
        self.assertEqual((copy["name"], copy["revision"], copy["pinned"], copy["notes"], copy["face"], copy["cover"]), ("Ayla (copy)", 1, False, "n", "silver hair", sha(RED)))
        self.assertEqual((copy["outfits"], copy["images"]), (character["outfits"], character["images"]))
        await self.post(f"characters/{character['id']}/delete")
        response = await self.client.get(f"/api/lm/characters/{copy['id']}/images/{sha(BLUE)}")
        self.assertEqual(await response.read(), BLUE)
        self.assertEqual((await self.post(f"characters/{copy['id']}/duplicate"))["character"]["name"], "Ayla (copy) (copy)")


class Delete(CharacterCase):
    async def test_delete_and_undo(self):
        character = (await self.upload(await self.create(), [("a.png", RED)]))["character"]
        files = self.names()
        batch = (await self.post(f"characters/{character['id']}/delete"))["batch_id"]
        self.assertEqual((self.names(), await self.show(character["id"])), ([], (404, "not_found")))
        answer = await self.post("undo-delete", {"batch_id": batch})
        self.assertEqual(answer["kind"], "character")
        self.assertEqual((self.names(), await self.show(character["id"])), (files, character))
        batch = (await self.post(f"characters/{character['id']}/delete"))["batch_id"]
        self.now += 30
        self.assertEqual((await self.post("undo-delete", {"batch_id": batch}, 404))["code"], "expired")
        self.assertEqual(list(self.folder.iterdir()), [])

    async def test_the_folder_is_closed_to_the_model_file_operations(self):
        await self.post("settings", {"characters_path": f"{self.L}/people"})
        character = await self.create()
        for route, body in (("delete-folder", {"folder_path": f"{self.L}/people"}), ("rename-folder", {"folder_path": f"{self.L}/people", "new_name": "x"})):
            response, answer = await self.call("POST", f"/api/lm/loras/{route}", json=body)
            self.assertEqual((response.status, answer["code"]), (400, "protected"), route)
        self.assertEqual(await self.show(character["id"]), character)

    async def test_the_trash_also_after_a_restart(self):
        await self.post("settings", {"trash_retention_days": 7})
        character = (await self.upload(await self.create(), [("a.png", RED)]))["character"]
        other = await self.create(name="Bram")
        for item in (character, other):
            await self.post(f"characters/{item['id']}/delete")
        self.ops.batches.index.clear()
        await self.service.adopt_staged()
        _, body = await self.get("trash?kind=character")
        self.assertEqual({(item["kind"], item["name"], item["file_name"], item["restorable"]) for item in body["items"]},
                         {("character", "Ayla", character["id"], True), ("character", "Bram", other["id"], True)})
        self.assertEqual((await self.get("trash?kind=recipe"))[1]["items"], [])
        kept = {item["name"]: item["batch_id"] for item in body["items"]}
        await self.post("trash/restore", {"items": [{"batch_id": kept["Ayla"]}]})
        self.assertEqual(await self.show(character["id"]), character)
        self.assertEqual((await self.post("trash/purge", {"batch_ids": [kept["Bram"]]}))["purged"], 1)
        self.assertEqual((await self.get("trash"))[1]["items"], [])
        self.assertEqual(await self.show(other["id"]), (404, "not_found"))


ROWS = [("silver_hair", "general", ""), ("blue_eyes", "general", "appearance:eyes"), ("closed_eyes", "general", "appearance:eyes"), ("twintails", "general", "appearance:hair"),
        ("cat_ears", "general", "appearance:anatomy"), ("tail", "general", "appearance:anatomy"), ("upper_body", "general", "appearance:anatomy"), ("pubic_hair", "general", "appearance:anatomy"),
        ("1girl", "general", "appearance:demographics"), ("white_dress", "general", "clothing:outfit"), ("full_body", "general", "clothing:outfit"), ("apron", "general", "other:unclassified"),
        ("smile", "general", "pose:expression"), ("adjusting_hair", "general", "pose:gesture"), ("outdoors", "general", "scenery:setting"), ("hatsune_miku", "character", "other:character"),
        ("vocaloid", "copyright", "other:copyright"), ("some_artist", "artist", ""), ("highres", "meta", "other:meta"), ("a_tag_with_far_more_than_six_words_in_it", "general", "scenery:props")]


class Draft(CharacterCase):
    def catalog(self):
        folder = Path(self.context.tags.folder)
        folder.mkdir(parents=True, exist_ok=True)
        with open(folder / "tags.csv", "w", encoding="utf-8", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["tag", "danbooru_category", "slot", "post_count", "aliases"])
            writer.writerows([name, category, slot, 1000, ""] for name, category, slot in ROWS)
        (folder / "wiki.jsonl").write_text("", encoding="utf-8")
        tagcatalog.build(str(folder / "wiki.jsonl"), str(folder / "tags.csv"), self.context.tags.path, tagcatalog.SOURCES)

    async def draft(self, **body):
        answer = await self.post("characters/draft", body)
        return answer["draft"], answer["catalog"]

    async def test_with_a_catalog(self):
        self.catalog()
        text = ("1girl, hatsune miku, vocaloid, (silver_hair:1.2), (blue eyes, white dress:1.1), closed eyes, twintails, cat ears, tail, pubic hair, upper body, full body, apron, smile, "
                "adjusting hair, outdoors, some artist, highres, a tag with far more than six words in it, Silver Hair, mystery, <lora:grain:0.8>\n"
                "She stands in a quiet garden, smiling.\na very old lantern hangs above the door")
        draft, catalog = await self.draft(text=text)
        self.assertTrue(catalog)
        self.assertEqual((draft["face"], draft["body"], draft["outfit"]),
                         ("hatsune miku, vocaloid, (silver_hair:1.2), (blue eyes:1.1), twintails, cat ears", "tail, pubic hair", "(white dress:1.1), apron"))
        self.assertEqual(draft["description"], "She stands in a quiet garden, smiling. a very old lantern hangs above the door")
        self.assertEqual({item["tag"]: item["section_label"] for item in draft["left_out"]},
                         {"1girl": "Appearance · People", "closed eyes": "Appearance · Eyes", "upper body": "Appearance · Body", "full body": "Clothing · Outfit", "smile": "Pose · Expression",
                          "adjusting hair": "Pose · Gesture", "outdoors": "Scenery · Setting", "some artist": "Artist", "highres": "Other · Meta", "a tag with far more than six words in it": "Scenery · Props",
                          "mystery": ""})
        self.assertEqual((draft["name"], draft["negative"], draft["loras"]), ("", "", []))
        self.assertEqual(self.names(), [])

    async def test_without_a_catalog(self):
        draft, catalog = await self.draft(text="1girl, silver hair, blue eyes, closed eyes, freckles, mole under eye, white dress, holding hat, smile")
        self.assertFalse(catalog)
        self.assertEqual((draft["face"], draft["body"], draft["outfit"]), ("silver hair, blue eyes, freckles, mole under eye", "", "white dress"))
        self.assertEqual([item["tag"] for item in draft["left_out"]], ["1girl", "closed eyes", "holding hat", "smile"])
        draft, _ = await self.draft(text="slender, athletic build, slim waist pose, solo")
        self.assertEqual(draft["body"], "slender, athletic build")

    async def test_from_a_recipe(self):
        Path(self.R).mkdir(parents=True, exist_ok=True)
        loras = [{"file_name": "other name", "hash": SHA_A, "strength": 0.7}, {"file_name": "ink_wash", "hash": "", "strength": "0.5", "exclude": True}, {"file_name": "gone", "hash": SHA_B[:10] + "x"},
                 {"file_name": "film_grain", "hash": ""}, {"file_name": "", "hash": ""}]
        Path(self.R, "r1.recipe.json").write_text(json.dumps({"title": "Evening " + "x" * 200, "loras": loras, "gen_params": {"prompt": "silver hair, white dress", "negative_prompt": " lowres "}}), encoding="utf-8")
        await self.call("GET", "/api/lm/recipes/scan")
        draft, _ = await self.draft(recipe_id="r1")
        self.assertEqual((draft["face"], draft["outfit"], draft["negative"], len(draft["name"])), ("silver hair", "white dress", "lowres", 100))
        self.assertEqual([(entry["name"], entry["sha256"], entry["strength"], entry["clip_strength"], entry["active"], entry["missing"]) for entry in draft["loras"]],
                         [("film_grain.safetensors", SHA_A, 0.7, 0.7, True, False), ("styles/ink_wash.safetensors", "c" * 64, 0.5, 0.5, False, False), ("gone.safetensors", "", 1.0, 1.0, True, True)])
        await self.create(loras=draft["loras"], face=draft["face"], name=draft["name"])
        self.assertEqual((await self.post("characters/draft", {"recipe_id": "nope"}, 404))["code"], "not_found")
        for body in ({}, {"text": " "}, {"text": 3}, {"text": "a", "recipe_id": "r1"}, {"text": "a", "file_path": f"{self.L}/film_grain.safetensors"}, {"file_path": ""}, {"file_path": 3}):
            await self.post("characters/draft", body, 400)

    async def test_from_a_lora(self):
        answer = await self.post("characters/draft", {"file_path": f"{self.L}/styles/detail_tweaker.safetensors"})
        draft = answer["draft"]
        self.assertEqual((answer["found"], draft["name"], draft["face"], draft["body"], draft["outfit"], draft["description"], draft["negative"], draft["left_out"]),
                         (True, "Detail Tweaker", "", "", "", "", "", []))
        self.assertEqual([(entry["name"], entry["sha256"], entry["strength"], entry["clip_strength"], entry["active"], entry["missing"]) for entry in draft["loras"]],
                         [("styles/detail_tweaker.safetensors", SHA_B, 1.0, 1.0, True, False)])
        for path in (f"{self.L}/no.safetensors", "/etc/passwd"):
            self.assertEqual((await self.post("characters/draft", {"file_path": path}, 404))["code"], "not_found")

    async def image(self, data, status=200, part="image", **kw):
        form = FormData()
        form.add_field(part, data, filename="a.png", content_type="application/octet-stream")
        response, body = await self.call("POST", "/api/lm/characters/draft-image", data=form, **kw)
        self.assertEqual(response.status, status, body)
        self.assertEqual(os.listdir(self.context.detail.tmp_dir) if os.path.isdir(self.context.detail.tmp_dir) else [], [])
        return body

    @staticmethod
    def png(**texts):
        info = PngImagePlugin.PngInfo()
        for key, value in texts.items():
            info.add_text(key, value)
        return picture("red", pnginfo=info)

    async def test_from_an_image(self):
        text = ("silver hair, white dress, outdoors <lora:film_grain:0.7> <lora:styles/ink_wash:inf> <lora:gone:0.4>\nNegative prompt: lowres\n"
                f"Steps: 20, Sampler: Euler, Seed: 1, Lora hashes: \"other: {SHA_B[:10]}\"")
        exif = Image.Exif()
        exif.get_ifd(0x8769)[0x9286] = b"UNICODE\x00" + text.encode("utf-16-be")
        for data in (self.png(parameters=text), picture("red", kind="JPEG", exif=exif), picture("red", kind="WEBP", exif=exif)):
            answer = await self.image(data)
            draft = answer["draft"]
            self.assertEqual((answer["found"], answer["catalog"], draft["name"], draft["face"], draft["outfit"], draft["negative"]), (True, False, "", "silver hair", "white dress", "lowres"))
            self.assertEqual([item["tag"] for item in draft["left_out"]], ["outdoors"])
            self.assertEqual([(entry["name"], entry["strength"], entry["missing"]) for entry in draft["loras"]],
                             [("film_grain.safetensors", 0.7, False), ("styles/ink_wash.safetensors", 1.0, False), ("gone.safetensors", 0.4, True), ("styles/detail_tweaker.safetensors", 1.0, False)])
        self.assertEqual((self.names(), self.fake.requests), ([], []))

    async def test_the_sources_go_in_the_order_of_the_recipes(self):
        graph = {"1": {"class_type": "KSampler", "inputs": {"positive": ["2", 0], "negative": ["3", 0], "model": ["4", 0], "seed": 1, "steps": 2}},
                 "2": {"class_type": "CLIPTextEncode", "inputs": {"text": "blue eyes", "clip": ["4", 1]}}, "3": {"class_type": "CLIPTextEncode", "inputs": {"text": "blurry", "clip": ["4", 1]}},
                 "4": {"class_type": "LoraLoaderModelOnly", "inputs": {"lora_name": "film_grain.safetensors", "strength_model": 0.5}}, "9": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}}}
        draft = (await self.image(self.png(prompt=json.dumps(graph))))["draft"]
        self.assertEqual((draft["face"], draft["negative"], [(entry["name"], entry["strength"]) for entry in draft["loras"]]), ("blue eyes", "blurry", [("film_grain.safetensors", 0.5)]))
        block = json.dumps({"gen_params": {"prompt": "freckles"}, "loras": []})
        draft = (await self.image(self.png(prompt=json.dumps(graph), parameters=f"silver hair\nSteps: 20, Sampler: Euler, Seed: 1\nRecipe metadata: {block}")))["draft"]
        self.assertEqual((draft["face"], draft["negative"], len(draft["loras"])), ("freckles", "blurry", 1))

    async def test_images_without_a_prompt(self):
        empty = {"name": "", "face": "", "body": "", "outfit": "", "description": "", "left_out": [], "negative": "", "loras": []}
        strange = [{"1": []}, {"1": {"inputs": []}}, {"1": {"class_type": [], "inputs": {"images": [1, 2]}}}, {"1": {"class_type": "SaveImage", "inputs": {"images": ["1", 0]}}}]
        blocks = [{"gen_params": {"prompt": 5}}, {"loras": [{"file_name": 3, "hash": 4}], "gen_params": {"prompt": "a"}}]
        for data in (RED, BLUE, self.png(parameters="  "), self.png(prompt="[" * 100_000), *(self.png(prompt=json.dumps(graph)) for graph in strange),
                     *(self.png(parameters=f"Recipe metadata: {json.dumps(block)}") for block in blocks), self.png(parameters="Negative prompt: a\nSteps: 20, Sampler: Euler, Seed: 1, Model: <lora:a:1>")):
            answer = await self.image(data)
            self.assertEqual((answer["draft"], answer["found"]), (empty, False))

    async def test_refused_images(self):
        for data in (b"plain text", b"", RED[:40], picture("red", kind="GIF")):
            self.assertRegex((await self.image(data, 400))["error"], r"^[A-Z].*\.$")
        await self.image(RED, 400, part="files")
        await self.post("characters/draft-image", {}, 400)
        await self.image(self.png(parameters="a, " * 20_000), 400)
        self.assertEqual((await self.image(RED, 403, headers=FOREIGN))["code"], "csrf_blocked")
        with mock.patch.object(character_routes, "IMAGE_LIMIT", 10):
            self.assertEqual((await self.image(RED, 413))["code"], "too_large")


class RecipeFiles(RecipeCase):
    async def test_a_recipe_the_index_cannot_hold_leaves_the_others(self):
        Path(self.R).mkdir(parents=True, exist_ok=True)
        for name, text in (("good", '{"title": "Good"}'), ("lone", '{"title": "\\ud800"}'), ("deep", "[" * 100_000)):
            Path(self.R, f"{name}.recipe.json").write_text(text, encoding="utf-8")
        await self.call("GET", "/api/lm/recipes/scan")
        _, body = await self.get("recipes")
        self.assertEqual({item["id"] for item in body["items"]} & {"good", "lone", "deep"}, {"good"})


class Text(unittest.TestCase):
    def test_tags_are_split_outside_brackets(self):
        cases = {"a, b,, c\nd": ["a", "b", "c", "d"], "(a, b:1.2), c": ["(a:1.2)", "(b:1.2)", "c"], "(a, (b:1.3))": ["(a)", "((b:1.3))"], "{x, y|z}, [a, b]": ["{x, y|z}", "[a, b]"],
                 ":(, blue eyes": [":(", "blue eyes"], r"miku \(a, b\)": [r"miku \(a", r"b\)"], "(a:1.2)": ["(a:1.2)"], "()": ["()"]}
        for text, expected in cases.items():
            self.assertEqual(tags_of(text), expected, text)

    def test_every_spelling_has_one_key(self):
        for tag in ("long hair", "Long_Hair", "(long hair:1.2)", "((long  hair))", "[long hair]", "(long_hair : 1.1)"):
            self.assertEqual(tag_key(tag), "long_hair", tag)
        # The web app holds the same rule (ui/src/utils/tagText.ts).
        for case in json.loads((Path(__file__).parent / "fixtures" / "tag-keys.json").read_text(encoding="utf-8")):
            self.assertEqual(tag_key(case["text"]), case["key"], case["text"])
        self.assertEqual(tag_key(r"miku \(racing\)"), tag_key("miku_(racing)"))
        self.assertEqual([tag_key(tag) for tag in ("(:3)", ":3", "()", "ratio:1.5")], [":3", ":3", "()", "ratio:1.5"])

    def test_the_text_of_a_character(self):
        record = {"face": "silver hair, (heterochromia:1.2)", "body": "tail, Silver_Hair", "description": "A tall mage.", "negative": " hat ",
                  "outfits": [{"id": "0123abcd", "tags": "robe, heterochromia, (tail, staff:0.9)", "description": "She wears a robe"}, {"id": "abcd0123", "tags": "", "description": ""}]}
        self.assertEqual(character_text(record), {
            "": {"tags": "silver hair, (heterochromia:1.2), tail", "face_tags": "silver hair, (heterochromia:1.2)", "description": "A tall mage.", "negative": "hat"},
            "0123abcd": {"tags": "silver hair, (heterochromia:1.2), tail, robe, (staff:0.9)", "face_tags": "silver hair, (heterochromia:1.2)", "description": "A tall mage. She wears a robe", "negative": "hat"},
            "abcd0123": {"tags": "silver hair, (heterochromia:1.2), tail", "face_tags": "silver hair, (heterochromia:1.2)", "description": "A tall mage.", "negative": "hat"}})

    def test_many_brackets_take_no_time(self):
        self.assertEqual(len(tags_of("(" * 8000)), 1)
        tag_key("(" * 1000 + "a" + ")" * 1000)

    def test_sentences_and_tag_lists(self):
        self.assertEqual(read("1girl, silver hair, blue eyes. BREAK red dress"), (["1girl", "silver hair", "blue eyes", "red dress"], []))
        tags, prose = read("A woman with silver hair, blue eyes and a smile stands in a field. She wears a red dress.")
        self.assertEqual((tags, divide(tags, prose, {})["description"]), ([], "A woman with silver hair, blue eyes and a smile stands in a field. She wears a red dress."))


if __name__ == "__main__":
    unittest.main()
