import importlib
import importlib.util
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from comfy_support import add_comfy_to_path

try:
    import torch
    from PIL import Image
except ModuleNotFoundError as missing:
    raise unittest.SkipTest(f"{missing.name} is not installed")


class Output:
    def __init__(self, *result, ui=None):
        self.result = result
        self.ui = ui


root = Path(__file__).resolve().parents[1]
package = types.ModuleType("moobox_test_pack")
package.__path__ = [str(root)]
native = types.ModuleType("nodes")
native.NODE_CLASS_MAPPINGS = {}
native.LoraLoader = Mock()
paths = types.ModuleType("folder_paths")
paths.get_full_path_or_raise = Mock(return_value="/models/alpha.safetensors")
paths.get_user_directory = Mock(return_value="/user")
paths.get_filename_list = Mock(return_value=["alpha.safetensors", "disabled.safetensors"])
api = types.ModuleType("comfy_api.latest")
api.io = types.SimpleNamespace(ComfyNode=object, NodeOutput=Output)
samplers = types.ModuleType("comfy.samplers")
comfy = types.ModuleType("comfy")
comfy.samplers = samplers
utils = types.ModuleType("comfy.utils")
utils.safetensors_header = Mock(return_value=None)
comfy.utils = utils
sd = types.ModuleType("comfy.sd")
comfy.sd = sd
model_base = types.ModuleType("comfy.model_base")
model_base.Anima = type("Anima", (), {"__init__": lambda self, blocks: setattr(self, "diffusion_model", types.SimpleNamespace(num_blocks=blocks))})
comfy.model_base = model_base
model_sampling = types.ModuleType("comfy.model_sampling")
model_sampling.ModelSamplingFlux = type("ModelSamplingFlux", (), {"__init__": lambda self, config=None: setattr(self, "config", config), "set_parameters": lambda self, shift=1.15: setattr(self, "shift", shift)})
model_sampling.CONST = type("CONST", (), {})
comfy.model_sampling = model_sampling
control_types = types.ModuleType("comfy.cldm.control_types")
control_types.UNION_CONTROLNET_TYPES = {"openpose": 0, "canny/lineart/anime_lineart/mlsd": 3, "tile": 6}
expanded = types.ModuleType("moobox_test_pack.anima_expanded")
expanded.is_expanded_clip = lambda clip: clip == "double clip"
expanded.encode_expanded = Mock(side_effect=lambda clip, text: [[f"expanded:{text}", {"t5xxl_ids": "ids", "model_conds": {"moobox_qwen35": "states"}}]])
expanded.native_conditioning = Mock(side_effect=lambda conditioning: [["native:" + conditioning[0][0], {"t5xxl_ids": "ids"}]])
expanded.release = Mock()
with patch.dict(sys.modules, {"moobox_test_pack": package, "moobox_test_pack.anima_expanded": expanded, "nodes": native, "folder_paths": paths, "comfy_api.latest": api, "comfy": comfy, "comfy.samplers": samplers, "comfy.utils": utils, "comfy.sd": sd, "comfy.model_base": model_base, "comfy.model_sampling": model_sampling, "comfy.cldm": types.ModuleType("comfy.cldm"), "comfy.cldm.control_types": control_types}):
    spec = importlib.util.spec_from_file_location("moobox_test_pack.nodes", root / "nodes.py")
    pack = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pack)

NOT_ANIMA = [{"blocks": None, "loras": []}]


class OtherModel(str):
    """A model that is not Anima, compared by its name."""
    model = None


MODEL, PATCHED = OtherModel("model"), OtherModel("patched_model")


class LoaderTests(unittest.TestCase):
    def setUp(self):
        native.NODE_CLASS_MAPPINGS.clear()
        native.LoraLoader.reset_mock()
        native.LoraLoader.return_value.load_lora = Mock(return_value=(PATCHED, "patched_clip"))
        paths.get_full_path_or_raise.reset_mock()

    def test_native_contract_and_disabled_entries(self):
        entries = [{"name": "alpha.safetensors", "strength": 0.4, "clipStrength": 0.6, "words": ["alpha"]}, {"name": "disabled.safetensors", "active": False}]
        output = pack.MooBoxLoraLoader.execute(MODEL, json.dumps(entries), clip="clip")
        native.LoraLoader.return_value.load_lora.assert_called_once_with("model", "clip", "alpha.safetensors", 0.4, 0.6)
        self.assertEqual(output.result[:3], ("patched_model", "patched_clip", "alpha"))

    def test_empty_list_allows_model_only(self):
        output = pack.MooBoxLoraLoader.execute(MODEL, "[]")
        self.assertEqual(output.result, ("model", None, "", ""))

    def test_runs_the_native_path_without_a_loader_input(self):
        entries = [{"name": "alpha", "strength": 0.8, "clipStrength": 0.5, "words": ["a"]}, {"name": "beta", "words": ["b"]}, {"name": "gone", "active": False}]
        with patch.object(paths, "get_filename_list", return_value=["sub/alpha.safetensors", "beta.safetensors"]):
            self.assertIs(pack.MooBoxLoraLoader.validate_inputs(json.dumps(entries), family="SDXL"), True)
            output = pack.MooBoxLoraLoader.execute(MODEL, json.dumps(entries), clip="clip", family="SDXL")
        self.assertEqual(output.result[2:], ("a,, b", "<lora:alpha:0.8:0.5> <lora:beta:1>"))
        self.assertEqual(output.ui, {"trigger_words": ["a,, b"], "anima": NOT_ANIMA})
        self.assertEqual(len(native.LoraLoader.return_value.load_lora.call_args_list), 2)
        self.assertEqual(native.NODE_CLASS_MAPPINGS, {})

    def test_schema_has_no_loader_input(self):
        captured = {}
        fake = types.SimpleNamespace(
            Schema=lambda **kwargs: captured.update(kwargs) or kwargs,
            Model=types.SimpleNamespace(Input=lambda name, **kw: name, Output=lambda *a, **kw: None),
            Clip=types.SimpleNamespace(Input=lambda name, **kw: name, Output=lambda *a, **kw: None),
            String=types.SimpleNamespace(Input=lambda name, **kw: name, Output=lambda *a, **kw: None),
            Combo=types.SimpleNamespace(Input=lambda name, **kw: name),
            Boolean=types.SimpleNamespace(Input=lambda name, **kw: (name, kw["default"], kw["optional"], kw["advanced"])),
            Custom=lambda io_type: types.SimpleNamespace(Input=lambda name, **kw: (io_type, name, kw["optional"])))
        with patch.object(pack, "io", fake):
            pack.MooBoxLoraLoader.define_schema()
        # New widgets come last, so saved widgets_values keep their meaning.
        self.assertEqual(captured["inputs"], ["model", "loras", "clip", "family", ("LORA_STACK", "lora_stack", True), ("auto_remap", True, True, True)])
        with self.assertRaises(TypeError):
            pack.MooBoxLoraLoader.execute(MODEL, "[]", loader="ComfyUI")

    def test_path_traversal_is_rejected_at_loading_boundary(self):
        for name in ("../outside.safetensors", "folder/../../outside.safetensors", "/outside.safetensors"):
            with self.assertRaises(ValueError):
                pack.MooBoxLoraLoader.execute(MODEL, json.dumps([{"name": name}]))
        paths.get_full_path_or_raise.assert_not_called()

    def test_extensionless_name_loads_file_in_subfolder(self):
        with patch.object(paths, "get_filename_list", return_value=["sub/alpha.safetensors", "other.safetensors"]):
            output = pack.MooBoxLoraLoader.execute(MODEL, json.dumps([{"name": "alpha"}]))
        native.LoraLoader.return_value.load_lora.assert_called_once_with("model", None, "sub/alpha.safetensors", 1.0, 1.0)
        self.assertEqual(output.result[3], "<lora:alpha:1>")

    def test_a_lora_saved_with_the_folder_of_another_system_loads(self):
        loras = json.dumps([{"name": "Win\\anime\\alpha.safetensors", "words": ["a"]}])
        with patch.object(paths, "get_filename_list", return_value=["sub/alpha.safetensors", "other.safetensors"]):
            for node in (pack.MooBoxLoraLoader, pack.MooBoxLoraTriggers):
                native.LoraLoader.return_value.load_lora.reset_mock()
                self.assertIs(node.validate_inputs(loras), True)
                node.execute(MODEL, loras)
                native.LoraLoader.return_value.load_lora.assert_called_once_with("model", None, "sub/alpha.safetensors", 1.0, 1.0)

    def run_words(self, entries, files=None):
        with patch.object(paths, "get_filename_list", return_value=files or ["alpha.safetensors", "beta.safetensors"]),                 patch.object(paths, "get_full_path_or_raise", side_effect=lambda kind, name: str(Path(self.folder) / name)):
            return pack.MooBoxLoraLoader.execute(MODEL, json.dumps(entries))

    def setup_files(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.folder = directory.name
        return Path(directory.name)

    def test_stored_words_win_over_sidecar(self):
        folder = self.setup_files()
        (folder / "alpha.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["side"]}}))
        self.assertEqual(self.run_words([{"name": "alpha", "words": ["stored"]}]).result[2], "stored")

    def test_sidecar_then_header_then_none(self):
        folder = self.setup_files()
        (folder / "alpha.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": [" side ", "two"]}}))
        self.assertEqual(self.run_words([{"name": "alpha", "words": []}]).result[2], "side,, two")
        utils.safetensors_header.return_value = json.dumps({"__metadata__": {"ss_trigger_words": ["head"]}}).encode()
        self.assertEqual(self.run_words([{"name": "beta"}]).result[2], "head")
        utils.safetensors_header.return_value = None
        self.assertEqual(self.run_words([{"name": "beta"}]).result[2], "")
        (folder / "beta.metadata.json").write_text("not json")
        self.assertEqual(self.run_words([{"name": "beta"}]).result[2], "")

    def test_words_are_deduplicated_in_order_and_inactive_skipped(self):
        self.setup_files()
        entries = [{"name": "alpha", "words": ["a", "b"]}, {"name": "beta", "words": [" b ", "c"]}, {"name": "alpha", "active": False, "words": ["z"]}]
        self.assertEqual(self.run_words(entries).result[2], "a,, b,, c")

    def test_loaded_text_shows_clip_strength_only_when_different(self):
        self.setup_files()
        entries = [{"name": "alpha", "strength": 0.8, "clipStrength": 0.8}, {"name": "beta", "strength": 1, "clipStrength": 0.5}, {"name": "alpha", "active": False}]
        self.assertEqual(self.run_words(entries).result[3], "<lora:alpha:0.8> <lora:beta:1:0.5>")

    def test_validation_rejects_missing_active_and_ignores_inactive(self):
        entries = [{"name": "alpha"}, {"name": "missing"}, {"name": "gone", "active": False}]
        message = pack.MooBoxLoraLoader.validate_inputs(json.dumps(entries))
        self.assertIn("'missing'", message)
        self.assertNotIn("gone", message)
        self.assertNotIn("'alpha'", message)
        self.assertIs(pack.MooBoxLoraLoader.validate_inputs(json.dumps(entries[:1] + entries[2:])), True)
        self.assertIs(pack.MooBoxLoraLoader.validate_inputs("[]"), True)
        self.assertIn("'missing'", pack.MooBoxLoraLoader.validate_inputs(json.dumps(entries), family="Any"))

    def test_incoming_lora_stack_is_applied_before_the_list(self):
        self.setup_files()
        (Path(self.folder) / "beta.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["b"]}}))
        entries = [{"name": "alpha", "strength": 0.8, "words": ["a"]}]
        with patch.object(paths, "get_filename_list", return_value=["alpha.safetensors", "sub/beta.safetensors"]),                 patch.object(paths, "get_full_path_or_raise", side_effect=lambda kind, name: str(Path(self.folder) / name.split("/")[-1])):
            output = pack.MooBoxLoraLoader.execute(MODEL, json.dumps(entries), clip="clip", lora_stack=[("sub/beta.safetensors", 0.5, 0.25, None)])
        self.assertEqual(native.LoraLoader.return_value.load_lora.call_args_list, [(("model", "clip", "sub/beta.safetensors", 0.5, 0.25),), (("patched_model", "patched_clip", "alpha.safetensors", 0.8, 0.8),)])
        self.assertEqual(output.result[2:], ("b,, a", "<lora:beta:0.5:0.25> <lora:alpha:0.8>"))

    def test_empty_or_missing_lora_stack_keeps_the_old_result(self):
        self.setup_files()
        entries = json.dumps([{"name": "alpha", "words": ["a"]}])
        expected = self.run_words(json.loads(entries)).result
        for value in (None, []):
            with patch.object(paths, "get_full_path_or_raise", side_effect=lambda kind, name: str(Path(self.folder) / name)):
                self.assertEqual(pack.MooBoxLoraLoader.execute(MODEL, entries, lora_stack=value).result, expected)

    def test_a_missing_file_in_the_incoming_stack_fails_with_its_name(self):
        # Linked inputs are not known during validation, so the run reports it.
        with self.assertRaisesRegex(ValueError, "'gone.safetensors' not found"):
            pack.MooBoxLoraLoader.execute(MODEL, "[]", lora_stack=[("gone.safetensors", 1.0, 1.0, None)])
        native.LoraLoader.return_value.load_lora.assert_not_called()

    def test_empty_connected_source_does_not_reuse_stale_manual_source(self):
        result = pack.MooBoxTriggerWords.execute('{"source":"old","groups":[]}', trigger_words="")
        self.assertEqual(result.result, ("",))


class LoraTriggersTests(unittest.TestCase):
    def setUp(self):
        native.LoraLoader.reset_mock()
        native.LoraLoader.return_value.load_lora = Mock(return_value=(PATCHED, "patched_clip"))
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    def run_triggers(self, entries, **settings):
        with patch.object(paths, "get_filename_list", return_value=["alpha.safetensors", "beta.safetensors"]), patch.object(paths, "get_full_path_or_raise", side_effect=lambda kind, name: str(self.folder / name)):
            return pack.MooBoxLoraTriggers.execute(MODEL, json.dumps(entries), **settings)

    def test_loads_like_the_loader_and_outputs_the_words_of_each_lora(self):
        entries = [{"name": "alpha", "strength": 0.8, "clipStrength": 0.5, "words": ["a, b", "c"]}, {"name": "beta", "words": ["c"]}]
        output = self.run_triggers(entries, clip="clip", family="SDXL", default_active=True)
        self.assertEqual(native.LoraLoader.return_value.load_lora.call_args_list, [(("model", "clip", "alpha.safetensors", 0.8, 0.5),), (("patched_model", "patched_clip", "beta.safetensors", 1.0, 1.0),)])
        self.assertEqual(output.result, ("patched_model", "patched_clip", "a, b, c, c", "<lora:alpha:0.8:0.5> <lora:beta:1>"))
        self.assertEqual(output.ui, {"file_words": [], "anima": NOT_ANIMA})

    def test_inactive_loras_groups_and_words_are_left_out(self):
        selection = {"groups": [
            {"text": "a, b", "active": True, "strength": 1, "items": [{"text": "a", "active": False}, {"text": "b", "active": True}]},
            {"text": "c", "active": False, "strength": 1, "items": [{"text": "c", "active": True}]},
        ]}
        entries = [{"name": "alpha", "words": ["a, b", "c", "d"], "selection": selection}, {"name": "beta", "active": False, "words": ["z"]}]
        output = self.run_triggers(entries, default_active=True)
        self.assertEqual(output.result[2:], ("b, d", "<lora:alpha:1>"))
        native.LoraLoader.return_value.load_lora.assert_called_once()

    def test_word_and_group_weights(self):
        selection = {"groups": [{"text": "a, b", "active": True, "strength": 1.2, "items": [{"text": "a", "active": True, "strength": 0.7}, {"text": "b", "active": True}]}]}
        self.assertEqual(self.run_triggers([{"name": "alpha", "words": ["a, b"], "selection": selection}]).result[2], "((a:0.7), b:1.2)")

    def test_output_matches_the_preview_the_editor_shows(self):
        # The same case as "the trigger output matches what the node outputs" in tests/state.test.mjs.
        selection = {"groups": [
            {"text": "a, b", "active": True, "strength": 1.2, "items": [{"text": "a", "active": True, "strength": 0.7}, {"text": "b", "active": True}]},
            {"text": "c", "active": False, "strength": 1, "items": [{"text": "c", "active": True}]},
            {"text": "e", "active": True, "strength": 1, "items": [{"text": "e", "active": False}]},
        ]}
        entries = [{"name": "alpha", "words": ["a, b", "c", "d", "e"], "selection": selection}, {"name": "gone", "active": False, "words": ["z"]}, {"name": "beta", "words": ["c"]}]
        self.assertEqual(self.run_triggers(entries, default_active=True).result[2], "((a:0.7), b:1.2), d, c")
        self.assertEqual(self.run_triggers(entries, default_active=False).result[2], "((a:0.7), b:1.2)")
        weighted = {"groups": [{"text": "a", "active": True, "strength": 1, "items": [{"text": "a", "active": True, "strength": 0.123456789}]}]}
        self.assertEqual(self.run_triggers([{"name": "alpha", "words": ["a"], "selection": weighted}]).result[2], "(a:0.123457)")

    def test_default_active_decides_groups_without_a_saved_choice(self):
        selection = {"groups": [{"text": "a", "active": True, "strength": 1, "items": [{"text": "a", "active": True}]}]}
        entries = [{"name": "alpha", "words": ["a", "b"], "selection": selection}, {"name": "beta", "words": ["c"]}]
        self.assertEqual(self.run_triggers(entries).result[2], "a")
        self.assertEqual(self.run_triggers(entries, default_active=True).result[2], "a, b, c")
        self.assertEqual(self.run_triggers(entries, default_active=False).result[2], "a")
        self.assertEqual(self.run_triggers([{"name": "beta", "words": ["c"]}], default_active=False).result[2:], ("", "<lora:beta:1>"))

    def test_words_read_from_the_file_are_reported_to_the_editor(self):
        (self.folder / "alpha.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["side", "two"]}}))
        selection = {"groups": [{"text": "two", "active": False, "strength": 1, "items": []}]}
        output = self.run_triggers([{"name": "alpha", "words": [], "selection": selection}, {"name": "beta"}], default_active=True)
        self.assertEqual(output.result[2], "side")
        self.assertEqual(output.ui, {"file_words": [["alpha", ["side", "two"]]], "anima": NOT_ANIMA})

    def test_incoming_lora_stack_comes_first_with_all_its_words(self):
        (self.folder / "beta.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["b1", "b2"]}}))
        output = self.run_triggers([{"name": "alpha", "words": ["a"]}, {"name": "beta", "words": []}], lora_stack=[("beta", 0.5, 0.5, None)], default_active=False)
        self.assertEqual(native.LoraLoader.return_value.load_lora.call_args_list[0], (("model", None, "beta.safetensors", 0.5, 0.5),))
        self.assertEqual(output.result[2:], ("b1, b2", "<lora:beta:0.5> <lora:alpha:1> <lora:beta:1>"))
        # Only entries of the node's own list get words reported to its editor.
        self.assertEqual(output.ui, {"file_words": [["beta", ["b1", "b2"]]], "anima": NOT_ANIMA})
        self.assertEqual(self.run_triggers([{"name": "alpha", "words": ["a"]}], lora_stack=None, default_active=True).result[2:], ("a", "<lora:alpha:1>"))

    def test_incoming_lora_stack_uses_the_selection_of_the_stack(self):
        (self.folder / "beta.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["b1", "b2, b3", "b4"]}}))
        stack_selection = {"groups": [
            {"text": "b1", "active": False, "strength": 1, "items": []},
            {"text": "b2, b3", "active": True, "strength": 1, "items": [{"text": "b2", "active": False}]},
        ]}
        own_selection = {"groups": [{"text": "b1", "active": True, "strength": 1, "items": []}]}
        entries = [{"name": "alpha", "words": ["a"]}, {"name": "beta", "selection": own_selection}]
        # The stack's groups it does not know (b4) start on; the node's own entries follow their own selection and default_active.
        output = self.run_triggers(entries, lora_stack=[("beta", 0.5, 0.5, stack_selection)], default_active=False)
        self.assertEqual(output.result[2], "b3, b4, b1")
        self.assertEqual(output.ui, {"file_words": [["beta", ["b1", "b2, b3", "b4"]]], "anima": NOT_ANIMA})
        self.assertEqual(self.run_triggers(entries, lora_stack=[("beta", 0.5, 0.5, stack_selection)], default_active=True).result[2], "b3, b4, a, b1, b2, b3, b4")

    def test_stack_node_output_feeds_the_selection_into_both_loaders(self):
        (self.folder / "beta.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["b1", "b2"]}}))
        (self.folder / "alpha.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["a1", "a2"]}}))
        first = json.dumps({"loras": [{"name": "beta", "selection": {"groups": [{"text": "b1", "active": False, "strength": 1, "items": []}]}}, {"name": "gone", "active": False}]})
        second = json.dumps({"loras": [{"name": "alpha", "selection": {"groups": [{"text": "a2", "active": False, "strength": 1, "items": []}]}}]})
        with patch.object(paths, "get_filename_list", return_value=["alpha.safetensors", "beta.safetensors"]), patch.object(paths, "get_full_path_or_raise", side_effect=lambda kind, name: str(self.folder / name)):
            chained = pack.MooBoxLoraStackLoader.execute(second, lora_stack=pack.MooBoxLoraStackLoader.execute(first).result[2]).result[2]
            loader = pack.MooBoxLoraLoader.execute(MODEL, "[]", lora_stack=chained)
        self.assertEqual([row[0] for row in chained], ["beta.safetensors", "alpha.safetensors"])
        self.assertEqual(loader.result[2], "b2,, a1")
        self.assertEqual(self.run_triggers([], lora_stack=chained).result[2], "b2, a1")

    def test_empty_list_missing_files_and_traversal(self):
        self.assertEqual(pack.MooBoxLoraTriggers.execute(MODEL, "[]").result, ("model", None, "", ""))
        self.assertIs(pack.MooBoxLoraTriggers.validate_inputs("[]", family="Any", default_active=True), True)
        message = pack.MooBoxLoraTriggers.validate_inputs(json.dumps([{"name": "alpha"}, {"name": "missing"}, {"name": "gone", "active": False}]))
        self.assertIn("'missing'", message)
        self.assertNotIn("gone", message)
        for name in ("missing", "../outside.safetensors"):
            with self.assertRaises(ValueError):
                self.run_triggers([{"name": name}])
        native.LoraLoader.return_value.load_lora.assert_not_called()

    def test_schema_matches_the_loader_plus_default_active(self):
        captured = {}
        named = types.SimpleNamespace(Input=lambda name, **kw: (name, kw), Output=lambda *a, **kw: a[0] if a else None)
        fake = types.SimpleNamespace(Schema=lambda **kwargs: captured.update(kwargs) or kwargs, Model=named, Clip=named, String=named, Combo=named, Boolean=named, Custom=lambda io_type: named)
        with patch.object(pack, "io", fake):
            pack.MooBoxLoraTriggers.define_schema()
        self.assertEqual((captured["node_id"], captured["category"]), ("MooBoxLoraTriggers", "MooBox/LoRA"))
        self.assertEqual([name for name, _ in captured["inputs"]], ["model", "loras", "clip", "family", "default_active", "lora_stack", "auto_remap"])
        self.assertTrue(dict(captured["inputs"])["lora_stack"]["optional"])
        settings = dict(captured["inputs"])
        self.assertEqual(settings["loras"]["extra_dict"], {"widgetType": "MOOBOX_LORATRIGGERS"})
        self.assertEqual((settings["default_active"]["default"], settings["default_active"]["optional"], settings["family"]["socketless"]), (False, True, True))
        self.assertEqual(captured["outputs"], ["MODEL", "CLIP", "trigger_words", "loaded_loras"])


class LoraStackLoaderTests(unittest.TestCase):
    def setUp(self):
        native.LoraLoader.reset_mock()
        native.LoraLoader.return_value.load_lora = Mock(return_value=(PATCHED, "patched_clip"))
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)

    @staticmethod
    def snapshot(*loras):
        return json.dumps({"id": "f" * 32, "name": "Portrait", "revision": 3, "loras": list(loras)})

    def run_stack(self, stack, **inputs):
        with patch.object(paths, "get_filename_list", return_value=["sub/alpha.safetensors", "beta.safetensors"]), patch.object(paths, "get_full_path_or_raise", side_effect=lambda kind, name: str(self.folder / name)):
            return pack.MooBoxLoraStackLoader.execute(stack, **inputs)

    def test_applies_active_entries_from_the_snapshot(self):
        (self.folder / "sub").mkdir()
        (self.folder / "sub" / "alpha.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["a1"]}}))
        stack = self.snapshot({"name": "sub/alpha.safetensors", "strength": 0.8, "clipStrength": 0.5, "active": True}, {"name": "beta", "strength": 1, "clipStrength": 1, "active": False})
        output = self.run_stack(stack, model=MODEL, clip="clip")
        native.LoraLoader.return_value.load_lora.assert_called_once_with("model", "clip", "sub/alpha.safetensors", 0.8, 0.5)
        self.assertEqual(output.result, ("patched_model", "patched_clip", [("sub/alpha.safetensors", 0.8, 0.5, None)], "a1", "<lora:alpha:0.8:0.5>"))

    def test_an_entry_with_the_folder_of_another_system_passes_the_found_file_on(self):
        output = self.run_stack(self.snapshot({"name": "Win\\alpha.safetensors"}), model=MODEL, clip="clip")
        native.LoraLoader.return_value.load_lora.assert_called_once_with("model", "clip", "sub/alpha.safetensors", 1.0, 1.0)
        self.assertEqual(output.result[2], [("sub/alpha.safetensors", 1.0, 1.0, None)])

    def test_trigger_words_follow_the_selection_of_each_entry(self):
        (self.folder / "beta.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["b1", "b2, b3", "b4"]}}))
        (self.folder / "sub").mkdir()
        (self.folder / "sub" / "alpha.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["a1", "b4"]}}))
        selection = {"groups": [
            {"text": "b1", "active": False, "strength": 1, "items": [{"text": "b1", "active": True}]},
            {"text": "b2, b3", "active": True, "strength": 1, "items": [{"text": "b2", "active": False}, {"text": "b3", "active": True}]},
            {"text": "no longer in the file", "active": True, "strength": 1, "items": []},
        ]}
        output = self.run_stack(self.snapshot({"name": "beta", "selection": selection}, {"name": "sub/alpha.safetensors"}))
        self.assertEqual(output.result[3], "b3,, b4,, a1")
        self.assertEqual(output.result[2], [("beta.safetensors", 1.0, 1.0, selection), ("sub/alpha.safetensors", 1.0, 1.0, None)])
        # A switched-off entry outputs no words, with or without a selection.
        off = self.run_stack(self.snapshot({"name": "beta", "active": False, "selection": selection}, {"name": "sub/alpha.safetensors"}))
        self.assertEqual(off.result[3], "a1,, b4")

    def test_trigger_words_are_read_from_the_sidecar_the_manager_points_to(self):
        central = self.folder / "central"
        central.mkdir()
        (central / "beta.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["central"]}}))
        with patch.object(pack, "sidecar_of", return_value=str(central / "beta.metadata.json")):
            self.assertEqual(self.run_stack(self.snapshot({"name": "beta"})).result[3], "central")
        (self.folder / "beta.metadata.json").write_text(json.dumps({"civitai": {"trainedWords": ["beside"]}}))
        self.assertEqual(self.run_stack(self.snapshot({"name": "beta"})).result[3], "beside")

    def test_without_model_and_clip_nothing_is_loaded(self):
        output = self.run_stack(self.snapshot({"name": "beta", "strength": 0.4}))
        native.LoraLoader.return_value.load_lora.assert_not_called()
        self.assertEqual(output.result, (None, None, [("beta.safetensors", 0.4, 0.4, None)], "", "<lora:beta:0.4>"))
        self.assertEqual(output.ui, {"anima": NOT_ANIMA})

    def test_incoming_stack_comes_first_and_is_not_applied(self):
        output = self.run_stack(self.snapshot({"name": "beta", "strength": 1, "clipStrength": 0.2}), model=MODEL, lora_stack=[("other.safetensors", 0.5, 0.5, None)])
        native.LoraLoader.return_value.load_lora.assert_called_once_with("model", None, "beta.safetensors", 1.0, 0.2)
        self.assertEqual(output.result[2], [("other.safetensors", 0.5, 0.5, None), ("beta.safetensors", 1.0, 0.2, None)])

    def test_empty_stack_passes_through(self):
        output = self.run_stack(pack.EMPTY_STACK, model=MODEL, clip="clip", lora_stack=[("x", 1.0, 1.0, None)])
        native.LoraLoader.return_value.load_lora.assert_not_called()
        self.assertEqual(output.result, ("model", "clip", [("x", 1.0, 1.0, None)], "", ""))

    def test_validation_reports_missing_active_files_only(self):
        stack = self.snapshot({"name": "beta"}, {"name": "missing"}, {"name": "gone", "active": False})
        with patch.object(paths, "get_filename_list", return_value=["beta.safetensors"]):
            message = pack.MooBoxLoraStackLoader.validate_inputs(stack, model=None)
            self.assertIn("'missing'", message)
            self.assertNotIn("gone", message)
            self.assertIs(pack.MooBoxLoraStackLoader.validate_inputs(pack.EMPTY_STACK), True)
        with self.assertRaises(ValueError):
            self.run_stack(stack, model=MODEL)
        native.LoraLoader.return_value.load_lora.assert_not_called()

    def test_schema(self):
        captured = {}
        named = types.SimpleNamespace(Input=lambda name, **kw: (name, kw), Output=lambda *a, **kw: a[0] if a else None)
        fake = types.SimpleNamespace(Schema=lambda **kwargs: captured.update(kwargs) or kwargs, Model=named, Clip=named, String=named, Boolean=named, Custom=lambda io_type: named)
        with patch.object(pack, "io", fake):
            pack.MooBoxLoraStackLoader.define_schema()
        self.assertEqual((captured["node_id"], captured["display_name"], captured["category"]), ("MooBoxLoraStackLoader", "Load LoRA Stack (MooBox)", "MooBox/LoRA"))
        self.assertEqual([name for name, _ in captured["inputs"]], ["model", "clip", "stack", "lora_stack", "auto_remap"])
        settings = dict(captured["inputs"])
        self.assertEqual((settings["stack"]["extra_dict"], settings["stack"]["socketless"]), ({"widgetType": "MOOBOX_LORASTACK"}, True))
        self.assertTrue(settings["model"]["optional"] and settings["clip"]["optional"] and settings["lora_stack"]["optional"])
        self.assertEqual(captured["outputs"], ["MODEL", "CLIP", "LORA_STACK", "trigger_words", "loaded_loras"])


if __name__ == "__main__":
    unittest.main()


class SeedTests(unittest.TestCase):
    def test_outputs_are_padded_to_the_declared_slots(self):
        output = pack.MooBoxSeeds.execute("[5, 7]")
        self.assertEqual(output.result[:3], (5, 7, 0))
        self.assertEqual(len(output.result), pack.MAX_SEEDS)

    def test_rejects_empty_list(self):
        with self.assertRaises(ValueError):
            pack.MooBoxSeeds.execute("[]")

    def test_api_random_seed_is_replaced_and_reruns(self):
        prompt = {"4": {"class_type": "MooBoxSeeds", "inputs": {"seeds": "[-1, 5]"}}}
        with patch.object(pack.MooBoxSeeds, "hidden", types.SimpleNamespace(prompt=prompt, unique_id="4"), create=True):
            output = pack.MooBoxSeeds.execute("[-1, 5]")
            # A node that another node created while running is not in the prompt.
            pack.MooBoxSeeds.hidden.unique_id = "4.0.0.1"
            pack.MooBoxSeeds.execute("[-1, 5]")
        self.assertEqual(json.loads(prompt["4"]["inputs"]["seeds"]), list(output.result[:2]))
        self.assertTrue(0 <= output.result[0] < pack.MAX_RANDOM)
        self.assertEqual(output.result[1], 5)
        fingerprint = pack.MooBoxSeeds.fingerprint_inputs("[-1, 5]")
        self.assertNotEqual(fingerprint, fingerprint)
        self.assertEqual(pack.MooBoxSeeds.fingerprint_inputs("[3, 5]"), "[3, 5]")


class GroupsToggleTests(unittest.TestCase):
    def test_runs_without_output(self):
        output = pack.MooBoxGroupsToggle.execute("bypass", "", "", "position", True, "(all)")
        self.assertEqual(output.result, ())


class ImageSwitchTests(unittest.TestCase):
    def test_returns_selected_input(self):
        self.assertEqual(pack.MooBoxImageSwitch.execute(True, on_false="a", on_true="b").result, ("b",))
        self.assertEqual(pack.MooBoxImageSwitch.execute(False, on_false="a", on_true="b").result, ("a",))

    def test_requests_only_the_selected_branch(self):
        # None means connected but not yet evaluated.
        self.assertEqual(pack.MooBoxImageSwitch.check_lazy_status(True, on_false=None, on_true=None), ["on_true"])
        self.assertEqual(pack.MooBoxImageSwitch.check_lazy_status(False, on_false=None, on_true=None), ["on_false"])
        self.assertEqual(pack.MooBoxImageSwitch.check_lazy_status(True, on_true=None), ["on_true"])
        self.assertEqual(pack.MooBoxImageSwitch.check_lazy_status(False, on_false=None), ["on_false"])

    def test_never_requests_an_unconnected_branch(self):
        # ComfyUI leaves unconnected inputs out of the kwargs; requesting one fails the whole prompt.
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(True))
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(False))
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(True, on_false=pack._MISSING, on_true=pack._MISSING))
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(True, on_false=None))
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(False, on_true=None))

    def test_requests_nothing_once_selected_branch_is_available(self):
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(True, on_false=None, on_true="b"))
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(False, on_false="a", on_true=None))
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(True, on_true="b"))
        self.assertIsNone(pack.MooBoxImageSwitch.check_lazy_status(False, on_false="a"))

    def test_unconnected_selected_branch_raises(self):
        with self.assertRaisesRegex(ValueError, "on_true is not connected"):
            pack.MooBoxImageSwitch.execute(True, on_false="a")
        with self.assertRaisesRegex(ValueError, "on_false is not connected"):
            pack.MooBoxImageSwitch.execute(False, on_true="b")
        with self.assertRaisesRegex(ValueError, "on_true is not connected"):
            pack.MooBoxImageSwitch.execute(True, on_false="a", on_true=pack._MISSING)
        with self.assertRaisesRegex(ValueError, "on_false is not connected"):
            pack.MooBoxImageSwitch.execute(False)

    def test_unselected_branch_need_not_be_connected(self):
        self.assertEqual(pack.MooBoxImageSwitch.execute(True, on_true="b").result, ("b",))
        self.assertEqual(pack.MooBoxImageSwitch.execute(False, on_false="a").result, ("a",))

    def test_returns_selected_value_as_is(self):
        image = object()
        self.assertIs(pack.MooBoxImageSwitch.execute(True, on_false="a", on_true=image).result[0], image)
        self.assertEqual(pack.MooBoxImageSwitch.execute(False, on_false=[1, 2], on_true="b").result, ([1, 2],))
        self.assertEqual(pack.MooBoxImageSwitch.execute(False, on_false=0, on_true="b").result, (0,))


class PromptEncodeTests(unittest.TestCase):
    def setUp(self):
        native.CLIPTextEncode = Mock()
        native.CLIPTextEncode.return_value.encode = Mock(side_effect=lambda clip, text: ([[f"cond:{text}", {}]],))
        native.ConditioningZeroOut = Mock()
        native.ConditioningZeroOut.return_value.zero_out = Mock(side_effect=lambda conditioning: ([["zero:" + conditioning[0][0], {}]],))
        expanded.release.reset_mock()
        self.addCleanup(pack.set_free_encoders, False)

    def test_text_mode_encodes_both_prompts_with_the_native_node(self):
        output = pack.MooBoxPromptEncode.execute("clip", "a woman", "text", "lowres", trigger_words="trig")
        self.assertEqual(output.result, ([["cond:a woman, trig", {}]], [["cond:lowres", {}]], "a woman, trig"))
        self.assertEqual(native.CLIPTextEncode.return_value.encode.call_args_list, [(("clip", "a woman, trig"),), (("clip", "lowres"),)])
        native.ConditioningZeroOut.return_value.zero_out.assert_not_called()

    def test_zero_out_mode_zeroes_the_positive_and_ignores_negative_text(self):
        output = pack.MooBoxPromptEncode.execute("clip", "a woman", "zero out", "lowres")
        self.assertEqual(output.result, ([["cond:a woman", {}]], [["zero:cond:a woman", {}]], "a woman"))
        native.CLIPTextEncode.return_value.encode.assert_called_once_with("clip", "a woman")
        native.ConditioningZeroOut.return_value.zero_out.assert_called_once_with([["cond:a woman", {}]])

    def test_the_clip_with_both_encoders_expands_the_positive_only(self):
        expanded.encode_expanded.reset_mock()
        positive, negative, prompt = pack.MooBoxPromptEncode.execute("double clip", "a woman", "text", "lowres", trigger_words="trig").result
        expanded.encode_expanded.assert_called_once_with("double clip", "a woman, trig")
        self.assertEqual((positive[0][0], negative, prompt), ("expanded:a woman, trig", [["cond:lowres", {}]], "a woman, trig"))
        native.CLIPTextEncode.return_value.encode.assert_called_once_with("double clip", "lowres")

    def test_zero_out_of_an_expanded_positive_zeroes_its_native_part(self):
        positive, negative, _ = pack.MooBoxPromptEncode.execute("double clip", "a woman", "zero out", "lowres").result
        self.assertIn("model_conds", positive[0][1])
        native.ConditioningZeroOut.return_value.zero_out.assert_called_once_with([["native:expanded:a woman", {"t5xxl_ids": "ids"}]])
        self.assertEqual(negative, [["zero:native:expanded:a woman", {}]])
        native.CLIPTextEncode.return_value.encode.assert_not_called()

    def test_frees_the_encoders_once_after_both_encodes_when_switched_on(self):
        pack.set_free_encoders(True)
        for mode, want in (("text", ["positive", "negative", "release double clip"]), ("zero out", ["positive", "release double clip"])):
            steps = []
            with self.subTest(mode=mode), patch.object(expanded, "encode_expanded", lambda clip, text: steps.append("positive") or [["cond", {}]]), \
                    patch.object(native.CLIPTextEncode.return_value, "encode", lambda clip, text: steps.append("negative") or ([["cond", {}]],)), \
                    patch.object(expanded, "release", lambda clip: steps.append("release " + clip)):
                pack.MooBoxPromptEncode.execute("double clip", "a woman", mode, "lowres")
                self.assertEqual(steps, want)

    def test_keeps_the_encoders_when_switched_off_and_those_of_a_normal_clip(self):
        for free, clip in ((False, "double clip"), (True, "clip")):
            pack.set_free_encoders(free)
            for mode in ("text", "zero out"):
                pack.MooBoxPromptEncode.execute(clip, "a woman", mode, "lowres")
        expanded.release.assert_not_called()

    def test_without_the_code_for_the_connector_every_clip_is_a_normal_one(self):
        with patch.object(pack, "anima_expanded", None):
            output = pack.MooBoxPromptEncode.execute("double clip", "a woman", "text", "lowres")
        self.assertEqual(output.result, ([["cond:a woman", {}]], [["cond:lowres", {}]], "a woman"))

    def test_empty_trigger_words_leave_no_trailing_comma(self):
        for words in (None, "", "  "):
            self.assertEqual(pack.MooBoxPromptEncode.execute("clip", "a woman ", "zero out", "", trigger_words=words).result[2], "a woman")


class AnimaPromptTests(unittest.TestCase):
    def test_tags_output_leaves_out_the_natural_text(self):
        with patch.object(pack, "tag_categories", return_value={"wlop": 1, "long_hair": 0}):
            run = pack.MooBoxAnimaPrompt.execute
            self.assertEqual(run("She waits, smiling.", "long hair, wlop, 1girl", "trig").result, ("1girl, @wlop, long hair, trig, She waits, smiling.", "1girl, @wlop, long hair"))
            self.assertEqual(run(tags="long hair, wlop", sort=False).result, ("long hair, @wlop", "long hair, @wlop"))
            self.assertEqual(run("She waits.").result, ("She waits.", ""))


class AnimaToIllustriousTests(unittest.TestCase):
    def test_extra_tags_and_trigger_words_are_ordered_along(self):
        with patch.object(pack, "tag_categories", return_value={"wlop": 1, "long_hair": 0}):
            run = pack.MooBoxAnimaToIllustrious.execute
            self.assertEqual(run("score_7, 1girl, @wlop, long hair", "front", "end", "before general").result, ("1girl, wlop, long hair",))
            self.assertEqual(run("score_7, 1girl, @wlop, long hair", "front", "end", "after general", "masterpiece, detailed eyes, long hair", "trig").result,
                             ("masterpiece, 1girl, long hair, wlop, detailed eyes, trig",))
            self.assertEqual(run("", "front", "end", "before general", " ", None).result, ("",))


def write_lora(path, tensors):
    header = json.dumps({"__metadata__": {"ss_output_name": "x"}, **{key: {"dtype": "F16", "shape": shape, "data_offsets": [0, 0]} for key, shape in tensors.items()}}).encode()
    with open(path, "wb") as file:
        file.write(len(header).to_bytes(8, "little") + header)


def read_header(path):
    with open(path, "rb") as file:
        return file.read(int.from_bytes(file.read(8), "little"))


class LoraFamilyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        write_lora(self.folder / "anima.safetensors", {"lora_unet_blocks_0_self_attn_q_proj.lora_down.weight": [16, 2048]})
        write_lora(self.folder / "sdxl.safetensors", {"lora_unet_input_blocks_4_1_proj_in.lora_down.weight": [8, 640]})
        write_lora(self.folder / "sd.safetensors", {"lora_unet_input_blocks_1_1_transformer_blocks_0_attn2_to_k.lora_down.weight": [8, 768]})
        write_lora(self.folder / "krea.safetensors", {"diffusion_model.blocks.0.attn.wq.lora_A.weight": [16, 6144]})
        write_lora(self.folder / "odd.safetensors", {"something.weight": [4, 4]})
        (self.folder / "broken.safetensors").write_bytes(b"\x01")
        pack._families.clear()
        native.LoraLoader.reset_mock()
        native.LoraLoader.return_value.load_lora = Mock(return_value=(PATCHED, "patched_clip"))
        names = sorted(path.name for path in self.folder.iterdir())
        for item in (patch.object(paths, "get_filename_list", return_value=names), patch.object(paths, "get_full_path", Mock(side_effect=lambda kind, name: str(self.folder / name)), create=True),
                     patch.object(paths, "get_full_path_or_raise", side_effect=lambda kind, name: str(self.folder / name)), patch.object(utils, "safetensors_header", Mock(side_effect=read_header))):
            item.start()
            self.addCleanup(item.stop)

    def test_family_is_read_from_the_header(self):
        self.assertEqual([pack.file_family(name + ".safetensors") for name in ("anima", "sdxl", "sd", "krea", "odd", "broken")], ["Anima", "SDXL", "SD 1.x/2.x", "Krea 2", "Unknown", "Unknown"])
        self.assertEqual(pack.file_family("old.ckpt"), "Unknown")

    def test_the_fit_says_whether_there_is_a_text_encoder_part(self):
        write_lora(self.folder / "both.safetensors", {"lora_unet_blocks_0_self_attn_q_proj.lora_down.weight": [16, 2048], "lora_te_layers_0_mlp_up_proj.lora_down.weight": [16, 1024]})
        self.assertEqual([pack.file_fit(name, None)["text_encoder"] for name in ("anima.safetensors", "both.safetensors", "odd.safetensors", "broken.safetensors", "old.ckpt")],
                         [False, True, None, None, None])
        self.assertIs(pack.file_fit("anima.safetensors", 40)["text_encoder"], False)
        # One header read per file, shared with the family.
        self.assertEqual((pack.file_family("anima.safetensors"), utils.safetensors_header.call_count), ("Anima", 4))

    def test_header_is_cached_until_the_file_changes(self):
        self.assertEqual((pack.file_family("anima.safetensors"), pack.file_family("anima.safetensors")), ("Anima", "Anima"))
        self.assertEqual(utils.safetensors_header.call_count, 1)
        write_lora(self.folder / "anima.safetensors", {"lora_unet_output_blocks_0_proj_in.lora_down.weight": [8, 1280], "pad": [1, 1]})
        self.assertEqual(pack.file_family("anima.safetensors"), "SDXL")
        self.assertEqual(utils.safetensors_header.call_count, 2)

    def test_a_loader_with_a_family_applies_only_that_family_of_the_incoming_stack(self):
        stack = [("anima.safetensors", 0.9, 0.9, None), ("sdxl.safetensors", 0.4, 0.4, None), ("odd.safetensors", 1.0, 1.0, None)]
        loaded = lambda node, family, **settings: node.execute(MODEL, "[]", family=family, lora_stack=stack, **settings).result[3]
        for node in (pack.MooBoxLoraLoader, pack.MooBoxLoraTriggers):
            self.assertEqual(loaded(node, "Anima"), "<lora:anima:0.9> <lora:odd:1>")
            self.assertEqual(loaded(node, "SDXL"), "<lora:sdxl:0.4> <lora:odd:1>")
            self.assertEqual(loaded(node, "Any"), "<lora:anima:0.9> <lora:sdxl:0.4> <lora:odd:1>")
        # The node's own list is never filtered.
        own = pack.MooBoxLoraLoader.execute(MODEL, json.dumps([{"name": "sdxl"}]), family="Anima", lora_stack=stack[:2]).result[3]
        self.assertEqual(own, "<lora:anima:0.9> <lora:sdxl:1>")

    def test_the_sdxl_filter_still_covers_the_older_stable_diffusion_loras(self):
        files = [name + ".safetensors" for name in ("anima", "sdxl", "sd", "krea", "odd")]
        listed = lambda family: [name[:-12] for name in files if pack.in_family(name, family)]
        self.assertEqual([listed(family) for family in pack.FAMILIES[1:]], [["sdxl", "sd"], ["anima"], ["krea"], [], ["odd"]])
        rows = pack.family_entries([{"name": name} for name in files], "SDXL", pack.file_family)
        self.assertEqual([row["name"] for row in rows], ["sdxl.safetensors", "sd.safetensors", "odd.safetensors"])

    def test_any_classifies_no_file(self):
        pack.MooBoxLoraLoader.execute(MODEL, "[]", lora_stack=[("anima.safetensors", 1.0, 1.0, None)])
        self.assertEqual(pack._families, {})


def anima_lora(blocks, extra=()):
    return {**{f"diffusion_model.blocks.{block}.self_attn.q_proj.lora_A.weight": [16, 2048] for block in blocks}, **dict.fromkeys(extra, [16, 1024])}


class AutoRemapTests(unittest.TestCase):
    ADAPTER = "diffusion_model.llm_adapter.blocks.2.self_attn.q_proj.lora_A.weight"

    def setUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.files = {
            "small.safetensors": anima_lora(range(28), [self.ADAPTER]), "medium.safetensors": anima_lora(range(40)), "big.safetensors": anima_lora(range(52)),
            "few.safetensors": anima_lora(range(13, 17)), "sdxl.safetensors": {"lora_unet_input_blocks_4_1_proj_in.lora_down.weight": [8, 640]},
        }
        for name, tensors in self.files.items():
            write_lora(self.folder / name, tensors)
        pack._families.clear()
        native.LoraLoader.reset_mock()
        native.LoraLoader.return_value.load_lora = Mock(side_effect=lambda model, clip, *rest: (model, clip))
        self.apply = Mock(side_effect=lambda model, clip, *rest, **kw: (model, clip))
        for item in (patch.object(paths, "get_filename_list", return_value=list(self.files)), patch.object(paths, "get_full_path", Mock(side_effect=lambda kind, name: str(self.folder / name)), create=True),
                     patch.object(paths, "get_full_path_or_raise", side_effect=lambda kind, name: str(self.folder / name)), patch.object(utils, "safetensors_header", Mock(side_effect=read_header)),
                     patch.object(utils, "load_torch_file", Mock(side_effect=lambda path, **kw: (dict(self.files[Path(path).name]), {"title": Path(path).name})), create=True),
                     patch.object(sd, "load_lora_for_models", self.apply, create=True)):
            item.start()
            self.addCleanup(item.stop)

    @staticmethod
    def model(blocks):
        return types.SimpleNamespace(model=model_base.Anima(blocks))

    def run_loader(self, blocks, *names, **settings):
        entries = [{"name": name, "strength": 0.8, "clipStrength": 0.5} for name in names]
        return pack.MooBoxLoraLoader.execute(self.model(blocks), json.dumps(entries), clip="clip", **settings).ui["anima"]

    def test_another_size_is_renumbered_and_the_rest_stays_native(self):
        with self.assertLogs(level="INFO") as logs:
            report = self.run_loader(40, "small", "medium", "big", "sdxl")
        self.assertEqual(logs.output, ["INFO:root:MooBox: remapped small.safetensors from Anima 2B to 2.9B", "INFO:root:MooBox: remapped big.safetensors from Anima 3.8B to 2.9B, blocks dropped: 12"])
        self.assertEqual([call.args[2] for call in native.LoraLoader.return_value.load_lora.call_args_list], ["medium.safetensors", "sdxl.safetensors"])
        small, big = self.apply.call_args_list
        self.assertEqual((small.args[1], small.args[3:], small.kwargs), ("clip", (0.8, 0.5), {"lora_metadata": {"title": "small.safetensors"}}))
        self.assertIn(self.ADAPTER, small.args[2])
        self.assertIn("diffusion_model.blocks.39.self_attn.q_proj.lora_A.weight", small.args[2])
        self.assertNotIn("diffusion_model.blocks.2.self_attn.q_proj.lora_A.weight", small.args[2])
        self.assertEqual(big.args[2].keys(), anima_lora(range(40)).keys())
        self.assertEqual(report, [{"blocks": 40, "loras": [
            {"name": "small", "family": "Anima", "size": "2B", "exact": True, "fit": "remap", "applied": 28, "used": 28, "text_encoder": False},
            {"name": "medium", "family": "Anima", "size": "2.9B", "exact": True, "fit": "same", "applied": 40, "used": 40, "text_encoder": False},
            {"name": "big", "family": "Anima", "size": "3.8B", "exact": True, "fit": "partial", "applied": 40, "used": 52, "text_encoder": False},
            {"name": "sdxl", "family": "SDXL", "size": None, "exact": None, "fit": None, "applied": None, "used": None, "text_encoder": False},
        ]}])

    def test_switched_off_or_without_strength_the_native_loader_does_the_work(self):
        report = self.run_loader(52, "few", auto_remap=False)
        self.assertEqual(report[0]["loras"], [{"name": "few", "family": "Anima", "size": "2B", "exact": False, "fit": "mismatch", "applied": 4, "used": 4, "text_encoder": False}])
        output = pack.MooBoxLoraLoader.execute(self.model(52), json.dumps([{"name": "small", "strength": 0}]))
        self.assertEqual(output.ui["anima"], [{"blocks": 52, "loras": []}])
        self.assertEqual(native.LoraLoader.return_value.load_lora.call_count, 2)
        self.apply.assert_not_called()

    def test_every_loader_remaps_by_default(self):
        entries = [{"name": "few"}]
        runs = (
            lambda **kw: pack.MooBoxLoraLoader.execute(self.model(52), json.dumps(entries), **kw),
            lambda **kw: pack.MooBoxLoraTriggers.execute(self.model(52), json.dumps(entries), **kw),
            lambda **kw: pack.MooBoxLoraStackLoader.execute(json.dumps({"loras": entries}), model=self.model(52), **kw),
        )
        for run in runs:
            self.assertEqual(run().ui["anima"][0]["loras"][0]["fit"], "remap")
            self.assertEqual(run(auto_remap=False).ui["anima"][0]["loras"][0]["fit"], "mismatch")
        self.assertEqual(self.apply.call_count, 3)
        self.assertEqual(self.apply.call_args.args[2].keys(), anima_lora([25, 26, 29, 30]).keys())

    def test_file_fit_without_a_model_still_names_the_size(self):
        self.assertEqual(pack.file_fit("few.safetensors", None), {"family": "Anima", "size": "2B", "exact": False, "fit": None, "applied": None, "used": None, "text_encoder": False})


class Img2ImgPassTests(unittest.TestCase):
    settings = {"seed": 7, "steps": 12, "cfg": 4.5, "sampler_name": "euler", "scheduler": "karras", "denoise": 0.4}

    def setUp(self):
        native.VAEEncode = Mock()
        native.VAEEncode.return_value.encode = Mock(return_value=({"samples": "latent"},))
        native.common_ksampler = Mock(return_value=({"samples": "sampled"},))
        native.VAEDecode = Mock()
        native.VAEDecode.return_value.decode = Mock(return_value=("decoded",))

    def test_enabled_runs_the_native_encode_sampler_and_decode(self):
        output = pack.MooBoxImg2ImgPass.execute("image", "model", "pos", "neg", "vae", **self.settings, enabled=True)
        self.assertEqual(output.result, ("decoded",))
        native.VAEEncode.return_value.encode.assert_called_once_with("vae", "image")
        native.common_ksampler.assert_called_once_with("model", 7, 12, 4.5, "euler", "karras", "pos", "neg", {"samples": "latent"}, denoise=0.4)
        native.VAEDecode.return_value.decode.assert_called_once_with("vae", {"samples": "sampled"})

    def test_disabled_passes_the_image_through(self):
        image = object()
        output = pack.MooBoxImg2ImgPass.execute(image, None, None, None, None, **self.settings, enabled=False)
        self.assertIs(output.result[0], image)
        native.VAEEncode.return_value.encode.assert_not_called()
        native.common_ksampler.assert_not_called()
        native.VAEDecode.return_value.decode.assert_not_called()

    def test_lazy_inputs_are_only_requested_when_enabled(self):
        # None means connected but not yet evaluated.
        lazy = pack.MooBoxImg2ImgPass.check_lazy_status
        self.assertIsNone(lazy("image", None, None, None, None, **self.settings, enabled=False))
        self.assertEqual(lazy("image", None, None, None, None, **self.settings, enabled=True), ["model", "positive", "negative", "vae"])
        self.assertEqual(lazy("image", "model", None, "neg", "vae", **self.settings, enabled=True), ["positive"])
        self.assertIsNone(lazy("image", "model", "pos", "neg", "vae", **self.settings, enabled=True))


class UnionControlNetStackTests(unittest.TestCase):
    off = {f"lock_{i}": {f"lock_{i}": "off"} for i in range(1, 5)}

    def setUp(self):
        self.calls = []
        set_type = types.SimpleNamespace(execute=Mock(side_effect=lambda cn, type: self.calls.append(("type", cn, type)) or Output(f"{cn}:{type}")))
        native.NODE_CLASS_MAPPINGS.clear()
        native.NODE_CLASS_MAPPINGS["SetUnionControlNetType"] = set_type
        native.ControlNetApplyAdvanced = Mock()
        native.ControlNetApplyAdvanced.return_value.apply_controlnet = Mock(side_effect=lambda pos, neg, cn, image, *args, vae=None: self.calls.append(("apply", pos, neg, cn, image, *args, vae)) or (f"{pos}+{image}", f"{neg}+{image}"))

    def lock(self, i, type, image, strength=1.0, start=0.0, end=1.0):
        return {f"lock_{i}": {f"lock_{i}": type, "image": image, "strength": strength, "start_percent": start, "end_percent": end}}

    def test_no_locks_returns_the_conditioning_unchanged(self):
        positive, negative = [["pos", {}]], [["neg", {}]]
        output = pack.MooBoxUnionControlNetStack.execute(positive, negative, "cn", **self.off)
        self.assertIs(output.result[0], positive)
        self.assertIs(output.result[1], negative)
        self.assertEqual(self.calls, [])

    def test_locks_chain_type_and_apply_in_order(self):
        locks = self.off | self.lock(1, "openpose", "pose", 0.8, 0.0, 0.6) | self.lock(3, "tile", "tile_img", 0.4, 0.2, 0.9)
        output = pack.MooBoxUnionControlNetStack.execute("pos", "neg", "cn", vae="vae", **locks)
        self.assertEqual(self.calls, [
            ("type", "cn", "openpose"),
            ("apply", "pos", "neg", "cn:openpose", "pose", 0.8, 0.0, 0.6, "vae"),
            ("type", "cn", "tile"),
            ("apply", "pos+pose", "neg+pose", "cn:tile", "tile_img", 0.4, 0.2, 0.9, "vae"),
        ])
        self.assertEqual(output.result, ("pos+pose+tile_img", "neg+pose+tile_img"))

    def test_lock_without_image_is_skipped(self):
        locks = self.off | self.lock(2, "canny/lineart/anime_lineart/mlsd", None)
        output = pack.MooBoxUnionControlNetStack.execute("pos", "neg", "cn", **locks)
        self.assertEqual(output.result, ("pos", "neg"))
        self.assertEqual(self.calls, [])

    def test_strength_zero_is_left_to_the_native_node(self):
        locks = self.off | self.lock(1, "auto", "img", 0.0)
        pack.MooBoxUnionControlNetStack.execute("pos", "neg", "cn", **locks)
        self.assertEqual(self.calls[1], ("apply", "pos", "neg", "cn:auto", "img", 0.0, 0.0, 1.0, None))


class UpscaleRefineTests(unittest.TestCase):
    settings = {"scale_by": 0.5, "upscale_method": "lanczos", "latent_multiplier": 0.95, "seed": 7, "steps": 20, "cfg": 5.0, "sampler_name": "dpmpp_2m", "scheduler": "karras",
                "denoise": 0.3, "tile_start_percent": 0.1, "tile_end_percent": 0.9}

    def setUp(self):
        self.calls = []
        record = self.calls.append
        native.NODE_CLASS_MAPPINGS.clear()
        native.NODE_CLASS_MAPPINGS["UpscaleModelLoader"] = types.SimpleNamespace(execute=Mock(side_effect=lambda name: record(("load_upscaler", name)) or Output("upscaler")))
        native.NODE_CLASS_MAPPINGS["ImageUpscaleWithModel"] = types.SimpleNamespace(execute=Mock(side_effect=lambda model, image: record(("model_upscale", model, image)) or Output("upscaled")))
        native.NODE_CLASS_MAPPINGS["SetUnionControlNetType"] = types.SimpleNamespace(execute=Mock(side_effect=lambda cn, type: record(("type", cn, type)) or Output(f"{cn}:{type}")))
        native.NODE_CLASS_MAPPINGS["LatentMultiply"] = types.SimpleNamespace(execute=Mock(side_effect=lambda samples, multiplier: record(("multiply", samples, multiplier)) or Output({"samples": "multiplied"})))
        native.ImageScaleBy = Mock()
        native.ImageScaleBy.return_value.upscale = Mock(side_effect=lambda image, method, scale: record(("scale", image, method, scale)) or ("scaled",))
        native.ControlNetApplyAdvanced = Mock()
        native.ControlNetApplyAdvanced.return_value.apply_controlnet = Mock(side_effect=lambda pos, neg, cn, image, *args, vae=None: record(("apply", pos, neg, cn, image, *args, vae)) or (f"{pos}+tile", f"{neg}+tile"))
        native.VAEEncode = Mock()
        native.VAEEncode.return_value.encode = Mock(side_effect=lambda vae, image: record(("encode", vae, image)) or ({"samples": "latent"},))
        native.common_ksampler = Mock(side_effect=lambda *args, denoise: record(("sample", *args, denoise)) or ({"samples": "sampled"},))
        native.VAEDecode = Mock()
        native.VAEDecode.return_value.decode = Mock(side_effect=lambda vae, latent: record(("decode", vae, latent)) or ("decoded",))

    def run_node(self, refine=True, tile_strength=0.0, upscale=True, **connected):
        return pack.MooBoxUpscaleRefine.execute("image", upscale, "upscaler.pth", refine=refine, model=MODEL, positive="pos", negative="neg", vae="vae",
                                                tile_strength=tile_strength, **self.settings, **connected)

    def test_upscale_off_skips_only_the_upscaler(self):
        output = self.run_node(upscale=False)
        self.assertEqual(output.result, ("decoded",))
        self.assertEqual([call[0] for call in self.calls], ["encode", "multiply", "sample", "decode"])
        self.assertEqual(self.calls[0], ("encode", "vae", "image"))

    def test_upscale_and_refine_off_pass_the_image_through(self):
        image = object()
        output = pack.MooBoxUpscaleRefine.execute(image, False, "upscaler.pth", refine=False, model=None, positive=None, negative=None, vae=None, tile_strength=0.6, control_net=None, **self.settings)
        self.assertIs(output.result[0], image)
        self.assertEqual(self.calls, [])

    def test_refine_off_only_upscales_and_scales(self):
        output = self.run_node(refine=False, tile_strength=0.6, control_net="cn")
        self.assertEqual(output.result, ("scaled",))
        self.assertEqual(self.calls, [("load_upscaler", "upscaler.pth"), ("model_upscale", "upscaler", "image"), ("scale", "upscaled", "lanczos", 0.5)])

    def test_refine_runs_the_native_steps_in_order(self):
        output = self.run_node()
        self.assertEqual(output.result, ("decoded",))
        self.assertEqual(self.calls, [
            ("load_upscaler", "upscaler.pth"),
            ("model_upscale", "upscaler", "image"),
            ("scale", "upscaled", "lanczos", 0.5),
            ("encode", "vae", "scaled"),
            ("multiply", {"samples": "latent"}, 0.95),
            ("sample", "model", 7, 20, 5.0, "dpmpp_2m", "karras", "pos", "neg", {"samples": "multiplied"}, 0.3),
            ("decode", "vae", {"samples": "sampled"}),
        ])

    def test_tile_lock_on_the_scaled_image(self):
        self.run_node(tile_strength=0.6, control_net="cn")
        self.assertEqual(self.calls[3:5], [("type", "cn", "tile"), ("apply", "pos", "neg", "cn:tile", "scaled", 0.6, 0.1, 0.9, "vae")])
        self.assertEqual(self.calls[7][7:9], ("pos+tile", "neg+tile"))

    def test_no_tile_lock_without_control_net_or_strength(self):
        for connected, strength in (({}, 0.6), ({"control_net": "cn"}, 0.0)):
            self.calls.clear()
            self.run_node(tile_strength=strength, **connected)
            self.assertEqual([call[0] for call in self.calls], ["load_upscaler", "model_upscale", "scale", "encode", "multiply", "sample", "decode"])
            self.assertEqual(self.calls[5][7:9], ("pos", "neg"))

    def test_lazy_inputs_are_only_requested_when_needed(self):
        # None means connected but not yet evaluated; an unconnected control_net is left out.
        def lazy(refine=True, tile_strength=0.0, upscale=True, model=None, **connected):
            return pack.MooBoxUpscaleRefine.check_lazy_status("image", upscale, "upscaler.pth", refine=refine, model=model, positive=None, negative=None, vae=None,
                                                              tile_strength=tile_strength, **self.settings, **connected)
        self.assertEqual(lazy(upscale=False), ["model", "positive", "negative", "vae"])
        self.assertIsNone(lazy(refine=False, tile_strength=0.6, control_net=None))
        self.assertEqual(lazy(), ["model", "positive", "negative", "vae"])
        self.assertEqual(lazy(control_net=None), ["model", "positive", "negative", "vae"])
        self.assertEqual(lazy(tile_strength=0.6, control_net=None), ["model", "positive", "negative", "vae", "control_net"])
        self.assertEqual(lazy(tile_strength=0.6, model=MODEL), ["positive", "negative", "vae"])
        self.assertEqual(lazy(tile_strength=0.6, model=MODEL, control_net="cn"), ["positive", "negative", "vae"])


class FakeModel:
    load_device = "cpu"
    model_options = {}

    def __init__(self, name):
        self.name = name

    def __repr__(self):
        return self.name


class TwoStageSamplerTests(unittest.TestCase):
    settings = {"seed": 7, "stage1_steps": 5, "stage1_cfg": 4.0, "stage1_sampler_name": "euler", "stage1_scheduler": "simple",
                "stage2_steps": 3, "stage2_cfg": 1.0, "stage2_sampler_name": "dpmpp_2m", "stage2_scheduler": "beta", "upscale_method": "bislerp"}
    schedules = {"m1": [1.0, 0.8, 0.6, 0.4, 0.2, 0.0], "m2": [1.0, 0.5, 0.25, 0.0]}

    def setUp(self):
        self.calls = []
        self.negative = [[torch.ones(1, 2), {"pooled_output": torch.ones(1, 2), "other": "kept"}]]
        record = self.calls.append
        native.NODE_CLASS_MAPPINGS.clear()
        native.NODE_CLASS_MAPPINGS["KSamplerSelect"] = types.SimpleNamespace(execute=lambda name: Output(name))
        native.NODE_CLASS_MAPPINGS["SamplerCustom"] = types.SimpleNamespace(execute=lambda model, add_noise, seed, cfg, pos, neg, sampler, sigmas, latent: record(
            dict(model=repr(model), noise=add_noise, seed=seed, cfg=cfg, pos=pos, neg=neg, sampler=sampler, sigmas=[round(v, 3) for v in sigmas.tolist()], latent=latent)) or Output(f"{latent}>{model}", "denoised"))
        native.LatentUpscaleBy = Mock()
        native.LatentUpscaleBy.upscale_methods = ["bislerp"]
        native.LatentUpscaleBy.return_value.upscale = Mock(side_effect=lambda latent, method, scale: record(("upscale", latent, method, scale)) or (f"{latent}*{scale}",))
        samplers.KSampler = lambda model, steps, device, sampler, scheduler, denoise, model_options: types.SimpleNamespace(sigmas=torch.tensor(self.schedules[model.name]))

    def run_node(self, handoff, upscale_by=1.0, **overrides):
        return pack.MooBoxTwoStageSampler.execute(FakeModel("m1"), FakeModel("m2"), "pos", self.negative, "latent", handoff_percent=handoff, upscale_by=upscale_by, **{**self.settings, **overrides}).result[0]

    def test_stages_share_noise_and_hand_over_at_the_boundary_sigma(self):
        self.assertEqual(self.run_node(40), "latent>m1>m2")
        first, second = self.calls
        self.assertEqual((first["noise"], first["seed"], first["cfg"], first["sampler"], first["sigmas"], first["latent"]), (True, 7, 4.0, "euler", [1.0, 0.8, 0.6], "latent"))
        # The nearest stage 2 sigma to 0.6 is 0.5; stage 2 continues from the boundary with its remaining steps.
        self.assertEqual((second["model"], second["noise"], second["cfg"], second["sampler"], second["sigmas"], second["latent"]), ("m2", False, 1.0, "dpmpp_2m", [0.6, 0.25, 0.0], "latent>m1"))

    def test_stage_two_negative_is_zeroed_at_cfg_1_only(self):
        self.run_node(40)
        negative = self.calls[1]["neg"]
        self.assertTrue(torch.equal(negative[0][0], torch.zeros(1, 2)))
        self.assertTrue(torch.equal(negative[0][1]["pooled_output"], torch.zeros(1, 2)))
        self.assertEqual(negative[0][1]["other"], "kept")
        self.assertIs(self.calls[0]["neg"], self.negative)
        self.calls.clear()
        self.run_node(40, stage2_cfg=2.0)
        self.assertIs(self.calls[1]["neg"], self.negative)

    def test_upscale_ends_stage_one_clean_and_renoises_stage_two(self):
        self.run_node(40, upscale_by=1.5)
        first, resize, second = self.calls
        self.assertEqual(first["sigmas"], [1.0, 0.8, 0.0])
        self.assertEqual(resize, ("upscale", "latent>m1", "bislerp", 1.5))
        self.assertEqual((second["noise"], second["sigmas"], second["latent"]), (True, [0.6, 0.25, 0.0], "latent>m1*1.5"))

    def test_handoff_extremes_run_one_stage_with_its_full_schedule(self):
        self.run_node(0, upscale_by=2.0)
        resize, only = self.calls
        self.assertEqual(resize, ("upscale", "latent", "bislerp", 2.0))
        self.assertEqual((only["model"], only["noise"], only["sigmas"], only["latent"]), ("m2", True, [1.0, 0.5, 0.25, 0.0], "latent*2.0"))
        self.calls.clear()
        self.run_node(100)
        self.assertEqual([(call["model"], call["sigmas"]) for call in self.calls], [("m1", [1.0, 0.8, 0.6, 0.4, 0.2, 0.0])])


class Krea2ModelSamplingTests(unittest.TestCase):
    def patch(self, **mode):
        clone = Mock()
        model = Mock(**{"clone.return_value": clone})
        model.model.model_config = "config"
        output = pack.MooBoxKrea2ModelSampling.execute(model, mode)
        self.assertIs(output.result[0], clone)
        key, sampling = clone.add_object_patch.call_args.args
        self.assertEqual((key, sampling.config), ("model_sampling", "config"))
        self.assertIsInstance(sampling, model_sampling.CONST)
        return sampling.shift

    def test_each_mode_uses_only_its_own_fields(self):
        self.assertAlmostEqual(self.patch(sampling_mode="raw_dynamic", width=1280, height=1280), 1.15)
        self.assertEqual(self.patch(sampling_mode="turbo_fixed"), 1.15)
        self.assertEqual(self.patch(sampling_mode="manual", manual_shift=0.8), 0.8)


class IllustriousResolutionTests(unittest.TestCase):
    def test_outputs_width_and_height(self):
        self.assertEqual(pack.MooBoxIllustriousResolution.execute("Portrait 832 x 1216 (13:19)").result, (832, 1216))
        self.assertEqual(pack.MooBoxIllustriousResolution.execute("Landscape 1344 x 768 (7:4)").result, (1344, 768))
        self.assertEqual(pack.MooBoxIllustriousResolution.execute("Square 1024 x 1024 (1:1)").result, (1024, 1024))

    def test_unknown_label_raises(self):
        with self.assertRaises(KeyError):
            pack.MooBoxIllustriousResolution.execute("Square 512 x 512")


class PreviewImagesTests(unittest.TestCase):
    # Loads compare.py against the real ComfyUI API so the previews are really written.
    @classmethod
    def setUpClass(cls):
        add_comfy_to_path()
        spec = importlib.util.spec_from_file_location("moobox_test_compare", root / "compare.py")
        cls.compare = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.compare)
        cls.paths = importlib.import_module("folder_paths")
        cls.io = importlib.import_module("comfy_api.latest").io

    def test_schema_is_v3_output_node_with_autogrow_images(self):
        schema = self.compare.MooBoxPreviewImages.define_schema()
        self.assertEqual((schema.node_id, schema.category, schema.is_output_node, schema.outputs), ("MooBoxPreviewImages", "MooBox/Utility", True, []))
        self.assertIsInstance(schema.inputs[0], self.io.Autogrow.Input)
        template = schema.inputs[0].template
        self.assertIsInstance(template.input, self.io.Image.Input)
        self.assertEqual((template.prefix, template.min, template.max), ("image", 1, 100))
        switch = schema.inputs[1]
        self.assertIsInstance(switch, self.io.Boolean.Input)
        self.assertEqual((len(schema.inputs), switch.id, switch.display_name, switch.default), (2, "add_to_assets", "add to assets", False))

    def test_all_images_of_all_inputs_are_saved_in_input_order(self):
        first, second = torch.rand(2, 8, 8, 3), torch.rand(3, 16, 12, 3)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp, patch.object(self.paths, "temp_directory", temp):
            files = self.compare.MooBoxPreviewImages.execute({"image1": second, "image0": first}).ui["previews"]
            self.assertEqual([file["type"] for file in files], ["temp"] * 5)
            self.assertEqual(len({file["name"] for file in files}), 5)
            sizes = []
            for file in files:
                with Image.open(Path(temp, file["subfolder"], file["name"])) as image:
                    sizes.append(image.size)
        self.assertEqual(sizes, [(8, 8)] * 2 + [(12, 16)] * 3)

    def test_add_to_assets_also_returns_the_previews_as_images(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp, patch.object(self.paths, "temp_directory", temp):
            output = self.compare.MooBoxPreviewImages.execute({"image0": torch.rand(2, 8, 8, 3)}, add_to_assets=True).ui
        self.assertEqual(sorted(output), ["images", "previews"])
        self.assertEqual(len(output["previews"]), 2)
        self.assertEqual([file["filename"] for file in output["images"]], [file["name"] for file in output["previews"]])

    def test_single_image_node_saves_the_whole_batch_and_honours_the_toggle(self):
        schema = self.compare.MooBoxPreviewImage.define_schema()
        self.assertEqual((schema.node_id, schema.category, schema.is_output_node, schema.outputs), ("MooBoxPreviewImage", "MooBox/Utility", True, []))
        self.assertEqual([(item.id, type(item)) for item in schema.inputs], [("images", self.io.Image.Input), ("add_to_assets", self.io.Boolean.Input)])
        self.assertIs(schema.inputs[1].default, False)
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp, patch.object(self.paths, "temp_directory", temp):
            plain = self.compare.MooBoxPreviewImage.execute(torch.rand(3, 8, 12, 3)).ui
            assets = self.compare.MooBoxPreviewImage.execute(torch.rand(2, 8, 8, 3), add_to_assets=True).ui
        self.assertEqual((sorted(plain), len(plain["previews"]), plain["previews"][0]["type"]), (["previews"], 3, "temp"))
        self.assertEqual(sorted(assets), ["images", "previews"])
        self.assertEqual([file["filename"] for file in assets["images"]], [file["name"] for file in assets["previews"]])
        self.assertFalse(any("filename" in file for file in plain["previews"] + assets["previews"]))
