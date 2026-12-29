import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from comfy_support import add_comfy_to_path


class Output:
    def __init__(self, *result, ui=None):
        self.result = result
        self.ui = ui


root = Path(__file__).resolve().parents[1]
models = tempfile.mkdtemp()
package = types.ModuleType("moobox_loaders_pack")
package.__path__ = [str(root)]
native = types.ModuleType("nodes")
native.NODE_CLASS_MAPPINGS = {}
paths = types.ModuleType("folder_paths")
paths.get_filename_list = Mock()
paths.get_full_path_or_raise = Mock(side_effect=lambda folder, name: os.path.join(models, name))
api = types.ModuleType("comfy_api.latest")
api.io = types.SimpleNamespace(ComfyNode=object, NodeOutput=Output)
utils = types.ModuleType("comfy.utils")
sd = types.ModuleType("comfy.sd")
sd.load_diffusion_model = Mock()
comfy = types.ModuleType("comfy")
comfy.utils = utils
comfy.sd = sd
torch = types.ModuleType("torch")
torch.float8_e4m3fn, torch.float8_e5m2 = "float8_e4m3fn", "float8_e5m2"
with patch.dict(sys.modules, {"moobox_loaders_pack": package, "nodes": native, "folder_paths": paths, "comfy_api.latest": api, "comfy": comfy, "comfy.utils": utils, "comfy.sd": sd, "torch": torch}):
    spec = importlib.util.spec_from_file_location("moobox_loaders_pack.loaders", root / "loaders.py")
    loaders = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaders)

ADAPTER = "model.diffusion_model.llm_adapter.blocks.0.cross_attn.q_proj.weight"
BLOCK = "model.diffusion_model.blocks.0.mlp.layer1.weight"


def tearDownModule():
    shutil.rmtree(models)


def write_model(name, keys):
    header = json.dumps({key: {"dtype": "BF16", "shape": [4, 4], "data_offsets": [0, 0]} for key in keys}).encode()
    with open(os.path.join(models, name), "wb") as file:
        file.write(len(header).to_bytes(8, "little") + header)


def list_folders(**folders):
    paths.get_filename_list.side_effect = lambda folder: folders.get(folder, [])


def read_header(path):
    with open(path, "rb") as file:
        return file.read(int.from_bytes(file.read(8), "little"))


class ModelFilesTests(unittest.TestCase):
    def setUp(self):
        write_model("anima.safetensors", [BLOCK, ADAPTER])
        write_model("cosmos.safetensors", [BLOCK])
        with open(os.path.join(models, "broken.safetensors"), "wb") as file:
            file.write(b"\x01")
        with open(os.path.join(models, "old.ckpt"), "wb") as file:
            file.write(b"pickle")
        paths.get_filename_list.return_value = ["anima.safetensors", "cosmos.safetensors", "broken.safetensors", "old.ckpt"]
        paths.get_filename_list.side_effect = None
        loaders._headers.clear()
        header = patch.object(utils, "safetensors_header", Mock(side_effect=read_header), create=True)
        self.header = header.start()
        self.addCleanup(header.stop)

    def test_anima_is_read_from_the_header_and_cached_until_the_file_changes(self):
        self.assertTrue(loaders.anima_model("anima.safetensors"))
        self.assertTrue(loaders.anima_model("anima.safetensors"))
        self.assertEqual(loaders.anima_blocks(os.path.join(models, "anima.safetensors")), 1)
        self.assertEqual(self.header.call_count, 1)
        write_model("anima.safetensors", [BLOCK, "pad.weight", "more.weight"])
        self.assertFalse(loaders.anima_model("anima.safetensors"))
        self.assertEqual(self.header.call_count, 2)

    def test_other_and_unreadable_models_are_not_anima(self):
        self.assertFalse(loaders.anima_model("cosmos.safetensors"))
        self.assertFalse(loaders.anima_model("broken.safetensors"))
        self.assertFalse(loaders.anima_model("old.ckpt"))
        self.assertIsNone(loaders.anima_blocks(os.path.join(models, "old.ckpt")))

    def test_parts_of_each_prefix_family_and_model_only_files(self):
        files = {
            "sdxl.safetensors": ["model.diffusion_model.input_blocks.0.0.weight", "conditioner.embedders.0.transformer.text_model.final_layer_norm.weight", "first_stage_model.decoder.conv_in.weight"],
            "sd15.safetensors": ["model.diffusion_model.out.0.weight", "cond_stage_model.transformer.text_model.final_layer_norm.weight", "first_stage_model.encoder.conv_in.weight"],
            "bundled.safetensors": [BLOCK, ADAPTER, "text_encoders.qwen3_06b.transformer.model.norm.weight", "vae.decoder.head.0.gamma"],
            "te_only.safetensors": ["model.diffusion_model.x.weight", "text_encoder.encoder.final_layer_norm.weight"],
            "vae_only.safetensors": [BLOCK, ADAPTER, "first_stage_model.decoder.conv_in.weight"],
            "net.safetensors": ["net.blocks.0.mlp.layer1.weight", "net.llm_adapter.blocks.0.cross_attn.q_proj.weight"],
            "bare.safetensors": ["blocks.0.mlp.layer1.weight", "llm_adapter.blocks.0.cross_attn.q_proj.weight"],
            "sam3.safetensors": ["detector.backbone.vision_backbone.x.weight", "detector.backbone.language_backbone.encoder.x.weight"],
        }
        for name, keys in files.items():
            write_model(name, keys)
        # gone.safetensors is listed but deleted before its header is read: unknown, never an error.
        list_folders(diffusion_models=["u.safetensors"], checkpoints=[*files, "broken.safetensors", "old.ckpt", "gone.safetensors"])
        self.assertEqual({name: (info["text_encoder"], info["vae"]) for name in files if (info := loaders.checkpoint_info(name))}, {
            "sdxl.safetensors": (True, True), "sd15.safetensors": (True, True), "bundled.safetensors": (True, True),
            "te_only.safetensors": (True, False), "vae_only.safetensors": (False, True),
            "net.safetensors": (False, False), "bare.safetensors": (False, False), "sam3.safetensors": (True, False),
        })
        self.assertIsNone(loaders.checkpoint_info("gone.safetensors"))
        # Load Checkpoint: complete and unknown files; Load Combined: the checkpoints without a text encoder, after the diffusion models.
        self.assertEqual(loaders.checkpoint_options(), ["sdxl.safetensors", "sd15.safetensors", "bundled.safetensors", "broken.safetensors", "old.ckpt", "gone.safetensors"])
        self.assertEqual(loaders.unet_options(), ["u.safetensors", "checkpoints:vae_only.safetensors", "checkpoints:net.safetensors", "checkpoints:bare.safetensors"])

    def test_parts_are_cached_until_the_file_changes(self):
        write_model("ckpt.safetensors", [BLOCK])
        list_folders(diffusion_models=[], checkpoints=["ckpt.safetensors"])
        self.assertEqual((loaders.checkpoint_options(), loaders.unet_options()), ([], ["checkpoints:ckpt.safetensors"]))
        self.assertEqual((loaders.checkpoint_options(), loaders.unet_options()), ([], ["checkpoints:ckpt.safetensors"]))
        self.assertEqual(self.header.call_count, 1)
        write_model("ckpt.safetensors", [BLOCK, "vae.decoder.weight", "text_encoders.qwen.weight"])
        self.assertEqual((loaders.checkpoint_options(), loaders.unet_options()), (["ckpt.safetensors"], []))
        self.assertEqual(self.header.call_count, 2)

    def test_unknown_files_have_no_parts(self):
        self.assertIsNone(loaders.header_info(os.path.join(models, "old.ckpt")))
        self.assertIsNone(loaders.header_info(os.path.join(models, "broken.safetensors")))
        self.header.assert_called_once()

    def test_combined_names_resolve_in_both_folders(self):
        list_folders(diffusion_models=["cosmos.safetensors", "checkpoints:odd.safetensors"], checkpoints=["anima.safetensors", "odd.safetensors"])
        self.assertEqual(loaders.unet_options(), ["cosmos.safetensors", "checkpoints:odd.safetensors", "checkpoints:anima.safetensors"])
        self.assertEqual(loaders.checkpoint_entry("checkpoints:anima.safetensors"), "anima.safetensors")
        self.assertIsNone(loaders.checkpoint_entry("cosmos.safetensors"))
        # An old diffusion_models value keeps its meaning, even one that starts with the prefix.
        self.assertIsNone(loaders.checkpoint_entry("checkpoints:odd.safetensors"))
        loaders.unet_path("cosmos.safetensors")
        loaders.unet_path("checkpoints:anima.safetensors")
        self.assertEqual(paths.get_full_path_or_raise.call_args_list[-2:], [(("diffusion_models", "cosmos.safetensors"),), (("checkpoints", "anima.safetensors"),)])
        for name in ("checkpoints:cosmos.safetensors", "checkpoints:..\\secret.safetensors", "anima.safetensors"):
            with self.assertRaises(ValueError, msg=name):
                loaders.unet_path(name)

    def test_anima_is_read_for_a_checkpoint_entry(self):
        list_folders(diffusion_models=["cosmos.safetensors"], checkpoints=["anima.safetensors", "cosmos.safetensors"])
        self.assertTrue(loaders.anima_model("checkpoints:anima.safetensors"))
        self.assertFalse(loaders.anima_model("checkpoints:cosmos.safetensors"))

    def test_only_listed_names_in_known_folders_resolve(self):
        self.assertEqual(loaders.model_path("diffusion_models", "anima.safetensors"), os.path.join(models, "anima.safetensors"))
        for folder, name in (("loras", "anima.safetensors"), ("unet", "anima.safetensors"), ("diffusion_models", "..\\secret.safetensors"), ("checkpoints", "missing.safetensors")):
            with self.assertRaises(ValueError, msg=(folder, name)):
                loaders.model_path(folder, name)


class ExecuteTests(unittest.TestCase):
    def setUp(self):
        paths.get_filename_list.side_effect = None
        native.CheckpointLoaderSimple = Mock()
        native.CheckpointLoaderSimple.return_value.load_checkpoint = Mock(return_value=("model", "clip", "vae"))
        native.UNETLoader = Mock()
        native.UNETLoader.return_value.load_unet = Mock(return_value=("unet",))
        native.CLIPLoader = Mock()
        native.CLIPLoader.return_value.load_clip = Mock(return_value=("clip",))
        native.VAELoader = Mock()
        native.VAELoader.return_value.load_vae = Mock(return_value=("vae",))
        aura = Mock()
        aura.return_value.patch_aura = Mock(return_value=("patched",))
        native.NODE_CLASS_MAPPINGS["ModelSamplingAuraFlow"] = aura
        self.aura = aura.return_value.patch_aura

    def test_checkpoint_and_diffusion_model_delegate_to_the_native_loaders(self):
        self.assertEqual(loaders.MooBoxCheckpointLoader.execute("a.safetensors").result, ("model", "clip", "vae"))
        native.CheckpointLoaderSimple.return_value.load_checkpoint.assert_called_once_with("a.safetensors")
        self.assertEqual(loaders.MooBoxDiffusionModelLoader.execute("u.safetensors", "fp8_e4m3fn").result, ("unet",))
        native.UNETLoader.return_value.load_unet.assert_called_once_with("u.safetensors", "fp8_e4m3fn")

    def test_combined_patches_only_what_the_server_reads_as_anima(self):
        with patch.object(loaders, "anima_model", Mock(return_value=True)):
            output = loaders.MooBoxCombinedLoader.execute("anima.safetensors", "default", "qwen.safetensors", "stable_diffusion", "vae.safetensors", "cpu", 2.5, "img_to_img_velocity")
        self.assertEqual(output.result, ("patched", "clip", "vae"))
        self.aura.assert_called_once_with("unet", 2.5, "img_to_img_velocity")
        native.CLIPLoader.return_value.load_clip.assert_called_once_with("qwen.safetensors", "stable_diffusion", "cpu")
        native.VAELoader.return_value.load_vae.assert_called_once_with("vae.safetensors")

    def test_combined_loads_the_diffusion_model_of_a_checkpoint_entry(self):
        list_folders(diffusion_models=["u.safetensors"], checkpoints=["Anima\\a.safetensors"])
        sd.load_diffusion_model.reset_mock()
        sd.load_diffusion_model.return_value = "ckpt unet"
        with patch.object(loaders, "anima_model", Mock(return_value=True)) as anima:
            output = loaders.MooBoxCombinedLoader.execute("checkpoints:Anima\\a.safetensors", "fp8_e4m3fn_fast", "qwen.safetensors", "stable_diffusion", "vae.safetensors")
        self.assertEqual(output.result, ("patched", "clip", "vae"))
        sd.load_diffusion_model.assert_called_once_with(os.path.join(models, "Anima\\a.safetensors"), model_options={"dtype": "float8_e4m3fn", "fp8_optimizations": True})
        native.UNETLoader.return_value.load_unet.assert_not_called()
        anima.assert_called_once_with("checkpoints:Anima\\a.safetensors")
        self.aura.assert_called_once_with("ckpt unet", 1.73, "flow")
        with patch.object(loaders, "anima_model", Mock(return_value=False)):
            loaders.MooBoxCombinedLoader.execute("checkpoints:Anima\\a.safetensors", "default", "qwen.safetensors", "stable_diffusion", "vae.safetensors")
        self.assertEqual(sd.load_diffusion_model.call_args.kwargs, {"model_options": {}})

    def test_combined_keeps_loading_old_diffusion_model_values_natively(self):
        list_folders(diffusion_models=["u.safetensors"], checkpoints=["u.safetensors"])
        sd.load_diffusion_model.reset_mock()
        with patch.object(loaders, "anima_model", Mock(return_value=False)):
            self.assertEqual(loaders.MooBoxCombinedLoader.execute("u.safetensors", "fp8_e5m2", "t5.safetensors", "flux", "ae.safetensors").result, ("unet", "clip", "vae"))
        native.UNETLoader.return_value.load_unet.assert_called_once_with("u.safetensors", "fp8_e5m2")
        sd.load_diffusion_model.assert_not_called()

    def test_combined_ignores_shift_and_sampling_for_other_models_and_api_defaults(self):
        with patch.object(loaders, "anima_model", Mock(return_value=False)):
            output = loaders.MooBoxCombinedLoader.execute("flux.safetensors", "default", "t5.safetensors", "flux2", "ae.safetensors", shift=9.0)
        self.assertEqual(output.result, ("unet", "clip", "vae"))
        self.aura.assert_not_called()
        native.CLIPLoader.return_value.load_clip.assert_called_once_with("t5.safetensors", "flux2", "default")
        with patch.object(loaders, "anima_model", Mock(return_value=True)):
            loaders.MooBoxCombinedLoader.execute("anima.safetensors", "default", "qwen.safetensors", "stable_diffusion", "vae.safetensors")
        self.aura.assert_called_once_with("unet", 1.73, "flow")


class SchemaTests(unittest.TestCase):
    # Loads loaders.py against the real ComfyUI API: the model fields stay COMBO inputs, so ComfyUI validates them as usual.
    @classmethod
    def setUpClass(cls):
        add_comfy_to_path()
        real_package = types.ModuleType("moobox_real_pack")
        real_package.__path__ = [str(root)]
        with patch.dict(sys.modules, {"moobox_real_pack": real_package}):
            spec = importlib.util.spec_from_file_location("moobox_real_pack.loaders", root / "loaders.py")
            cls.loaders = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.loaders)

    def test_inputs_types_and_advanced_fields(self):
        info = {}
        for node in (self.loaders.MooBoxCheckpointLoader, self.loaders.MooBoxDiffusionModelLoader, self.loaders.MooBoxCombinedLoader):
            schema = node.define_schema()
            info[schema.node_id] = {item.id: item for item in schema.inputs}
            self.assertEqual(schema.category, "MooBox/Loaders")
        combined = info["MooBoxCombinedLoader"]
        self.assertEqual(list(combined), ["unet_name", "weight_dtype", "clip_name", "type", "vae_name", "device", "shift", "sampling"])
        for node_id, field in (("MooBoxCheckpointLoader", "ckpt_name"), ("MooBoxDiffusionModelLoader", "unet_name"), ("MooBoxCombinedLoader", "unet_name")):
            item = info[node_id][field]
            self.assertEqual(item.get_io_type(), "COMBO", node_id)
            self.assertEqual(item.as_dict()["widgetType"], "MOOBOX_MODEL")
        self.assertEqual(info["MooBoxCheckpointLoader"]["ckpt_name"].as_dict()["modelFolder"], "checkpoints")
        self.assertEqual({name for name, item in combined.items() if item.advanced}, {"weight_dtype", "type", "device", "sampling"})
        self.assertTrue(info["MooBoxDiffusionModelLoader"]["weight_dtype"].advanced)
        self.assertEqual((combined["shift"].default, combined["sampling"].default, combined["sampling"].options), (1.73, "flow", ["flow", "img_to_img_velocity"]))


if __name__ == "__main__":
    unittest.main()
