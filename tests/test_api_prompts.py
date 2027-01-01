"""Prompts in the API format, validated and run by ComfyUI's own executor: what the editor never sends, such as a seed of -1 or a link to a JSON input."""
import asyncio
import json
import logging
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import agent_nodes_support as support
from agent_nodes_support import INK, agent_nodes, comfy_nodes, folder_paths, pack

import torch
from PIL import Image

try:
    import execution
    from comfy_execution import caching
except ModuleNotFoundError as missing:
    raise unittest.SkipTest(f"{missing.name} is not installed (run inside ComfyUI)")

CLASSES = {cls.__name__: cls for cls in asyncio.run(pack.MooBox().get_node_list())}


class Sampler:
    """Stands in for KSampler: notes the seed and gives a small image."""
    seeds = []
    RETURN_TYPES = ("IMAGE",)
    FUNCTION = "run"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"seed": ("INT", {"forceInput": True}), "steps": ("INT", {})}}

    def run(self, seed, steps):
        self.seeds.append(seed)
        return (torch.zeros(1, 8, 8, 3),)


class Text:
    """A node with a text output."""
    RETURN_TYPES = ("STRING",)
    FUNCTION = "run"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"value": ("STRING", {})}}

    def run(self, value):
        return (value,)


class Upper:
    """A node whose output Save Image cannot work out."""
    RETURN_TYPES = ("STRING",)
    FUNCTION = "run"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"text": ("STRING", {"forceInput": True})}}

    def run(self, text):
        return (text.upper(),)


class Model:
    """Gives no model, with which the LoRA loaders check names and read words but load nothing."""
    RETURN_TYPES = ("MODEL",)
    FUNCTION = "run"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {}}

    def run(self):
        return (None,)


class Show:
    """An output node that keeps what it gets."""
    shown = []
    RETURN_TYPES = ()
    OUTPUT_NODE = True
    FUNCTION = "run"

    @classmethod
    def INPUT_TYPES(cls):
        return {"required": {"text": ("STRING", {"forceInput": True})}}

    def run(self, text):
        self.shown.append(text)
        return ()


class ApiCase(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        support.add_models(self, Path(folder.name))
        self.output = Path(folder.name) / "output"
        self.output.mkdir()
        Sampler.seeds, Show.shown = [], []
        for change in (mock.patch.dict(comfy_nodes.NODE_CLASS_MAPPINGS, {**CLASSES, "KSampler": Sampler, "TestText": Text, "TestUpper": Upper, "TestModel": Model, "TestShow": Show}),
                       mock.patch.dict(caching.NODE_CLASS_CONTAINS_UNIQUE_ID, clear=True), mock.patch.object(folder_paths, "output_directory", str(self.output))):
            change.start()
            self.addCleanup(change.stop)
        # ComfyUI logs every failed run with its traceback.
        logging.disable(logging.ERROR)
        self.addCleanup(logging.disable, logging.NOTSET)
        server = types.SimpleNamespace(client_id=None, last_node_id=None, send_sync=lambda *_: None)
        self.executor = execution.PromptExecutor(server, cache_type=execution.CacheType.CLASSIC, cache_args={"lru": 0, "ram": 0, "ram_inactive": 0})

    def validate(self, prompt):
        """The errors ComfyUI gives per node before a run."""
        valid, error, outputs, node_errors = asyncio.run(execution.validate_prompt("test", prompt, None))
        return {node_id: [item["details"] for item in found["errors"]] for node_id, found in node_errors.items()}, outputs

    def queue(self, prompt):
        """Send a prompt as a client does: as JSON. Returns the error of the run, if any."""
        prompt = json.loads(json.dumps(prompt))
        errors, outputs = self.validate(prompt)
        self.assertEqual(errors, {})
        failed = []
        with mock.patch.object(self.executor, "handle_execution_error", lambda run, prompt, current, executed, error, ex: failed.append(str(ex))):
            self.executor.execute(prompt, "test", {}, outputs)
        return failed[0] if failed else None


class SeedTests(ApiCase):
    def prompt(self, seeds="[-1, 7]"):
        return {
            "s": {"class_type": "MooBoxSeeds", "inputs": {"seeds": seeds}},
            "k": {"class_type": "KSampler", "inputs": {"seed": ["s", 0], "steps": 4}},
            "simple": {"class_type": "MooBoxSaveImageSimple", "inputs": {"images": ["k", 0], "filename_prefix": "simple_%seed%_", "file_format": "png", "file_format.compress_level": 4}},
            "core": {"class_type": "SaveImage", "inputs": {"images": ["k", 0], "filename_prefix": "core"}},
            "full": {"class_type": "MooBoxSaveImage", "inputs": {
                "images": ["k", 0], "filename_prefix": "full_%seed%_", "file_format": "png", "save": True, "embed_workflow": True, "recipe_metadata": True, "add_loras_to_prompt": False,
                "save_with_metadata": True, "counter": True, "overwrite": False, "quality": 95, "lossless_webp": False, "webp_method": 4, "jpeg_subsampling": "4:4:4", "compress_level": 4,
                "optimize_png": False, "easy_remix": False, "save_workflow_as_json": False, "caption_txt": False, "additional_data": ""}},
        }

    def saved(self):
        found = {}
        for path in sorted(self.output.iterdir(), key=lambda path: path.stat().st_mtime_ns):
            with Image.open(path) as image:
                found[path.name] = dict(image.info)
        return found

    def assertRecorded(self, seed, files):
        names = {name.split("_")[0]: name for name in files}
        self.assertEqual(set(names), {"simple", "core", "full"})
        for kind in ("simple", "full"):
            self.assertIn(f"_{seed}_", names[kind])
            self.assertIn(f"Seed: {seed}", files[names[kind]]["parameters"])
            self.assertIn(f'"seed":{seed}', files[names[kind]]["parameters"].replace(" ", ""))
        for kind in ("core", "full"):
            self.assertEqual(json.loads(json.loads(files[names[kind]]["prompt"])["s"]["inputs"]["seeds"]), [seed, 7])

    def test_the_seed_drawn_for_minus_one_is_recorded(self):
        self.assertIsNone(self.queue(self.prompt()))
        [seed] = Sampler.seeds
        self.assertGreaterEqual(seed, 0)
        self.assertRecorded(seed, self.saved())

    def test_every_queued_run_draws_and_records_its_own_seed(self):
        before = {}
        for run in range(3):
            self.assertIsNone(self.queue(self.prompt()))
            after = self.saved()
            self.assertRecorded(Sampler.seeds[run], {name: info for name, info in after.items() if name not in before})
            before = after
        self.assertEqual(len(set(Sampler.seeds)), 3)

    def test_the_recorded_prompt_repeats_the_picture(self):
        self.queue(self.prompt())
        recorded = json.loads(next(info["prompt"] for name, info in self.saved().items() if name.startswith("core")))
        self.assertIsNone(self.queue(recorded))
        self.assertEqual(Sampler.seeds[0], Sampler.seeds[1])

    def test_a_seed_of_your_own_is_kept_and_cached(self):
        for _ in range(2):
            self.assertIsNone(self.queue(self.prompt("[5, 7]")))
        self.assertEqual(Sampler.seeds, [5])
        self.assertRecorded(5, self.saved())

    def test_a_linked_list_of_seeds(self):
        prompt = {**self.prompt(["t", 0]), "t": {"class_type": "TestText", "inputs": {"value": "[-1, 7]"}}}
        self.assertIsNone(self.queue(prompt))
        self.assertRecorded(Sampler.seeds[0], self.saved())

    def test_a_list_of_seeds_that_cannot_be_read_from_the_graph_leaves_out_only_the_seed(self):
        prompt = {**self.prompt(["u", 0]), "t": {"class_type": "TestText", "inputs": {"value": "[9, 7]"}}, "u": {"class_type": "TestUpper", "inputs": {"text": ["t", 0]}}}
        self.assertIsNone(self.queue(prompt))
        self.assertEqual(Sampler.seeds, [9])
        for name, info in self.saved().items():
            if not name.startswith("core"):
                self.assertIn("Steps: 4", info["parameters"])
                self.assertNotIn("Seed:", info["parameters"])


class LinkTests(ApiCase):
    """A JSON input that comes through a link: ComfyUI validates without its value."""

    def prompt(self, kind, value, **inputs):
        name = agent_nodes.LORA_INPUT[kind]
        return {"t": {"class_type": "TestText", "inputs": {"value": value}}, "l": {"class_type": kind, "inputs": {name: ["t", 0], **inputs}},
                "show": {"class_type": "TestShow", "inputs": {"text": ["l", agent_nodes.WORDS_OUTPUT[kind]]}}}

    def values(self, name):
        entries = [{"name": name, "words": ["ink"], "selection": {"groups": [{"text": "ink", "active": True}]}}]
        return {agent_nodes.LOADER: json.dumps(entries), agent_nodes.TRIGGERS: json.dumps(entries), agent_nodes.STACK: json.dumps({"id": "", "name": "", "revision": 0, "loras": entries})}

    def queue(self, prompt):
        # The model input of the loaders is required; the LoRA itself is not loaded here.
        prompt["m"] = {"class_type": "TestModel", "inputs": {}}
        if prompt["l"]["class_type"] != agent_nodes.STACK:
            prompt["l"]["inputs"]["model"] = ["m", 0]
        return super().queue(prompt)

    def test_a_linked_list_runs(self):
        for kind, value in self.values(INK).items():
            Show.shown.clear()
            self.assertIsNone(self.queue(self.prompt(kind, value)), kind)
            self.assertEqual(Show.shown, ["ink"], kind)

    def test_what_a_link_brings_is_checked_when_the_node_runs(self):
        for kind, value in self.values("gone").items():
            self.assertIn("'gone'", self.queue(self.prompt(kind, value)), kind)
        for kind in agent_nodes.LORA_NODES:
            for text in ("", "no json", "{}", "3", '[{"strength": 1}]', "[1]"):
                self.assertRegex(self.queue(self.prompt(kind, text)) or "", "needs the JSON text of", (kind, text))

    def test_a_wrong_value_in_the_workflow_is_refused_with_the_same_message(self):
        for kind in agent_nodes.LORA_NODES:
            prompt = {"l": {"class_type": kind, "inputs": {"model": ["m", 0], agent_nodes.LORA_INPUT[kind]: "no json"}}, "m": {"class_type": "TestModel", "inputs": {}},
                      "show": {"class_type": "TestShow", "inputs": {"text": ["l", agent_nodes.WORDS_OUTPUT[kind]]}}}
            self.assertRegex(" ".join(self.validate(prompt)[0]["l"]), "needs the JSON text of", kind)


if __name__ == "__main__":
    unittest.main()
