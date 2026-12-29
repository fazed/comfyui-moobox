import importlib.util
import inspect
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
sd.detect_te_model = Mock(return_value=None)
comfy = types.ModuleType("comfy")
comfy.utils = utils
comfy.sd = sd
torch = types.ModuleType("torch")
torch.float8_e4m3fn, torch.float8_e5m2 = "float8_e4m3fn", "float8_e5m2"
torch.device = lambda name: f"device {name}"
expanded = types.ModuleType("moobox_loaders_pack.anima_expanded")
STAND_INS = {"moobox_loaders_pack": package, "moobox_loaders_pack.anima_expanded": expanded, "nodes": native, "folder_paths": paths, "comfy_api.latest": api, "comfy": comfy, "comfy.utils": utils, "comfy.sd": sd, "torch": torch}
with patch.dict(sys.modules, STAND_INS):
    spec = importlib.util.spec_from_file_location("moobox_loaders_pack.loaders", root / "loaders.py")
    loaders = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaders)
real_header_info = loaders.header_info

ADAPTER = "model.diffusion_model.llm_adapter.blocks.0.cross_attn.q_proj.weight"
BLOCK = "model.diffusion_model.blocks.0.mlp.layer1.weight"
BUNDLE = {"net.anima_v2_connector.query_tokens": {"dtype": "BF16", "shape": [64, 4], "data_offsets": [0, 0]}, "net.blocks.0.mlp.layer1.weight": {},
          "net.llm_adapter.blocks.0.cross_attn.q_proj.weight": {}, "__metadata__": {"architecture": "anima_3_8b_semantic_connector_v2_bundle", "anima_v2_bundle_format": "1"}}


def tearDownModule():
    shutil.rmtree(models)


def write_model(name, keys):
    write_header(name, {key: {"dtype": "BF16", "shape": [4, 4], "data_offsets": [0, 0]} for key in keys})


def write_header(name, tensors):
    header = json.dumps(tensors).encode()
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
        self.assertEqual({name: (info["text_encoder"], info["vae"]) for name in files if (info := loaders.listed_info("checkpoints", name))}, {
            "sdxl.safetensors": (True, True), "sd15.safetensors": (True, True), "bundled.safetensors": (True, True),
            "te_only.safetensors": (True, False), "vae_only.safetensors": (False, True),
            "net.safetensors": (False, False), "bare.safetensors": (False, False), "sam3.safetensors": (True, False),
        })
        self.assertIsNone(loaders.listed_info("checkpoints", "gone.safetensors"))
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

    def test_connector_and_kind_come_from_the_same_single_read(self):
        write_header("bundle.safetensors", BUNDLE)
        path = os.path.join(models, "bundle.safetensors")
        for _ in range(2):
            self.assertEqual(loaders.header_info(path), {"blocks": 1, "connector": "v2", "kind": "other", "label": None, "precision": "bf16", "text_encoder": False, "vae": False})
            self.assertEqual(loaders.anima_blocks(path), 1)
        self.assertEqual(self.header.call_count, 1)

    def test_a_v2_connector_is_unsupported_without_the_code_that_runs_it(self):
        write_header("bundle.safetensors", BUNDLE)
        write_header("plain.safetensors", {"net.blocks.0.mlp.layer1.weight": {}})
        with patch.object(loaders, "anima_expanded", None):
            self.assertEqual([loaders.header_info(os.path.join(models, name))["connector"] for name in ("bundle.safetensors", "plain.safetensors")], ["unsupported", None])

    def test_a_header_with_entries_that_are_no_tensors_is_unknown(self):
        for entries in ({"model.layers.0.self_attn.q_norm.weight": 1}, {"__metadata__": None}):
            write_header("odd.safetensors", entries)
            loaders._headers.clear()
            self.assertIsNone(loaders.header_info(os.path.join(models, "odd.safetensors")))

    def test_component_files_hold_the_kind_of_every_name_load_combined_lists(self):
        write_header("qwen3.safetensors", {"model.layers.0.post_attention_layernorm.weight": {"shape": [1024]}, "model.layers.0.self_attn.q_norm.weight": {"shape": [128]}})
        write_header("qwen_vae.safetensors", {"decoder.middle.0.residual.0.gamma": {"shape": [384, 1, 1, 1]}, "conv2.weight": {"shape": [16, 16, 1, 1, 1]}})
        list_folders(text_encoders=["qwen3.safetensors", "cosmos.safetensors", "broken.safetensors", "old.ckpt"], vae=["qwen_vae.safetensors"])

        def full_path(folder, name):
            if name not in paths.get_filename_list(folder):
                raise FileNotFoundError(name)
            return os.path.join(models, name)

        native.VAELoader = types.SimpleNamespace(vae_list=lambda loader: [*paths.get_filename_list("vae"), "taef1", "pixel_space"])
        with patch.object(paths, "get_full_path_or_raise", Mock(side_effect=full_path)):
            for _ in range(2):
                self.assertEqual(loaders.component_files("Anima"), {
                    "text_encoder": {"wanted": "qwen3_06b", "label": "Qwen3 0.6B",
                                     "files": {"qwen3.safetensors": "qwen3_06b", "cosmos.safetensors": "other", "broken.safetensors": None, "old.ckpt": None}},
                    "vae": {"wanted": "wan21_vae", "label": "Qwen Image VAE", "files": {"qwen_vae.safetensors": "wan21_vae", "taef1": None, "pixel_space": None}},
                    "connector_encoder": {"wanted": "qwen35_4b", "label": "Qwen3.5 4B",
                                          "files": {"qwen3.safetensors": "qwen3_06b", "cosmos.safetensors": "other", "broken.safetensors": None, "old.ckpt": None}},
                })
        # The three readable files and the broken one, each opened once over both calls.
        self.assertEqual(self.header.call_count, 4)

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

    def test_anima_sizes_name_only_the_anima_models_a_loader_lists(self):
        def anima(name, blocks, *more):
            write_model(name, [f"model.diffusion_model.blocks.{index}.mlp.layer1.weight" for index in range(blocks)] + [ADAPTER, *more])

        anima("two.safetensors", 28)
        anima("thirty.safetensors", 30)
        anima("bare.safetensors", 52)
        anima("full.safetensors", 40, "text_encoders.qwen.weight", "vae.decoder.weight")
        # gone.safetensors is listed but deleted.
        list_folders(diffusion_models=["two.safetensors", "thirty.safetensors", "cosmos.safetensors", "broken.safetensors", "gone.safetensors"], checkpoints=["bare.safetensors", "full.safetensors", "old.ckpt"])
        folder = {"two.safetensors": "2B", "thirty.safetensors": None}
        self.assertEqual(loaders.anima_sizes("diffusion_models"), folder)
        self.assertEqual(loaders.anima_sizes("checkpoints"), {"full.safetensors": "2.9B"})
        self.assertEqual(loaders.anima_sizes(None), {**folder, "checkpoints:bare.safetensors": "3.8B"})
        with self.assertRaises(ValueError):
            loaders.anima_sizes("loras")

    def test_component_labels_name_the_kind_and_precision_of_every_listed_file(self):
        norm, head = "model.layers.0.post_attention_layernorm.weight", "encoder.block.23.layer.1.DenseReluDense.wi_1.weight"
        write_header("label_qwen3.safetensors", {norm: {"dtype": "BF16", "shape": [1024]}, "model.layers.0.self_attn.q_norm.weight": {"dtype": "BF16", "shape": [128]}})
        write_header("label_t5.safetensors", {head: {"dtype": "F8_E4M3", "shape": [10240, 4096]}, "a.scale": {"dtype": "F32", "shape": []}, "b.scale": {"dtype": "F32", "shape": [1]}})
        write_header("label_ae.safetensors", {"decoder.conv_in.weight": {"dtype": "F32", "shape": [512, 16, 3, 3]}})
        list_folders(text_encoders=["label_qwen3.safetensors", "label_t5.safetensors", "cosmos.safetensors", "broken.safetensors", "old.ckpt", "gone.safetensors"], vae=["label_ae.safetensors"])
        native.VAELoader = types.SimpleNamespace(vae_list=lambda loader: [*paths.get_filename_list("vae"), "pixel_space"])
        # As ComfyUI's own: keys and the first dimension of a shape.
        detect = lambda tensors: types.SimpleNamespace(name="T5_XXL") if head in tensors and tensors[head].shape[0] == 10240 else None
        unknown = {"kind": None, "precision": None}
        with patch.object(sd, "detect_te_model", detect):
            for _ in range(2):
                self.assertEqual(loaders.component_labels("text_encoders"), {
                    "label_qwen3.safetensors": {"kind": "Qwen3 0.6B", "precision": "bf16"}, "label_t5.safetensors": {"kind": "T5 XXL", "precision": "fp8"},
                    "cosmos.safetensors": {"kind": None, "precision": "bf16"}, "broken.safetensors": unknown, "old.ckpt": unknown, "gone.safetensors": unknown})
                self.assertEqual(loaders.component_labels("vae"), {"label_ae.safetensors": {"kind": "Flux / SD3", "precision": "fp32"}, "pixel_space": unknown})
        # The four readable files and the broken one, each opened once.
        self.assertEqual(self.header.call_count, 5)
        for folder in ("loras", "diffusion_models", None):
            with self.assertRaises(ValueError):
                loaders.component_labels(folder)

    def test_the_llama_that_comfyui_falls_back_to_has_a_label_only_at_its_own_width(self):
        with patch.object(sd, "detect_te_model", lambda tensors: types.SimpleNamespace(name="LLAMA3_8")):
            for width, label in ((4096, "Llama 3 8B"), (2304, None)):
                write_header(f"label_llama_{width}.safetensors", {"model.layers.0.post_attention_layernorm.weight": {"dtype": "F16", "shape": [width]}})
                list_folders(text_encoders=[f"label_llama_{width}.safetensors"])
                self.assertEqual(loaders.component_labels("text_encoders")[f"label_llama_{width}.safetensors"]["kind"], label)

    def test_a_detection_that_reads_the_contents_of_a_tensor_gives_no_label(self):
        write_header("label_new.safetensors", {"a.weight": {"dtype": "F16", "shape": [4]}, "empty.weight": {"dtype": "F16", "shape": []}})
        for detect in (lambda tensors: tensors["a.weight"].sum(), lambda tensors: tensors["a.weight"][0], lambda tensors: tensors["empty.weight"].shape[0], lambda tensors: tensors["gone.weight"]):
            loaders._headers.clear()
            list_folders(text_encoders=["label_new.safetensors"])
            with patch.object(sd, "detect_te_model", detect):
                self.assertEqual(loaders.component_labels("text_encoders"), {"label_new.safetensors": {"kind": None, "precision": "fp16"}})

    def test_only_listed_names_in_known_folders_resolve(self):
        self.assertEqual(loaders.model_path("diffusion_models", "anima.safetensors"), os.path.join(models, "anima.safetensors"))
        for folder, name in (("loras", "anima.safetensors"), ("unet", "anima.safetensors"), ("diffusion_models", "..\\secret.safetensors"), ("checkpoints", "missing.safetensors")):
            with self.assertRaises(ValueError, msg=(folder, name)):
                loaders.model_path(folder, name)


    def test_a_saved_folder_of_another_system_resolves_to_the_listed_name(self):
        list_folders(diffusion_models=["Linux/anima.safetensors", "a/dup.safetensors", "b/dup.safetensors"], checkpoints=["Here/cosmos.safetensors"], text_encoders=["q/anima.safetensors"])
        self.assertEqual(loaders.combined_name("Windows\\anima.safetensors"), "Linux/anima.safetensors")
        self.assertEqual(loaders.combined_name("checkpoints:Windows\\cosmos.safetensors"), "checkpoints:Here/cosmos.safetensors")
        self.assertEqual(loaders.model_path("diffusion_models", "Windows\\anima.safetensors"), os.path.join(models, "Linux/anima.safetensors"))
        self.assertEqual(loaders.unet_path("checkpoints:Windows\\cosmos.safetensors"), os.path.join(models, "Here/cosmos.safetensors"))
        self.assertEqual(loaders.text_encoder_path("Windows\\anima.safetensors"), os.path.join(models, "q/anima.safetensors"))
        with self.assertRaisesRegex(ValueError, "ambiguous.*a/dup.safetensors, b/dup.safetensors"):
            loaders.unet_path("Windows\\dup.safetensors")


class ValidateTests(unittest.TestCase):
    def setUp(self):
        list_folders(diffusion_models=["Here/u.safetensors", "a/dup.safetensors", "b/dup.safetensors"], checkpoints=["Here/full.safetensors", "Here/bare.safetensors", "Here/old.ckpt"],
                     text_encoders=["Here/q.safetensors", "Here/q35.safetensors"], vae=["Here/v.safetensors"])
        native.VAELoader = types.SimpleNamespace(vae_list=lambda loader: [*paths.get_filename_list("vae"), "pixel_space"])
        parts = {"Here/full.safetensors": {"text_encoder": True, "vae": True}, "Here/bare.safetensors": {"text_encoder": False, "vae": False}}
        info = patch.object(loaders, "listed_info", lambda folder, name: parts.get(name))
        info.start()
        self.addCleanup(info.stop)
        self.names = {"unet_name": "Win\\u.safetensors", "clip_name": "Win\\q.safetensors", "vae_name": "Win\\v.safetensors", "qwen35_name": "Win\\q35.safetensors"}

    def test_a_folder_that_does_not_exist_here_is_accepted(self):
        for name in ("Here/full.safetensors", "Win\\full.safetensors", "Win\\old.ckpt"):
            self.assertIs(loaders.MooBoxCheckpointLoader.validate_inputs(name), True, name)
        self.assertIs(loaders.MooBoxDiffusionModelLoader.validate_inputs("Win\\u.safetensors"), True)
        self.assertIs(loaders.MooBoxCombinedLoader.validate_inputs(**self.names), True)
        for change in ({"unet_name": "checkpoints:Win\\bare.safetensors"}, {"vae_name": "pixel_space"}, {"qwen35_name": "none"}):
            self.assertIs(loaders.MooBoxCombinedLoader.validate_inputs(**{**self.names, **change}), True, change)

    def test_none_or_several_files_are_an_error_that_names_the_field(self):
        self.assertEqual(loaders.MooBoxCheckpointLoader.validate_inputs("Win\\gone.safetensors"), "ckpt_name: model 'Win\\gone.safetensors' not found in ComfyUI's model folders.")
        self.assertEqual(loaders.MooBoxDiffusionModelLoader.validate_inputs("Win\\dup.safetensors"),
                         "unet_name: model 'Win\\dup.safetensors' is ambiguous, use a folder-qualified name: a/dup.safetensors, b/dup.safetensors")
        for field in self.names:
            self.assertRegex(loaders.MooBoxCombinedLoader.validate_inputs(**{**self.names, field: "gone.safetensors"}), f"^{field}: model 'gone.safetensors' not found[^;]*$")
        both = loaders.MooBoxCombinedLoader.validate_inputs(**{**self.names, "clip_name": "x", "vae_name": "y"})
        self.assertRegex(both, "^clip_name: .*; vae_name: ")

    def test_a_checkpoint_the_loader_does_not_list_stays_refused(self):
        self.assertEqual(loaders.MooBoxCheckpointLoader.validate_inputs("Win\\bare.safetensors"), "ckpt_name: Not in the model list: Here/bare.safetensors")
        self.assertEqual(loaders.MooBoxCombinedLoader.validate_inputs(**{**self.names, "unet_name": "checkpoints:Win\\full.safetensors"}),
                         "unet_name: Not in the model list: checkpoints:Here/full.safetensors")

    def test_linked_and_absent_fields_are_not_judged(self):
        self.assertIs(loaders.MooBoxCheckpointLoader.validate_inputs(None), True)
        self.assertIs(loaders.MooBoxCombinedLoader.validate_inputs(unet_name="Win\\u.safetensors", clip_name=None, qwen35_name=None), True)


class ExecuteTests(unittest.TestCase):
    def setUp(self):
        list_folders(checkpoints=["a.safetensors"], diffusion_models=["u.safetensors", "anima.safetensors", "flux.safetensors"], vae=["vae.safetensors", "ae.safetensors", "qwen_vae.safetensors", "sdxl.safetensors"],
                     text_encoders=["qwen.safetensors", "t5.safetensors", "q35.safetensors", "unknown.gguf"])
        native.CheckpointLoaderSimple = Mock()
        native.CheckpointLoaderSimple.return_value.load_checkpoint = Mock(return_value=("model", "clip", "vae"))
        native.UNETLoader = Mock()
        native.UNETLoader.return_value.load_unet = Mock(return_value=("unet",))
        native.CLIPLoader = Mock()
        native.CLIPLoader.return_value.load_clip = Mock(return_value=("clip",))
        native.VAELoader = Mock()
        native.VAELoader.vae_list = lambda loader: [*paths.get_filename_list("vae"), "pixel_space"]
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

    def test_the_native_loaders_get_the_listed_names(self):
        list_folders(checkpoints=["Here/c.safetensors"], diffusion_models=["Here/u.safetensors"], text_encoders=["Here/q.safetensors", "Here/q35.safetensors"], vae=["Here/v.safetensors"])
        loaders.MooBoxCheckpointLoader.execute("Win\\c.safetensors")
        native.CheckpointLoaderSimple.return_value.load_checkpoint.assert_called_once_with("Here/c.safetensors")
        loaders.MooBoxDiffusionModelLoader.execute("Win\\u.safetensors", "default")
        native.UNETLoader.return_value.load_unet.assert_called_once_with("Here/u.safetensors", "default")
        fields = ("default", "Win\\q.safetensors", "flux", "Win\\v.safetensors")
        with patch.object(loaders, "anima_model", Mock(return_value=True)), patch.object(loaders, "log_misfits") as misfits, patch.object(loaders, "runs_connector", Mock(return_value=False)) as connector:
            loaders.MooBoxCombinedLoader.execute("Win\\u.safetensors", *fields, qwen35_name="Win\\q35.safetensors")
            connector.assert_called_once_with("Here/u.safetensors", "Here/q.safetensors", "Here/q35.safetensors")
            misfits.assert_called_once_with("Anima", "Here/q.safetensors", "Here/v.safetensors")
            sd.load_diffusion_model.reset_mock()
            loaders.MooBoxCombinedLoader.execute("checkpoints:Win\\c.safetensors", *fields)
        sd.load_diffusion_model.assert_called_once_with(os.path.join(models, "Here/c.safetensors"), model_options={})
        self.assertEqual(native.UNETLoader.return_value.load_unet.call_args.args, ("Here/u.safetensors", "default"))
        native.CLIPLoader.return_value.load_clip.assert_called_with("Here/q.safetensors", "flux", "default")
        native.VAELoader.return_value.load_vae.assert_called_with("Here/v.safetensors")

    def test_combined_patches_only_what_the_server_reads_as_anima(self):
        with patch.object(loaders, "anima_model", Mock(return_value=True)):
            output = loaders.MooBoxCombinedLoader.execute("anima.safetensors", "default", "qwen.safetensors", "stable_diffusion", "vae.safetensors", "cpu", 2.5, "img_to_img_velocity")
        self.assertEqual(output.result, ("patched", "clip", "vae"))
        self.aura.assert_called_once_with("unet", 2.5, "img_to_img_velocity")
        native.CLIPLoader.return_value.load_clip.assert_called_once_with("qwen.safetensors", "stable_diffusion", "cpu")
        native.VAELoader.return_value.load_vae.assert_called_once_with("vae.safetensors")

    def test_combined_loads_the_diffusion_model_of_a_checkpoint_entry(self):
        list_folders(diffusion_models=["u.safetensors"], checkpoints=["Anima\\a.safetensors"], text_encoders=["qwen.safetensors"], vae=["vae.safetensors"])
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
        list_folders(diffusion_models=["u.safetensors"], checkpoints=["u.safetensors"], text_encoders=["t5.safetensors"], vae=["ae.safetensors"])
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

    def test_combined_logs_one_line_for_files_that_are_known_not_to_fit_anima(self):
        kinds = {"qwen.safetensors": "qwen3_06b", "q35.safetensors": "qwen35_4b", "qwen_vae.safetensors": "wan21_vae", "sdxl.safetensors": "other"}

        def run(clip_name, vae_name, anima=True):
            info = Mock(side_effect=lambda folder, name: {"kind": kinds[name]} if name in kinds else None)
            with patch.object(loaders, "anima_model", Mock(return_value=anima)), patch.object(loaders, "listed_info", info), patch.object(loaders.logging, "warning") as warning:
                output = loaders.MooBoxCombinedLoader.execute("u.safetensors", "default", clip_name, "stable_diffusion", vae_name)
            self.assertEqual(output.result, ("patched" if anima else "unet", "clip", "vae"))
            return [call.args[0] % call.args[1:] for call in warning.call_args_list]

        self.assertEqual(run("q35.safetensors", "sdxl.safetensors"),
                         ["MooBox Load Combined: does not fit Anima: q35.safetensors (needs Qwen3 0.6B), sdxl.safetensors (needs Qwen Image VAE)"])
        self.assertEqual(run("qwen.safetensors", "sdxl.safetensors"), ["MooBox Load Combined: does not fit Anima: sdxl.safetensors (needs Qwen Image VAE)"])
        self.assertEqual(run("qwen.safetensors", "qwen_vae.safetensors"), [])
        self.assertEqual(run("unknown.gguf", "pixel_space"), [])
        self.assertEqual(run("q35.safetensors", "sdxl.safetensors", anima=False), [])


class ConnectorTests(unittest.TestCase):
    MODELS = {"bundle.safetensors": "v2", "plain.safetensors": None, "merged.safetensors": "unverified", "int8.safetensors": "quantised"}
    ENCODERS = {"qwen3.safetensors": "qwen3_06b", "q35.safetensors": "qwen35_4b", "q08.safetensors": "qwen35_08b", "t5.safetensors": "other"}

    def setUp(self):
        ExecuteTests.setUp(self)
        list_folders(diffusion_models=[*self.MODELS, "model.gguf"], checkpoints=["bundle.safetensors"], text_encoders=[*self.ENCODERS, "broken.safetensors"])
        infos = {**{name: {"blocks": 52, "connector": connector, "kind": "other"} for name, connector in self.MODELS.items()},
                 **{name: {"blocks": None, "connector": None, "kind": kind} for name, kind in self.ENCODERS.items()}}
        self.header_info = Mock(side_effect=lambda path: infos.get(os.path.basename(path)))
        self.add, self.load = Mock(return_value="connected"), Mock(return_value="double clip")
        for name, mock in (("header_info", self.header_info), ("anima_expanded", types.SimpleNamespace(add_connector=self.add, load_expanded_clip=self.load))):
            patcher = patch.object(loaders, name, mock)
            patcher.start()
            self.addCleanup(patcher.stop)

    def run_node(self, unet_name="bundle.safetensors", clip_name="qwen3.safetensors", *more, **options):
        """The outputs and the log lines, without those about the VAE."""
        with patch.object(loaders.logging, "warning") as warning:
            output = loaders.MooBoxCombinedLoader.execute(unet_name, "default", clip_name, "stable_diffusion", "pixel_space", *more, **options)
        return output.result, [call.args[0] % call.args[1:] for call in warning.call_args_list]

    def assertNative(self, result, clip_name="qwen3.safetensors"):
        self.assertEqual(result, ("patched", "clip", "vae"))
        native.CLIPLoader.return_value.load_clip.assert_called_with(clip_name, "stable_diffusion", "default")
        self.add.assert_not_called()
        self.load.assert_not_called()

    def test_without_the_field_or_with_none_the_native_path_runs(self):
        for more in ((), ("default", 1.73, "flow"), ("default", 1.73, "flow", "none")):
            result, lines = self.run_node("bundle.safetensors", "qwen3.safetensors", *more)
            self.assertNative(result)
            self.assertEqual(lines, [])
        self.assertNotIn("q35.safetensors", [os.path.basename(call.args[0]) for call in self.header_info.call_args_list])

    def test_a_model_without_a_usable_connector_ignores_the_encoder(self):
        for name in ("plain.safetensors", "merged.safetensors", "int8.safetensors"):
            result, lines = self.run_node(name, qwen35_name="q35.safetensors")
            self.assertNative(result)
            self.assertEqual(lines, ["MooBox Load Combined: q35.safetensors is not used, the model has no Qwen3.5 connector that can run here"], name)
        result, lines = self.run_node("model.gguf", qwen35_name="t5.safetensors")
        self.assertEqual((result, len(lines)), (("unet", "clip", "vae"), 1))
        self.assertFalse({"q35.safetensors", "t5.safetensors"} & {os.path.basename(call.args[0]) for call in self.header_info.call_args_list})

    def test_without_the_code_that_runs_it_the_connector_is_not_used(self):
        write_header("bundle.safetensors", BUNDLE)
        self.addCleanup(os.remove, os.path.join(models, "bundle.safetensors"))
        loaders._headers.clear()
        infos = self.header_info.side_effect
        self.header_info.side_effect = lambda path: real_header_info(path) if path.endswith("bundle.safetensors") else infos(path)
        with patch.object(loaders, "anima_expanded", None), patch.object(utils, "safetensors_header", read_header, create=True):
            result, lines = self.run_node(qwen35_name="q35.safetensors")
        self.assertNative(result)
        self.assertEqual(lines, ["MooBox Load Combined: q35.safetensors is not used, the model has no Qwen3.5 connector that can run here"])

    def test_the_pack_loads_when_the_code_for_the_connector_is_missing(self):
        # anima_expanded.py itself runs here, on a comfy without the modules it imports.
        with patch.dict(sys.modules, STAND_INS), patch.object(loaders.logging, "warning") as warning:
            del sys.modules["moobox_loaders_pack.anima_expanded"]
            spec = importlib.util.spec_from_file_location("moobox_loaders_pack.old_comfy_loaders", root / "loaders.py")
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
        self.assertIsNone(module.anima_expanded)
        warning.assert_called_once()
        self.assertTrue(warning.call_args.args[0].startswith("MooBox: the Qwen3.5 connector is off"))
        # After a test module that loaded the real ComfyUI, the import gets as far as the stand-in torch.
        self.assertIsInstance(warning.call_args.args[1], (ImportError, AttributeError))

    def test_a_file_that_is_no_qwen35_4b_encoder_is_an_error_before_anything_loads(self):
        for name in ("q08.safetensors", "t5.safetensors", "qwen3.safetensors", "broken.safetensors"):
            with self.assertRaisesRegex(ValueError, f"^{name} is not a Qwen3.5 4B encoder"):
                self.run_node(qwen35_name=name)
        native.UNETLoader.return_value.load_unet.assert_not_called()

    def test_the_connector_needs_qwen3_06b_as_text_encoder(self):
        result, lines = self.run_node(clip_name="broken.safetensors", qwen35_name="q35.safetensors")
        self.assertNative(result, "broken.safetensors")
        off = "MooBox Load Combined: the Qwen3.5 connector is not used, it needs Qwen3 0.6B as text encoder instead of "
        self.assertEqual(lines, [off + "broken.safetensors"])
        result, lines = self.run_node(clip_name="t5.safetensors", qwen35_name="q35.safetensors")
        self.assertNative(result, "t5.safetensors")
        self.assertEqual(lines, [off + "t5.safetensors", "MooBox Load Combined: does not fit Anima: t5.safetensors (needs Qwen3 0.6B)"])

    def test_the_connector_and_both_encoders_are_loaded(self):
        encoders = [os.path.join(models, name) for name in ("qwen3.safetensors", "q35.safetensors")]
        result, lines = self.run_node(shift=2.5, qwen35_name="q35.safetensors")
        self.assertEqual((result, lines), (("connected", "double clip", "vae"), []))
        self.aura.assert_called_once_with("unet", 2.5, "flow")
        self.add.assert_called_once_with("patched", os.path.join(models, "bundle.safetensors"))
        self.load.assert_called_once_with(*encoders, {})
        native.CLIPLoader.return_value.load_clip.assert_not_called()
        self.run_node(device="cpu", qwen35_name="q35.safetensors")
        self.load.assert_called_with(*encoders, {"load_device": "device cpu", "offload_device": "device cpu"})

    def test_a_checkpoint_entry_gives_its_own_file_to_the_connector(self):
        sd.load_diffusion_model.return_value = "ckpt unet"
        with patch.object(paths, "get_full_path_or_raise", Mock(side_effect=lambda folder, name: os.path.join(models, folder, name))):
            result, _ = self.run_node("checkpoints:bundle.safetensors", qwen35_name="q35.safetensors")
        self.assertEqual(result, ("connected", "double clip", "vae"))
        self.add.assert_called_once_with("patched", os.path.join(models, "checkpoints", "bundle.safetensors"))

    def test_only_listed_text_encoders_resolve(self):
        for name in ("..\\secret.safetensors", "gone.safetensors"):
            with self.assertRaises(ValueError, msg=name):
                loaders.text_encoder_path(name)


class SchemaTests(unittest.TestCase):
    # Loads loaders.py against the real ComfyUI API: the model fields stay COMBO inputs, and validate_inputs takes over ComfyUI's list check for them alone.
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
        self.assertEqual(list(combined), ["unet_name", "weight_dtype", "clip_name", "type", "vae_name", "device", "shift", "sampling", "qwen35_name"])
        for node_id, field in (("MooBoxCheckpointLoader", "ckpt_name"), ("MooBoxDiffusionModelLoader", "unet_name"), ("MooBoxCombinedLoader", "unet_name")):
            item = info[node_id][field]
            self.assertEqual(item.get_io_type(), "COMBO", node_id)
            self.assertEqual(item.as_dict()["widgetType"], "MOOBOX_MODEL")
        self.assertEqual(info["MooBoxCheckpointLoader"]["ckpt_name"].as_dict()["modelFolder"], "checkpoints")
        for field, folder in (("clip_name", "text_encoders"), ("vae_name", "vae"), ("qwen35_name", "text_encoders")):
            spec = combined[field].as_dict()
            self.assertEqual((combined[field].get_io_type(), spec["widgetType"], spec["modelFolder"]), ("COMBO", "MOOBOX_COMPONENT", folder), field)
        self.assertEqual({name for name, item in combined.items() if item.advanced}, {"weight_dtype", "type", "device", "sampling"})
        self.assertTrue(info["MooBoxDiffusionModelLoader"]["weight_dtype"].advanced)
        self.assertEqual((combined["shift"].default, combined["sampling"].default, combined["sampling"].options), (1.73, "flow", ["flow", "img_to_img_velocity"]))
        qwen35 = combined["qwen35_name"]
        for node, fields in ((self.loaders.MooBoxCheckpointLoader, ["ckpt_name"]), (self.loaders.MooBoxDiffusionModelLoader, ["unet_name"]),
                             (self.loaders.MooBoxCombinedLoader, ["unet_name", "clip_name", "vae_name", "qwen35_name"])):
            spec = inspect.getfullargspec(node.validate_inputs)
            self.assertEqual((spec.args[1:], spec.varkw), (fields, None))
        self.assertEqual((qwen35.default, qwen35.options[0], qwen35.options[1:], qwen35.optional), ("none", "none", combined["clip_name"].options, True))


if __name__ == "__main__":
    unittest.main()
