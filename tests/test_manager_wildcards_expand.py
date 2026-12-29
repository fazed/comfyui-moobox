"""The pure `expand` (expand_cases.json) and the Wildcards node. The node module is loaded with stand-ins for torch
and ComfyUI, so these tests run without either."""
import importlib.util
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from filelibs_support import FileLibraryCase, fixture
from manager.core.expand import expand

FIXTURE = fixture("expand_cases.json", "bridge")


def text_of(parts) -> str:
    return "".join(part if isinstance(part, str) else part["repeat"] * part["times"] for part in parts)


def load_nodes():
    root = Path(__file__).resolve().parents[1]
    package = types.ModuleType("moobox_wildcards_pack")
    package.__path__ = [str(root)]
    comfy = types.ModuleType("comfy")
    for name in ("samplers", "utils", "model_sampling", "model_base", "sd"):
        setattr(comfy, name, types.ModuleType(f"comfy.{name}"))
    control = types.ModuleType("comfy.cldm.control_types")
    control.UNION_CONTROLNET_TYPES = {}
    paths = types.ModuleType("folder_paths")
    paths.get_user_directory = Mock(return_value="/user")
    api = types.ModuleType("comfy_api.latest")
    api.io = types.SimpleNamespace(ComfyNode=object, NodeOutput=lambda *result, ui=None: result)
    loaders = types.ModuleType("moobox_wildcards_pack.loaders")
    loaders.anima_expanded = None
    stand_ins = {"moobox_wildcards_pack": package, "moobox_wildcards_pack.loaders": loaders, "torch": types.ModuleType("torch"), "comfy": comfy, "comfy.samplers": comfy.samplers, "comfy.utils": comfy.utils,
                 "comfy.model_sampling": comfy.model_sampling, "comfy.model_base": comfy.model_base, "comfy.sd": comfy.sd, "comfy.cldm": types.ModuleType("comfy.cldm"), "comfy.cldm.control_types": control,
                 "folder_paths": paths, "nodes": types.ModuleType("nodes"), "comfy_api.latest": api}
    with patch.dict(sys.modules, stand_ins):
        spec = importlib.util.spec_from_file_location("moobox_wildcards_pack.nodes", root / "nodes.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    return module


NODES = load_nodes()


class Expand(unittest.TestCase):
    def table(self) -> dict:
        return {key: [value if isinstance(value, str) else value["repeat"] * value["times"] for value in values] for key, values in FIXTURE["table"].items()}

    def test_cases(self):
        for case in FIXTURE["cases"]:
            with self.subTest(case["name"]):
                picks = [case["picks_repeat"]["pick"]] * case["picks_repeat"]["times"] if "picks_repeat" in case else list(case["picks"])
                weights = list(case.get("weights", []))
                calls = []

                def choose(given):
                    calls.append(list(given))
                    return picks.pop(0)
                text = case["text"] if "text" in case else text_of(case["text_parts"])
                out = expand(text, self.table(), choose)
                self.assertEqual(out, case["out"] if "out" in case else text_of(case["out_parts"]))
                self.assertEqual(picks, [], "every pick is used")
                if weights:
                    self.assertEqual(calls, weights)


class Node(unittest.TestCase):
    def run_node(self, active, text, seed):
        with patch.object(NODES, "active_wildcards", Mock(return_value=None if active == "no manager" else active)):
            return NODES.MooBoxWildcards.execute(text, seed)[0]

    def test_cases(self):
        for case in FIXTURE["node"]["cases"]:
            with self.subTest(case["name"]):
                if "out" in case:
                    self.assertEqual(self.run_node(case["active"], case["text"], case["seed"]), case["out"])
                elif "seeds" in case:
                    first, second = (self.run_node(case["active"], case["text"], seed) for seed in case["seeds"])
                    self.assertEqual(first, second)
                    self.assertTrue(all(word in case["active"]["colors"] for word in first.split(" ")))

    def test_groups_expand_with_the_manager_and_seeds_differ(self):
        outputs = {self.run_node({}, "{a|b|c|d|e|f|g|h}", seed) for seed in range(40)}
        self.assertGreater(len(outputs), 1)
        self.assertEqual(self.run_node("no manager", "{a|b}", 1), "{a|b}")

    def test_without_the_manager_nothing_is_installed(self):
        self.assertIsNone(NODES.active_wildcards())
        self.assertIsNone(NODES.wildcards_revision())


class Fingerprint(FileLibraryCase):
    async def test_the_fingerprint_follows_the_active_revision(self):
        manager = NODES.wildcards_revision.__globals__  # the namespace of the pack's own manager package, as install() fills it
        manager["_installed"] = self.context
        self.addCleanup(manager.__setitem__, "_installed", None)
        before = NODES.MooBoxWildcards.fingerprint_inputs("a __colors__", 3)
        self.assertEqual(NODES.MooBoxWildcards.fingerprint_inputs("a __colors__", 3), before)
        response, _ = await self.post("wildcards/activate", {"file_path": "{C}/colors.txt"})
        self.assertEqual(response.status, 200)
        self.assertNotEqual(NODES.MooBoxWildcards.fingerprint_inputs("a __colors__", 3), before)
        self.assertIn(NODES.MooBoxWildcards.execute("a __colors__", 3)[0], ("a red", "a blue", "a green"))


if __name__ == "__main__":
    unittest.main()
