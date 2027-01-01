import importlib
import importlib.util
import json
import os
import re
import struct
import sys
import tempfile
import types
import unittest
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from comfy_support import add_comfy_to_path

root = Path(__file__).resolve().parents[1]
package = types.ModuleType("moobox_save_pack")
package.__path__ = [str(root)]
sys.modules["moobox_save_pack"] = package
meta = importlib.import_module("moobox_save_pack.image_metadata")
NOW = datetime(2026, 11, 28, 9, 5, 7)


def graph(**extra):
    # Checkpoint -> two LoRAs -> KSampler -> VAEDecode -> Save (node "9").
    nodes = {
        "1": {"class_type": "CheckpointLoaderSimple", "inputs": {"ckpt_name": "sdxl/base.safetensors"}},
        "2": {"class_type": "LoraLoader", "inputs": {"model": ["1", 0], "clip": ["1", 1], "lora_name": "style.safetensors", "strength_model": 0.8, "strength_clip": 1}},
        "3": {"class_type": "LoraLoaderModelOnly", "inputs": {"model": ["2", 0], "lora_name": "detail/eyes.safetensors", "strength_model": 0.5}},
        "4": {"class_type": "CLIPSetLastLayer", "inputs": {"clip": ["2", 1], "stop_at_clip_layer": -2}},
        "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": "1girl, smile"}},
        "6": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": "lowres"}},
        "7": {"class_type": "KSampler", "inputs": {"model": ["3", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["10", 0],
                                                   "seed": 42, "steps": 28, "cfg": 5.5, "sampler_name": "euler_ancestral", "scheduler": "karras", "denoise": 1.0}},
        "8": {"class_type": "VAEDecode", "inputs": {"samples": ["7", 0], "vae": ["1", 2]}},
        "9": {"class_type": "MooBoxSaveImage", "inputs": {"images": ["8", 0]}},
        "10": {"class_type": "EmptyLatentImage", "inputs": {"width": 832, "height": 1216, "batch_size": 1}},
    }
    nodes.update(extra)
    return nodes


def extract(prompt, categories=None):
    return meta.extract_generation(prompt, "9", categories or {})


def details(name, sha="", version=0, base="", air="", strength=None):
    result = meta.model_details(name, sha, {"civitai": {"id": version, "modelId": 7, "name": "v1", "baseModel": base, "air": air, "model": {"name": name.title()}}} if version else {})
    return result if strength is None else {**result, "strength": strength}


class GraphTests(unittest.TestCase):
    def test_plain_ksampler_with_two_loras(self):
        self.assertEqual(extract(graph()), {
            "seed": 42, "steps": 28, "cfg": 5.5, "sampler": "euler_ancestral", "scheduler": "karras", "prompt": "1girl, smile", "negative_prompt": "lowres",
            "clip_skip": 2, "checkpoint": ("sdxl/base.safetensors", "checkpoints"), "loras": [("style.safetensors", 0.8), ("detail/eyes.safetensors", 0.5)],
        })

    def test_linked_text_seed_and_moobox_prompt_nodes(self):
        prompt = graph(**{
            "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": ["11", 0]}},
            "11": {"class_type": "StringConcatenate", "inputs": {"string_a": ["12", 0], "string_b": ["13", 0], "delimiter": ", "}},
            "12": {"class_type": "PrimitiveStringMultiline", "inputs": {"value": "masterpiece"}},
            "13": {"class_type": "MooBoxTagPrompt", "inputs": {"tags": "smile,\nsmile, 1girl"}},
            "14": {"class_type": "MooBoxSeeds", "inputs": {"seeds": "[5, 7]"}},
        })
        prompt["7"]["inputs"]["seed"] = ["14", 1]
        result = extract(prompt)
        self.assertEqual((result["prompt"], result["seed"]), ("masterpiece, smile, 1girl", 7))

    def test_a_selection_from_an_unknown_node_leaves_out_only_the_prompt(self):
        prompt = graph(**{"5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": ["11", 0]}},
                          "11": {"class_type": "MooBoxTriggerWords", "inputs": {"selection": ["12", 0], "default_active": True}}, "12": {"class_type": "Unknown", "inputs": {}}})
        result = extract(prompt)
        self.assertNotIn("prompt", result)
        self.assertEqual((result["seed"], result["negative_prompt"]), (42, "lowres"))

    def test_illustrious_tags_use_the_tag_categories(self):
        prompt = graph(**{"5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": ["11", 0]}},
                          "11": {"class_type": "MooBoxIllustriousTags", "inputs": {"tags": "hatsune miku, masterpiece, 1girl", "quality_tags": "front"}}})
        self.assertEqual(extract(prompt, {"hatsune_miku": 4})["prompt"], "masterpiece, 1girl, hatsune miku")
        prompt["11"]["inputs"]["sort"] = False
        self.assertEqual(extract(prompt, {"hatsune_miku": 4})["prompt"], "hatsune miku, masterpiece, 1girl")

    def test_anima_prompt_uses_the_tag_categories(self):
        prompt = graph(**{"5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": ["11", 0]}},
                          "11": {"class_type": "MooBoxAnimaPrompt", "inputs": {"tags": "wlop, score_7, 1girl", "unknown_tags": "end", "sort": True}}})
        self.assertEqual(extract(prompt, {"wlop": 1})["prompt"], "score_7, 1girl, @wlop")
        prompt["11"]["inputs"]["natural_text"] = "She waits in the rain, smiling."
        self.assertEqual(extract(prompt, {"wlop": 1, "smiling": 0})["prompt"], "score_7, 1girl, @wlop, She waits in the rain, smiling.")
        prompt["11"]["inputs"]["trigger_words"] = "trig"
        self.assertEqual(extract(prompt, {"wlop": 1, "smiling": 0})["prompt"], "score_7, 1girl, @wlop, trig, She waits in the rain, smiling.")
        prompt["5"]["inputs"]["text"] = ["11", 1]
        self.assertEqual(extract(prompt, {"wlop": 1, "smiling": 0})["prompt"], "score_7, 1girl, @wlop")

    def test_anima_tags_converted_for_illustrious(self):
        prompt = graph(**{"5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": ["12", 0]}},
                          "11": {"class_type": "MooBoxAnimaPrompt", "inputs": {"tags": "long hair, wlop, score_7, 1girl", "unknown_tags": "end", "sort": True, "natural_text": "She waits."}},
                          "12": {"class_type": "MooBoxAnimaToIllustrious", "inputs": {"tags": ["11", 1], "quality_tags": "front", "unknown_tags": "end", "artist_tags": "after general"}}})
        self.assertEqual(extract(prompt, {"wlop": 1, "long_hair": 0})["prompt"], "1girl, long hair, wlop")
        prompt["12"]["inputs"].update(extra_tags="masterpiece, detailed eyes", trigger_words="trig")
        self.assertEqual(extract(prompt, {"wlop": 1, "long_hair": 0})["prompt"], "masterpiece, 1girl, long hair, wlop, detailed eyes, trig")

    def test_cycles_end_without_hanging(self):
        prompt = graph(**{
            "2": {"class_type": "LoraLoader", "inputs": {"model": ["3", 0], "clip": ["1", 1], "lora_name": "style.safetensors", "strength_model": 0.8}},
            "5": {"class_type": "ConditioningCombine", "inputs": {"conditioning_1": ["15", 0], "conditioning_2": ["16", 0]}},
            "15": {"class_type": "ConditioningCombine", "inputs": {"conditioning_1": ["5", 0], "conditioning_2": ["16", 0]}},
            "16": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": ["17", 0]}},
            "17": {"class_type": "StringConcatenate", "inputs": {"string_a": ["17", 0], "string_b": "x", "delimiter": ""}},
        })
        result = extract(prompt)
        self.assertNotIn("checkpoint", result)
        self.assertNotIn("prompt", result)
        self.assertEqual(result["loras"], [("style.safetensors", 0.8), ("detail/eyes.safetensors", 0.5)])

    def test_unknown_nodes_leave_fields_out(self):
        prompt = graph(**{"5": {"class_type": "SomeCustomEncoder", "inputs": {"magic": ["4", 0]}},
                          "1": {"class_type": "MysteryLoader", "inputs": {"path": "x"}}})
        result = extract(prompt)
        self.assertNotIn("prompt", result)
        self.assertNotIn("checkpoint", result)
        self.assertEqual(result["negative_prompt"], "lowres")
        self.assertEqual(extract({"9": {"class_type": "MooBoxSaveImage", "inputs": {"images": ["404", 0]}}}), {})
        self.assertEqual(meta.extract_generation(None, "9", {}), {})

    def test_hires_pass_and_detailer_keep_the_base_sampler(self):
        prompt = graph(**{
            "8": {"class_type": "VAEDecode", "inputs": {"samples": ["18", 0], "vae": ["1", 2]}},
            "18": {"class_type": "KSampler", "inputs": {"model": ["3", 0], "positive": ["5", 0], "negative": ["6", 0], "latent_image": ["7", 0],
                                                        "seed": 1, "steps": 12, "cfg": 4, "sampler_name": "euler", "scheduler": "normal", "denoise": 0.45}},
        })
        self.assertEqual((extract(prompt)["seed"], extract(prompt)["steps"]), (42, 28))

    def test_sampler_custom_advanced_reads_its_helper_nodes(self):
        prompt = graph(**{
            "7": {"class_type": "SamplerCustomAdvanced", "inputs": {"noise": ["20", 0], "guider": ["21", 0], "sampler": ["22", 0], "sigmas": ["23", 0], "latent_image": ["10", 0]}},
            "20": {"class_type": "RandomNoise", "inputs": {"noise_seed": 99}},
            "21": {"class_type": "CFGGuider", "inputs": {"model": ["3", 0], "positive": ["5", 0], "negative": ["24", 0], "cfg": 3.5}},
            "22": {"class_type": "KSamplerSelect", "inputs": {"sampler_name": "dpmpp_2m"}},
            "23": {"class_type": "BasicScheduler", "inputs": {"model": ["3", 0], "scheduler": "simple", "steps": 20, "denoise": 1.0}},
            "24": {"class_type": "ConditioningZeroOut", "inputs": {"conditioning": ["5", 0]}},
        })
        result = extract(prompt)
        self.assertEqual({key: result.get(key) for key in ("seed", "cfg", "sampler", "scheduler", "steps", "prompt", "negative_prompt")},
                         {"seed": 99, "cfg": 3.5, "sampler": "dpmpp_2m", "scheduler": "simple", "steps": 20, "prompt": "1girl, smile", "negative_prompt": ""})

    def test_moobox_lora_manager_and_rgthree_loaders(self):
        moobox = json.dumps([{"name": "a.safetensors", "strength": 0.7}, {"name": "off.safetensors", "active": False}])
        prompt = graph(**{
            "2": {"class_type": "MooBoxLoraLoader", "inputs": {"model": ["30", 0], "loras": moobox}},
            "30": {"class_type": "Lora Loader (LoraManager)", "inputs": {"model": ["31", 0], "lora_stack": ["32", 0], "loras": {"__value__": [{"name": "b", "strength": 1.0, "active": True}]}}},
            "32": {"class_type": "Lora Stacker (LoraManager)", "inputs": {"loras": [{"name": "c", "strength": 0.3, "active": True}]}},
            "31": {"class_type": "Power Lora Loader (rgthree)", "inputs": {"model": ["1", 0], "lora_1": {"on": True, "lora": "d.safetensors", "strength": 0.9}, "lora_2": {"on": False, "lora": "e.safetensors", "strength": 1}}},
        })
        self.assertEqual(extract(prompt)["loras"], [("d.safetensors", 0.9), ("c", 0.3), ("b", 1.0), ("a.safetensors", 0.7), ("detail/eyes.safetensors", 0.5)])

    def test_lora_stack_loader_gives_the_active_entries_of_its_snapshot(self):
        stack = json.dumps({"id": "x", "name": "S", "revision": 1, "loras": [{"name": "a.safetensors", "strength": 0.6, "clipStrength": 0.4, "active": True}, {"name": "off.safetensors", "active": False}]})
        # The chained stack in lora_stack is passed on, not applied, so it is not in the metadata.
        prompt = graph(**{"2": {"class_type": "MooBoxLoraStackLoader", "inputs": {"model": ["1", 0], "stack": stack, "lora_stack": ["11", 2]}},
                          "11": {"class_type": "MooBoxLoraStackLoader", "inputs": {"stack": json.dumps({"loras": [{"name": "chained.safetensors"}]})}}})
        self.assertEqual(extract(prompt)["loras"], [("a.safetensors", 0.6), ("detail/eyes.safetensors", 0.5)])

    def test_a_loader_counts_the_whole_stack_it_applies_once(self):
        # Two Load LoRA Stack nodes without model and clip feed a loader through lora_stack; only the loader is on the model chain.
        prompt = graph(**{"2": {"class_type": "MooBoxLoraLoader", "inputs": {"model": ["1", 0], "lora_stack": ["11", 2], "loras": json.dumps([{"name": "own.safetensors", "strength": 0.9}])}},
                          "11": {"class_type": "MooBoxLoraStackLoader", "inputs": {"stack": json.dumps({"loras": [{"name": "s.safetensors", "strength": 0.6}]}), "lora_stack": ["12", 2]}},
                          "12": {"class_type": "MooBoxLoraStackLoader", "inputs": {"stack": json.dumps({"loras": [{"name": "first.safetensors", "strength": 0.4}]})}}})
        self.assertEqual(extract(prompt)["loras"], [("first.safetensors", 0.4), ("s.safetensors", 0.6), ("own.safetensors", 0.9), ("detail/eyes.safetensors", 0.5)])

    def test_lora_loader_with_triggers_gives_its_loras_and_chosen_words(self):
        selection = {"groups": [{"text": "b", "active": False, "strength": 1, "items": []}]}
        loras = json.dumps([{"name": "a.safetensors", "strength": 0.7, "words": ["a", "b"], "selection": selection}, {"name": "off.safetensors", "active": False, "words": ["z"]}, {"name": "c.safetensors", "words": ["c"]}])
        encode = {"clip": ["4", 0], "text": "1girl", "trigger_words": ["2", 2], "negative_mode": "text", "negative_text": "lowres"}
        prompt = graph(**{"2": {"class_type": "MooBoxLoraTriggers", "inputs": {"model": ["1", 0], "loras": loras}}, "5": {"class_type": "MooBoxPromptEncode", "inputs": encode}})
        result = extract(prompt)
        self.assertEqual(result["prompt"], "1girl, a, c")
        self.assertEqual(result["loras"][:2], [("a.safetensors", 0.7), ("c.safetensors", 1)])
        prompt["2"]["inputs"]["default_active"] = False
        self.assertEqual(extract(prompt)["prompt"], "1girl")

    def test_unet_loader_and_lora_manager_prompt(self):
        prompt = graph(**{"1": {"class_type": "UNETLoader", "inputs": {"unet_name": "flux.safetensors", "weight_dtype": "default"}},
                          "5": {"class_type": "Prompt (LoraManager)", "inputs": {"clip": ["4", 0], "text": "a cat", "trigger_words1": "trig"}}})
        result = extract(prompt)
        self.assertEqual((result["checkpoint"], result["prompt"]), (("flux.safetensors", "diffusion_models"), "trig, a cat"))

    def test_load_combined_with_a_qwen35_encoder_and_prompt_encode(self):
        prompt = graph(**{"1": {"class_type": "MooBoxCombinedLoader", "inputs": {"unet_name": "anima.safetensors", "weight_dtype": "default", "clip_name": "qwen3.safetensors", "type": "stable_diffusion",
                                                                                 "vae_name": "vae.safetensors", "device": "default", "shift": 1.73, "sampling": "flow", "qwen35_name": "q35.safetensors"}},
                          "5": {"class_type": "MooBoxPromptEncode", "inputs": {"clip": ["4", 0], "text": "a cat", "negative_mode": "text", "negative_text": "lowres"}}})
        prompt["7"]["inputs"]["negative"] = ["5", 1]
        result = extract(prompt)
        self.assertEqual((result["checkpoint"], result["prompt"], result["negative_prompt"]), (("anima.safetensors", "diffusion_models"), "a cat", "lowres"))

    def test_moobox_prompt_encode_outputs(self):
        encode = {"clip": ["4", 0], "text": "1girl", "trigger_words": ["13", 0], "negative_mode": "text", "negative_text": "lowres"}
        prompt = graph(**{"5": {"class_type": "MooBoxPromptEncode", "inputs": encode}, "13": {"class_type": "PrimitiveStringMultiline", "inputs": {"value": "trig"}}})
        prompt["7"]["inputs"]["negative"] = ["5", 1]
        result = extract(prompt)
        self.assertEqual((result["prompt"], result["negative_prompt"], result["clip_skip"]), ("1girl, trig", "lowres", 2))
        prompt["5"]["inputs"]["negative_mode"] = "zero out"
        self.assertEqual(extract(prompt)["negative_prompt"], "")
        prompt["6"] = {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": ["5", 2]}}
        prompt["7"]["inputs"]["positive"] = ["6", 0]
        self.assertEqual(extract(prompt)["prompt"], "1girl, trig")


    def test_img2img_pass_is_read_as_a_sampler(self):
        # LoadImage -> Img2Img Pass -> Save, with the model through a LoRA and the seed from Seeds.
        prompt = graph(**{
            "9": {"class_type": "MooBoxSaveImage", "inputs": {"images": ["18", 0]}},
            "17": {"class_type": "LoadImage", "inputs": {"image": "in.png"}},
            "18": {"class_type": "MooBoxImg2ImgPass", "inputs": {"image": ["17", 0], "model": ["3", 0], "positive": ["5", 0], "negative": ["6", 0], "vae": ["1", 2],
                                                                 "seed": ["14", 0], "steps": 15, "cfg": 6, "sampler_name": "dpmpp_2m", "scheduler": "normal", "denoise": 0.35, "enabled": True}},
            "14": {"class_type": "MooBoxSeeds", "inputs": {"seeds": "[123]"}},
        })
        self.assertEqual(extract(prompt), {
            "seed": 123, "steps": 15, "cfg": 6, "sampler": "dpmpp_2m", "scheduler": "normal", "denoise": 0.35, "prompt": "1girl, smile", "negative_prompt": "lowres",
            "clip_skip": 2, "checkpoint": ("sdxl/base.safetensors", "checkpoints"), "loras": [("style.safetensors", 0.8), ("detail/eyes.safetensors", 0.5)],
        })

    def test_img2img_pass_after_the_base_keeps_the_base_and_disabled_passes_are_skipped(self):
        stage = {"image": ["8", 0], "model": ["3", 0], "positive": ["5", 0], "negative": ["6", 0], "vae": ["1", 2],
                 "seed": 1, "steps": 10, "cfg": 4, "sampler_name": "euler", "scheduler": "normal", "denoise": 0.5, "enabled": True}
        prompt = graph(**{"9": {"class_type": "MooBoxSaveImage", "inputs": {"images": ["18", 0]}}, "18": {"class_type": "MooBoxImg2ImgPass", "inputs": stage}})
        self.assertEqual((extract(prompt)["seed"], extract(prompt)["steps"]), (42, 28))
        # A disabled pass with the highest denoise must not replace the base sampler, also with enabled from a primitive.
        prompt["18"]["inputs"].update(denoise=1.0, enabled=["19", 0])
        prompt["19"] = {"class_type": "PrimitiveBoolean", "inputs": {"value": False}}
        prompt["7"]["inputs"]["denoise"] = 0.9
        self.assertEqual((extract(prompt)["seed"], extract(prompt)["denoise"]), (42, 0.9))
        prompt["19"]["inputs"]["value"] = True
        self.assertEqual((extract(prompt)["seed"], extract(prompt).get("denoise")), (1, None))
        # Only a disabled pass on a loaded image: nothing to report.
        prompt["18"]["inputs"].update(image=["17", 0], enabled=False)
        prompt["17"] = {"class_type": "LoadImage", "inputs": {"image": "in.png"}}
        self.assertEqual(extract(prompt), {})

    def test_upscale_refine_is_a_sampler_only_when_refining(self):
        stage = {"image": ["8", 0], "upscale_model": ["20", 0], "scale_by": 0.5, "upscale_method": "lanczos", "refine": True, "latent_multiplier": 1.0,
                 "model": ["3", 0], "positive": ["5", 0], "negative": ["6", 0], "vae": ["1", 2], "seed": 1, "steps": 20, "cfg": 5, "sampler_name": "dpmpp_2m",
                 "scheduler": "karras", "denoise": 0.3, "tile_strength": 0.6, "tile_start_percent": 0.0, "tile_end_percent": 1.0, "upscale": True}
        prompt = graph(**{"9": {"class_type": "MooBoxSaveImage", "inputs": {"images": ["18", 0]}}, "18": {"class_type": "MooBoxUpscaleRefine", "inputs": stage},
                          "20": {"class_type": "UpscaleModelLoader", "inputs": {"model_name": "4x-AnimeSharp.pth"}}})
        # The low-denoise refine pass keeps the base sampler.
        self.assertEqual((extract(prompt)["seed"], extract(prompt)["steps"]), (42, 28))
        # With the highest denoise it is read as the sampler, unless refine is off (also from a primitive).
        prompt["18"]["inputs"]["denoise"] = 1.0
        prompt["7"]["inputs"]["denoise"] = 0.9
        self.assertEqual((extract(prompt)["seed"], extract(prompt)["sampler"]), (1, "dpmpp_2m"))
        prompt["18"]["inputs"]["refine"] = ["19", 0]
        prompt["19"] = {"class_type": "PrimitiveBoolean", "inputs": {"value": False}}
        self.assertEqual((extract(prompt)["seed"], extract(prompt)["denoise"]), (42, 0.9))
        prompt["18"]["inputs"].update(refine=True, upscale=False)
        self.assertEqual((extract(prompt)["seed"], extract(prompt)["sampler"]), (1, "dpmpp_2m"))
        # Only an upscale without refine on a loaded image: nothing to report.
        prompt["18"]["inputs"].update(image=["17", 0], refine=False, upscale=True)
        prompt["17"] = {"class_type": "LoadImage", "inputs": {"image": "in.png"}}
        self.assertEqual(extract(prompt), {})
        prompt["18"]["inputs"]["refine"] = True
        self.assertEqual((extract(prompt)["seed"], extract(prompt)["prompt"], extract(prompt)["checkpoint"]), (1, "1girl, smile", ("sdxl/base.safetensors", "checkpoints")))


class NodeRuns:
    """Runs the nodes of a prompt, to compare their outputs with what the metadata says."""
    categories = {}
    files = ["mage.safetensors", "style.safetensors"]
    words = {}
    families = {}

    @classmethod
    def setUpClass(cls):
        # Skips without torch. The stand-ins of that module let the nodes run without ComfyUI.
        cls.support = importlib.import_module("test_nodes")

    def family(self, name):
        return self.families.get(name, "Unknown")

    def run_node(self, prompt, node_id, done):
        """The outputs of a node of the prompt, run with those of the nodes it links to."""
        if node_id not in done:
            node = prompt[node_id]
            inputs = {name: self.run_node(prompt, value[0], done)[value[1]] if meta.is_link(value) else value for name, value in node["inputs"].items()}
            done[node_id] = getattr(self.support.pack, node["class_type"]).execute(**inputs).result
        return done[node_id]

    def outputs(self, prompt, node_id):
        support = self.support
        support.native.CLIPTextEncode = support.Mock()
        support.native.CLIPTextEncode.return_value.encode = lambda clip, text: (text,)
        support.native.ConditioningZeroOut = support.Mock()
        support.native.ConditioningZeroOut.return_value.zero_out = lambda conditioning: ("",)
        support.native.LoraLoader.return_value.load_lora = support.Mock(return_value=(support.PATCHED, "clip"))
        with patch.object(support.pack, "tag_categories", return_value=self.categories), patch.object(support.pack, "file_words", side_effect=lambda path: self.words.get(path, [])), \
                patch.object(support.pack, "file_family", side_effect=self.family), patch.object(support.paths, "get_filename_list", return_value=self.files), \
                patch.object(support.paths, "get_full_path_or_raise", side_effect=lambda folder, name: name):
            return self.run_node(prompt, node_id, {"1": (support.MODEL, "clip"), "4": ("clip",)})


class CharacterTests(NodeRuns, unittest.TestCase):
    """What the metadata says about a Character node is what the nodes output."""
    categories = {"wlop": 1, "long_hair": 0, "blue_eyes": 0, "robe": 0}
    loras = [{"name": "mage.safetensors", "strength": 0.7, "clipStrength": 0.5, "active": True}, {"name": "off.safetensors", "active": False}]
    saved = json.dumps({"name": "Mira Vale", "outfit": "0a", "face": "long hair, (blue eyes:1.2)", "body": "tail", "description": "A tall mage.", "negative": "hat, blurry",
                        "outfits": [{"id": "0a", "tags": "robe", "description": "She wears a robe."}], "loras": loras})

    def nodes(self, **extra):
        # Character -> LoRA Loader -> Anima Prompt -> Prompt Encode -> KSampler.
        return graph(**{
            "20": {"class_type": "MooBoxCharacter", "inputs": {"character_data": self.saved}},
            "2": {"class_type": "MooBoxLoraLoader", "inputs": {"model": ["1", 0], "clip": ["1", 1], "lora_stack": ["20", 1],
                                                               "loras": json.dumps([{"name": "style.safetensors", "strength": 0.8, "words": ["trig", "Long_Hair", "wlop"]}])}},
            "11": {"class_type": "MooBoxAnimaPrompt", "inputs": {"natural_text": "She waits, smiling.", "tags": "1girl, (tail, smile:1.1), blue_eyes", "trigger_words": ["2", 2], "character": ["20", 0]}},
            "5": {"class_type": "MooBoxPromptEncode", "inputs": {"clip": ["4", 0], "text": ["11", 0], "negative_mode": "text", "negative_text": "lowres, (blurry:1.3)", "character": ["20", 0]}},
            **extra})

    def test_the_chain_gives_what_the_nodes_output(self):
        prompt = self.nodes()
        prompt["7"]["inputs"]["negative"] = ["5", 1]
        result = extract(prompt, self.categories)
        self.assertEqual((result["prompt"], result["negative_prompt"]), self.outputs(prompt, "5")[:2])
        self.assertEqual(result["prompt"], "1girl, @wlop, long hair, (blue eyes:1.2), robe, tail, (smile:1.1), trig, A tall mage. She wears a robe. She waits, smiling.")
        self.assertEqual(result["negative_prompt"], "lowres, (blurry:1.3), hat")
        self.assertEqual(result["loras"], [("mage.safetensors", 0.7), ("style.safetensors", 0.8), ("detail/eyes.safetensors", 0.5)])
        prompt["5"]["inputs"]["negative_mode"] = "zero out"
        self.assertEqual(extract(prompt, self.categories)["negative_prompt"], "")

    def test_every_text_output_and_prompt_node(self):
        sources = {"11": {"class_type": "MooBoxTagTextPrompt", "inputs": {"tags": "1girl, tail", "natural_text": "She waits.", "order": "text first", "character": ["20", 0]}},
                   "12": {"class_type": "MooBoxIllustriousTags", "inputs": {"tags": "1girl, tail", "quality_tags": "front", "trigger_words": "trig, robe", "character": ["20", 0]}},
                   "13": {"class_type": "MooBoxIllustriousTags", "inputs": {"tags": "1girl, tail", "quality_tags": "front", "sort": False, "character": ["20", 0]}},
                   "14": {"class_type": "MooBoxAnimaPrompt", "inputs": {"tags": "1girl, tail", "sort": False, "character": ["20", 0]}},
                   "15": {"class_type": "MooBoxAnimaToIllustrious", "inputs": {"tags": ["14", 1], "quality_tags": "front", "unknown_tags": "end", "artist_tags": "after general"}}}
        for link in (["20", 2], ["20", 3], ["20", 4], ["20", 5], ["11", 0], ["11", 1], ["11", 2], ["12", 0], ["13", 0], ["14", 0], ["14", 1], ["15", 0]):
            with self.subTest(link=link):
                prompt = self.nodes(**{**sources, "5": {"class_type": "CLIPTextEncode", "inputs": {"clip": ["4", 0], "text": link}}})
                expected = self.outputs(prompt, link[0])[link[1]]
                self.assertTrue(expected)
                self.assertEqual(extract(prompt, self.categories)["prompt"], expected)

    def test_loras_count_only_through_a_loader(self):
        prompt = self.nodes()
        del prompt["2"]["inputs"]["lora_stack"]
        self.assertEqual(extract(prompt)["loras"], [("style.safetensors", 0.8), ("detail/eyes.safetensors", 0.5)])
        # A stack node passes them on without applying them; an earlier stack goes through the Character node.
        stack = lambda name: json.dumps({"loras": [{"name": name}]})
        prompt["3"] = {"class_type": "MooBoxLoraStackLoader", "inputs": {"model": ["2", 0], "stack": stack("own.safetensors"), "lora_stack": ["20", 1]}}
        self.assertEqual(extract(prompt)["loras"], [("style.safetensors", 0.8), ("own.safetensors", 1)])
        prompt["21"] = {"class_type": "MooBoxLoraStackLoader", "inputs": {"stack": stack("first.safetensors")}}
        prompt["20"]["inputs"]["lora_stack"] = ["21", 2]
        prompt["2"]["inputs"]["lora_stack"] = ["20", 1]
        self.assertEqual(extract(prompt)["loras"], [("first.safetensors", 1), ("mage.safetensors", 0.7), ("style.safetensors", 0.8), ("own.safetensors", 1)])

    def test_a_malformed_or_unknown_character(self):
        for value in ("", "{", "[]", '{"face":3,"outfits":"x","loras":[1,{"name":null}]}'):
            prompt = self.nodes(**{"20": {"class_type": "MooBoxCharacter", "inputs": {"character_data": value}}})
            self.assertEqual(extract(prompt)["loras"], [("style.safetensors", 0.8), ("detail/eyes.safetensors", 0.5)], value)
            self.assertIn("She waits", extract(prompt)["prompt"])
        # The text behind a node that cannot be read is left out, not guessed.
        prompt = self.nodes(**{"20": {"class_type": "SomeOtherNode", "inputs": {}}})
        prompt["7"]["inputs"]["negative"] = ["5", 1]
        self.assertFalse({"prompt", "negative_prompt"} & set(extract(prompt)))


class LoraWordTests(NodeRuns, unittest.TestCase):
    """The trigger words and LoRAs in the metadata are those of the run, also where only the files hold them."""
    files = ["sub/first.safetensors", "mage.safetensors", "own.safetensors", "plain.safetensors"]
    words = {"sub/first.safetensors": ["f1", "f2, f3", "shared"], "mage.safetensors": ["m1", "m2"], "own.safetensors": ["o1", "shared", "o2"], "plain.safetensors": ["not used"]}
    families = {"sub/first.safetensors": "SDXL", "mage.safetensors": "Anima", "own.safetensors": "SDXL"}

    @staticmethod
    def chosen(text, active=True, *off):
        return {"groups": [{"text": text, "active": active, "strength": 1.2, "items": [{"text": word, "active": False} for word in off]}]}

    def prompt(self, loader="MooBoxLoraLoader", text=("2", 2), **inputs):
        # Load LoRA Stack -> Character -> loader with a list of its own. The stack names its file as another system saved it.
        first = [{"name": "Win\\first.safetensors", "strength": 0.4, "selection": self.chosen("f2, f3", True, "f2")}, {"name": "off.safetensors", "active": False}]
        mage = [{"name": "mage.safetensors", "strength": 0.7, "selection": self.chosen("m1", False)}]
        own = [{"name": "own.safetensors", "strength": 0.9, "selection": self.chosen("o2")}, {"name": "plain", "words": ["p1", "m2"]}, {"name": "off.safetensors", "active": False, "words": ["off"]}]
        return graph(**{
            "21": {"class_type": "MooBoxLoraStackLoader", "inputs": {"stack": json.dumps({"loras": first})}},
            "20": {"class_type": "MooBoxCharacter", "inputs": {"character_data": json.dumps({"name": "Mira Vale", "loras": mage}), "lora_stack": ["21", 2]}},
            "2": {"class_type": loader, "inputs": {"model": ["1", 0], "clip": ["1", 1], "lora_stack": ["20", 1], "loras": json.dumps(own), **inputs}},
            "5": {"class_type": "MooBoxPromptEncode", "inputs": {"clip": ["4", 0], "text": "1girl", "trigger_words": list(text), "negative_mode": "zero out", "negative_text": ""}}})

    def read(self, prompt):
        def name_of(name):
            return self.support.pack.resolve_lora_name(name, self.files)
        files = types.SimpleNamespace(words=lambda name: self.words.get(name_of(name), []), family=lambda name: self.family(name_of(name)))
        return meta.extract_generation(prompt, "9", {}, files)

    def check(self, prompt, expected):
        self.assertEqual(self.outputs(prompt, "5")[2], expected)
        self.assertEqual(self.read(prompt)["prompt"], expected)

    def loras(self, prompt):
        return [(name.replace("\\", "/").rsplit("/", 1)[-1].removesuffix(".safetensors"), strength) for name, strength in self.read(prompt)["loras"][:-1]]

    def test_the_loader_gives_the_words_of_the_stack_and_of_the_files(self):
        prompt = self.prompt()
        self.check(prompt, "1girl, f1,, (f3:1.2),, shared,, m2,, o1,, o2,, p1")
        self.assertEqual(self.loras(prompt), [("first", 0.4), ("mage", 0.7), ("own", 0.9), ("plain", 1)])

    def test_the_loader_with_triggers_follows_both_word_choices(self):
        self.check(self.prompt("MooBoxLoraTriggers", default_active=False), "1girl, f1, (f3:1.2), shared, m2, (o2:1.2)")
        self.check(self.prompt("MooBoxLoraTriggers", default_active=True), "1girl, f1, (f3:1.2), shared, m2, o1, shared, (o2:1.2), p1, m2")

    def test_a_loader_with_a_family_leaves_the_others_of_the_stack_out(self):
        for loader, words in (("MooBoxLoraLoader", "1girl, m2,, o1,, shared,, o2,, p1"), ("MooBoxLoraTriggers", "1girl, m2, o1, shared, (o2:1.2), p1, m2")):
            prompt = self.prompt(loader, family="Anima", **({"default_active": True} if loader == "MooBoxLoraTriggers" else {}))
            self.check(prompt, words)
            self.assertEqual(self.loras(prompt), [("mage", 0.7), ("own", 0.9), ("plain", 1)])
            self.assertIn("<lora:mage:0.7> <lora:own:0.9> <lora:plain:1>", self.outputs(prompt, "2")[3])

    def test_the_words_of_load_lora_stack(self):
        self.check(self.prompt(text=("21", 3)), "1girl, f1,, (f3:1.2),, shared")

    def test_without_the_files_the_saved_words_and_all_loras_stay(self):
        prompt = self.prompt(family="Anima")
        self.assertEqual(extract(prompt)["prompt"], "1girl, p1,, m2")
        self.assertEqual(len(extract(prompt)["loras"]), 5)
        prompt["5"]["inputs"]["trigger_words"] = ["21", 3]
        self.assertEqual(extract(prompt)["prompt"], "1girl")

    def test_rows_of_an_unknown_node_and_a_loop_add_nothing(self):
        prompt = self.prompt()
        prompt["21"]["class_type"] = "SomeStackNode"
        self.assertEqual(self.read(prompt)["prompt"], "1girl, m2,, o1,, shared,, o2,, p1")
        self.assertEqual(self.loras(prompt), [("mage", 0.7), ("own", 0.9), ("plain", 1)])
        prompt["20"]["inputs"]["lora_stack"] = ["20", 1]
        self.assertEqual(self.loras(prompt), [("mage", 0.7), ("own", 0.9), ("plain", 1)])


class TextTests(unittest.TestCase):
    def test_lora_tags_and_embeddings(self):
        text = "1girl, <lora:style:0.8>, embedding:neg/EasyNegative.pt, (embedding:good:1.2), <lora:x:bad>"
        self.assertEqual(meta.parse_lora_tags(text), [("style", 0.8)])
        self.assertEqual(meta.embedding_names(text), ["neg/EasyNegative.pt", "good"])
        self.assertEqual(meta.shorten_embeddings(meta.strip_lora_tags(text)), "1girl, embedding:EasyNegative, (embedding:good:1.2)")
        self.assertEqual(meta.model_stem("loras\\sub\\foo_v1.5"), "foo_v1.5")
        self.assertEqual(meta.model_stem("sub/foo_v1.5.safetensors"), "foo_v1.5")

    def test_model_details_from_lora_manager_and_civitai_info(self):
        manager = {"sha256": "AB" * 32, "base_model": "Illustrious", "model_name": "Local", "civitai": {"id": 3, "modelId": 2, "name": "V1", "air": "urn:air:sdxl:lora:civitai:2@3", "model": {"name": "Silver"}}}
        self.assertEqual(meta.model_details("file", "", manager), {"file_name": "file", "sha256": "ab" * 32, "model_id": 2, "version_id": 3, "model_name": "Silver",
                                                                   "version_name": "V1", "base_model": "Illustrious", "air": "urn:air:sdxl:lora:civitai:2@3"})
        info = meta.model_details("file", "cd" * 32, {"id": 5, "modelId": 4, "name": "V2", "baseModel": "SDXL 1.0", "model": {"name": "Ckpt"}})
        self.assertEqual((info["version_id"], info["model_id"], info["base_model"], info["sha256"]), (5, 4, "SDXL 1.0", "cd" * 32))
        self.assertEqual(meta.model_details("file", "", {})["model_name"], "file")


class FormatTests(unittest.TestCase):
    gen = {"prompt": "1girl, smile", "negative_prompt": "lowres", "steps": 28, "cfg": 5.5, "seed": 42, "sampler": "euler_ancestral", "scheduler": "karras",
           "width": 832, "height": 1216, "clip_skip": 2}

    def test_a1111_layout(self):
        checkpoint = details("base, v2", "ab" * 32, version=11, air="urn:air:sdxl:checkpoint:civitai:7@11")
        loras = [details("style", "cd" * 32, version=12, strength=0.8), details("eyes{x}", "ef" * 32, strength=0.5)]
        text = meta.format_parameters(self.gen, checkpoint, loras, [], True, "Hires upscale: 1.5,\nfoo")
        self.assertEqual(text, (
            "1girl, smile\n<lora:style:0.8> <lora:eyes{x}:0.5>\nNegative prompt: lowres\n"
            "Steps: 28, Sampler: Euler a Karras, CFG scale: 5.5, Seed: 42, Size: 832x1216, Clip skip: 2, engine: ComfyUI, Hires upscale: 1.5, foo, "
            "Model hash: ABABABABAB, Model: base v2, "
            'Hashes: {"model":"ABABABABAB","LORA:style":"CDCDCDCDCD","LORA:eyesx":"EFEFEFEFEF"}, Version: ComfyUI, '
            'Civitai resources: [{"air":"urn:air:sdxl:checkpoint:civitai:7@11","versionName":"v1"},{"type":"lora","modelVersionId":12,"weight":0.8,"versionName":"v1"}]'))

    def test_minimal_text_has_no_empty_fields(self):
        self.assertEqual(meta.format_parameters({"width": 64, "height": 64}, None, [], [], False, ""), "\nSize: 64x64, engine: ComfyUI, Version: ComfyUI")

    def test_recipe_block_is_the_last_single_line(self):
        checkpoint = details("base", "ab" * 32, version=11, base="SDXL 1.0")
        loras = [details("style", "cd" * 32, version=12, base="Illustrious", strength=0.8), details("eyes", "", strength=0.5)]
        recipe = meta.recipe_metadata({**self.gen, "denoise": 0.6}, checkpoint, loras)
        text = meta.with_recipe("params", recipe)
        self.assertTrue(text.startswith("params \n Recipe metadata: {"))
        self.assertTrue(text.endswith("}"))
        self.assertNotIn("\n", text.split("Recipe metadata: ")[1])
        self.assertEqual(json.loads(text.split("Recipe metadata: ")[1]), recipe)
        self.assertEqual(recipe["loras"][1], {"file_name": "eyes", "hash": "", "strength": 0.5, "modelVersionId": 0, "modelName": "eyes", "modelVersionName": ""})
        self.assertEqual(recipe["checkpoint"]["name"], recipe["checkpoint"]["modelName"])
        self.assertEqual((recipe["title"], recipe["base_model"], recipe["tags"]), ("style-0.80_eyes-0.50", "Illustrious", []))
        self.assertEqual(recipe["gen_params"], {"prompt": "1girl, smile", "negative_prompt": "lowres", "steps": 28, "cfg_scale": 5.5, "seed": 42, "clip_skip": 2,
                                                "denoising_strength": 0.6, "sampler": "Euler a Karras", "size": "832x1216"})


class NamingTests(unittest.TestCase):
    values = {"seed": 42, "width": 832, "height": 1216, "steps": 28, "cfg": "5.5", "sampler": "euler", "scheduler": "karras", "model": "base", "pprompt": 'a "cat"\non/a mat', "nprompt": None}

    def test_tokens(self):
        expand = lambda text: meta.expand_tokens(text, self.values, NOW)
        self.assertEqual(expand("%date%/%model%_%seed%_%width%x%height%"), "2026-11-28/base_42_832x1216")
        self.assertEqual(expand("%date:yyMMdd-hhmmss%_%time%_%year%%month%"), "261128-090507_090507_202611")
        self.assertEqual(expand("%pprompt:9%|%nprompt%|%model:2%|%cfg%|%unknown%|%batch_num%|%counter:3%"), "a cat ona||ba|5.5|%unknown%|%batch_num%|%counter:3%")

    def test_an_empty_first_folder_is_dropped_but_an_absolute_path_stays_refused(self):
        self.assertEqual(meta.expand_tokens("%character%/%seed%/a", {"character": "", "seed": None}, NOW), "a")
        for template in ("/%seed%/a", "\\%seed%\\a"):
            with self.assertRaises(ValueError):
                meta.split_prefix(meta.expand_tokens(template, {"seed": 1}, NOW), NOW)

    def test_prefix_is_split_sanitised_and_kept_inside(self):
        self.assertEqual(meta.split_prefix("out/sub: x/name?_%counter:3%", NOW), (["out", "sub x"], "name_%counter%", 3))
        self.assertEqual(meta.split_prefix("folder/", NOW), (["folder"], "20261128-090507", 5))
        for prefix in ("../x", "a/../../x", "/abs", "C:/x", "\\\\server\\x", "a\\..\\x"):
            with self.assertRaises(ValueError, msg=prefix):
                meta.split_prefix(prefix, NOW)

    def test_counter_continues_after_existing_files(self):
        stems = {"comfyui_00007_", "comfyui_00002_", "other_00099_"}
        self.assertEqual(meta.plan_names("ComfyUI", [0, 1], ".png", stems, True, False), ["ComfyUI_00008_.png", "ComfyUI_00009_.png"])
        self.assertEqual(meta.plan_names("img_%counter%_%batch_num%", [0, 1], ".webp", {"img_004_0"}, False, False, 3), ["img_005_0.webp", "img_006_1.webp"])

    def test_counter_off_dedupes_overwrites_and_forces_a_counter_for_batches(self):
        self.assertEqual(meta.plan_names("Name", [0], ".png", {"name", "name_0001"}, False, False), ["Name_0002.png"])
        self.assertEqual(meta.plan_names("Name", [0], ".png", {"name"}, False, True), ["Name.png"])
        self.assertEqual(meta.plan_names("Name", [0, 1], ".png", set(), False, False), ["Name_00001_.png", "Name_00002_.png"])
        self.assertEqual(meta.plan_names("Name_%batch_num%", [0, 1], ".png", {"name_1"}, False, False), ["Name_0.png", "Name_1_0001.png"])

    def test_output_folder_rejects_escapes(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            self.assertEqual(meta.output_folder(folder, ["a", "b"]), os.path.join(folder, "a", "b"))
            with self.assertRaises(ValueError):
                meta.output_folder(folder, ["..", "x"])


def manifest(run="0123456789ab", index=0, **extra):
    return {"run": run, "index": index, "folder": ["sub"], "name": "Pic", "digits": 5, "counter": False, "overwrite": False, "caption": "a cat", "workflow": {"nodes": []}, **extra}


def temp_preview(folder, index=0, data=b"\x89PNG data", **extra):
    name = f"MooBoxSave_{extra.get('run', '0123456789ab')}_{index:05d}.png"
    with open(os.path.join(folder, name), "wb") as file:
        file.write(data)
    with open(os.path.join(folder, name + meta.MANIFEST), "w") as file:
        json.dump(manifest(index=index, **extra), file)
    return {"filename": name, "subfolder": "", "type": "temp"}


class ExportTests(unittest.TestCase):
    def setUp(self):
        self.temp, self.output = tempfile.mkdtemp(), tempfile.mkdtemp()

    def tearDown(self):
        import shutil
        shutil.rmtree(self.temp)
        shutil.rmtree(self.output)

    def test_copies_bytes_names_like_a_save_and_writes_sidecars(self):
        images = [temp_preview(self.temp, 0, b"first"), temp_preview(self.temp, 1, b"second")]
        saved = meta.export_previews(self.temp, self.output, images)
        self.assertEqual(saved, [{"filename": "Pic_00001_.png", "subfolder": "sub", "type": "output"}, {"filename": "Pic_00002_.png", "subfolder": "sub", "type": "output"}])
        folder = os.path.join(self.output, "sub")
        with open(os.path.join(folder, "Pic_00002_.png"), "rb") as file:
            self.assertEqual(file.read(), b"second")
        with open(os.path.join(folder, "Pic_00001_.txt"), encoding="utf-8") as file:
            self.assertEqual(file.read(), "a cat")
        self.assertTrue(os.path.isfile(os.path.join(folder, "Pic_00001_.json")))
        # A second export of the same image never replaces the first.
        self.assertEqual(meta.export_previews(self.temp, self.output, images[:1])[0]["filename"], "Pic.png")
        self.assertEqual(meta.export_previews(self.temp, self.output, images[:1])[0]["filename"], "Pic_0001.png")

    def test_overwrite_mode_replaces_the_fixed_name(self):
        image = temp_preview(self.temp, 0, b"new", overwrite=True, caption=None, workflow=None)
        os.makedirs(os.path.join(self.output, "sub"))
        with open(os.path.join(self.output, "sub", "Pic.png"), "wb") as file:
            file.write(b"old")
        self.assertEqual(meta.export_previews(self.temp, self.output, [image])[0]["filename"], "Pic.png")
        with open(os.path.join(self.output, "sub", "Pic.png"), "rb") as file:
            self.assertEqual(file.read(), b"new")
        self.assertEqual(sorted(os.listdir(os.path.join(self.output, "sub"))), ["Pic.png"])

    def test_rejects_anything_but_this_nodes_temp_previews(self):
        good = temp_preview(self.temp)
        bad = [[], None, "x", [{"filename": "../x.png", "subfolder": "", "type": "temp"}], [{**good, "type": "output"}], [{**good, "subfolder": "sub"}],
               [{**good, "filename": "ComfyUI_temp_abcde_00001_.png"}], [{**good, "filename": good["filename"] + meta.MANIFEST}],
               [{**good, "filename": "C:\\" + good["filename"]}], [good, temp_preview(self.temp, 1, run="ba9876543210")]]
        for images in bad:
            with self.assertRaises(ValueError, msg=images):
                meta.export_previews(self.temp, self.output, images)
        self.assertEqual(os.listdir(self.output), [])

    def test_missing_preview_reports_that_it_is_gone(self):
        image = temp_preview(self.temp)
        os.remove(os.path.join(self.temp, image["filename"]))
        with self.assertRaisesRegex(FileNotFoundError, "Run the workflow again"):
            meta.export_previews(self.temp, self.output, [image])


class SaveNodeTests(unittest.TestCase):
    # Loads save_image.py against the real ComfyUI API and Pillow, so files are really written and read back.
    @classmethod
    def setUpClass(cls):
        add_comfy_to_path()
        for name in ("torch", "folder_paths"):
            if importlib.util.find_spec(name) is None:
                raise unittest.SkipTest(f"{name} is not installed (run inside ComfyUI)")
        stub = types.ModuleType("moobox_save_pack.nodes")
        stub.tag_categories, stub.file_words, stub.file_family, stub.resolve_lora = lambda: {}, lambda path: [], lambda name: "Unknown", lambda name: name
        sys.modules["moobox_save_pack.nodes"] = stub
        cls.save = importlib.import_module("moobox_save_pack.save_image")
        cls.paths = importlib.import_module("folder_paths")
        global torch, Image
        import torch
        from PIL import Image

    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.output, self.temp, self.models = (os.path.join(self.folder, name) for name in ("output", "temp", "models"))
        os.makedirs(self.models)
        for name in ("base.safetensors", "style.safetensors", "detail/eyes.safetensors"):
            os.makedirs(os.path.dirname(os.path.join(self.models, name)), exist_ok=True)
            with open(os.path.join(self.models, name), "wb") as file:
                file.write(name.encode())
        with open(os.path.join(self.models, "style.metadata.json"), "w") as file:
            json.dump({"sha256": "AB" * 32, "base_model": "Illustrious", "civitai": {"id": 12, "modelId": 6, "name": "V1", "model": {"name": "Style"}}}, file)
        full = lambda folder, name: path if os.path.isfile(path := os.path.join(self.models, name.replace("\\", "/"))) else None
        listed = lambda folder: ["base.safetensors", "style.safetensors", "detail/eyes.safetensors"]
        patches = [patch.object(self.paths, "get_output_directory", lambda: self.output), patch.object(self.paths, "get_temp_directory", lambda: self.temp),
                   patch.object(self.paths, "get_full_path", full), patch.object(self.paths, "get_filename_list", listed),
                   patch.object(self.save, "HASH_CACHE", os.path.join(self.folder, "hashes.json")), patch.object(self.save, "_hashes", None)]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        prompt = graph()
        prompt["1"]["inputs"]["ckpt_name"] = "base.safetensors"
        self.save.MooBoxSaveImage.hidden = types.SimpleNamespace(prompt=prompt, extra_pnginfo={"workflow": {"nodes": [1, 2]}}, unique_id="9")
        self.save.MooBoxSaveImageSimple.hidden = self.save.MooBoxSaveImage.hidden

    def tearDown(self):
        import shutil
        shutil.rmtree(self.folder)

    def run_node(self, count=1, **options):
        settings = dict(filename_prefix="run/%model%_%seed%", file_format="png", save=True, embed_workflow=True, recipe_metadata=True, add_loras_to_prompt=False,
                        save_with_metadata=True, counter=True, overwrite=False, quality=90, lossless_webp=False, webp_method=4, jpeg_subsampling="4:2:0",
                        compress_level=4, optimize_png=False, easy_remix=False, save_workflow_as_json=False, caption_txt=False, additional_data="")
        settings.update(options)
        return self.save.MooBoxSaveImage.execute(torch.rand(count, 16, 24, 3), **settings)

    def exif_text(self, image):
        exif = image.getexif()
        comment = exif.get_ifd(0x8769).get(0x9286, b"")
        return exif.get(0x010F, ""), exif.get(0x0110, ""), comment[8:].decode("utf-16be") if comment.startswith(b"UNICODE\0") else ""

    def test_a_model_name_of_another_system_describes_the_file_the_loader_uses(self):
        files = ["a/dup.safetensors", "b/dup.safetensors", "Here/one.ckpt", "Here/one.safetensors"]
        with patch.object(self.paths, "get_filename_list", lambda folder: files), patch.object(self.paths, "get_full_path", lambda folder, name: name if name in files else None):
            for name, file in (("b\\dup.safetensors", "b/dup.safetensors"), ("Win\\one.safetensors", "Here/one.safetensors"), ("one", "Here/one.ckpt"), ("gone", None)):
                self.assertEqual(self.save.find_model("checkpoints", name), file, name)

    def test_words_and_families_come_from_the_lora_files(self):
        prompt = self.save.MooBoxSaveImage.hidden.prompt
        stack = {"loras": [{"name": "Win\\eyes.safetensors", "strength": 0.4}, {"name": "base.safetensors"}, {"name": "gone.safetensors"}]}
        prompt["20"] = {"class_type": "MooBoxLoraStackLoader", "inputs": {"stack": json.dumps(stack)}}
        prompt["2"] = {"class_type": "MooBoxLoraLoader", "inputs": {"model": ["1", 0], "clip": ["1", 1], "family": "Anima", "lora_stack": ["20", 2], "loras": '[{"name": "style"}]'}}
        prompt["5"] = {"class_type": "MooBoxPromptEncode", "inputs": {"clip": ["4", 0], "text": ["2", 2], "trigger_words": ["2", 2], "negative_mode": "zero out"}}
        read = []

        def words(path):
            read.append(os.path.relpath(path, self.models).replace(os.sep, "/"))
            if read[-1].startswith("style"):
                raise AttributeError("a damaged metadata file")
            return ["blue", "red"]

        families = {"detail/eyes.safetensors": "Anima", "base.safetensors": "SDXL"}
        with patch.object(self.save, "file_words", words), patch.object(self.save, "file_family", families.__getitem__), \
                patch.object(self.save, "resolve_lora", lambda name: os.path.join(self.models, self.save.resolve_lora_name(name, self.paths.get_filename_list("loras")))):
            parameters = self.run_node(add_loras_to_prompt=True).result[1]
        self.assertTrue(parameters.startswith("blue,, red, blue,, red\n<lora:eyes:0.4> <lora:gone:1> <lora:style:1> <lora:eyes:0.5>\n"), parameters)
        self.assertEqual(read.count("detail/eyes.safetensors"), 1)

    def test_png_carries_parameters_recipe_prompt_and_workflow(self):
        output = self.run_node()
        self.assertEqual(output.ui, {"images": [{"filename": "base_42_00001_.png", "subfolder": "run", "type": "output"}]})
        with Image.open(os.path.join(self.output, "run", "base_42_00001_.png")) as image:
            image.load()
            info = dict(image.info)
        self.assertEqual(json.loads(info["workflow"]), {"nodes": [1, 2]})
        self.assertEqual(json.loads(info["prompt"])["7"]["inputs"]["seed"], 42)
        self.assertTrue(info["parameters"].startswith(output.result[1] + " \n Recipe metadata: {"))
        self.assertIn("Size: 24x16", output.result[1])
        self.assertIn('"LORA:style":"ABABABABAB"', output.result[1])
        self.assertIn('Civitai resources: [{"type":"lora","modelVersionId":12,"weight":0.8,"versionName":"V1"}]', output.result[1])
        recipe = json.loads(info["parameters"].split("Recipe metadata: ")[1])
        import hashlib
        self.assertEqual(recipe["checkpoint"]["hash"], hashlib.sha256(b"base.safetensors").hexdigest())
        self.assertEqual([lora["file_name"] for lora in recipe["loras"]], ["style", "eyes"])
        self.assertEqual(recipe["loras"][0]["modelVersionId"], 12)
        with open(os.path.join(self.folder, "hashes.json")) as file:
            self.assertEqual(len(json.load(file)), 2)

    def test_webp_and_jpeg_store_metadata_in_exif(self):
        for file_format in ("webp", "jpeg"):
            output = self.run_node(file_format=file_format)
            with Image.open(os.path.join(self.output, "run", output.ui["images"][0]["filename"])) as image:
                make, model, comment = self.exif_text(image)
            self.assertTrue(make.startswith("workflow:"), file_format)
            self.assertEqual(json.loads(model[len("prompt:"):])["9"]["class_type"], "MooBoxSaveImage")
            self.assertIn("Recipe metadata: {", comment)

    def test_jpeg_drops_prompt_then_workflow_when_too_large(self):
        self.save.MooBoxSaveImage.hidden.extra_pnginfo = {"workflow": {"big": "x" * 40000}}
        self.save.MooBoxSaveImage.hidden.prompt["99"] = {"class_type": "Note", "inputs": {"text": "y" * 40000}}
        with self.assertLogs(level="WARNING") as logs:
            output = self.run_node(file_format="jpeg")
        self.assertIn("left out the prompt", logs.output[0])
        with Image.open(os.path.join(self.output, "run", output.ui["images"][0]["filename"])) as image:
            make, model, comment = self.exif_text(image)
        self.assertEqual(model, "")
        self.assertTrue(make.startswith("workflow:"))
        self.assertIn("Steps: 28", comment)

    def test_toggles_sidecars_and_batches(self):
        output = self.run_node(count=2, filename_prefix="Fixed", counter=False, embed_workflow=False, recipe_metadata=False, caption_txt=True,
                               save_workflow_as_json=True, add_loras_to_prompt=True, easy_remix=True)
        self.assertEqual([image["filename"] for image in output.ui["images"]], ["Fixed_00001_.png", "Fixed_00002_.png"])
        self.assertEqual(sorted(os.listdir(self.output)), ["Fixed_00001_.json", "Fixed_00001_.png", "Fixed_00001_.txt", "Fixed_00002_.json", "Fixed_00002_.png", "Fixed_00002_.txt"])
        with Image.open(os.path.join(self.output, "Fixed_00001_.png")) as image:
            image.load()
            self.assertEqual(sorted(image.info), ["parameters"])
            self.assertNotIn("Recipe metadata", image.info["parameters"])
            self.assertIn("<lora:style:0.8> <lora:eyes:0.5>", image.info["parameters"])

    def test_without_metadata_and_with_overrides(self):
        output = self.run_node(save_with_metadata=False, embed_workflow=False, positive="override", negative="bad", loras="<lora:style:0.3>", checkpoint="style.safetensors")
        self.assertTrue(output.result[1].startswith("override\nNegative prompt: bad\n"))
        self.assertIn('weight":0.3', output.result[1])
        self.assertIn("Model: style,", output.result[1])
        # Seed, steps, CFG, sampler and scheduler always come from the graph.
        self.assertIn("Steps: 28, Sampler: Euler a Karras, CFG scale: 5.5, Seed: 42,", output.result[1])
        with Image.open(os.path.join(self.output, "run", "style_42_00001_.png")) as image:
            image.load()
            self.assertEqual(image.info.get("parameters"), None)

    def test_schema_keeps_only_the_four_overrides(self):
        optional = [item.id for item in self.save.MooBoxSaveImage.define_schema().inputs if item.optional]
        self.assertEqual(optional, ["positive", "negative", "loras", "checkpoint"])

    def test_links_to_removed_inputs_of_saved_workflows_are_ignored(self):
        # ComfyUI passes a link that a saved workflow keeps to a removed input as a keyword argument.
        output = self.run_node(seed=7, steps=1, cfg=1.0, sampler_name="ddim", scheduler="normal")
        self.assertIn("Steps: 28, Sampler: Euler a Karras, CFG scale: 5.5, Seed: 42,", output.result[1])
        recipe = json.loads(self.read_parameters(output).split("Recipe metadata: ")[1])
        self.assertEqual({key: recipe["gen_params"][key] for key in ("seed", "steps", "cfg_scale", "sampler")}, {"seed": 42, "steps": 28, "cfg_scale": 5.5, "sampler": "Euler a Karras"})

    def read_parameters(self, output):
        image = output.ui["images"][0]
        with Image.open(os.path.join(self.output, image["subfolder"], image["filename"])) as file:
            file.load()
            return file.info["parameters"]

    def test_broken_graph_still_saves_the_image(self):
        self.save.MooBoxSaveImage.hidden.prompt["2"]["inputs"]["strength_model"] = {"weird": True}
        with patch.object(self.save, "extract_generation", side_effect=RuntimeError("boom")), self.assertLogs(level="WARNING"):
            output = self.run_node(filename_prefix="safe")
        self.assertEqual(output.result[1], "")
        self.assertTrue(os.path.isfile(os.path.join(self.output, "safe_00001_.png")))

    def test_the_character_goes_into_the_file_name_of_both_nodes(self):
        prompt = self.save.MooBoxSaveImage.hidden.prompt
        for node in (self.run_node, lambda **options: self.run_simple({**options, "file_format": "png", "file_format.compress_level": 4})):
            for name, folder in (("Mira: Vale/2", "Mira Vale2"), ("", "")):
                prompt["5"]["inputs"]["character"] = ["20", 0]
                prompt["20"] = {"class_type": "MooBoxCharacter", "inputs": {"character_data": json.dumps({"name": name})}}
                image = node(filename_prefix="%character%/x%character:4%").ui["images"][0]
                self.assertEqual((image["subfolder"], image["filename"]), (folder, f"x{folder[:4]}_00001_.png"))
                os.remove(os.path.join(self.output, image["subfolder"], image["filename"]))
        for node in (self.save.MooBoxSaveImage, self.save.MooBoxSaveImageSimple):
            tooltip = next(item.tooltip for item in node.define_schema().inputs if item.id == "filename_prefix")
            self.assertIn("%character%, %character:N%", tooltip)

    def test_traversal_in_the_prefix_is_rejected(self):
        with self.assertRaises(ValueError):
            self.run_node(filename_prefix="../escape")

    def test_save_off_previews_in_temp_with_full_metadata_and_exports_later(self):
        output = self.run_node(count=2, save=False, caption_txt=True, file_format="webp")
        images = output.ui["images"]
        self.assertEqual([image["type"] for image in images], ["temp", "temp"])
        self.assertFalse(os.path.exists(self.output))
        with Image.open(os.path.join(self.temp, images[0]["filename"])) as image:
            self.assertIn("Recipe metadata: {", self.exif_text(image)[2])
        saved = meta.export_previews(self.temp, self.output, images)
        self.assertEqual([file["filename"] for file in saved], ["base_42_00001_.webp", "base_42_00002_.webp"])
        for image, file in zip(images, saved):
            with open(os.path.join(self.temp, image["filename"]), "rb") as source, open(os.path.join(self.output, "run", file["filename"]), "rb") as target:
                self.assertEqual(source.read(), target.read())
        self.assertTrue(os.path.isfile(os.path.join(self.output, "run", "base_42_00001_.txt")))

    def test_advanced_schema_only_changes_its_display_name(self):
        schema = self.save.MooBoxSaveImage.define_schema()
        self.assertEqual((schema.node_id, schema.display_name, schema.category), ("MooBoxSaveImage", "Save Image Advanced (MooBox)", "MooBox/Utility"))
        self.assertEqual([item.id for item in schema.inputs], [
            "images", "filename_prefix", "file_format", "save", "embed_workflow", "recipe_metadata", "add_loras_to_prompt", "save_with_metadata", "counter",
            "overwrite", "quality", "lossless_webp", "webp_method", "jpeg_subsampling", "compress_level", "optimize_png", "easy_remix", "save_workflow_as_json",
            "caption_txt", "additional_data", "positive", "negative", "loras", "checkpoint"])
        self.assertEqual([item.id for item in schema.outputs], ["images", "parameters"])
        self.assertTrue(all(item.advanced for item in schema.inputs if item.id in ("quality", "webp_method", "jpeg_subsampling", "compress_level")))

    def test_simple_schema_has_only_images_prefix_and_format_and_no_outputs(self):
        schema = self.save.MooBoxSaveImageSimple.define_schema()
        self.assertEqual((schema.node_id, schema.display_name, schema.category, schema.is_output_node), ("MooBoxSaveImageSimple", "Save Image (MooBox)", "MooBox/Utility", True))
        self.assertEqual([(item.id, item.optional) for item in schema.inputs], [("images", False), ("filename_prefix", False), ("file_format", False)])
        self.assertEqual(schema.outputs, [])
        node_info = self.save.MooBoxSaveImageSimple.GET_NODE_INFO_V1()
        self.assertEqual((node_info["output"], node_info["output_node"]), ([], True))
        self.assertEqual(set(node_info["input"]["required"]), {"images", "filename_prefix", "file_format"})
        self.assertNotIn("optional", node_info["input"])

    def test_simple_format_shows_only_its_own_options_with_the_advanced_defaults(self):
        file_format = self.save.MooBoxSaveImageSimple.define_schema().inputs[2]
        options = {option.key: option.inputs for option in file_format.options}
        self.assertEqual({key: [item.id for item in inputs] for key, inputs in options.items()},
                         {"png": ["compress_level"], "jpeg": ["quality", "jpeg_subsampling"], "webp": ["lossless_webp", "webp_method"]})
        lossless = {option.key: [item.id for item in option.inputs] for option in options["webp"][0].options}
        # Quality is hidden while lossless WebP is on; png is the first and default format, like the advanced node.
        self.assertEqual(lossless, {"off": ["quality"], "on": []})
        self.assertEqual(list(options), list(self.save.EXTENSIONS))
        advanced = {item.id: item.as_dict() for item in self.save.MooBoxSaveImage.define_schema().inputs}
        simple = [*options["png"], *options["jpeg"], options["webp"][1], *options["webp"][0].options[0].inputs]
        for item in simple:
            self.assertEqual({**item.as_dict(), "advanced": True}, advanced[item.id], item.id)

    def run_simple(self, flat, count=1):
        # The executor's own path from the flat prompt inputs (file_format.lossless_webp.quality ...) to execute().
        io = importlib.import_module("comfy_api.latest._io")
        flat = {"filename_prefix": "run/%model%_%seed%", **flat}
        _, _, v3_data = io.get_finalized_class_inputs(self.save.MooBoxSaveImageSimple.INPUT_TYPES(), flat)
        return self.save.MooBoxSaveImageSimple.execute(torch.rand(count, 16, 24, 3), **io.build_nested_inputs(flat, v3_data))

    def test_simple_node_saves_with_its_fixed_settings(self):
        self.assertEqual(self.save.SIMPLE_SETTINGS, {
            "save": True, "embed_workflow": False, "recipe_metadata": True, "add_loras_to_prompt": True, "save_with_metadata": True, "counter": True,
            "overwrite": False, "easy_remix": False, "save_workflow_as_json": False, "caption_txt": False, "additional_data": "", "overrides": {}})
        output = self.run_simple({"file_format": "png", "file_format.compress_level": 9}, count=2)
        self.assertIsNone(output.result)
        self.assertEqual(output.ui, {"images": [{"filename": f"base_42_0000{index}_.png", "subfolder": "run", "type": "output"} for index in (1, 2)]})
        # No sidecars, and the counter never overwrites.
        self.assertEqual(self.run_simple({"file_format": "png", "file_format.compress_level": 9}).ui["images"][0]["filename"], "base_42_00003_.png")
        self.assertEqual(sorted(os.listdir(os.path.join(self.output, "run"))), ["base_42_00001_.png", "base_42_00002_.png", "base_42_00003_.png"])
        with Image.open(os.path.join(self.output, "run", "base_42_00001_.png")) as image:
            image.load()
            self.assertEqual(sorted(image.info), ["parameters"])
            parameters = image.info["parameters"]
        self.assertTrue(parameters.startswith("1girl, smile\n<lora:style:0.8> <lora:eyes:0.5>\nNegative prompt: lowres\nSteps: 28, Sampler: Euler a Karras, CFG scale: 5.5, Seed: 42,"))
        recipe = json.loads(parameters.split("Recipe metadata: ")[1])
        self.assertEqual([lora["file_name"] for lora in recipe["loras"]], ["style", "eyes"])
        self.assertEqual(recipe["loras"][0]["modelVersionId"], 12)

    def test_simple_node_writes_each_format_with_its_options(self):
        cases = [({"file_format": "jpeg", "file_format.quality": 80, "file_format.jpeg_subsampling": "4:4:4"}, {"quality": 80, "jpeg_subsampling": "4:4:4"}),
                 ({"file_format": "webp", "file_format.lossless_webp": "off", "file_format.lossless_webp.quality": 70, "file_format.webp_method": 6},
                  {"quality": 70, "lossless_webp": False, "webp_method": 6}),
                 ({"file_format": "webp", "file_format.lossless_webp": "on", "file_format.webp_method": 0}, {"quality": 95, "lossless_webp": True, "webp_method": 0}),
                 ({"file_format": "png", "file_format.compress_level": 1}, {"compress_level": 1, "optimize_png": False})]
        for flat, expected in cases:
            with patch.object(self.save, "write_image", wraps=self.save.write_image) as write:
                output = self.run_simple(flat)
            options = write.call_args.args[5]
            self.assertEqual({key: options[key] for key in expected}, expected, flat)
            with Image.open(os.path.join(self.output, "run", output.ui["images"][0]["filename"])) as image:
                image.load()
                if flat["file_format"] == "png":
                    self.assertIn("Recipe metadata: {", image.info["parameters"])
                    continue
                make, model, comment = self.exif_text(image)
            # Without embed_workflow there is no prompt or workflow, only the parameters with the recipe block.
            self.assertEqual((make, model), ("", ""), flat)
            self.assertIn("<lora:style:0.8> <lora:eyes:0.5>", comment)
            self.assertIn("Recipe metadata: {", comment)

    def test_user_comment_is_typed_undefined(self):
        data = self.save.exif_bytes("héllo", {0x010F: "workflow:{}"})
        self.assertTrue(data.startswith(b"Exif\0\0MM\0*"))
        # 7 is UNDEFINED; Pillow would write BYTE, which piexif-based readers turn into a tuple.
        self.assertIn(struct.pack(">HH", 0x9286, 7), data)
        self.assertIsNone(self.save.exif_bytes("", {}))


if __name__ == "__main__":
    unittest.main()
