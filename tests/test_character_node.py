import json
import unittest
from unittest.mock import Mock, patch

import test_nodes as support
from test_nodes import native, pack, paths

from manager.core.charactertext import added_negative, joined_tags

SELECTION = {"groups": [{"text": "b1", "active": False, "strength": 1, "items": []}]}
RECORD = {
    "id": "f" * 32, "name": "Mira Vale", "revision": 2, "outfit": "0a", "cover": None, "face": "long hair, (blue eyes:1.2)", "body": "tail", "description": "A tall mage.", "negative": "hat, blurry",
    "outfits": [{"id": "0a", "name": "Robe", "tags": "robe, Long_Hair", "description": "She wears a robe."}, {"id": "0b", "name": "Armor", "tags": "armor", "description": ""}],
    "loras": [{"name": "Win\\mage.safetensors", "strength": 0.7, "clipStrength": 0.5, "active": True, "selection": SELECTION}, {"name": "gone.safetensors", "active": False}], "images": [],
}


def run(record=RECORD, **inputs):
    with patch.object(paths, "get_filename_list", return_value=["sub/mage.safetensors", "other.safetensors"]):
        return pack.MooBoxCharacter.execute(record if isinstance(record, str) else json.dumps(record), **inputs).result


class RepeatTests(unittest.TestCase):
    def test_a_repeat_goes_in_every_spelling_and_the_first_one_stays(self):
        for text in ("long hair", "Long_Hair", "(long hair:1.4)", "((long hair))", "[long hair]", "(long_hair, LONG HAIR:1.1)"):
            self.assertEqual(joined_tags("(long hair:1.2)", text + ", smile"), "(long hair:1.2), smile", text)
        self.assertEqual(joined_tags(r"miku \(racing\)", "miku_(racing)", "trig, smile", "Smile"), r"miku \(racing\), trig, smile")

    def test_a_group_keeps_its_form_and_loses_only_its_repeats(self):
        cases = {"(a, b:1.2)": "(a, b:1.2)", "(a,b :1.2)": "(a,b :1.2)", "(a, long hair, b:1.2)": "(a, b:1.2)", "(long hair, tail:1.2)": "", "(a, (long hair, b:1.1):0.9)": "(a, (b:1.1):0.9)",
                 "((long hair:0.7), b:1.2)": "(b:1.2)", "((a, tail:1.2))": "((a:1.2))", "(a, tail)": "(a)", "{long hair|a, b}": "{long hair|a, b}", ":(, a": ":(, a", "(tail, a": "(tail, a", "(,)": "(,)"}
        for text, expected in cases.items():
            self.assertEqual(joined_tags("long hair, tail", text), ", ".join(filter(None, ("long hair, tail", expected))), text)

    def test_the_negative_keeps_its_text(self):
        cases = {("lowres, (blurry:1.3)", "hat, blurry"): "lowres, (blurry:1.3), hat", (" lowres,,x ", "lowres, X"): " lowres,,x ", ("lowres, ", "hat"): "lowres, hat", ("", "hat, Hat"): "hat", ("lowres", ""): "lowres",
                 ("(a, b:1.2)", "(b, c:1.1)"): "(a, b:1.2), (c:1.1)"}
        for (text, negative), expected in cases.items():
            self.assertEqual(added_negative(text, negative), expected)


class CharacterNodeTests(unittest.TestCase):
    def test_the_texts_of_each_outfit(self):
        character, stack, *texts = run()
        self.assertEqual(texts, ["long hair, (blue eyes:1.2), tail, robe", "long hair, (blue eyes:1.2)", "A tall mage. She wears a robe.", "hat, blurry"])
        self.assertEqual(character, {"name": "Mira Vale", **dict(zip(("tags", "face_tags", "description", "negative"), texts)), "id": "f" * 32, "outfit": "0a", "outfit_name": "Robe", "images": []})
        self.assertEqual(run({**RECORD, "outfit": "0b"})[2:5], ("long hair, (blue eyes:1.2), tail, armor", "long hair, (blue eyes:1.2)", "A tall mage."))
        for outfit in ("", "removed", None, ["0a"]):
            self.assertEqual(run({**RECORD, "outfit": outfit})[2:5], ("long hair, (blue eyes:1.2), tail", "long hair, (blue eyes:1.2)", "A tall mage."))

    def test_the_words_of_the_build_and_a_nude_base_come_from_the_copy(self):
        words = {"build_tags": "wide hips, Tail", "build_text": "The body has wide hips.", "base_tags": "nude", "base_text": "The character is nude."}
        character, _, tags, face_tags, description, _ = run({**RECORD, **words, "outfit": ""})
        self.assertEqual((tags, face_tags, description), ("long hair, (blue eyes:1.2), tail, wide hips, nude", "long hair, (blue eyes:1.2)", "A tall mage. The body has wide hips. The character is nude."))
        self.assertEqual((character["tags"], character["description"]), (tags, description))
        # The base is what shows without an outfit; an outfit takes its place.
        self.assertEqual(run({**RECORD, **words})[2:5:2], ("long hair, (blue eyes:1.2), tail, wide hips, robe", "A tall mage. The body has wide hips. She wears a robe."))
        self.assertEqual(run({**RECORD, "build_tags": ["x"], "base_tags": None, "outfit": ""})[2], "long hair, (blue eyes:1.2), tail")

    def test_the_stack_goes_after_the_incoming_one_with_its_word_choices(self):
        own = ("sub/mage.safetensors", 0.7, 0.5, SELECTION)
        self.assertEqual(run()[1], [own])
        self.assertEqual(run(lora_stack=[("other.safetensors", 1.0, 1.0, None)])[1], [("other.safetensors", 1.0, 1.0, None), own])
        with patch.object(pack, "file_words", return_value=["b1", "b2"]), patch.object(paths, "get_filename_list", return_value=["sub/mage.safetensors"]):
            native.LoraLoader.return_value.load_lora = Mock(return_value=(support.PATCHED, "clip"))
            self.assertEqual(pack.MooBoxLoraLoader.execute(support.MODEL, "[]", lora_stack=run()[1]).result[2], "b2")

    def test_it_loads_nothing(self):
        native.LoraLoader.return_value.load_lora = Mock()
        run()
        native.LoraLoader.return_value.load_lora.assert_not_called()

    def test_an_empty_or_malformed_value_only_passes_the_stack_on(self):
        incoming = [("other.safetensors", 1.0, 1.0, None)]
        wrong = {"name": 1, "outfit": {}, "face": ["a"], "body": None, "negative": 2, "outfits": [3, {"id": "", "tags": "robe"}, {"id": "0a", "tags": 4}], "loras": [None, {}, {"name": 5}], "id": 7, "images": [None, {}, {"id": 5, "role": "face"}]}
        for value in (pack.EMPTY_CHARACTER, "", "{", "null", "[]", "3", "[" * 100000, wrong, {"outfits": {}, "loras": "x"}):
            self.assertIs(pack.MooBoxCharacter.validate_inputs(value if isinstance(value, str) else json.dumps(value)), True)
            self.assertEqual(run(value, lora_stack=incoming), ({"name": "", "tags": "", "face_tags": "", "description": "", "negative": "", "id": "", "outfit": "", "outfit_name": "", "images": []}, incoming, "", "", "", ""))

    def test_a_missing_active_lora_is_refused(self):
        with patch.object(paths, "get_filename_list", return_value=["other.safetensors"]):
            message = pack.MooBoxCharacter.validate_inputs(json.dumps(RECORD))
            self.assertIn("mage.safetensors' not found", message)
            self.assertNotIn("gone", message)
        with self.assertRaisesRegex(ValueError, "not found"):
            run({**RECORD, "loras": [{"name": "gone.safetensors"}]})


class CharacterSocketTests(unittest.TestCase):
    def setUp(self):
        categories = patch.object(pack, "tag_categories", return_value={"wlop": 1, "long_hair": 0, "blue_eyes": 0, "tail": 0, "robe": 0})
        categories.start()
        self.addCleanup(categories.stop)
        native.CLIPTextEncode = Mock()
        native.CLIPTextEncode.return_value.encode = Mock(side_effect=lambda clip, text: (f"cond:{text}",))
        native.ConditioningZeroOut = Mock()
        native.ConditioningZeroOut.return_value.zero_out = Mock(side_effect=lambda conditioning: (f"zero:{conditioning}",))
        self.character = run()[0]

    def check(self, node, inputs, without, connected):
        self.assertEqual(node.execute(**inputs).result, without)
        self.assertEqual(node.execute(**inputs, character=None).result, without)
        self.assertEqual(node.execute(**inputs, character=self.character).result, connected)

    def test_illustrious_tags(self):
        inputs = {"tags": "(Long_Hair:1.3), (tail, smile:1.1), 1girl, wlop", "quality_tags": "front", "trigger_words": "trig,, blue_eyes"}
        self.check(pack.MooBoxIllustriousTags, inputs, ("1girl, wlop, (Long_Hair:1.3), blue_eyes, (tail, smile:1.1), trig",), ("1girl, wlop, long hair, (blue eyes:1.2), tail, robe, (smile:1.1), trig",))
        self.check(pack.MooBoxIllustriousTags, {**inputs, "sort": False}, ("(Long_Hair:1.3), (tail, smile:1.1), 1girl, wlop, trig, blue_eyes",),
                   ("long hair, (blue eyes:1.2), tail, robe, (smile:1.1), 1girl, wlop, trig",))

    def test_anima_prompt(self):
        inputs = {"natural_text": " She waits. ", "tags": "wlop, long_hair, 1girl", "trigger_words": "trig,, tail"}
        self.check(pack.MooBoxAnimaPrompt, inputs, ("1girl, @wlop, long_hair, tail, trig, She waits.", "1girl, @wlop, long_hair"),
                   ("1girl, @wlop, long hair, (blue eyes:1.2), tail, robe, trig, A tall mage. She wears a robe. She waits.", "1girl, @wlop, long hair, (blue eyes:1.2), tail, robe"))
        self.check(pack.MooBoxAnimaPrompt, {}, ("", ""), ("long hair, (blue eyes:1.2), tail, robe, A tall mage. She wears a robe.", "long hair, (blue eyes:1.2), tail, robe"))

    def test_tag_text_prompt(self):
        tags, text = "long hair, (blue eyes:1.2), tail, robe, 1girl", "A tall mage. She wears a robe. She waits."
        for order in ("tags first", "text first"):
            self.check(pack.MooBoxTagTextPrompt, {"tags": "1girl,\nlong_hair", "natural_text": "She waits.\n", "order": order},
                       (("1girl, long_hair, She waits." if order == "tags first" else "She waits. 1girl, long_hair"), "1girl, long_hair", "She waits."),
                       ((f"{tags}, {text}" if order == "tags first" else f"{text} {tags}"), tags, text))

    def test_prompt_encode_takes_only_the_negative(self):
        inputs = {"clip": "clip", "text": "1girl", "negative_mode": "text", "negative_text": " lowres, (blurry:1.3)"}
        self.check(pack.MooBoxPromptEncode, inputs, ("cond:1girl", "cond: lowres, (blurry:1.3)", "1girl"), ("cond:1girl", "cond:lowres, (blurry:1.3), hat", "1girl"))
        zero = ("cond:1girl", "zero:cond:1girl", "1girl")
        self.check(pack.MooBoxPromptEncode, {**inputs, "negative_mode": "zero out"}, zero, zero)


class SchemaTests(unittest.TestCase):
    @staticmethod
    def schema(node):
        kind = lambda io_type: Mock(Input=lambda name, **options: (io_type, name, options), Output=lambda name=None, **options: (io_type, name))
        fake = Mock(Schema=lambda **fields: fields, Custom=kind, **{name: kind(name) for name in ("String", "Combo", "Boolean", "Clip", "Conditioning")})
        with patch.object(pack, "io", fake):
            return node.define_schema()

    def test_the_character_node(self):
        schema = self.schema(pack.MooBoxCharacter)
        self.assertEqual((schema["node_id"], schema["display_name"], schema["category"]), ("MooBoxCharacter", "Character (MooBox)", "MooBox/Prompt"))
        self.assertEqual([(io_type, name) for io_type, name, _ in schema["inputs"]], [("String", "character_data"), ("LORA_STACK", "lora_stack")])
        data = schema["inputs"][0][2]
        self.assertEqual((data["socketless"], data["extra_dict"], json.loads(data["default"]).keys()), (True, {"widgetType": "MOOBOX_CHARACTER_DATA"}, RECORD.keys()))
        self.assertTrue(schema["inputs"][1][2]["optional"])
        self.assertEqual(schema["outputs"], [("MOOBOX_CHARACTER", "character"), ("LORA_STACK", "LORA_STACK"), *(("String", name) for name in ("tags", "face_tags", "description", "negative"))])

    def test_the_socket_is_the_last_input_and_optional(self):
        for node in (pack.MooBoxIllustriousTags, pack.MooBoxAnimaPrompt, pack.MooBoxTagTextPrompt, pack.MooBoxPromptEncode):
            io_type, name, options = self.schema(node)["inputs"][-1]
            self.assertEqual((io_type, name, options["optional"]), ("MOOBOX_CHARACTER", "character", True))


if __name__ == "__main__":
    unittest.main()
