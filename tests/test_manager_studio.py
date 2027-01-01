"""The Studio: the designs with their pictures, what the page may keep in them, and the built-in workflows filled in for a draft and for the tasks of an edit
model."""
import json
import re
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from aiohttp import FormData

from comfy_support import PACK, comfy_root
from test_manager_characters import BLUE, FOREIGN, RED, CharacterCase, sha
from manager.core import studio, studioflow
from manager.core.studiofiles import picture_file

LOOK = {"name": "Ayla", "face": "silver hair, green eyes", "body": "tan", "description": "A mage of thirty.", "negative": "hat",
        "proportions": {"figure": "female", "measures": {"waist": "narrow"}}, "base": "tshirt_leggings", "outfit": {"tags": "red coat, boots", "description": "She wears a red coat."}}
MODELS = {"model": "edit.safetensors", "text_encoder": "encoder.safetensors", "vae": "vae.safetensors"}
EDIT = {"style": {"family": "qwen_edit", "models": MODELS}, "seed": 7, "references": [{"design": "d" * 32, "picture": "e" * 64}]}
DRAFT = {"style": {"family": "sdxl", "models": {"model": "style.safetensors"}}, "task": {"kind": "draft"}, "seed": 7}


def styled(body, **style):
    return {**body, "style": {**body["style"], **style}}


def edit(kind, look=LOOK, **task):
    return studioflow.prompt_of({**EDIT, "look": look, "task": {"kind": kind, **task}})


class Workflows(unittest.TestCase):
    def test_every_file_is_a_whole_workflow(self):
        for name, family in studioflow.FAMILIES.items():
            prompt = studioflow.template(family["file"])
            self.assertEqual({node["class_type"] for key, node in prompt.items() if key == "output"}, {"PreviewImage"}, name)
            for key, node in prompt.items():
                self.assertTrue(node["_meta"]["title"], (name, key))
                for value in node["inputs"].values():
                    if isinstance(value, list):
                        self.assertIn(value[0], prompt, (name, key))
            for folder in family["models"].values():
                node, key = studioflow.LOADERS[folder]
                self.assertIn(key, prompt[node]["inputs"], name)
            for key in family["settings"]:
                node, field = studioflow.NUMBERS[key][:2] if key in studioflow.NUMBERS else studioflow.NAMES[key]
                self.assertIn(field, prompt[node]["inputs"], (name, key))

    def test_comfyui_has_every_node_and_input(self):
        """Read from the source of ComfyUI, without loading it: a node that was renamed or lost an input shows here before a user sees it."""
        root = comfy_root()
        if root is None:
            self.skipTest("ComfyUI not found above the pack (set COMFYUI_ROOT)")
        sources = [path.read_text(encoding="utf-8") for path in (Path(root, "nodes.py"), *sorted(Path(root, "comfy_extras").glob("nodes_*.py")), PACK / "nodes.py")]
        for name, family in studioflow.FAMILIES.items():
            for key, node in studioflow.template(family["file"]).items():
                kind = node["class_type"]
                # A node names itself with node_id in a schema, or stands in the table of its file; its class holds the names of its inputs.
                found = [(source, match) for source in sources for match in [re.search(rf'node_id="{kind}"|"{kind}": {kind},', source)] if match]
                self.assertEqual(len(found), 1, (name, kind))
                source, match = found[0]
                start = source.rfind("\nclass ", 0, match.start()) if "node_id" in match[0] else source.index(f"\nclass {kind}")
                end = source.find("\nclass ", start + 1)
                for field in node["inputs"]:
                    self.assertIn(f'"{field}"', source[start:end if end > 0 else None], (name, kind, field))

    def test_a_draft(self):
        answer = studioflow.prompt_of({**styled(DRAFT, steps=20, loras=[{"name": "a.safetensors", "strength": 0.8}, {"name": "b.safetensors"}]), "look": LOOK, "batch": 4})
        prompt = answer["prompt"]
        self.assertEqual(answer["text"], "masterpiece, best quality, amazing quality, very aesthetic, absurdres, 1girl, silver hair, green eyes, tan, narrow waist, red coat, boots, solo, "
                                         "full body, standing, straight-on, looking at viewer, arms at sides, simple background, white background")
        self.assertEqual(answer["negative"], "worst quality, low quality, bad anatomy, bad hands, extra digits, hat, multiple views, multiple girls, multiple boys, from behind, "
                                             "cropped, out of frame, cropped legs, feet out of frame, head out of frame, text, watermark, signature, logo")
        self.assertEqual((prompt["positive"]["inputs"]["text"], prompt["negative"]["inputs"]["text"]), (answer["text"], answer["negative"]))
        self.assertEqual(prompt["model"]["inputs"], {"ckpt_name": "style.safetensors"})
        self.assertEqual(prompt["latent"]["inputs"], {"width": 832, "height": 1216, "batch_size": 4})
        self.assertEqual({key: prompt["sampler"]["inputs"][key] for key in ("seed", "steps", "cfg", "sampler_name", "scheduler")},
                         {"seed": 7, "steps": 20, "cfg": 5.0, "sampler_name": "euler_ancestral", "scheduler": "normal"})
        # The LoRAs stand in a row after the checkpoint, and everything that used its model or text encoder uses the last one.
        self.assertEqual(prompt["lora1"]["inputs"], {"model": ["model", 0], "clip": ["model", 1], "lora_name": "a.safetensors", "strength_model": 0.8, "strength_clip": 0.8})
        self.assertEqual(prompt["lora2"]["inputs"], {"model": ["lora1", 0], "clip": ["lora1", 1], "lora_name": "b.safetensors", "strength_model": 1.0, "strength_clip": 1.0})
        self.assertEqual((prompt["sampler"]["inputs"]["model"], prompt["positive"]["inputs"]["clip"], prompt["negative"]["inputs"]["clip"], prompt["decode"]["inputs"]["vae"]),
                         (["lora2", 0], ["lora2", 1], ["lora2", 1], ["model", 2]))
        # The file in the pack is not changed by filling it in.
        self.assertEqual(studioflow.template("draft_sdxl")["model"]["inputs"], {"ckpt_name": ""})

    def test_a_draft_in_the_base_and_for_a_model_that_reads_sentences(self):
        bare = {**LOOK, "outfit": None}
        self.assertIn("tan, narrow waist, grey t-shirt, grey leggings, barefoot, solo", studioflow.prompt_of({**DRAFT, "look": bare})["text"])
        self.assertIn("tan, narrow waist, nude, solo", studioflow.prompt_of({**DRAFT, "look": {**bare, "base": "nude"}})["text"])
        self.assertIn("tan, narrow waist, solo", studioflow.prompt_of({**DRAFT, "look": {**bare, "base": ""}})["text"])
        # A tag that counts the people is not added twice, and a look without a figure adds none.
        self.assertEqual(studioflow.prompt_of({**DRAFT, "look": {**LOOK, "face": "1boy, silver hair"}})["text"].count("1girl"), 0)
        self.assertNotIn("1girl", studioflow.prompt_of({**DRAFT, "look": {**LOOK, "proportions": {}}})["text"])
        self.assertIn("a mage woman", studioflow.prompt_of({**DRAFT, "look": {**LOOK, "figure_words": "a mage woman"}})["text"])
        anima = studioflow.prompt_of({**DRAFT, "style": {"family": "anima", "models": MODELS, "positive": "best quality", "negative": ""}, "look": LOOK})
        self.assertEqual(anima["text"], "best quality, 1girl, silver hair, green eyes, tan, narrow waist, red coat, boots, solo, full body, standing, straight-on, looking at viewer, arms at sides, "
                                        "simple background, white background. A mage of thirty. The body has a narrow waist. She wears a red coat. One person alone, full body from head to feet, "
                                        "standing straight and seen from the front, arms at the sides, on a plain white background.")
        self.assertTrue(anima["negative"].startswith("hat, multiple views"))
        self.assertEqual([anima["prompt"][node]["inputs"][key] for node, key in (("model", "unet_name"), ("clip", "clip_name"), ("vae", "vae_name"))],
                         ["edit.safetensors", "encoder.safetensors", "vae.safetensors"])

    def test_a_draft_of_a_model_that_reads_sentences_only(self):
        krea = studioflow.prompt_of({**DRAFT, "style": {"family": "krea2", "models": MODELS, "positive": "anime illustration"}, "look": LOOK})
        # The figure is told in words: at cfg 1 the negative text is not read.
        self.assertTrue(krea["text"].startswith("anime illustration, a woman, silver hair, green eyes, tan, narrow waist, red coat, boots, solo, full body"), krea["text"])
        self.assertNotIn("1girl", krea["text"])
        self.assertTrue(krea["text"].endswith("A mage of thirty. The body has a narrow waist. She wears a red coat. One person alone, full body from head to feet, standing straight and seen "
                                              "from the front, arms at the sides, on a plain white background."), krea["text"])
        prompt = krea["prompt"]
        self.assertEqual(prompt["clip"]["inputs"], {"clip_name": "encoder.safetensors", "type": "krea2", "device": "default"})
        self.assertEqual({key: prompt["sampler"]["inputs"][key] for key in ("steps", "cfg", "sampler_name", "scheduler")}, {"steps": 8, "cfg": 1.0, "sampler_name": "euler", "scheduler": "simple"})
        self.assertEqual((krea["width"], krea["height"], prompt["latent"]["inputs"]), (1024, 1536, {"width": 1024, "height": 1536, "batch_size": 1}))
        self.assertIn("hat", krea["negative"])
        self.assertIn("a man", studioflow.prompt_of({**DRAFT, "style": {"family": "krea2", "models": MODELS}, "look": {**LOOK, "proportions": {"figure": "male", "measures": {}}}})["text"])
        # The figure words of the character take the place of the words of the family.
        named = studioflow.prompt_of({**DRAFT, "style": {"family": "krea2", "models": MODELS},
                                      "look": {**LOOK, "figure_words": "a tall woman", "proportions": {"figure": "male", "measures": {}}}})["text"]
        self.assertTrue(named.startswith("a tall woman, silver hair"), named)
        self.assertNotIn("a man", named, named)
        # The numbers of the other model of the family are the user's to set, and a LoRA goes after the model alone.
        raw = studioflow.prompt_of({**DRAFT, "style": {"family": "krea2", "models": MODELS, "steps": 52, "cfg": 3.5, "width": 704, "height": 1024, "loras": [{"name": "ink.safetensors"}]}, "look": LOOK})["prompt"]
        self.assertEqual((raw["sampler"]["inputs"]["steps"], raw["sampler"]["inputs"]["cfg"], raw["latent"]["inputs"]["width"]), (52, 3.5, 704))
        self.assertEqual((raw["lora1"]["inputs"], raw["sampler"]["inputs"]["model"]), ({"model": ["model", 0], "lora_name": "ink.safetensors", "strength_model": 1.0}, ["lora1", 0]))

    def test_a_view(self):
        answer = edit("view", view="back", fix="the scarf is missing")
        prompt = answer["prompt"]
        self.assertEqual(answer["text"], "Show the same character in a full body back view, seen from behind, facing away from the viewer, standing straight with the arms at the sides, from "
                                         "head to feet. Keep the face, hair, skin tone, body build and clothes exactly the same, in the same art style. Details of the character: silver hair, "
                                         "green eyes, tan, narrow waist, red coat, boots. A mage of thirty. The body has a narrow waist. She wears a red coat. Correct this: the scarf is "
                                         "missing. Use a plain flat pure white background, no floor, no cast shadow, no text.")
        self.assertEqual((answer["width"], answer["height"], edit("view", view="smile")["width"], edit("view", view="smile")["height"]), (832, 1216, 1024, 1024))
        # A close-up keeps the whole head; a full body view needs no such sentence.
        self.assertIn("She wears a red coat. The whole head with all of the hair and any headwear is inside the picture, with some empty space above it. Use a plain", edit("view", view="smile")["text"])
        self.assertNotIn("whole head", answer["text"])
        # One reference: the nodes of the other two are gone, with their wires.
        self.assertEqual(prompt["image1"]["inputs"], {"design": "d" * 32, "picture": "e" * 64})
        self.assertFalse({"image2", "image3"} & set(prompt))
        self.assertEqual(prompt["positive"]["inputs"], {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": answer["text"], "image1": ["image1", 0]})
        self.assertEqual(prompt["negative"]["inputs"], {"clip": ["clip", 0], "vae": ["vae", 0], "prompt": "", "image1": ["image1", 0]})
        self.assertEqual((prompt["shift"]["inputs"], prompt["sampler"]["inputs"]["steps"], prompt["sampler"]["inputs"]["cfg"]), ({"model": ["model", 0], "shift": 3.1}, 10, 3.0))
        three = studioflow.prompt_of({**styled(EDIT, loras=[{"name": "fast.safetensors"}]), "look": LOOK, "task": {"kind": "view", "view": "side"}, "references": [EDIT["references"][0]] * 3})["prompt"]
        self.assertEqual([three["positive"]["inputs"][f"image{index}"] for index in (1, 2, 3)], [["image1", 0], ["image2", 0], ["image3", 0]])
        self.assertEqual((three["lora1"]["inputs"], three["shift"]["inputs"]["model"]), ({"model": ["model", 0], "lora_name": "fast.safetensors", "strength_model": 1.0}, ["lora1", 0]))
        # The size of a view is that of its kind, whatever is sent.
        self.assertEqual(studioflow.prompt_of({**styled(EDIT, width=512, height=512), "look": LOOK, "task": {"kind": "view", "view": "face"}, "batch": 4})["prompt"]["latent"]["inputs"], {"width": 1024, "height": 1024, "batch_size": 1})

    def test_the_weight_of_a_tag_is_for_a_draft_only(self):
        look = {**LOOK, "face": r"(blue eyes:1.2), (long hair, [freckles]:0.9), holo \(spice and wolf\), ((smile))", "base": ""}
        draft = studioflow.prompt_of({**DRAFT, "look": look})["text"]
        # The text of a character writes a group out per tag, each with its weight.
        self.assertIn(r"(blue eyes:1.2), (long hair:0.9), ([freckles]:0.9), holo \(spice and wolf\), ((smile)), tan", draft)
        # An instruction is a sentence: there the brackets and the weight are noise. The brackets of a name stay.
        for text in (edit("view", look, view="back")["text"], edit("try", look, scene="a beach")["text"], edit("dress", look, wear="a hat")["text"]):
            self.assertIn(r"Details of the character: blue eyes, long hair, freckles, holo \(spice and wolf\), smile, tan, narrow waist", text)
        self.assertIn("red coat, boots. A mage", edit("view", {**look, "outfit": {**LOOK["outfit"], "tags": "(red coat, boots:1.3)"}}, view="back")["text"])

    def test_a_quick_sheet(self):
        answer = studioflow.prompt_of({**DRAFT, "task": {"kind": "draft", "sheet": True}, "look": LOOK})
        self.assertTrue(answer["text"].endswith("red coat, boots, solo, character sheet, reference sheet, turnaround, multiple views, front view, from side, from behind, full body, standing, "
                                                "simple background, white background"), answer["text"])
        # It shows the character several times and lies on its side.
        self.assertNotIn("multiple views", answer["negative"])
        self.assertIn("hat", answer["negative"])
        self.assertEqual((answer["width"], answer["height"], answer["prompt"]["latent"]["inputs"]["batch_size"]), (1216, 832, 1))
        prose = studioflow.prompt_of({**styled(DRAFT, family="anima", models=MODELS), "task": {"kind": "draft", "sheet": True}, "look": LOOK})["text"]
        self.assertIn("A character reference sheet of one person on a plain white background", prose)

    def test_the_base_and_the_other_tasks(self):
        nude = {**LOOK, "base": "nude"}
        self.assertIn("Replace all clothing, armour, headwear, gloves, shoes and accessories of the character with a plain grey t-shirt and plain grey leggings, with bare feet. "
                      "Nothing of the old outfit remains and the hands are empty. Keep the face, hair, "
                      "skin tone, body build and pose exactly the same, in the same art style. Details of the character: silver hair, green eyes, tan, narrow waist, grey t-shirt, grey leggings, "
                      "barefoot. A mage of thirty. The body has a narrow waist. The character wears a plain grey t-shirt", edit("base")["text"])
        self.assertIn("Show the same character completely nude: the whole naked body is visible from head to feet", edit("base", nude)["text"])
        self.assertIn("the hands are empty. Keep the face, hair, skin tone, body build and pose exactly the same", edit("base", nude)["text"])
        self.assertNotIn("red coat", edit("base", nude)["text"])
        # A view without the outfit shows the base; with it, the words of the base stay out.
        self.assertIn("narrow waist, nude. A mage of thirty. The body has a narrow waist. The character is nude. The character is completely nude, with the whole naked body visible", edit("view", nude, view="side", dressed=False)["text"])
        self.assertNotIn("nude", edit("view", nude, view="side")["text"])
        self.assertNotIn("grey", edit("view", view="side")["text"])
        dress = edit("dress", nude, wear="a blue summer dress")["text"]
        self.assertTrue(dress.startswith("Dress the character in this outfit: a blue summer dress. Keep the face"), dress)
        self.assertNotIn("narrow waist, nude", dress)
        # The base needs no word in the instruction: it does not show through the new clothes.
        self.assertNotIn("grey", edit("dress", wear="plate armour.")["text"])
        self.assertEqual(edit("recolour", part="coat", colour="burgundy")["text"], "Change only the colour of the coat to burgundy. Keep everything else exactly the same, in the same art style.")
        self.assertTrue(edit("change", sentence="shorter hair, no scarf")["text"].startswith("Change this about the character: shorter hair, no scarf. Keep everything else"))
        # A change keeps the size of the view it is made of.
        self.assertEqual([edit("change", sentence="shorter hair", **size)["width"] for size in ({}, {"size": "face"}, {"size": "none"})], [832, 1024, 832])
        scene = edit("try", scene="sitting in a tavern")
        self.assertTrue(scene["text"].startswith("Use the character shown in the reference sheet and draw one single new picture: the character sitting in a tavern. Keep the character's face"), scene["text"])
        self.assertTrue(scene["text"].endswith("She wears a red coat. One person only, one view, a full background; do not copy the layout of the sheet."), scene["text"])
        self.assertEqual((scene["width"], scene["height"]), (1216, 832))

    def test_what_is_refused(self):
        view = {"look": LOOK, "task": {"kind": "view", "view": "back"}}
        for change in ({"task": {"kind": "draft"}}, {"task": {"kind": "view", "view": "top"}}, {"task": {"kind": "dress"}}, {"seed": -1}, {"seed": 1.5}, {"seed": None}, {"references": []},
                       {"references": [{"design": "x", "picture": "e" * 64}]}, {"references": [EDIT["references"][0]] * 4}, {"look": None}, {"look": {**LOOK, "base": "armour"}},
                       {"look": {**LOOK, "outfit": "coat"}}, {"look": {**LOOK, "base": ""}, "task": {"kind": "base"}}, {"style": None}, {"style": {"family": "other", "models": MODELS}}):
            with self.assertRaises(ValueError, msg=change):
                studioflow.prompt_of({**EDIT, **view, **change})
        for change in ({"models": {"model": "a"}}, {"models": None}, {"steps": 0}, {"cfg": "3"}, {"shift": 50}, {"sampler": ""}, {"loras": [{"name": ""}]}, {"loras": [{"name": "a", "strength": "1"}]},
                       {"loras": [{"name": "a"}] * 17}, {"positive": 3}, {"width": 100}):
            with self.assertRaises(ValueError, msg=change):
                studioflow.prompt_of({**styled(EDIT, **change), **view})
        with self.assertRaises(ValueError):
            studioflow.prompt_of({**DRAFT, **view})
        with self.assertRaises(ValueError):
            studioflow.prompt_of({**DRAFT, "look": LOOK, "batch": 9})

    def test_a_style_keeps_what_its_family_knows(self):
        self.assertEqual(studioflow.style_of({"family": "sdxl", "models": {"model": " a.safetensors ", "vae": "unused"}, "shift": 9, "cfg": 6, "loras": [{"name": "l.safetensors", "strength": 0.5, "other": 1}]}),
                         {"family": "sdxl", "models": {"model": "a.safetensors"}, "loras": [{"name": "l.safetensors", "strength": 0.5}], "positive": studioflow.FAMILIES["sdxl"]["positive"],
                          "negative": studioflow.FAMILIES["sdxl"]["negative"], "steps": 26, "cfg": 6, "sampler": "euler_ancestral", "scheduler": "normal", "width": 832, "height": 1216})
        self.assertEqual(studioflow.style_of({"family": "qwen_edit", "models": MODELS})["shift"], 3.1)

    def test_a_nude_picture_of_anyone_is_drawn(self):
        young = {**LOOK, "base": "nude", "description": "A schoolgirl of 15 years old."}
        for body in ({**EDIT, "look": young, "task": {"kind": "base"}}, {**EDIT, "look": young, "task": {"kind": "view", "view": "front", "dressed": False}},
                     {**DRAFT, "look": {**young, "outfit": None}}, {**EDIT, "look": {**young, "outfit": None}, "task": {"kind": "try", "scene": "a beach"}}):
            self.assertTrue(studioflow.prompt_of(body)["text"])
        # Dressed, or with a grey base layer, the same character is drawn.
        self.assertTrue(studioflow.prompt_of({**EDIT, "look": young, "task": {"kind": "view", "view": "front"}})["text"])
        self.assertTrue(studioflow.prompt_of({**EDIT, "look": {**young, "base": "bodysuit"}, "task": {"kind": "base"}})["text"])

    def test_the_catalog(self):
        found = studioflow.catalog()
        self.assertEqual([(family["id"], family["task"]) for family in found["families"]], [("sdxl", "draft"), ("anima", "draft"), ("krea2", "draft"), ("qwen_edit", "edit")])
        self.assertEqual(found["families"][3]["models"], {"model": "diffusion_models", "text_encoder": "text_encoders", "vae": "vae"})
        self.assertEqual([view["id"] for view in found["views"]][:6], ["front", "threequarter", "side", "back", "face", "smile"])
        self.assertEqual(found["sizes"]["face"], [1024, 1024])
        # A family says where its model files come from, per part it loads; the pages are of the sources the manager may name.
        for family in found["families"][2:]:
            self.assertEqual(set(family["downloads"]), set(family["models"]), family["id"])
            self.assertTrue(all(entry["url"].startswith("https://huggingface.co/") for entry in family["downloads"].values()), family["id"])
        self.assertNotIn("downloads", found["families"][0])
        # Only a family whose models come in two kinds says which kind its numbers fit.
        self.assertEqual([family["id"] for family in found["families"] if "note" in family], ["krea2"])
        self.assertIn("RAW", found["families"][2]["note"])
        # Without ComfyUI the built-in lists stand in; they hold what the families are drawn with.
        self.assertEqual((found["samplers"], found["schedulers"]), (studioflow.SAMPLERS, studioflow.SCHEDULERS))
        for family in found["families"]:
            self.assertTrue(family["settings"]["sampler"] in found["samplers"] and family["settings"]["scheduler"] in found["schedulers"], family["id"])
        named = studioflow.catalog({"samplers": ["own"], "schedulers": ["added"]})
        self.assertEqual((named["samplers"], named["schedulers"]), (["own"], ["added"]))
        json.dumps(found)


class Designs(CharacterCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.designs = Path(self.context.library.home, "studio", "designs")

    async def design(self, **fields):
        return (await self.post("studio/designs", {"name": "Mage", **fields}))["design"]

    async def add(self, design, data, status=200, name="a.png", **fields):
        form = FormData()
        for key, value in fields.items():
            form.add_field(key, value)
        form.add_field("files", data, filename=name, content_type="application/octet-stream")
        response, body = await self.call("POST", f"/api/lm/studio/designs/{design['id']}/pictures", data=form)
        self.assertEqual(response.status, status, body)
        return body

    async def change(self, design, status=200, **fields):
        answer = await self.post(f"studio/designs/{design['id']}/update", {"revision": design["revision"], **fields}, status)
        return answer["design"] if status == 200 else answer

    async def test_a_design_is_a_folder_with_a_file(self):
        design = await self.design(state={"look": {"face": "silver hair"}})
        self.assertEqual({key: design[key] for key in ("name", "revision", "character", "picked", "state", "pictures", "size")},
                         {"name": "Mage", "revision": 1, "character": "", "picked": "", "state": {"look": {"face": "silver hair"}}, "pictures": [], "size": 0})
        self.assertEqual(sorted(path.name for path in (self.designs / design["id"]).iterdir()), ["design.json"])
        stored = json.loads((self.designs / design["id"] / "design.json").read_text(encoding="utf-8"))
        self.assertEqual((stored["format"], stored["id"], stored["state"]), (1, design["id"], {"look": {"face": "silver hair"}}))
        response, body = await self.get(f"studio/designs/{design['id']}")
        self.assertEqual(body["design"], design)
        response, body = await self.get("studio/designs")
        self.assertEqual([(item["id"], item["pictures"], item["cover"]) for item in body["designs"]], [(design["id"], 0, "")])
        self.assertEqual((body["unreadable"], body["folder"]), ([], self.designs.as_posix()))

    async def test_changes_and_the_revision(self):
        design = await self.design()
        changed = await self.change(design, name="Fire mage", state={"step": "sheet"})
        self.assertEqual((changed["name"], changed["state"], changed["revision"]), ("Fire mage", {"step": "sheet"}, 2))
        self.assertEqual((await self.change(changed, name="Fire mage"))["revision"], 2)
        self.assertEqual((await self.change(design, 409, name="Other"))["code"], "revision_conflict")
        for fields in ({"name": ""}, {"state": []}, {"state": {"big": "x" * studio.MAX_STATE}}, {"character": "x"}, {"picked": "f" * 64}, {"state": {"number": float("nan")}}):
            response, body = await self.call("POST", f"/api/lm/studio/designs/{design['id']}/update", data=json.dumps({"revision": 2, **fields}), headers={"Content-Type": "application/json"})
            self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"), fields)
        self.assertEqual((await self.post(f"studio/designs/{'0' * 32}/update", {"revision": 1}, 404))["code"], "not_found")
        self.assertEqual((await self.post("studio/designs/nothing/update", {"revision": 1}, 404))["code"], "not_found")
        response, body = await self.call("POST", "/api/lm/studio/designs", json={"name": "Mage"}, headers=FOREIGN)
        self.assertEqual(response.status, 403)

    async def test_pictures(self):
        design = await self.design()
        answer = await self.add(design, RED, kind="draft", note=json.dumps({"seed": 5}))
        first = answer["design"]["pictures"][0]
        self.assertEqual((answer["picture"], first["id"], first["kind"], first["note"], first["width"], first["height"], first["size"]), (sha(RED), sha(RED), "draft", {"seed": 5}, 12, 8, len(RED)))
        self.assertNotIn("file", first)
        # A picture changes nothing the page has open: the revision stays.
        self.assertEqual((answer["design"]["revision"], answer["design"]["size"]), (1, len(RED)))
        self.assertEqual((self.designs / design["id"] / f"{sha(RED)[:16]}.png").read_bytes(), RED)
        second = await self.add(design, BLUE, kind="draft")
        self.assertEqual(len((await self.add(design, RED, kind="view"))["design"]["pictures"]), 2)
        response = await self.client.get(f"/api/lm/studio/designs/{design['id']}/pictures/{sha(BLUE)}")
        self.assertEqual((response.status, response.headers["Content-Type"], await response.read()), (200, "image/webp", BLUE))
        response = await self.client.get(f"/api/lm/studio/designs/{design['id']}/pictures/{sha(RED)}?thumb=1")
        self.assertEqual((response.status, response.headers["Content-Type"]), (200, "image/webp"))
        self.assertEqual(picture_file(self.context.library.home, design["id"], sha(RED)), (self.designs / design["id"] / f"{sha(RED)[:16]}.png").as_posix())
        self.assertIsNone(picture_file(self.context.library.home, design["id"], "f" * 64))
        self.assertIsNone(picture_file(self.context.library.home, "../x", sha(RED)))
        for data, fields in ((b"no picture", {}), (RED, {"kind": "poster"}), (RED, {"note": "[1]"}), (RED, {"note": "{"})):
            self.assertEqual((await self.add(design, data, 400, **fields))["code"], "invalid_parameter", fields)
        self.assertEqual((await self.add({"id": "0" * 32}, RED, 404))["code"], "not_found")
        # Picked, and removed: the drafts that were not picked go with `unused`, and a picked picture that goes is no longer picked.
        picked = await self.change(second["design"], picked=sha(BLUE))
        response, listed = await self.get("studio/designs")
        self.assertEqual((listed["designs"][0]["cover"], listed["designs"][0]["unused"], listed["designs"][0]["size"]), (sha(BLUE), len(RED), len(RED) + len(BLUE)))
        answer = await self.post(f"studio/designs/{design['id']}/pictures/delete", {"unused": True})
        self.assertEqual((answer["removed"], [item["id"] for item in answer["design"]["pictures"]], answer["design"]["picked"], answer["design"]["revision"]), ([sha(RED)], [sha(BLUE)], sha(BLUE), picked["revision"]))
        self.assertFalse((self.designs / design["id"] / f"{sha(RED)[:16]}.png").exists())
        answer = await self.post(f"studio/designs/{design['id']}/pictures/delete", {"ids": [sha(BLUE), "unknown"]})
        self.assertEqual((answer["removed"], answer["design"]["pictures"], answer["design"]["picked"]), ([sha(BLUE)], [], ""))
        self.assertEqual((await self.post(f"studio/designs/{design['id']}/pictures/delete", {"ids": "all"}, 400))["code"], "invalid_parameter")

    async def test_a_design_from_a_picture_of_a_character(self):
        character = await self.create()
        character = (await self.upload(character, [("a.png", RED)], role="full_body"))["character"]
        design = await self.design(character=character["id"], image=sha(RED))
        self.assertEqual((design["character"], design["picked"], [(item["id"], item["kind"]) for item in design["pictures"]]), (character["id"], sha(RED), [(sha(RED), "source")]))
        self.assertEqual((self.designs / design["id"] / f"{sha(RED)[:16]}.png").read_bytes(), RED)
        self.assertEqual((await self.post("studio/designs", {"name": "Mage", "character": character["id"], "image": sha(BLUE)}, 404))["code"], "not_found")
        self.assertEqual(len(list(self.designs.iterdir())), 1)
        # Deleting the design leaves the character as it is.
        self.assertEqual(await self.post(f"studio/designs/{design['id']}/delete"), {"success": True, "deleted": design["id"]})
        self.assertEqual((list(self.designs.iterdir()), (await self.get(f"studio/designs/{design['id']}"))[0].status), ([], 404))
        self.assertEqual(len((await self.show(character["id"]))["images"]), 1)

    async def test_a_character_remembers_its_design(self):
        character = await self.create()
        design = await self.design()
        linked = await self.update(character, design=design["id"])
        # It is a mark: no prompt follows from it, so the revision stays.
        self.assertEqual((linked["design"], linked["revision"], self.stored(character["id"])["design"]), (design["id"], character["revision"], design["id"]))
        self.assertEqual((await self.update(linked, 400, design="studio"))["code"], "invalid_parameter")
        await self.post(f"studio/designs/{design['id']}/delete")
        self.assertEqual((await self.show(character["id"]))["design"], design["id"])
        self.assertEqual((await self.update(linked, design=""))["design"], "")

    async def test_a_file_from_elsewhere(self):
        design = await self.design()
        await self.add(design, RED, kind="draft")
        path = self.designs / design["id"] / "design.json"
        stored = json.loads(path.read_text(encoding="utf-8"))
        # Keys of a later version stay, a picked picture that is gone is no longer picked, and a file that is not ours is named and left alone.
        path.write_text(json.dumps({**stored, "later": 1, "picked": "f" * 64}), encoding="utf-8")
        changed = await self.change(design, name="Again")
        self.assertEqual((changed["later"], changed["picked"], json.loads(path.read_text(encoding="utf-8"))["later"]), (1, "", 1))
        for content in ("{", json.dumps({**stored, "format": 2}), json.dumps({**stored, "id": "0" * 32}), json.dumps({**stored, "pictures": [{**stored["pictures"][0], "file": "../x.png"}]})):
            path.write_text(content, encoding="utf-8")
            response, body = await self.get(f"studio/designs/{design['id']}")
            self.assertEqual((response.status, body["code"]), (409, "design_unreadable"), content[:40])
            response, body = await self.get("studio/designs")
            self.assertEqual((body["designs"], body["unreadable"]), ([], [design["id"]]))
            self.assertEqual(path.read_text(encoding="utf-8"), content)

    async def test_styles(self):
        style = (await self.post("studio/styles", {"name": "Ink", "family": "sdxl", "models": {"model": "ink.safetensors"}, "cfg": 6, "positive": "ink drawing"}))["style"]
        self.assertEqual({key: style[key] for key in ("name", "family", "models", "cfg", "steps", "positive", "loras")},
                         {"name": "Ink", "family": "sdxl", "models": {"model": "ink.safetensors"}, "cfg": 6, "steps": 26, "positive": "ink drawing", "loras": []})
        path = Path(self.context.library.home, "studio", "styles", f"{style['id']}.json")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), style)
        edit = (await self.post("studio/styles", {"name": "Edit", **EDIT["style"]}))["style"]
        changed = (await self.post(f"studio/styles/{style['id']}/update", {**style, "name": "Ink 2", "steps": 30}))["style"]
        self.assertEqual((changed["id"], changed["name"], changed["steps"], changed["created"]), (style["id"], "Ink 2", 30, style["created"]))
        response, body = await self.get("studio/styles")
        self.assertEqual(([item["name"] for item in body["styles"]], body["unreadable"]), (["Edit", "Ink 2"], []))
        self.assertEqual((await self.post("studio/styles", {"name": "edit", **EDIT["style"]}, 409))["code"], "name_taken")
        for body in ({"name": "", **EDIT["style"]}, {"name": "No family"}, {"name": "No model", "family": "sdxl", "models": {}}, {"name": "Steps", **EDIT["style"], "steps": 0}):
            self.assertEqual((await self.post("studio/styles", body, 400))["code"], "invalid_parameter", body)
        self.assertEqual((await self.post(f"studio/styles/{'0' * 32}/update", {"name": "x", **EDIT["style"]}, 404))["code"], "not_found")
        path.write_text("{", encoding="utf-8")
        response, body = await self.get("studio/styles")
        self.assertEqual(([item["name"] for item in body["styles"]], body["unreadable"]), (["Edit"], [path.name]))
        self.assertEqual(await self.post(f"studio/styles/{edit['id']}/delete"), {"success": True, "deleted": edit["id"]})
        self.assertEqual((await self.post(f"studio/styles/{edit['id']}/delete", status=404))["code"], "not_found")

    async def test_the_workflow_route(self):
        answer = await self.post("studio/prompt", {**EDIT, "look": LOOK, "task": {"kind": "view", "view": "back"}})
        self.assertEqual((answer["width"], answer["prompt"]["output"]["class_type"], answer["prompt"]["image1"]["class_type"]), (832, "PreviewImage", "MooBoxStudioImage"))
        self.assertEqual((await self.post("studio/prompt", {**EDIT, "look": LOOK, "task": {"kind": "view"}}, 400))["code"], "invalid_parameter")
        nude = await self.post("studio/prompt", {**EDIT, "look": {**LOOK, "base": "nude", "face": "loli"}, "task": {"kind": "base"}})
        self.assertIn("completely nude", nude["text"])
        # Without ComfyUI there is no editor to open a workflow in.
        self.assertEqual((await self.post("studio/open", {**EDIT, "look": LOOK, "task": {"kind": "view", "view": "back"}, "name": "Mage - back"}, 400))["code"], "standalone")
        response, body = await self.get("studio/engines")
        self.assertEqual([family["id"] for family in body["families"]], ["sdxl", "anima", "krea2", "qwen_edit"])
        self.assertEqual(body["samplers"], studioflow.SAMPLERS)
        # Inside ComfyUI the lists are its own, asked for at every request.
        names = {"samplers": ["euler"], "schedulers": ["normal"]}
        self.context.sampling = lambda: names
        self.assertEqual((await self.get("studio/engines"))[1]["schedulers"], ["normal"])
        names["schedulers"].append("added_later")
        self.assertEqual((await self.get("studio/engines"))[1]["schedulers"], ["normal", "added_later"])


class Sampling(unittest.TestCase):
    def test_comfyui_names_its_samplers_when_asked(self):
        samplers = types.ModuleType("comfy.samplers")
        samplers.KSampler, samplers.SCHEDULER_NAMES = types.SimpleNamespace(SAMPLERS=["euler"]), ["normal"]
        comfy = types.ModuleType("comfy")
        comfy.samplers = samplers
        server = types.ModuleType("server")
        server.PromptServer = Mock()
        import manager
        before = vars(manager).get("comfy")
        with patch.dict(sys.modules, {"folder_paths": types.ModuleType("folder_paths"), "server": server, "comfy": comfy, "comfy.samplers": samplers}):
            sys.modules.pop("manager.comfy", None)
            from manager import comfy as own
            try:
                samplers.SCHEDULER_NAMES.append("added_later")
                self.assertEqual(own.sampling(), {"samplers": ["euler"], "schedulers": ["normal", "added_later"]})
                with patch.object(own, "install") as install:
                    own.install_in_comfy()
                self.assertIs(install.call_args.args[-1], own.sampling)
            finally:
                del manager.comfy
                if before:
                    manager.comfy = before

    def test_install_hands_it_to_the_routes(self):
        import manager
        ask = Mock()
        with patch("manager.register") as register, patch("manager._installed", None):
            self.assertTrue(manager.install(Mock(), lambda: "/user", lambda name: [], sampling=ask))
        self.assertIs(register.call_args.args[1].sampling, ask)


if __name__ == "__main__":
    unittest.main()
