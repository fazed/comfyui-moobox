"""The build and the base of a character: the measures and the words they give, the colours, what raises the revision, and the nude base that is refused for a
character whose texts name someone who is no adult."""
import json
import unittest

from test_manager_characters import CharacterCase
from manager.core import characterbuild
from manager.core.characterbuild import build_words, catalog, minor_words, palette_of, proportions_of
from manager.core.charactertext import character_text, chosen_text, saved_character

FEMALE = {"figure": "female", "measures": {"waist": "narrow", "chest": "d", "height": "8"}}
RECORD = {"face": "silver hair", "body": "tail", "description": "A mage.", "negative": "", "outfits": [{"id": "0123abcd", "tags": "robe", "description": "She wears a robe."}]}


class Measures(unittest.TestCase):
    def test_the_catalog_is_whole(self):
        found = catalog()
        self.assertEqual(list(found["figures"]), ["female", "male"])
        for figure, part in found["figures"].items():
            self.assertEqual(sorted(measure for group in part["groups"] for measure in group), sorted(part["measures"]), figure)
            for name, measure in part["measures"].items():
                steps = {step["id"]: step for step in measure["steps"]}
                self.assertEqual(steps[measure["average"]]["tags"], "", (figure, name))
                self.assertEqual([step["amount"] for step in measure["steps"]], sorted(step["amount"] for step in measure["steps"]), (figure, name))
                self.assertFalse(any("{" in step["tags"] for step in measure["steps"]), (figure, name))
                self.assertTrue(all(6 <= step["amount"] <= 9 if name == "height" else -1 <= step["amount"] <= 1 for step in measure["steps"]), (figure, name))
        self.assertEqual((found["figures"]["female"]["measures"]["chest"]["label"], found["figures"]["male"]["measures"]["chest"]["label"]), ("Bust", "Chest"))
        self.assertEqual([preset["id"] for preset in found["presets"]], ["slim", "athletic", "curvy", "heavy", "broad"])
        for preset in found["presets"]:
            for figure, measures in preset["measures"].items():
                self.assertEqual(proportions_of({"figure": figure, "measures": measures})["measures"].keys(), measures.keys(), (preset["id"], figure))
        self.assertEqual([base["id"] for base in found["bases"]], ["nude", "tshirt_leggings", "tshirt_shorts", "bodysuit"])

    def test_the_stored_form(self):
        self.assertEqual(proportions_of({"figure": "female", "measures": {"waist": "narrow", "hips": "average", "chest": "c", "height": "7.5", "fat": "lean"}}),
                         {"figure": "female", "measures": {"waist": "narrow", "fat": "lean"}})
        self.assertEqual(proportions_of({"figure": "", "measures": {"waist": "narrow"}}), {"figure": "", "measures": {}})
        self.assertEqual(proportions_of({}), {"figure": "", "measures": {}})
        for value in (None, [], {"figure": "other"}, {"figure": "male", "measures": []}, {"figure": "male", "measures": {"chest": "d"}}, {"figure": "male", "measures": {"nose": "wide"}},
                      {"figure": "female", "measures": {"waist": ["narrow"]}}):
            with self.assertRaises(ValueError, msg=value):
                proportions_of(value)
        # The copy in a workflow can come from anyone and from a later version.
        self.assertEqual(proportions_of({"figure": "male", "measures": {"chest": "d", "waist": "wide", "nose": 3}}, strict=False), {"figure": "male", "measures": {"waist": "wide"}})
        self.assertEqual(proportions_of("x", strict=False), {"figure": "", "measures": {}})

    def test_the_words_of_the_measures(self):
        self.assertEqual(build_words(proportions_of(FEMALE), set()), ("large breasts, narrow waist, tall female", "The body has large breasts, a narrow waist and a tall build."))
        self.assertEqual(build_words(proportions_of({"figure": "male", "measures": {"muscle": "very_muscular", "height": "9"}}), set()),
                         ("tall male, muscular male, abs, biceps", "The body has a very tall build and a very muscular body."))
        self.assertEqual(build_words(proportions_of({"figure": "female", "measures": {"hips": "very_wide"}}), set()), ("wide hips, thick thighs", "The body has very wide hips and thick thighs."))
        # Words for wide hips draw a woman, so a man's hips add nothing; the step is still kept for the figure.
        self.assertEqual(build_words(proportions_of({"figure": "male", "measures": {"hips": "very_wide", "fat": "soft"}}), set()), ("plump", "The body has a soft, plump body."))
        self.assertEqual(proportions_of({"figure": "male", "measures": {"hips": "wide"}}), {"figure": "male", "measures": {"hips": "wide"}})
        # A short figure gets no word.
        self.assertEqual(build_words(proportions_of({"figure": "female", "measures": {"height": "6"}}), set()), ("", ""))
        self.assertEqual(build_words({"figure": "", "measures": {}}, set()), ("", ""))

    def test_a_word_of_the_body_wins(self):
        for taken in ({"flat_chest"}, {"medium_breasts"}, {"large_pectorals"}):
            self.assertEqual(build_words(proportions_of(FEMALE), taken)[0], "narrow waist, tall female", taken)
        self.assertEqual(build_words(proportions_of(FEMALE), {"tall", "wide_waist"}), ("large breasts", "The body has large breasts."))
        self.assertEqual(build_words(proportions_of(FEMALE), {"tail", "breasts"})[0], "large breasts, narrow waist, tall female")

    def test_colours(self):
        self.assertEqual(palette_of({" hair ": "#C0C0C0", "red scarf": "#aa0000"}), {"hair": "#c0c0c0", "red scarf": "#aa0000"})
        for value in ([], {"hair": "silver"}, {"hair": "#fff"}, {"": "#ffffff"}, {"x" * 61: "#ffffff"}, {"hair": 3}, {str(number): "#ffffff" for number in range(41)}):
            with self.assertRaises(ValueError, msg=value):
                palette_of(value)

    def test_words_that_name_no_adult(self):
        self.assertEqual(minor_words("1girl, LOLI, flat chest", "a 14 year old", "female_child", "age: 9", "Teenage witch, 16yo"), ["loli", "14 year old", "child", "age: 9", "teenage", "16yo"])
        for text in ("childhood friend, kidney, minor scar, mature female", "a 25 year old woman, aged 40", "young woman, petite, flat chest, school uniform", "18 years old", "300 years old elf"):
            self.assertEqual(minor_words(text), [], text)


class Text(unittest.TestCase):
    def test_the_build_goes_after_the_body_and_the_nude_base_only_without_an_outfit(self):
        text = character_text({**RECORD, "proportions": FEMALE, "base": "nude"})
        self.assertEqual(text[""], {"tags": "silver hair, tail, large breasts, narrow waist, tall female, nude", "face_tags": "silver hair",
                                    "description": "A mage. The body has large breasts, a narrow waist and a tall build. The character is nude.", "negative": ""})
        self.assertEqual((text["0123abcd"]["tags"], text["0123abcd"]["description"]),
                         ("silver hair, tail, large breasts, narrow waist, tall female, robe", "A mage. The body has large breasts, a narrow waist and a tall build. She wears a robe."))
        for base in ("", "bodysuit"):
            self.assertEqual(character_text({**RECORD, "proportions": {"figure": "", "measures": {}}, "base": base})[""]["tags"], "silver hair, tail", base)
        # A tag of the character itself is not repeated, and one about the same measure wins.
        self.assertEqual(character_text({**RECORD, "body": "Narrow_Waist, (nude:1.1), flat chest", "proportions": FEMALE, "base": "nude"})[""]["tags"], "silver hair, Narrow_Waist, (nude:1.1), flat chest, tall female")

    def test_the_copy_in_a_workflow_holds_its_words(self):
        saved = saved_character(json.dumps({**RECORD, "id": "f" * 32, "name": "Mira", "outfit": "", "build_tags": "wide hips", "build_text": "The body has wide hips.", "base_tags": "nude",
                                            "base_text": "The character is nude.", "proportions": {"figure": "female", "measures": {"waist": "narrow"}}}))
        self.assertNotIn("proportions", saved)
        self.assertEqual((chosen_text(saved)["tags"], chosen_text(saved)["description"]), ("silver hair, tail, wide hips, nude", "A mage. The body has wide hips. The character is nude."))
        self.assertEqual(chosen_text({**saved, "outfit": "0123abcd"})["tags"], "silver hair, tail, wide hips, robe")
        old = saved_character(json.dumps({**RECORD, "build_tags": 3}))
        self.assertEqual((old["build_tags"], chosen_text(old)["tags"]), ("", "silver hair, tail"))


class Stored(CharacterCase):
    async def test_the_page_gets_the_measures(self):
        response, body = await self.get("characters/build")
        self.assertEqual((response.status, {key: body[key] for key in ("figures", "presets", "bases")}), (200, catalog()))

    async def test_a_character_keeps_them(self):
        character = await self.create(body="tail", proportions={"figure": "male", "measures": {"shoulders": "broad", "waist": "average"}}, palette={"hair": "#C0C0C0"}, base="nude",
                                      outfits=[{"name": "Coat", "tags": "red coat", "palette": {"coat": "#aa0000"}}])
        outfit = character["outfits"][0]
        self.assertEqual((character["proportions"], character["palette"], character["base"], outfit["palette"]),
                         ({"figure": "male", "measures": {"shoulders": "broad"}}, {"hair": "#c0c0c0"}, "nude", {"coat": "#aa0000"}))
        self.assertEqual(character["words"], {"build_tags": "broad shoulders", "build_text": "The body has broad shoulders.", "base_tags": "nude", "base_text": "The character is nude."})
        self.assertEqual((character["text"][""]["tags"], character["text"][outfit["id"]]["tags"]), ("tail, broad shoulders, nude", "tail, broad shoulders, red coat"))
        stored = self.stored(character["id"])
        self.assertEqual((stored["proportions"], stored["palette"], stored["base"], stored["outfits"][0]["palette"]), (character["proportions"], {"hair": "#c0c0c0"}, "nude", {"coat": "#aa0000"}))
        self.assertFalse({"words", "text", "build_tags"} & set(stored))
        # An outfit that is sent without its colours keeps them.
        character = await self.update(character, outfits=[{"id": outfit["id"], "name": "Coat", "tags": "blue coat"}])
        self.assertEqual(character["outfits"][0]["palette"], {"coat": "#aa0000"})
        blank = await self.create(name="Bram")
        self.assertEqual((blank["proportions"], blank["palette"], blank["base"], blank["words"]), ({"figure": "", "measures": {}}, {}, "", dict.fromkeys(character["words"], "")))

    async def test_colours_keep_the_revision_and_the_build_raises_it(self):
        character = await self.create(outfits=[{"name": "Coat"}])
        outfit = character["outfits"][0]
        for fields in ({"palette": {"hair": "#111111"}}, {"outfits": [{**outfit, "palette": {"coat": "#222222"}}]}):
            updated = await self.update(character, **fields)
            self.assertEqual(updated["revision"], 1, fields)
        self.assertEqual((updated["palette"], updated["outfits"][0]["palette"]), ({"hair": "#111111"}, {"coat": "#222222"}))
        for number, fields in enumerate(({"proportions": {"figure": "female", "measures": {"waist": "narrow"}}}, {"base": "bodysuit"}, {"base": "nude"}), 2):
            character = await self.update(character, **fields)
            self.assertEqual(character["revision"], number, fields)
        # The same proportions with an average step named are no change.
        self.assertEqual((await self.update(character, proportions={"figure": "female", "measures": {"waist": "narrow", "hips": "average"}}))["revision"], 4)

    async def test_invalid_values(self):
        character = await self.create()
        for fields in ({"proportions": []}, {"proportions": {"figure": "female", "measures": {"waist": "slim"}}}, {"palette": {"hair": "silver"}}, {"base": "naked"}, {"base": None},
                       {"outfits": [{"name": "a", "palette": []}]}):
            await self.update(character, 400, **fields)
        self.assertEqual(await self.show(character["id"]), character)

    async def test_a_nude_base_needs_an_adult(self):
        for fields in ({"face": "loli, silver hair"}, {"description": "A 15 year old mage."}, {"tags": ["child"]}, {"notes": "teenager"}, {"outfits": [{"name": "Uniform", "tags": "kindergarten_uniform"}]}):
            answer = await self.post("characters", {"name": "Ayla", "base": "nude", **fields}, 400)
            self.assertEqual(answer["code"], "nude_base_refused", fields)
            self.assertIn("grey base layer", answer["error"])
        self.assertEqual(self.names(), [])
        # Neither order gets past it: the base after the text, or the text after the base.
        young = await self.create(face="loli")
        self.assertEqual((await self.update(young, 400, base="nude"))["code"], "nude_base_refused")
        self.assertEqual((await self.update(young, base="bodysuit"))["base"], "bodysuit")
        adult = await self.create(name="Bram", face="mature male, beard", description="A 40 year old smith.", base="nude")
        self.assertEqual((await self.update(adult, 400, body="shota"))["code"], "nude_base_refused")
        self.assertEqual((await self.show(adult["id"]))["base"], "nude")
        self.assertEqual((await self.update(adult, body="shota", base=""))["words"]["base_tags"], "")

    async def test_a_file_from_elsewhere_does_not_bring_it_in(self):
        character = await self.create(face="mature female", base="nude")
        path = self.file(character["id"])
        path.write_text(json.dumps({**self.stored(character["id"]), "body": "female child"}), encoding="utf-8")
        shown = await self.show(character["id"])
        self.assertEqual((shown["body"], shown["base"], shown["text"][""]["tags"]), ("female child", "", "mature female, female child"))
        path.write_text(json.dumps({**self.stored(character["id"]), "body": "tail", "base": "naked"}), encoding="utf-8")
        self.assertEqual(await self.show(character["id"]), (409, "character_unreadable"))

    async def test_an_export_carries_them(self):
        from manager.core import characterarchive
        character = await self.create(proportions=FEMALE, palette={"hair": "#c0c0c0"}, base="tshirt_shorts", outfits=[{"name": "Coat", "palette": {"coat": "#aa0000"}}])
        path, _, _ = await characterarchive.export(self.service, character["id"], False)
        await self.post(f"characters/{character['id']}/delete")
        copy = (await characterarchive.import_archive(self.service, path))["character"]
        self.assertEqual((copy["proportions"], copy["palette"], copy["base"], copy["outfits"][0]["palette"]),
                         (characterbuild.proportions_of(FEMALE), {"hair": "#c0c0c0"}, "tshirt_shorts", {"coat": "#aa0000"}))


if __name__ == "__main__":
    unittest.main()
