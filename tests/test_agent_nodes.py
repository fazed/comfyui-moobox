"""What agents are told about the MooBox nodes: a text for every registered node, snippets and values the real nodes accept, and the check of a workflow."""
import asyncio
import contextlib
import copy
import json
import os
import random
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from test_manager_mcp import McpCase

import agent_nodes_support as support
from manager.core import charactertext
from agent_nodes_support import ANIMA_LORA, BIG_LORA, EYES, INK, INK_WORDS, KREA_LORA, agent_nodes, comfy_nodes, folder_paths, listed, pack

try:
    import execution
except ModuleNotFoundError:
    execution = None

CLASSES = asyncio.run(pack.MooBox().get_node_list())
LOADER, TRIGGERS, STACK, WORDS = agent_nodes.LOADER, agent_nodes.TRIGGERS, agent_nodes.STACK, agent_nodes.WORDS
CHARACTER, CHARACTER_IMAGE = agent_nodes.CHARACTER, agent_nodes.CHARACTER_IMAGE
CHARACTER_FIXTURE = Path(__file__).parent / "fixtures" / "agent_character_value.json"
FIXTURE = Path(__file__).parent / "fixtures" / "agent_lora_value.json"
SKILL = support.ROOT / "skills" / "moobox" / "SKILL.md"
# Inputs of the editor that hold plain text, a file name or an option.
PLAIN_WIDGETS = {"MOOBOX_TEXT", "MOOBOX_TAGS", "MOOBOX_MODEL", "MOOBOX_COMPONENT"}
# The nodes that the links of the snippets name.
BASE = {
    "loader": {"class_type": "MooBoxCheckpointLoader", "inputs": {"ckpt_name": "base_xl.safetensors"}},
    "prompt": {"class_type": "MooBoxPromptEncode", "inputs": {"clip": ["loader", 1], "text": "a lighthouse", "negative_mode": "text", "negative_text": ""}},
    "latent": {"class_type": "EmptyLatentImage", "inputs": {"width": 1024, "height": 1024, "batch_size": 1}},
    "decode": {"class_type": "VAEDecode", "inputs": {"samples": ["latent", 0], "vae": ["loader", 2]}},
    "controlnet": {"class_type": "ControlNetLoader", "inputs": {"control_net_name": "union.safetensors"}},
    "loras": {"class_type": LOADER, "inputs": {"model": ["loader", 0], "loras": "[]"}},
}


def entry(name, **extra):
    return {"name": name, "strength": 1, "clipStrength": 1, **extra}


def lora_node(kind, entries, **inputs):
    value = {"id": "", "name": "", "revision": 0, "loras": entries} if kind == STACK else entries
    return {"class_type": kind, "inputs": {agent_nodes.LORA_INPUT[kind]: json.dumps(value), **inputs}}


def character_node(**changes):
    return {"class_type": CHARACTER, "inputs": {"character_data": json.dumps({**agent_nodes.TEXTS[CHARACTER].json["character_data"][1], **changes})}}


def character_workflow(character=None, **encode):
    """A correct workflow with a character, its LoRAs and its reference image; `encode` changes inputs of Prompt Encode."""
    return {"c": character or character_node(), "l": lora_node(TRIGGERS, [], model=["loader", 0], clip=["loader", 1], lora_stack=["c", 1]),
            "t": {"class_type": "MooBoxTagTextPrompt", "inputs": {"tags": "1girl", "natural_text": "", "order": "tags first", "character": ["c", 0]}},
            "p": {"class_type": "MooBoxPromptEncode", "inputs": {"clip": ["l", 1], "text": ["t", 0], "negative_mode": "text", "negative_text": "lowres", "trigger_words": ["l", 2], "character": ["c", 0], **encode}},
            "i": {"class_type": CHARACTER_IMAGE, "inputs": {"character": ["c", 0], "role": "sheet"}}}


def comfy_problem(workflow, node_id):
    """What ComfyUI itself says about a node and everything before it; None when it accepts them."""
    workflow = copy.deepcopy(workflow)
    with mock.patch.dict(comfy_nodes.NODE_CLASS_MAPPINGS, {cls.__name__: cls for cls in CLASSES}):
        validated = {}
        valid, *_ = asyncio.run(execution.validate_inputs("check", workflow, node_id, validated))
    return None if valid else validated


class GuideCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        support.add_models(self, Path(folder.name))
        user = mock.patch.object(folder_paths, "get_user_directory", return_value=folder.name)
        user.start()
        self.addCleanup(user.stop)
        # The sheet of the character in the texts.
        sheet = Path(folder.name, "moobox", "characters", "0123456789abcdef0123456789abcdef_0123456789abcdef.png")
        sheet.parent.mkdir(parents=True)
        sheet.touch()
        self.guide = agent_nodes.NodeGuide(CLASSES)

    def check(self, **workflow):
        answer = self.guide.check({**BASE, **workflow})
        json.dumps(answer)
        return answer

    def problems(self, level=None, **workflow):
        """(node, input, problem) of what the check finds."""
        return [(found["node"], found.get("input"), found["problem"]) for found in self.check(**workflow)["problems"] if level in (None, found["level"])]

    def assertFinds(self, level, node, name, pattern, **workflow):
        found = self.problems(level, **workflow)
        self.assertTrue(any(item[:2] == (node, name) and re.search(pattern, item[2]) for item in found), found)


class Texts(GuideCase):
    def test_every_registered_node_has_a_text_and_no_other(self):
        self.assertEqual(set(agent_nodes.TEXTS), set(self.guide.classes))
        self.assertEqual([cls.__name__ for cls in CLASSES], list(self.guide.classes))
        for node_id, text in agent_nodes.TEXTS.items():
            self.assertTrue(text.purpose and text.use_when, node_id)
            self.assertNotIn("\n", text.purpose)

    def test_every_input_that_holds_json_is_described(self):
        for node_id, cls in self.guide.classes.items():
            found = set()
            for name, (kind, options, _) in agent_nodes.live_fields(cls.INPUT_TYPES(), {}).items():
                with contextlib.suppress(TypeError, ValueError):
                    if kind == "STRING" and isinstance(json.loads(options.get("default", "")), (list, dict)):
                        found.add(name)
                if options.get("widgetType", "MOOBOX_TEXT") not in PLAIN_WIDGETS:
                    found.add(name)
            self.assertEqual(found, set(agent_nodes.TEXTS[node_id].json), node_id)

    def test_the_texts_only_name_inputs_and_outputs_that_exist(self):
        for node_id, cls in self.guide.classes.items():
            text, schema = agent_nodes.TEXTS[node_id], cls.GET_SCHEMA()
            fields = agent_nodes.live_fields(cls.INPUT_TYPES(), text.example)
            for names in (text.inputs, text.values, text.json, text.example):
                self.assertLessEqual(set(names), set(fields), node_id)
            self.assertLessEqual(set(text.outputs), {output.display_name or output.io_type for output in schema.outputs}, node_id)
            for name in text.values:
                self.assertEqual(fields[name][0], "COMBO", (node_id, name))

    def test_the_indexes_this_module_uses_are_those_of_the_schemas(self):
        for node_id, index in agent_nodes.WORDS_OUTPUT.items():
            self.assertIn("trigger_words", self.guide.classes[node_id].RETURN_NAMES[index])
        self.assertEqual(self.guide.classes[STACK].RETURN_NAMES[:3], ["MODEL", "CLIP", "LORA_STACK"])
        self.assertEqual(self.guide.classes[CHARACTER].RETURN_NAMES[:2], ["character", "LORA_STACK"])
        self.assertEqual({node_id for node_id, cls in self.guide.classes.items() if "LORA_STACK" in cls.RETURN_TYPES}, set(agent_nodes.STACK_NODES))
        for node_id in (LOADER, TRIGGERS):
            self.assertEqual(self.guide.classes[node_id].RETURN_NAMES[:2], ["MODEL", "CLIP"])

    def test_a_list_of_files_or_a_long_list_is_a_count(self):
        for node_id in self.guide.classes:
            [answer] = self.guide.describe([node_id])
            for folder in support.FILES.values():
                for file in folder:
                    self.assertNotIn(file, json.dumps(answer["inputs"]), node_id)
            for item in answer["inputs"]:
                self.assertLessEqual(len(item.get("options", [])), agent_nodes.OPTIONS_SHOWN)
                if item["type"] == "COMBO" and "options" not in item:
                    self.assertTrue(item["value_from"] and item["options_count"], (node_id, item))

    def test_types_defaults_and_outputs_are_live(self):
        [answer] = self.guide.describe(["MooBoxImg2ImgPass"])
        inputs = {item["name"]: item for item in answer["inputs"]}
        self.assertEqual({key: inputs["cfg"][key] for key in ("type", "required", "given_as", "default", "min", "max")}, {"type": "FLOAT", "required": True, "given_as": "value", "default": 8.0, "min": 0.0, "max": 100.0})
        self.assertEqual((inputs["image"]["given_as"], inputs["positive"]["also"]), ("link", ["negative"]))
        [seeds] = self.guide.describe(["seeds"])
        self.assertEqual(seeds["outputs"], [{"index": 0, "name": "seed_1", "type": "INT", "about": mock.ANY, "up_to": {"index": 15, "name": "seed_16"}}])
        [images] = self.guide.describe(["MooBoxImageCompare"])
        self.assertEqual((images["inputs"][0]["name"], images["inputs"][0]["up_to"], images["inputs"][0]["required_count"]), ("images.image0", "images.image99", 2))
        [locks] = self.guide.describe(["MooBoxUnionControlNetStack"])
        self.assertEqual(next(item["also"] for item in locks["inputs"] if item["name"] == "lock_1"), ["lock_2", "lock_3", "lock_4"])

    def test_names_titles_and_unknown_names(self):
        answer = self.guide.describe(["MooBoxSeeds", "Seeds (MooBox)", "lora loader + triggers", "MooBoxLoraTrigger", "KSampler"])
        self.assertEqual([item["node"] for item in answer], ["MooBoxSeeds", TRIGGERS, "MooBoxLoraTrigger", "KSampler"])
        self.assertIn(TRIGGERS, answer[2]["error"])
        self.assertIn("comfy-mcp", answer[3]["error"])


class Snippets(GuideCase):
    def workflow(self, node_id):
        [answer] = self.guide.describe([node_id])
        stack = {"stack": lora_node(STACK, [])} if "stack" in json.dumps(answer["example"]) else {}
        character = {"character": character_node()} if answer["example"]["inputs"].get("character") else {}
        return {**BASE, **stack, **character, "it": answer["example"]}

    def test_the_check_accepts_every_snippet(self):
        for node_id in self.guide.classes:
            workflow = self.workflow(node_id)
            # Nothing reads the trigger words or the character in such a small workflow.
            found = [item for item in self.guide.check(workflow)["problems"] if not re.search("Trigger words are on|No output of this character|LoRAs of this character", item["problem"])]
            if node_id == "MooBoxGroupsToggle":
                self.assertIn("leave it out", found.pop()["problem"])
            self.assertEqual(found, [], node_id)

    @unittest.skipIf(execution is None, "ComfyUI's execution module needs a package that is not installed")
    def test_comfyui_accepts_every_snippet(self):
        for node_id in self.guide.classes:
            self.assertIsNone(comfy_problem(self.workflow(node_id), "it"), node_id)

    def test_the_snippets_without_a_model_run(self):
        expected = {
            WORDS: ("inksketch, (pen lines:1.2)",), "MooBoxTagPrompt": ("",), "MooBoxTagTextPrompt": ("1girl, lighthouse, A quiet evening at sea.", "1girl, lighthouse", "A quiet evening at sea."),
            "MooBoxIllustriousTags": ("masterpiece, 1girl, lighthouse",), "MooBoxAnimaToIllustrious": ("masterpiece, best quality, 1girl, general, lighthouse",),
            "MooBoxAnimaPrompt": ("masterpiece, 1girl, lighthouse, A quiet evening at sea.", "masterpiece, 1girl, lighthouse"), "MooBoxSeeds": (123456789, 42, *[0] * 14),
            "MooBoxIllustriousResolution": (832, 1216), "MooBoxWildcards": ("a lighthouse in {spring|winter}",),
            LOADER: (None, None, "inksketch,, pen lines, hatching", "<lora:ink_sketch:0.75>"), TRIGGERS: (None, None, "inksketch, (pen lines:1.2)", "<lora:ink_sketch:0.75>"),
            CHARACTER: ({"name": "Mira Vale", "tags": "red hair, green eyes, tall, yellow raincoat, boots", "face_tags": "red hair, green eyes", "description": "A tall woman. She wears a raincoat.", "negative": "hat",
                         "id": "0123456789abcdef0123456789abcdef", "outfit": "11111111", "outfit_name": "Raincoat", "images": [{"id": "0123456789abcdef" * 4, "role": "sheet", "outfit": ""}]}, [(listed(INK), 0.75, 0.75, None)],
                        "red hair, green eyes, tall, yellow raincoat, boots", "red hair, green eyes", "A tall woman. She wears a raincoat.", "hat"),
            STACK: (None, None, [(listed(INK), 0.75, 0.75, agent_nodes.INK_SELECTION)], "inksketch,, (pen lines:1.2)", "<lora:ink_sketch:0.75>"),
        }
        for node_id, wanted in expected.items():
            inputs = {name: value for name, value in self.workflow(node_id)["it"]["inputs"].items() if not isinstance(value, list)}
            if node_id in agent_nodes.LORA_NODES:
                inputs["model"] = None
            if node_id == WORDS:
                inputs["trigger_words"] = ",, ".join(INK_WORDS)
            self.assertEqual(tuple(self.guide.classes[node_id].execute(**inputs).result), wanted, node_id)


class LoraValues(GuideCase):
    def value(self, node, *loras, model=None, stack=None):
        wanted = [{"strength": 1, "clip_strength": 1, "active": True, **lora} for lora in loras]
        answer = self.guide.lora_value(node, wanted, self.guide.find_model(model) if model else None, stack)
        if "value" in answer:
            self.assertIs(self.guide.classes[node].validate_inputs(answer["value"]), True)
        return answer

    def test_the_shape_is_the_one_the_editor_reads(self):
        """tests/state.test.mjs gives the same file to the editor's own functions."""
        answer = self.value(TRIGGERS, {"name": INK, "strength": 0.75, "clip_strength": 0.5, "words": ["inksketch", "(pen lines:1.2)"]}, {"name": EYES, "active": False})
        wanted = json.loads(FIXTURE.read_text(encoding="utf-8"))
        for lora in wanted["loras"]:
            lora["name"] = listed(lora["name"])
        self.assertEqual({"loras": json.loads(answer["value"]), "trigger_words": answer["trigger_words_output"]}, wanted)

    def test_word_choices(self):
        for words, output in ((None, "inksketch, pen lines, hatching"), ([], ""), (["pen lines, hatching"], "pen lines, hatching"), (["Hatching"], "hatching"),
                              (["(pen lines, hatching:1.3)"], "(pen lines, hatching:1.3)"), (["(inksketch:0.8)", "hatching"], "(inksketch:0.8), hatching")):
            for node in (TRIGGERS, STACK):
                answer = self.value(node, {"name": INK, "words": words})
                self.assertEqual(answer["trigger_words_output"].replace(",,", ","), output, (node, words))
        report = self.value(TRIGGERS, {"name": INK, "words": ["hatching"]})["loras"][0]
        self.assertEqual((report["words_on"], report["words_off"]), (["hatching"], ["inksketch", "pen lines"]))
        answer = self.value(TRIGGERS, {"name": INK, "words": ["zebra"]})
        self.assertNotIn("value", answer)
        self.assertIn("inksketch; pen lines, hatching", answer["errors"][0])

    def test_lora_loader_has_no_word_choices(self):
        self.assertEqual(self.value(LOADER, {"name": INK})["trigger_words_output"], "inksketch,, pen lines, hatching")
        self.assertIn(TRIGGERS, self.value(LOADER, {"name": INK, "words": ["inksketch"]})["errors"][0])

    def test_missing_double_and_ambiguous_files(self):
        answer = self.value(TRIGGERS, {"name": "styles/ink_sketsh.safetensors"}, {"name": EYES}, {"name": "eyes"})
        self.assertNotIn("value", answer)
        self.assertRegex(answer["errors"][0], "not found.*Close names: " + re.escape(listed(INK)))
        self.assertIn("twice", answer["errors"][1])
        for name in ("/etc/x.safetensors", "../x.safetensors"):
            self.assertIn("configured LoRA folders", self.value(TRIGGERS, {"name": name})["errors"][0])

    def test_a_stack_keeps_its_choices_and_its_missing_lora_that_is_off(self):
        stack = {"id": "0" * 32, "name": "Sketchbook", "revision": 4}
        selection = {"groups": [{"text": "inksketch", "active": False, "strength": 1, "items": []}]}
        loras = ({"name": INK, "selection": selection}, {"name": "gone.safetensors", "active": False})
        answer = self.value(STACK, *loras, stack=stack)
        value = json.loads(answer["value"])
        self.assertEqual({key: value[key] for key in stack}, stack)
        self.assertEqual(answer["trigger_words_output"], "pen lines, hatching")
        self.assertEqual([item["name"] for item in value["loras"]], [listed(INK), "gone.safetensors"])
        self.assertIn("gone.safetensors", answer["warnings"][0])
        self.assertEqual(self.value(TRIGGERS, *loras, stack=stack)["trigger_words_output"], "pen lines, hatching")
        self.assertIn("always gives all trigger words", self.value(LOADER, *loras, stack=stack)["warnings"][0])

    def test_whether_it_fits_the_model(self):
        for model, lora, family, fits, note in (("anima_base.safetensors", ANIMA_LORA, "Anima", True, None), ("anima_base.safetensors", BIG_LORA, "Anima", True, "only 28 of its 40"),
                                                ("anima_base.safetensors", INK, "SDXL", False, "the model is Anima"), ("base_xl.safetensors", ANIMA_LORA, "Anima", False, "the model is SDXL"),
                                                ("krea_turbo.safetensors", KREA_LORA, "Krea 2", True, None), ("krea_turbo.safetensors", EYES, "SDXL", False, "the model is Krea 2"),
                                                ("checkpoints:anima_only.safetensors", ANIMA_LORA, "Anima", True, None)):
            answer = self.value(TRIGGERS, {"name": lora}, model=model)
            report = answer["loras"][0]
            self.assertEqual((report["family"], report["fits_model"]), (family, fits), (model, lora))
            self.assertIn(note or "", report["fit_note"])
            self.assertEqual(len(answer["warnings"]), 1 if note else 0)
        with self.assertRaisesRegex(ValueError, r"Close names: anima_base\.safetensors"):
            self.guide.find_model("anima_bas.safetensors")


class Checks(GuideCase):
    def test_what_is_right_gives_ok(self):
        answer = self.guide.check(BASE)
        self.assertEqual((answer["status"], answer["problems"], answer["checked"], answer["not_checked"]), ("ok", [], 3, 3))
        self.assertIn("validate_workflow", answer["note"])

    def test_inputs(self):
        def seeds(**inputs):
            return {"class_type": "MooBoxSeeds", "inputs": inputs}
        self.assertFinds("error", "s", "seeds", "Required input is missing", s=seeds())
        self.assertFinds("warning", "s", "sedes", "no such input.*seeds", s=seeds(seeds="[1]", sedes="[1]"))
        for value, problem in (("[1", "not valid JSON"), ("{}", "list of 1 to 16"), ("[]", "list of 1 to 16"), ("[1.5]", "whole numbers"), ("[-2]", "whole numbers"), ([1, 2, 3], "JSON-encode"),
                               ({"a": 1}, "JSON-encode"), (5, "needs text"), (["latent", 0], "needs STRING, but output 0")):
            self.assertFinds("error", "s", "seeds", problem, s=seeds(seeds=value))
        self.assertEqual(self.problems(s=seeds(seeds="[-1, 5]")), [])
        # ComfyUI runs a JSON input that comes through a link; only its content is unknown here.
        source = {"class_type": "PrimitiveString", "inputs": {"value": "[]"}}
        with mock.patch.dict(comfy_nodes.NODE_CLASS_MAPPINGS, {"PrimitiveString": mock.Mock(RETURN_TYPES=("STRING",))}):
            for kind, name, more in (("MooBoxSeeds", "seeds", {}), (LOADER, "loras", {"model": ["loader", 0]}), (TRIGGERS, "loras", {"model": ["loader", 0]}), (STACK, "stack", {}), (WORDS, "selection", {"default_active": True})):
                [found] = self.problems(t=source, n={"class_type": kind, "inputs": {name: ["t", 0], **more}})
                self.assertRegex(found[2], "through a link, so its content was not checked", kind)
        self.assertFinds("warning", "s", "seeds", r"Output 1 \(seed_2\).*gives 0", s=seeds(seeds="[7]"), other={"class_type": "KSampler", "inputs": {"seed": ["s", 1]}})
        save = {"class_type": "MooBoxSaveImageSimple", "inputs": {"images": ["decode", 0], "filename_prefix": "a", "file_format": "png", "file_format.compress_level": 4}}
        self.assertEqual(self.problems(save=save), [])
        for name, value, problem in (("file_format", "gif", "Options: png, jpeg, webp"), ("file_format.compress_level", 12, "out of range: 0 to 9"), ("file_format.compress_level", "x", "needs a number"),
                                     ("images", "decode", "needs a link"), ("images", ["latent", 0], "needs IMAGE, but output 0 of node 'latent' is LATENT"), ("images", ["decode", 4], "outputs 0 to 0"),
                                     ("images", ["gone", 0], "not in the workflow"), ("images", [3, 0], "id as text"), ("file_format", {"file_format": "png"}, r"file_format\.<input>")):
            self.assertFinds("error", "save", name, problem, save={**save, "inputs": {**save["inputs"], name: value}})
        self.assertFinds("warning", "save", "file_format.quality", "no such input", save={**save, "inputs": {**save["inputs"], "file_format.quality": 90}})
        self.assertFinds("error", "l", "default_active", "true or false", l=lora_node(TRIGGERS, [], model=["loader", 0], default_active="false"))
        self.assertFinds("error", "l", "family", "Options: Any, SDXL", l=lora_node(TRIGGERS, [], model=["loader", 0], family="Pony"))

    def test_files(self):
        for kind, name, value, problem in (("MooBoxCheckpointLoader", "ckpt_name", "base_x.safetensors", r"Close names: base_xl\.safetensors"), ("MooBoxCheckpointLoader", "ckpt_name", "anima_only.safetensors", "Not in the model list"),
                                           ("MooBoxDiffusionModelLoader", "unet_name", "anima_bass.safetensors", r"Close names: anima_base\.safetensors")):
            self.assertFinds("error", "m", name, problem, m={"class_type": kind, "inputs": {name: value, **({"weight_dtype": "default"} if name == "unet_name" else {})}})
        self.assertEqual(self.problems(m={"class_type": "MooBoxCheckpointLoader", "inputs": {"ckpt_name": "other\\system\\base_xl.safetensors"}}), [])
        combined = {"class_type": "MooBoxCombinedLoader", "inputs": {"unet_name": "checkpoints:anima_only.safetensors", "weight_dtype": "default", "clip_name": "qwen3_06b.safetensors", "type": "stable_diffusion",
                                                                     "vae_name": "qwen_image_vae.safetensors"}}
        self.assertEqual(self.problems(m=combined), [])
        self.assertFinds("warning", "m", None, r"other_encoder\.safetensors \(needs Qwen3 0\.6B\)", m={**combined, "inputs": {**combined["inputs"], "clip_name": "other_encoder.safetensors"}})
        [upscale] = self.guide.describe(["MooBoxUpscaleRefine"])
        upscale["example"]["inputs"]["upscale_model"] = "upscaler_2x.safetensors"
        self.assertFinds("error", "u", "upscale_model", r"not an option.*upscaler_4x", u=upscale["example"])

    def test_lora_values(self):
        def loras(entries):
            return lora_node(TRIGGERS, entries, model=["loader", 0], clip=["loader", 1])
        for entries, problem in (({}, "list of LoRAs"), ([1], "object with a name"), ([{"strength": 1}], "object with a name"), ([entry(INK, strength="1")], "numbers as strength"), ([entry(INK, active="yes")], "true or false"),
                                 ([entry(INK, words="ink")], "list of texts"), ([entry(INK, selection=[])], "list groups"), ([entry(INK, selection={"groups": [{"active": True}]})], "text in every group"),
                                 ([entry("styles/ink_sketc.safetensors")], "Close names: " + re.escape(listed(INK))), ([entry("../x")], "configured LoRA folders")):
            self.assertFinds("error", "l", "loras", problem, l=loras(entries))
        self.assertFinds("warning", "l", "loras", "keys that do nothing: clip_strength", l=loras([entry(EYES, clip_strength=1)]))
        self.assertFinds("warning", "l", "loras", "in the list twice", l=loras([entry(EYES), entry("eyes")]))
        self.assertEqual(self.problems(l=loras([entry(EYES), entry("gone.safetensors", active=False)])), [])
        self.assertFinds("error", "s", "stack", "list loras", s={"class_type": STACK, "inputs": {"stack": "[]"}})
        self.assertFinds("error", "w", "selection", "list groups", w={"class_type": WORDS, "inputs": {"selection": "[]", "default_active": True}})

    def test_a_stack_applied_twice(self):
        stack = lora_node(STACK, [entry(EYES)], model=["loader", 0], clip=["loader", 1])
        self.assertFinds("warning", "l", "lora_stack", "stack of node 's' is applied twice.*" + re.escape(listed(EYES)), s=stack, l=lora_node(TRIGGERS, [], model=["s", 0], clip=["s", 1], lora_stack=["s", 2]))
        # Passed on by a second stack node, and through a node of ComfyUI on the way.
        between = {"class_type": "ModelSamplingDiscrete", "inputs": {"model": ["s", 0], "sampling": "eps", "zsnr": False}}
        self.assertFinds("warning", "l", "lora_stack", "applied twice", s=stack, t=lora_node(STACK, [], lora_stack=["s", 2]), m=between, l=lora_node(LOADER, [], model=["m", 0], lora_stack=["t", 2]))
        self.assertFinds("warning", "l", None, "applied twice, here and by node 's'", s=stack, l=lora_node(TRIGGERS, [entry(EYES)], model=["s", 0], clip=["s", 1]))
        for model in (["loader", 0], ["other", 0]):
            alone = lora_node(STACK, [entry(EYES)])
            self.assertEqual(self.problems(s=alone, other=BASE["loader"], l=lora_node(TRIGGERS, [], model=model, lora_stack=["s", 2])), [])
        # Another family on the loader leaves the LoRA of the stack out.
        self.assertEqual(self.problems(s=stack, l=lora_node(TRIGGERS, [], model=["s", 0], lora_stack=["s", 2], family="Krea 2")), [])

    def test_empty_model_and_clip_outputs(self):
        sampler = {"class_type": "KSampler", "inputs": {"model": ["s", 0]}}
        self.assertFinds("error", "s", "model", "Output 0 is used, but model is not connected", s=lora_node(STACK, [entry(EYES)]), k=sampler)
        encode = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["l", 1], "text": "a"}}
        self.assertFinds("error", "l", "clip", "Output 1 is used", l=lora_node(LOADER, [], model=["loader", 0]), e=encode)

    def test_trigger_words_that_go_nowhere(self):
        node = lora_node(LOADER, [entry(INK)], model=["loader", 0], clip=["loader", 1])
        encode = {"class_type": "MooBoxPromptEncode", "inputs": {**BASE["prompt"]["inputs"], "clip": ["l", 1]}}
        self.assertFinds("warning", "l", None, "output 2 is not connected.*inksketch, pen lines, hatching", l=node)
        self.assertEqual(self.problems(l=node, p={**encode, "inputs": {**encode["inputs"], "trigger_words": ["l", 2]}}), [])
        self.assertEqual(self.problems(l=node, p={**encode, "inputs": {**encode["inputs"], "text": "Inksketch, pen lines, hatching, a boat"}}), [])
        off = lora_node(TRIGGERS, [entry(INK)], model=["loader", 0], clip=["loader", 1])
        self.assertFinds("warning", "l", "loras", "no selection and default_active is false", l=off)
        off["inputs"]["default_active"] = True
        self.assertFinds("warning", "l", None, "output 2 is not connected", l=off)
        # The words of a passed-on stack come out of the loader.
        stack = lora_node(STACK, [entry(INK)])
        loader = lora_node(TRIGGERS, [], model=["loader", 0], lora_stack=["s", 2])
        found = self.problems(s=stack, l=loader)
        self.assertEqual([item[0] for item in found], ["l"], found)
        words = {"class_type": WORDS, "inputs": {"selection": '{"source":"","groups":[]}', "default_active": False, "trigger_words": ["l", 2]}}
        self.assertFinds("warning", "w", "selection", "All trigger words are off", l=node, w=words)

    def test_loras_of_another_family(self):
        anima = {"class_type": "UNETLoader", "inputs": {"unet_name": "anima_base.safetensors", "weight_dtype": "default"}}
        shift = {"class_type": "ModelSamplingAuraFlow", "inputs": {"model": ["u", 0], "shift": 1.7}}
        node = lora_node(LOADER, [entry(ANIMA_LORA), entry(EYES)], model=["m", 0])
        found = self.problems(u=anima, m=shift, l=node)
        self.assertEqual(len(found), 1, found)
        self.assertRegex(found[0][2], re.escape(listed(EYES)) + r".*made for SDXL, while the model is Anima.*anima_base\.safetensors")
        # A LoRA for Stable Diffusion 1.5 has the layer names of SDXL.
        old = "detail/old.safetensors"
        support.write_model(Path(folder_paths.get_folder_paths("loras")[0]) / old, support.tensors(["lora_unet_input_blocks_4_1_transformer_blocks_0_attn2_to_k.lora_down.weight"], (4, 768)))
        folder_paths.filename_list_cache.clear()
        self.assertFinds("warning", "l", None, re.escape(listed(old)) + r".*made for SD 1\.x/2\.x, while the model is SDXL", l=lora_node(LOADER, [entry(old), entry(EYES)], model=["loader", 0]))
        self.assertEqual(len(self.problems(l=lora_node(LOADER, [entry(old), entry(EYES)], model=["loader", 0]))), 1)
        self.assertFinds("warning", "l", None, "only 28 of its 40 blocks", u=anima, l=lora_node(LOADER, [entry(BIG_LORA)], model=["u", 0]))
        self.assertFinds("warning", "l", None, "auto_remap is false", u=anima, l=lora_node(LOADER, [entry(BIG_LORA)], model=["u", 0], auto_remap=False))

    def test_settings_of_other_nodes(self):
        switch = {"class_type": "MooBoxImageSwitch", "inputs": {"switch": True, "on_false": ["decode", 0]}}
        self.assertFinds("error", "i", "on_true", "switch chooses on_true", i=switch)
        self.assertFinds("error", "x", None, "MooBoxLoraTriggers", x={"class_type": "LoRA Loader + Triggers (MooBox)", "inputs": {}})
        self.assertFinds("error", "x", None, "MooBoxSeeds", x={"class_type": "MooBoxSeed", "inputs": {}})

    def test_what_is_no_api_workflow(self):
        for workflow, text in (({"nodes": [], "links": []}, "Export \\(API\\)"), ({"prompt": BASE}, "under prompt"), ({}, "no entry has a class_type"), ({"1": 3, "2": {"class_type": 4}}, "no entry has a class_type"),
                               ({str(number): BASE["latent"] for number in range(1001)}, "more than 1000 nodes")):
            with self.assertRaisesRegex(ValueError, text):
                self.guide.check(workflow)

    def test_many_missing_loras_are_cut_off(self):
        answer = self.check(l=lora_node(LOADER, [entry(f"gone{number}") for number in range(300)], model=["loader", 0]))
        self.assertEqual(answer["status"], "errors")
        self.assertIn("more than 100 LoRAs", answer["problems"][-1]["problem"])

    def test_a_correct_workflow_with_a_character(self):
        self.assertEqual(self.problems(**character_workflow()), [])
        if execution is not None:
            for node_id in ("p", "i"):
                self.assertIsNone(comfy_problem({**BASE, **character_workflow()}, node_id))

    def test_the_value_of_a_character(self):
        def finds(level, problem, **changes):
            self.assertFinds(level, "c", "character_data", problem, **character_workflow(character_node(**changes)))
        for value, problem in (("{", "not valid JSON"), ("[]", "must be an object"), ("null", "must be an object"), ({"id": ""}, "JSON-encode")):
            self.assertFinds("error", "c", "character_data", problem, c={"class_type": CHARACTER, "inputs": {"character_data": value}})
        for value in ("{}", self.guide.classes[CHARACTER].INPUT_TYPES()["required"]["character_data"][1]["default"]):
            self.assertFinds("warning", "c", "character_data", "holds no character", c={"class_type": CHARACTER, "inputs": {"character_data": value}})
        finds("error", "a text as face, body", face=["red hair"], body=None)
        finds("error", "list of objects as outfits", outfits=["robe"])
        finds("error", "list of objects as images", images=[{"role": "face"}])
        finds("error", "list of LoRAs", loras={})
        finds("error", "not found.*Close names: " + re.escape(listed(INK)), loras=[entry("styles/ink_sketc.safetensors")])
        finds("warning", r"'Gala' is no outfit.*Raincoat \(11111111\)", outfit="Gala")
        self.assertEqual(self.problems(**character_workflow(character_node(outfit="", loras=[entry(INK), entry("gone.safetensors", active=False)]))), [])

    def test_the_outputs_of_a_character(self):
        self.assertFinds("warning", "c", None, "No output of this character", c=character_node())
        # A stack node passes the LoRAs on and loads only its own.
        for stack in ({}, {"s": lora_node(STACK, [], lora_stack=["c", 1])}):
            loose = {**character_workflow(), **stack, "l": lora_node(TRIGGERS, [], model=["loader", 0], clip=["loader", 1])}
            [found] = self.problems(**loose)
            self.assertRegex(found[2], r"not loaded \(" + re.escape(listed(INK)) + r".*output 1 \(LORA_STACK\)")
        self.assertEqual(self.problems(**{**loose, "c": character_node(loras=[entry(INK, active=False)])}), [])

    def test_the_loras_of_a_character(self):
        workflow = character_workflow()
        silent = copy.deepcopy(workflow["p"])
        del silent["inputs"]["trigger_words"]
        self.assertFinds("warning", "l", None, "output 2 is not connected.*inksketch, pen lines, hatching", **{**workflow, "p": silent})
        # Words that the tags of the character hold are in the prompt already.
        self.assertEqual(self.problems(**{**workflow, "p": silent, "c": character_node(face="inksketch, pen lines, hatching")}), [])
        anima = {"class_type": "UNETLoader", "inputs": {"unet_name": "anima_base.safetensors", "weight_dtype": "default"}}
        self.assertFinds("warning", "l", None, "made for SDXL, while the model is Anima", **{**workflow, "u": anima, "l": lora_node(TRIGGERS, [], model=["u", 0], clip=["loader", 1], lora_stack=["c", 1])})
        both = lora_node(TRIGGERS, [entry(INK)], model=["loader", 0], clip=["loader", 1], lora_stack=["c", 1], default_active=True)
        self.assertFinds("warning", "l", "lora_stack", "applied twice, because nodes 'c', 'l' each name them: " + re.escape(listed(INK)), **{**workflow, "l": both})
        self.assertFinds("warning", "k", None, "applied twice, here and by node 'l'", **workflow, k=lora_node(LOADER, [entry(INK)], model=["l", 0], clip=["l", 1]))
        self.assertFinds("error", "l", "lora_stack", "needs LORA_STACK, but output 2", **{**workflow, "l": lora_node(TRIGGERS, [], model=["loader", 0], clip=["loader", 1], lora_stack=["c", 2])})

    def test_a_chain_of_characters_and_stacks(self):
        for first, second, outputs in ((lora_node(STACK, [entry(INK)]), character_node(loras=[entry(EYES)]), (2, 1)), (character_node(), lora_node(STACK, [entry(EYES)]), (1, 2))):
            second["inputs"]["lora_stack"] = ["a", outputs[0]]
            chain = {**character_workflow(second if second["class_type"] == CHARACTER else first), "a": first, "b": second}
            del chain["c"], chain["i"], chain["t"]
            chain["p"]["inputs"].update(text="a", character=["a" if outputs[0] == 1 else "b", 0])
            chain["l"]["inputs"]["lora_stack"] = ["b", outputs[1]]
            self.assertEqual(self.problems(**chain), [])
            chain["l"]["inputs"]["loras"] = json.dumps([entry(INK, selection={"groups": []}), entry(EYES)])
            found = self.problems(**chain)
            self.assertEqual(len(found), 1, found)
            self.assertRegex(found[0][2], "applied twice, because nodes 'a', 'b', 'l' each name them: " + re.escape(f"{listed(INK)}, {listed(EYES)}"))

    def test_the_image_of_a_character(self):
        def image(role, **changes):
            workflow = character_workflow(character_node(**changes))
            workflow["i"]["inputs"]["role"] = role
            return workflow
        self.assertFinds("error", "i", "role", "'Mira Vale' has no image with this role for the outfit 'Raincoat' or without an outfit. Roles it has an image for: sheet", **image("face"))
        self.assertFinds("error", "i", "role", "without an outfit.*: none", **image("full body", outfit="", images=[{"id": "1" * 64, "role": "full_body", "outfit": "11111111"}]))
        self.assertFinds("error", "i", "role", "not in the library of this computer", **image("sheet", images=[{"id": "1" * 64, "role": "sheet", "outfit": "11111111"}]))
        [found] = self.problems(**image("full_body"))
        self.assertIn("is not an option", found[2])
        self.assertFalse([item for item in self.problems(**image(["t", 0])) if "no image" in item[2]])

    def test_the_negative_tags_of_a_character(self):
        def without(character=None, **encode):
            workflow = character_workflow(character, **encode)
            del workflow["p"]["inputs"]["character"]
            return workflow
        self.assertFinds("warning", "p", "character", "character of node 'c'.*negative tags are left out", **without())
        self.assertFinds("warning", "p", "character", "negative tags are left out", **{**without(), "t": {"class_type": "MooBoxTagPrompt", "inputs": {"tags": ["c", 2]}}})
        for right in (without(character_node(negative="")), without(negative_mode="zero out"), without(negative_text="lowres, (hat:1.2)"), without(negative_text=["c", 5]), without(text="1girl")):
            self.assertEqual(self.problems(**right), [])

    def test_a_linked_character_gives_no_false_alarm(self):
        source = {"class_type": "PrimitiveString", "inputs": {"value": "{}"}}
        with mock.patch.dict(comfy_nodes.NODE_CLASS_MAPPINGS, {"PrimitiveString": mock.Mock(RETURN_TYPES=("STRING",))}):
            [found] = self.problems(v=source, **character_workflow({"class_type": CHARACTER, "inputs": {"character_data": ["v", 0]}}))
        self.assertRegex(found[2], "through a link, so its content was not checked")

    def test_odd_input_never_raises(self):
        odd = [None, True, -1, 1e400, "", "x" * 500, "[]", "{}", "[null]", '[{"name":1}]', '{"loras":[{"name":"a","selection":{"groups":[{"text":"a","items":null}]}}]}', '{"groups":null}', [], ["it", 0], ["it", 99],
               ["it", -1], [None, None], ["loader", "0"], '{"outfits":[{"id":[]}],"images":[3]}', '{"outfit":{},"loras":"x"}', [[], {}], {}, {"__value__": []}, {"__value__": "[]"}, "[" * 5000]
        chance = random.Random(1)
        for node_id in self.guide.classes:
            [answer] = self.guide.describe([node_id])
            names = [*answer["example"]["inputs"], "extra"]
            for value in odd:
                for name in names:
                    self.check(it={"class_type": node_id, "inputs": {**answer["example"]["inputs"], name: value}})
            for _ in range(20):
                self.check(it={"class_type": node_id, "inputs": {name: chance.choice(odd) for name in names}})
            for inputs in odd:
                self.check(it={"class_type": node_id, "inputs": inputs})

    def test_links_in_a_circle(self):
        self.check(a=lora_node(STACK, [entry(INK)], model=["b", 0], lora_stack=["b", 2]), b=lora_node(STACK, [entry(INK)], model=["a", 0], lora_stack=["a", 2]),
                   c=lora_node(TRIGGERS, [], model=["c", 0], lora_stack=["a", 2]))


class Skill(GuideCase):
    def example(self):
        return json.loads(next(text for text in re.findall(r"```json\n(.*?)```", SKILL.read_text(encoding="utf-8"), re.S) if "MooBoxSaveImageSimple" in text))

    def test_the_example_passes_the_check(self):
        workflow = self.example()
        self.assertEqual(self.guide.check(workflow)["problems"], [])
        self.assertLessEqual({"MooBoxCheckpointLoader", TRIGGERS, "MooBoxPromptEncode", "MooBoxSeeds", "KSampler", "VAEDecode", "MooBoxSaveImageSimple"}, {node["class_type"] for node in workflow.values()})
        value = self.guide.lora_value(TRIGGERS, [{"name": INK, "strength": 0.75, "clip_strength": 0.75, "active": True, "words": ["inksketch", "pen lines"]}], None, None)["value"]
        shown = next(node["inputs"]["loras"] for node in workflow.values() if node["class_type"] == TRIGGERS)
        self.assertEqual(shown.replace(INK, json.dumps(listed(INK))[1:-1]), value)

    def test_the_part_with_a_character_passes_the_check(self):
        part = next(json.loads(text) for text in re.findall(r"```json\n(.*?)```", SKILL.read_text(encoding="utf-8"), re.S) if CHARACTER in text)
        part["mira"] = character_node()
        self.assertEqual(self.problems(**part), [])

    @unittest.skipIf(execution is None, "ComfyUI's execution module needs a package that is not installed")
    def test_comfyui_accepts_the_example(self):
        workflow = self.example()
        save = next(node_id for node_id, node in workflow.items() if node["class_type"] == "MooBoxSaveImageSimple")
        self.assertIsNone(comfy_problem(workflow, save))


class NodeTools(McpCase):
    """The tools over the protocol, with the library and ComfyUI looking at the same files."""
    async def asyncSetUp(self):
        await super().asyncSetUp()
        support.add_models(self, self.tmp)
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        self.context.mcp.tools.guide = agent_nodes.NodeGuide(CLASSES)
        user = mock.patch.object(folder_paths, "get_user_directory", return_value=os.path.dirname(self.context.library.home))
        user.start()
        self.addCleanup(user.stop)

    async def test_the_tools_and_instructions_depend_on_the_guide(self):
        names = {"get_nodes", "make_lora_value", "make_character_value", "check_moobox_nodes"}
        _, body = await self.modern("tools/list")
        self.assertLessEqual(names, {tool["name"] for tool in body["result"]["tools"]})
        text = (await self.modern("server/discover"))[1]["result"]["instructions"]
        self.assertTrue(all(name in text for name in names))
        self.assertLessEqual(len(text), 2000)
        self.context.mcp.tools.guide = None
        _, body = await self.modern("tools/list")
        self.assertFalse(names & {tool["name"] for tool in body["result"]["tools"]})
        text = (await self.modern("server/discover"))[1]["result"]["instructions"]
        self.assertFalse(any(name in text for name in names))
        _, body = await self.modern("tools/call", {"name": "get_nodes", "arguments": {}})
        self.assertEqual(body["error"]["code"], -32602)

    async def test_get_nodes(self):
        answer = await self.tool("get_nodes")
        self.assertEqual(len(answer["nodes"]), len(CLASSES))
        self.assertLess(len(json.dumps(answer)), 8000)
        heaviest = sorted(agent_nodes.TEXTS, key=lambda name: -len(json.dumps(self.context.mcp.tools.guide.node(name))))[:10]
        answer = await self.tool("get_nodes", names=heaviest)
        self.assertEqual([node["node"] for node in answer["nodes"]], heaviest)
        self.assertEqual(answer["nodes"][0], self.context.mcp.tools.guide.node(heaviest[0]))
        self.assertIn("1 to 10", await self.refusal("get_nodes", names=["a"] * 11))

    async def test_make_lora_value(self):
        answer = await self.tool("make_lora_value", node=TRIGGERS, loras=[{"name": f"loras:{INK}"}, {"name": EYES, "clip_strength": 0.5}, {"name": ANIMA_LORA, "strength": 2, "active": False}], model="base_xl.safetensors")
        value = json.loads(answer["value"])
        self.assertEqual([(item["name"], item["strength"], item["clipStrength"]) for item in value], [(listed(INK), 0.75, 0.75), (listed(EYES), 1, 0.5), (listed(ANIMA_LORA), 2, 2)])
        self.assertEqual([item["strength_from"] for item in answer["loras"]], ["recommended in the library", "1, because the library recommends none", "you"])
        self.assertEqual((answer["loras"][0]["base_model"], answer["model"]["family"], answer["input"]), ("SDXL 1.0", "SDXL", "loras"))
        self.assertEqual((len(answer["warnings"]), answer["trigger_words_output"]), (1, "inksketch, pen lines, hatching"))
        self.assertEqual(self.guide_check(value), "ok")
        self.assertIn("errors", await self.tool("make_lora_value", node=TRIGGERS, loras=[{"name": "gone"}]))
        for arguments, text in (({}, "either loras or stack_id"), ({"loras": [{"name": INK}], "stack_id": "x"}, "either"), ({"loras": [{}]}, "Missing arguments in loras: name"), ({"loras": [{"name": INK, "weight": 1}]}, "Unknown arguments in loras"),
                                ({"loras": [{"name": INK, "strength": "1"}]}, "type number"), ({"loras": [{"name": INK, "strength": 1000}]}, "out of range"), ({"stack_id": "x"}, "not found"),
                                ({"loras": [{"name": INK}], "model": "nope"}, "no checkpoint or diffusion model")):
            self.assertIn(text, await self.refusal("make_lora_value", node=TRIGGERS, **arguments))

    def guide_check(self, value):
        workflow = {**BASE, "l": lora_node(TRIGGERS, [item for item in value if item["active"]], model=["loader", 0], clip=["loader", 1]), "p": {"class_type": "MooBoxPromptEncode", "inputs": {**BASE["prompt"]["inputs"], "trigger_words": ["l", 2]}}}
        return self.context.mcp.tools.guide.check(workflow)["status"]

    async def test_a_saved_stack(self):
        selection = {"groups": [{"text": "inksketch", "active": False, "strength": 1, "items": [{"text": "inksketch", "active": True}]}]}
        stack = await self.context.stacks.create({"name": "Sketchbook", "entries": [{"name": INK, "strength": 0.6, "clip_strength": 0.4, "selection": selection}]})
        answer = await self.tool("make_lora_value", node=STACK, stack_id=stack["id"])
        value = json.loads(answer["value"])
        self.assertEqual((value["id"], value["name"], value["revision"]), (stack["id"], "Sketchbook", 1))
        self.assertEqual({key: value["loras"][0][key] for key in ("name", "strength", "clipStrength", "active")}, {"name": listed(INK), "strength": 0.6, "clipStrength": 0.4, "active": True})
        self.assertEqual((answer["trigger_words_output"], answer["loras"][0]["strength_from"], answer["input"]), ("pen lines, hatching", "the stack", "stack"))

    async def test_make_character_value(self):
        """tests/character.test.mjs gives the same file to the editor's own function."""
        item, wanted = json.loads(CHARACTER_FIXTURE.read_text(encoding="utf-8")).values()
        for outfit in ("", "11111111", "22222222"):
            self.assertEqual(charactertext.snapshot_of(item, outfit), {**wanted, "outfit": outfit})
        loras = [{"name": INK, **{key: item["loras"][0][key] for key in ("strength", "clip_strength", "active", "selection")}}, {"name": "gone.safetensors", "active": False}]
        await self.add_character(loras=loras)
        detail = await self.context.characters.detail(item["id"])
        self.assertEqual({key: detail[key] for key in item if key != "loras"}, {key: value for key, value in item.items() if key != "loras"}, "the fixture has the form of the service's answer")
        self.assertLessEqual(set().union(*item["loras"]), set().union(*detail["loras"]))
        for arguments, outfit, name, roles in (({}, "22222222", "Gala", ["face"]), ({"outfit": " raincoat"}, "11111111", "Raincoat", ["face", "full body"]), ({"outfit": "11111111"}, "11111111", "Raincoat", ["face", "full body"]),
                                               ({"no_outfit": True}, "", "no outfit", ["face"]), ({"outfit": "", "no_outfit": False}, "22222222", "Gala", ["face"])):
            answer = await self.tool("make_character_value", character="mira vale", **arguments)
            self.assertNotIn("private", json.dumps(answer))
            self.assertEqual(json.loads(answer.pop("value")), {**wanted, "outfit": outfit}, arguments)
            self.assertRegex(" ".join(answer.pop("connect")), r"character \(output 0\).*MooBoxPromptEncode.*LORA_STACK \(output 1\)")
            self.assertEqual(answer, {"node": CHARACTER, "input": "character_data", "name": "Mira Vale", "outfit": name, "missing_loras": ["gone.safetensors"], "image_roles": roles, **({"outfit_id": outfit} if outfit else {})})

    async def test_a_character_from_the_tool_to_the_check(self):
        await self.add_character(loras=[{"name": INK, "strength": 0.6}])
        value = (await self.tool("make_character_value", character="Mira Vale", outfit="Raincoat"))["value"]
        workflow = character_workflow({"class_type": CHARACTER, "inputs": {"character_data": value}})
        workflow["i"]["inputs"]["role"] = "full body"
        self.assertEqual((await self.tool("check_moobox_nodes", workflow={**BASE, **workflow}))["problems"], [])

    async def test_a_character_value_that_cannot_be_given(self):
        await self.add_character(loras=[{"name": "gone.safetensors"}])
        answer = await self.tool("make_character_value", character="Mira Vale")
        self.assertIn("'gone.safetensors', and ComfyUI refuses", answer["warnings"][0])
        for arguments, text in (({"outfit": "robe"}, "Its outfits: Raincoat, Gala"), ({"outfit": "gala", "no_outfit": True}, "either outfit or no_outfit"), ({"character": "Nobody"}, "no character with this name")):
            self.assertIn(text, await self.refusal("make_character_value", **{"character": "Mira Vale", **arguments}))
        await self.add_character(description=f"See {self.T}/loras.")
        self.assertIn("names a folder of this computer", await self.refusal("make_character_value", character="Mira Vale"))
        await self.add_character(outfits=[{"id": f"{number:08}", "name": "Twin", "tags": "x" * 7000} for number in range(6)], default_outfit="")
        self.assertIn("too long for an answer", await self.refusal("make_character_value", character="Mira Vale"))
        self.assertIn("00000000, 00000001", await self.refusal("make_character_value", character="Mira Vale", outfit="twin"))

    async def test_a_value_is_whole_or_refused(self):
        with mock.patch.object(agent_nodes, "file_words", return_value=["w" * 6000]):
            answer = await self.tool("make_lora_value", node=LOADER, loras=[{"name": INK}])
            self.assertEqual(json.loads(answer["value"])[0]["words"], ["w" * 6000])
        with mock.patch.object(agent_nodes, "file_words", return_value=["w" * 50_000]):
            self.assertIn("too long", await self.refusal("make_lora_value", node=LOADER, loras=[{"name": INK}]))

    async def test_check_moobox_nodes(self):
        self.assertEqual((await self.tool("check_moobox_nodes", workflow=BASE))["status"], "ok")
        answer = await self.tool("check_moobox_nodes", workflow={**BASE, **{f"s{number}": {"class_type": "MooBoxSeeds", "inputs": {}} for number in range(900)}})
        self.assertGreater(answer["left_out"], 0)
        self.assertIn("Export (API)", await self.refusal("check_moobox_nodes", workflow={"nodes": [], "links": []}))
        self.assertIn("type object", await self.refusal("check_moobox_nodes", workflow="{}"))


class Wiring(unittest.TestCase):
    def test_the_pack_hands_the_guide_to_the_manager(self):
        manager = pack.manager
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as user, mock.patch.object(manager, "_installed", None):
            asyncio.run(pack.comfy_entrypoint())
            self.assertIsNone(manager._installed)
            with mock.patch.dict(os.environ):
                os.environ.pop("MOOBOX_MANAGER", None)
                manager.install(support.prompt_server(), lambda: user, lambda name: [])
            self.assertIsNone(manager._installed.mcp.tools.guide)
            asyncio.run(pack.comfy_entrypoint())
            self.assertEqual(manager._installed.mcp.tools.guide.registered, CLASSES)


if __name__ == "__main__":
    unittest.main()
