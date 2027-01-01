"""Whether a LoRA has a part for the text encoder: by its tensor names, and those names against ComfyUI's own mapping."""
import json
import os
import struct
import subprocess
import sys
import tempfile
import textwrap
import unittest
from pathlib import Path
from unittest.mock import patch

from comfy_support import PACK, comfy_root

sys.path.insert(0, str(PACK))

from manager.core import loraheader
from manager.core.loraheader import file_text_encoder, text_encoder_part

UNET = ["lora_unet_blocks_0_self_attn_q_proj.lora_down.weight", "lora_unet_blocks_0_self_attn_q_proj.alpha"]


def write(path: Path, keys) -> None:
    header = json.dumps({"__metadata__": {"a": "b"}, **{key: {"dtype": "F32", "shape": [0], "data_offsets": [0, 0]} for key in keys}}).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header)


class NameTests(unittest.TestCase):
    def test_a_text_encoder_part(self):
        for key in ("lora_te_layers_0_self_attn_q_proj.lora_down.weight", "lora_te1_text_model_encoder_layers_0_mlp_fc1.alpha", "lora_te2_text_projection.alpha",
                    "text_encoder.text_model.encoder.layers.0.mlp.fc1.lora_A.weight", "text_encoder_2.text_model.encoder.layers.0.mlp.fc1.lora_A.weight",
                    "text_encoders.qwen3_06b.transformer.model.layers.0.mlp.up_proj.lora_A.weight", "lora_prior_te_text_projection.alpha"):
            self.assertIs(text_encoder_part([*UNET, key]), True, key)

    def test_none_when_every_tensor_belongs_to_the_diffusion_model(self):
        for keys in (UNET, ["__metadata__", *UNET], ["diffusion_model.blocks.0.attn.wq.lora_A.weight"], ["lora_unet__blocks_0_cross_attn_k.lora_down.weight"],
                     ["unet.down_blocks.0.attentions.0.proj_in.lora_A.weight"], ["transformer.single_transformer_blocks.0.attn.to_q.lora_A.weight"]):
            self.assertIs(text_encoder_part(keys), False, keys)

    def test_unknown_when_the_names_do_not_tell(self):
        for keys in ([], ["__metadata__"], ["something.weight"], ["clip_l", "clip_g"], [*UNET, "odd.weight"], ["layers.0.proj.q.lora_A.weight"],
                     [*UNET, "lycoris_te_layers_0.lokr_w1"], ["base_model.model.text_model.encoder.layers.0.mlp.fc1.lora_A.weight"]):
            self.assertIsNone(text_encoder_part(keys), keys)


class FileTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        loraheader._parts.clear()

    def test_only_a_readable_safetensors_file_gives_an_answer(self):
        write(self.folder / "plain.safetensors", UNET)
        (self.folder / "broken.safetensors").write_bytes(b"\x01")
        (self.folder / "old.ckpt").write_bytes(b"\x01" * 20)
        self.assertEqual([file_text_encoder(str(self.folder / name)) for name in ("plain.safetensors", "broken.safetensors", "old.ckpt", "gone.safetensors")], [False, None, None, None])

    def test_the_header_is_read_again_only_when_the_file_changed(self):
        path = self.folder / "a.safetensors"
        write(path, UNET)
        with patch.object(loraheader, "read_header", side_effect=loraheader.read_header) as read:
            self.assertEqual([file_text_encoder(str(path)), file_text_encoder(str(path)), read.call_count], [False, False, 1])
            write(path, [*UNET, "lora_te_layers_0_mlp_up_proj.alpha"])
            self.assertEqual([file_text_encoder(str(path)), read.call_count], [True, 2])


# In a process of its own, as it loads the real ComfyUI. The mapping only asks a model for the names of its weights.
MAPPING = """
import json, sys, types
import comfy.options
comfy.options.enable_args_parsing(False)
from comfy.cli_args import args
args.cpu = True
import torch, comfy.lora, comfy.lora_convert, comfy.model_base, comfy.supported_models

def clip(*names):
    return types.SimpleNamespace(state_dict=lambda: dict.fromkeys(names))
layers = [f"transformer.text_model.encoder.layers.0.{layer}.weight" for layer in comfy.lora.LORA_CLIP_MAP]
def sides(*parts):
    return [f"{part}.{layer}" for part in parts for layer in layers] + [f"{part}.transformer.text_projection.weight" for part in parts]
clips = [clip(*sides("clip_l")), clip(*sides("clip_l", "clip_g")), clip(*sides("clip_g")), clip(*sides("clip_h")), clip("qwen3_06b.transformer.model.layers.0.self_attn.q_proj.weight"),
         clip(*sides("clip_l"), "t5xxl.transformer.encoder.block.0.layer.0.SelfAttention.q.weight"), clip("hydit_clip.transformer.bert.encoder.layer.0.attention.self.query.weight")]
text = sorted({key for model in clips for key in comfy.lora.model_lora_keys_clip(model, {})})

config = comfy.supported_models.SDXL({"image_model": None, "model_channels": 320, "num_res_blocks": [2, 2, 2], "channel_mult": [1, 2, 4], "transformer_depth": [0, 0, 2, 2, 10, 10],
                                      "transformer_depth_output": [0, 0, 0, 2, 2, 2, 10, 10, 10], "transformer_depth_middle": 10, "context_dim": 2048, "adm_in_channels": 2816, "num_heads": -1})
model = types.SimpleNamespace(state_dict=lambda: {"diffusion_model.blocks.0.self_attn.q_proj.weight": None}, model_config=config)
unet = sorted(comfy.lora.model_lora_keys_unet(model, {}))
converted = sorted(comfy.lora_convert.convert_lora({"lora_unet__blocks_0_cross_attn_k.lora_down.weight": None}))
print(json.dumps({"text": text, "unet": unet, "converted": converted}))
"""


class MappingTests(unittest.TestCase):
    def test_the_names_are_those_of_comfyui(self):
        if comfy_root() is None:
            self.skipTest("ComfyUI not found above the pack (set COMFYUI_ROOT)")
        run = subprocess.run([sys.executable, "-c", textwrap.dedent(MAPPING)], cwd=comfy_root(), env={**os.environ, "PYTHONPATH": comfy_root()}, capture_output=True, text=True, timeout=120)
        self.assertEqual(run.returncode, 0, run.stderr)
        names = json.loads(run.stdout.splitlines()[-1])
        self.assertGreater(len(names["text"]), 20)
        for name in names["text"]:
            self.assertIs(text_encoder_part([f"{name}.lora_down.weight"]), True, name)
        self.assertGreater(len(names["unet"]), 100)
        # Nothing ComfyUI puts on the diffusion model counts as a text encoder part; names without a prefix stay unknown.
        for name in names["unet"]:
            self.assertIsNot(text_encoder_part([f"{name}.lora_down.weight"]), True, name)
        for name in [name for name in names["unet"] if name.startswith(("lora_unet_", "diffusion_model.", "unet.", "lycoris_"))] + names["converted"]:
            self.assertIs(text_encoder_part([f"{name}.lora_down.weight"]), False, name)


if __name__ == "__main__":
    unittest.main()
