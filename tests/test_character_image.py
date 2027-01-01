import json
import os
import tempfile
import unittest
from unittest.mock import Mock, patch

from test_nodes import pack, paths
from test_save_image import graph, meta

from PIL import Image

CHARACTER = "ab" * 16
SHEET, ROBE_FACE, PLAIN_FACE, ARMOR_BODY = ("1" * 64, "2" * 64, "3" * 64, "4" * 64)
RECORD = {
    "id": CHARACTER, "name": "Mira Vale", "outfit": "0a", "outfits": [{"id": "0a", "name": "Robe"}, {"id": "0b", "name": "Armor"}],
    "images": [{"id": SHEET, "role": "sheet", "outfit": ""}, {"id": PLAIN_FACE, "role": "face", "outfit": ""}, {"id": ROBE_FACE, "role": "face", "outfit": "0a"},
               {"id": "5" * 64, "role": "face", "outfit": "0a"}, {"id": ARMOR_BODY, "role": "full_body", "outfit": "0b"}],
}


class CharacterImageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = os.path.join(folder.name, "user", "moobox")
        self.folder = os.path.join(self.home, "characters")
        os.makedirs(self.folder)
        for item in (patch.object(paths, "get_user_directory", return_value=os.path.dirname(self.home)), patch.dict(os.environ, {"MOOBOX_MANAGER": "0"})):
            item.start()
            self.addCleanup(item.stop)

    def add(self, image_id, color=(255, 0, 0), size=(2, 1), extension="png", folder=None, mode="RGB", **options):
        path = os.path.join(folder or self.folder, f"{CHARACTER}_{image_id[:16]}.{extension}")
        Image.new(mode, size, color).save(path, **options)
        return path

    def load(self, role, **record):
        character = pack.MooBoxCharacter.execute(json.dumps({**RECORD, **record})).result[0]
        return pack.MooBoxCharacterImage.execute(character, role).result[0]

    def color(self, role, **record):
        return [round(value * 255) for value in self.load(role, **record)[0, 0, 0].tolist()]

    def test_the_chosen_outfit_goes_before_an_image_without_an_outfit(self):
        for image_id, color in ((SHEET, (10, 0, 0)), (ROBE_FACE, (20, 0, 0)), (PLAIN_FACE, (30, 0, 0)), (ARMOR_BODY, (40, 0, 0))):
            self.add(image_id, color)
        self.assertEqual(self.color("sheet"), [10, 0, 0])
        self.assertEqual(self.color("face"), [20, 0, 0])
        self.assertEqual([self.color("face", outfit=outfit) for outfit in ("0b", "", "removed")], [[30, 0, 0]] * 3)
        self.assertEqual(self.color("full body", outfit="0b"), [40, 0, 0])

    def test_no_image_for_the_role_says_what_to_do(self):
        for role, record, message in (("full body", {}, "Mira Vale has no image with the role 'full body' for the outfit Robe, .*Add one on the Characters page .* press Refresh"),
                                      ("full body", {"outfit": ""}, "Mira Vale has no image with the role 'full body'\\. Add one"), ("other", {"images": "x", "name": ""}, "The character has no image")):
            with self.assertRaisesRegex(ValueError, message):
                self.load(role, **record)

    def test_every_format_gives_a_float_image_as_it_is_shown(self):
        # An EXIF orientation of 6 turns a wide picture upright.
        exif = Image.Exif()
        exif[0x0112] = 6
        for extension in ("jpg", "webp", "png"):
            path = self.add(SHEET, size=(32, 16), extension=extension, exif=exif)
            image = self.load("sheet")
            self.assertEqual((tuple(image.shape), str(image.dtype)), ((1, 32, 16, 3), "torch.float32"), extension)
            self.assertGreater(image[0, 0, 0, 0].item(), 0.95)
            os.remove(path)
        for mode, color in (("RGBA", (0, 51, 255, 0)), ("L", 51)):
            self.add(SHEET, color, mode=mode)
            self.assertEqual(self.color("sheet"), [0, 51, 255] if mode == "RGBA" else [51] * 3)

    def test_the_folder_of_the_settings(self):
        other = os.path.join(os.path.dirname(os.path.dirname(self.home)), "elsewhere")
        os.makedirs(other)
        self.add(SHEET, (10, 0, 0))
        self.add(SHEET, (20, 0, 0), folder=other)
        default, moved = [10, 0, 0], [20, 0, 0]
        for text, color in ((json.dumps({"characters_path": other}), moved), (json.dumps({"characters_path": ""}), default), ('{"characters_path"', default), ("[]", default),
                            ('{"characters_path": 5}', default), ('{"characters_path": "relative"}', default)):
            with open(os.path.join(self.home, "settings.json"), "w", encoding="utf-8") as file:
                file.write(text)
            self.assertEqual(self.color("sheet"), color, text)

    def test_a_missing_file_a_wrong_id_and_a_link_are_not_in_the_library(self):
        message = "image of Mira Vale with the role 'sheet' is not in the library of this system"
        with self.assertRaisesRegex(ValueError, message):
            self.load("sheet")
        path = self.add(SHEET)
        os.rename(path, os.path.join(self.home, os.path.basename(path)))
        for record in ({"id": f"../{CHARACTER}"}, {"id": CHARACTER.upper()}, {"id": ""}, {"images": [{"id": f"/../{SHEET}", "role": "sheet"}]}, {"images": [{"id": SHEET[:16], "role": "sheet"}]}):
            with self.assertRaisesRegex(ValueError, message):
                self.load("sheet", **record)
        try:
            os.symlink(os.path.join(self.home, os.path.basename(path)), path)
        except OSError:
            self.skipTest("links are not allowed on this system")
        with self.assertRaisesRegex(ValueError, message):
            self.load("sheet")

    def test_schema(self):
        kind = lambda io_type: Mock(Input=lambda name, **options: (io_type, name, options), Output=lambda name: (io_type, name))
        with patch.object(pack, "io", Mock(Schema=lambda **fields: fields, Custom=kind, Combo=kind("Combo"), Image=kind("Image"))):
            schema = pack.MooBoxCharacterImage.define_schema()
        self.assertEqual((schema["node_id"], schema["display_name"], schema["category"], schema["outputs"]), ("MooBoxCharacterImage", "Character Image (MooBox)", "MooBox/Prompt", [("Image", "image")]))
        (wire, name, character), (combo, role, options) = schema["inputs"]
        self.assertEqual((wire, name, character.get("optional")), ("MOOBOX_CHARACTER", "character", None))
        self.assertEqual((combo, role, options["options"], options["default"]), ("Combo", "role", ["sheet", "face", "full body", "other"], "sheet"))


class StudioImageTests(unittest.TestCase):
    DESIGN, PICTURE = "cd" * 16, "6" * 64

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = os.path.join(folder.name, "user", "moobox")
        self.folder = os.path.join(self.home, "studio", "designs", self.DESIGN)
        os.makedirs(self.folder)
        for item in (patch.object(paths, "get_user_directory", return_value=os.path.dirname(self.home)), patch.dict(os.environ, {"MOOBOX_MANAGER": "0"})):
            item.start()
            self.addCleanup(item.stop)

    def test_the_picture_of_a_design_with_the_manager_off(self):
        Image.new("RGB", (3, 2), (0, 255, 0)).save(os.path.join(self.folder, f"{self.PICTURE[:16]}.webp"), lossless=True)
        image = pack.MooBoxStudioImage.execute(self.DESIGN, self.PICTURE).result[0]
        self.assertEqual((tuple(image.shape), [round(value * 255) for value in image[0, 0, 0].tolist()]), ((1, 2, 3, 3), [0, 255, 0]))

    def test_a_picture_that_is_not_there_and_ids_that_are_no_ids(self):
        Image.new("RGB", (3, 2)).save(os.path.join(os.path.dirname(self.folder), "outside.png"))
        for design, picture in ((self.DESIGN, "7" * 64), ("ef" * 16, self.PICTURE), ("", ""), ("..", "outside"), (self.DESIGN, "../outside")):
            with self.assertRaisesRegex(ValueError, "not in a design of the Studio on this system"):
                pack.MooBoxStudioImage.execute(design, picture)

    def test_schema(self):
        kind = lambda io_type: Mock(Input=lambda name, **options: (io_type, name, options), Output=lambda name: (io_type, name))
        with patch.object(pack, "io", Mock(Schema=lambda **fields: fields, String=kind("String"), Image=kind("Image"))):
            schema = pack.MooBoxStudioImage.define_schema()
        self.assertEqual((schema["node_id"], schema["display_name"], schema["category"], schema["outputs"]), ("MooBoxStudioImage", "Studio Image (MooBox)", "MooBox/Prompt", [("Image", "image")]))
        self.assertEqual([(kind, name) for kind, name, _ in schema["inputs"]], [("String", "design"), ("String", "picture")])


class CharacterTokenTests(unittest.TestCase):
    @staticmethod
    def character(name):
        return {"class_type": "MooBoxCharacter", "inputs": {"character_data": json.dumps({"name": name})}}

    def names(self, prompt):
        return meta.character_names(prompt, "9")

    def test_every_character_behind_the_image_once_and_nearest_first(self):
        prompt = graph(**{"20": self.character("Mira Vale"), "21": self.character("Tom"), "22": self.character("Mira Vale"), "23": self.character("Unused"), "24": self.character(" "),
                          "30": {"class_type": "MooBoxCharacterImage", "inputs": {"character": ["21", 0], "role": "face"}}})
        self.assertEqual(self.names(prompt), "")
        prompt["5"]["inputs"]["text"] = ["20", 2]
        prompt["6"]["inputs"]["text"] = ["22", 5]
        prompt["4"]["inputs"]["extra"] = ["24", 0]
        self.assertEqual(self.names(prompt), "Mira Vale")
        prompt["8"]["inputs"]["pixels"] = ["30", 0]
        self.assertEqual(self.names(prompt), "Tom, Mira Vale")
        # Only the images count, not what else goes into the save node.
        prompt["9"]["inputs"]["positive"] = ["23", 2]
        self.assertEqual(self.names(prompt), "Tom, Mira Vale")

    def test_a_graph_without_a_sampler_or_with_a_loop_or_no_graph(self):
        prompt = {"9": {"inputs": {"images": ["30", 0]}}, "30": {"class_type": "MooBoxCharacterImage", "inputs": {"character": ["21", 0], "back": ["30", 0]}}, "21": self.character("Tom")}
        self.assertEqual(self.names(prompt), "Tom")
        prompt["21"]["inputs"]["character_data"] = "{"
        for broken in (prompt, None, {}, {"9": {"inputs": {"images": ["gone", 0]}}}, {"9": {"inputs": {}}}):
            self.assertEqual(self.names(broken), "")


if __name__ == "__main__":
    unittest.main()
