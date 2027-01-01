"""What kind of model a file is by its content, the check for models in the wrong folder, moving them, and downloads that arrive in the wrong library."""
import hashlib
import json
import os
import struct
import tempfile
import unittest
from pathlib import Path

from download_support import DownloadCase
from test_manager_doctor import DoctorCase, snapshot

from manager.core.library import Root
from manager.core.modelkind import civitai_kind, file_kind, home_root, kind_of_keys, misplaced

KEYS = {
    "lora": [["diffusion_model.blocks.0.attn.q.lora_A.weight", "diffusion_model.blocks.0.attn.q.lora_B.weight"],
             ["lora_unet_time_embed_0.lora_down.weight", "lora_unet_time_embed_0.lora_up.weight", "lora_unet_time_embed_0.alpha"],
             ["lora_te1_text_model_encoder_layers_0_mlp_fc1.hada_w1_a", "lora_te1_text_model_encoder_layers_0_mlp_fc1.hada_w1_b"],
             ["lora_unet_layers_0_x.lokr_w1", "lora_unet_layers_0_x.lokr_w2", "lora_unet_layers_0_x.alpha"],
             ["diffusion_model.time_embedding.0.diff", "diffusion_model.time_embedding.0.diff_b", "diffusion_model.blocks.0.x.lora_down.weight"]],
    "checkpoint": [["model.diffusion_model.time_embed.0.weight", "first_stage_model.decoder.conv_in.weight", "cond_stage_model.transformer.text_model.encoder.layers.0.mlp.fc1.weight"],
                   ["model.diffusion_model.blocks.0.x", "text_encoders.qwen3.transformer.model.layers.0.self_attn.q_proj.weight", "vae.conv1.weight"]],
    "diffusion_model": [["model.diffusion_model.input_blocks.0.0.weight"], ["time_in.in_layer.weight", "double_blocks.0.img_attn.qkv.weight"],
                        ["net.t_embedder.1.linear_1.weight", "net.blocks.0.mlp.layer1.weight"], ["time_text_embed.timestep_embedder.linear_1.weight"],
                        ["adaln_single.emb.timestep_embedder.linear_1.weight"], ["blocks.0.attn.wq.weight"], ["time_embedding.linear_1.weight", "down_blocks.0.resnets.0.conv1.weight"],
                        # An autoregressive image model is built like a language model, but it embeds a timestep.
                        ["model.layers.0.self_attn.o_proj.weight", "time_embed.mlp.0.weight"]],
    "text_encoder": [["text_model.encoder.layers.0.mlp.fc1.weight"], ["encoder.block.0.layer.0.SelfAttention.k.weight", "shared.weight"],
                     ["model.layers.0.self_attn.q_proj.weight", "model.embed_tokens.weight", "visual.patch_embed.proj.weight"],
                     ["model.language_model.layers.0.input_layernorm.weight"], ["layers.0.linear_attn.A_log", "norm.0.weight"]],
    "vae": [["encoder.conv_in.weight", "decoder.conv_in.weight", "quant_conv.weight"], ["conv1.weight", "conv2.weight", "decoder.middle.0.residual.0.gamma"],
            ["decoder.conv_in.conv.weight", "decoder.last_time_embedder.timestep_embedder.linear_1.weight", "per_channel_statistics.mean"]],
    None: [[], ["__metadata__"], ["weight"], ["control_model.time_embed.0.weight"], ["controlnet_blocks.0.weight", "time_in.in_layer.weight"],
           ["text_model.encoder.layers.0.mlp.fc1.weight", "vision_model.encoder.layers.0.mlp.fc1.weight"], ["model.encoder.layers.0.self_attn.k_proj.weight"],
           ["layers.0.attention.qkv.weight"]],
}
TEXT_ENCODER = KEYS["text_encoder"][2]
DIFFUSION = KEYS["diffusion_model"][1]
LORA = KEYS["lora"][0]


def tensors(keys) -> bytes:
    header = json.dumps({key: {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]} for key in keys}).encode()
    return struct.pack("<Q", len(header)) + header + bytes(4)


def gguf(architecture: str) -> bytes:
    name, value = b"general.architecture", architecture.encode()
    return b"GGUF" + struct.pack("<IQQ", 3, 0, 1) + struct.pack("<Q", len(name)) + name + struct.pack("<IQ", 8, len(value)) + value


class KindTests(unittest.TestCase):
    def test_kinds_by_tensor_names(self):
        for kind, groups in KEYS.items():
            for keys in groups:
                with self.subTest(kind=kind, keys=keys):
                    self.assertEqual(kind_of_keys(keys), kind)

    def test_files(self):
        with tempfile.TemporaryDirectory() as folder:
            cases = {"a.safetensors": (tensors(TEXT_ENCODER), "text_encoder"), "b.gguf": (gguf("t5encoder"), "text_encoder"), "c.gguf": (gguf("flux"), "diffusion_model"),
                     "d.gguf": (gguf("something"), None), "e.gguf": (b"GGUF", None), "f.safetensors": (b"broken", None), "g.pt": (tensors(TEXT_ENCODER), None)}
            for name, (data, kind) in cases.items():
                Path(folder, name).write_bytes(data)
                self.assertEqual(file_kind(f"{folder}/{name}"), kind, name)
            Path(folder, "a.safetensors").write_bytes(tensors(DIFFUSION))
            self.assertEqual(file_kind(f"{folder}/a.safetensors"), "diffusion_model")
            self.assertIsNone(file_kind(f"{folder}/gone.safetensors"))

    def test_the_civitai_file_type_counts_only_for_this_very_file(self):
        data = {"civitai": {"files": [{"type": "Model", "hashes": {"SHA256": "AA"}}, {"type": "Text Encoder", "hashes": {"SHA256": "BB"}}]}}
        self.assertEqual([civitai_kind(data, sha) for sha in ("aa", "bb", "cc", "")], [None, "text_encoder", None, None])
        self.assertIsNone(civitai_kind(None, "aa"))

    def test_what_is_misplaced(self):
        roots = {"loras": [Root("/m/loras", "lora", False)], "checkpoints": [Root("/m/checkpoints", "checkpoint", False), Root("/m/unet", "diffusion_model", True)],
                 "other": [Root("/m/text", "text_encoder", True), Root("/m/shared", "vae", False), Root("/m/checkpoints/shared", "text_encoder", True)]}
        cases = ((("text_encoder", "/m/checkpoints/a", "checkpoints", "checkpoint"), True), (("diffusion_model", "/m/text/a", "other", "text_encoder"), True),
                 (("vae", "/m/text/a", "other", "text_encoder"), True), (("lora", "/m/unet/a", "checkpoints", "diffusion_model"), True),
                 (("diffusion_model", "/m/checkpoints/a", "checkpoints", "checkpoint"), False), ((None, "/m/checkpoints/a", "checkpoints", "checkpoint"), False),
                 # Also in a folder that is right for it, and a kind of folder that is not judged.
                 (("text_encoder", "/m/checkpoints/shared/a", "checkpoints", "checkpoint"), False), (("vae", "/m/up/a", "other", "upscaler"), False))
        for args, expected in cases:
            with self.subTest(args=args):
                self.assertEqual(misplaced(*args, roots), expected)

    def test_the_default_folder_comes_first(self):
        with tempfile.TemporaryDirectory() as folder:
            first, second = (Root(f"{folder}/{name}".replace("\\", "/"), "text_encoder", True) for name in ("a", "b"))
            roots, on = {"other": [first, second]}, {"enable_other_models": True}
            self.assertIsNone(home_root("text_encoder", "x.gguf", roots, on))
            os.mkdir(first.path), os.mkdir(second.path)
            self.assertEqual(home_root("text_encoder", "x.gguf", roots, on), first)
            self.assertIsNone(home_root("text_encoder", "x.gguf", roots, {}))
            self.assertEqual(home_root("text_encoder", "x.gguf", roots, {**on, "default_other_roots": {"text_encoder": second.path}}), second)


class MisplacedCase(DoctorCase):
    def build(self):
        self.X, self.U = f"{self.tmp}/text".replace("\\", "/"), f"{self.tmp}/unet".replace("\\", "/")
        self.write(f"{self.C}/sub/encoder.safetensors", tensors(TEXT_ENCODER))
        self.write(f"{self.C}/sub/encoder.metadata.json", json.dumps({"file_name": "encoder", "model_name": "A page", "sub_type": "checkpoint", "notes": "mine"}).encode())
        self.write(f"{self.C}/sub/encoder.png", b"picture")
        self.write(f"{self.C}/right.safetensors", tensors(DIFFUSION))
        self.write(f"{self.X}/model.safetensors", tensors(DIFFUSION))
        self.write(f"{self.X}/fine.safetensors", tensors(KEYS["text_encoder"][0]))
        self.write(f"{self.L}/a/real.safetensors", tensors(LORA))
        os.makedirs(self.U)

    async def setup_settings(self):
        self.roots.update(text_encoders=[self.X], diffusion_models=[self.U])
        await self.settings(enable_other_models=True)

    def rows(self):
        return {(library, path): kind for library, path, kind in self.sql("SELECT library, file_path, sub_type FROM models")}


class MisplacedTests(MisplacedCase):
    async def test_the_check_names_the_models_and_changes_nothing(self):
        before = snapshot(self.tmp / "checkpoints")
        check = await self.check_of("misplaced_models")
        self.assertEqual((check["status"], check["summary"]), ("warning", "2 models are in a folder for another type of model."))
        self.assertEqual(check["details"], [{"misplaced_models": 2, "movable_models": 2}, f"{self.C}/sub/encoder.safetensors is a text encoder; it belongs in {self.X}/sub",
                                            f"{self.X}/model.safetensors is a diffusion model; it belongs in {self.U}"])
        self.assertEqual([item["id"] for item in check["actions"]], ["move-misplaced-models"])
        self.assertEqual(snapshot(self.tmp / "checkpoints"), before)

    async def test_both_directions_move_with_metadata_and_preview(self):
        response, body = await self.post("doctor/move-misplaced-models")
        self.assertEqual((response.status, body["count"], body["skipped"]), (200, 2, []), body)
        self.assertEqual(sorted(name for name in os.listdir(f"{self.X}/sub")), ["encoder.metadata.json", "encoder.png", "encoder.safetensors"])
        self.assertEqual(os.listdir(self.U), ["model.safetensors"])
        self.assertEqual(os.listdir(f"{self.C}/sub"), [])
        data = json.loads(Path(f"{self.X}/sub/encoder.metadata.json").read_text(encoding="utf-8"))
        self.assertEqual((data["sub_type"], data["notes"], data["model_name"]), ("text_encoder", "mine", "A page"))
        rows = self.rows()
        self.assertEqual(rows[("other", f"{self.X}/sub/encoder.safetensors")], "text_encoder")
        self.assertEqual(rows[("checkpoints", f"{self.U}/model.safetensors")], "diffusion_model")
        self.assertNotIn(("checkpoints", f"{self.C}/sub/encoder.safetensors"), rows)
        self.assertNotIn(("other", f"{self.X}/model.safetensors"), rows)
        self.assertEqual((await self.check_of("misplaced_models"))["status"], "ok")
        _, log = await self.call("GET", "/api/lm/operations")
        self.assertEqual((log["entries"][0]["op"], log["entries"][0]["summary"]["ok"]), ("move", 2), log)

    async def test_a_taken_name_gets_a_suffix(self):
        self.write(f"{self.U}/model.safetensors", b"another model")
        _, body = await self.post("doctor/move-misplaced-models")
        new = next(item["new_path"] for item in body["moved"] if item["old_path"] == f"{self.X}/model.safetensors")
        self.assertRegex(new, r"/model-\w+\.safetensors$")
        self.assertEqual(Path(f"{self.U}/model.safetensors").read_bytes(), b"another model")

    async def test_without_a_folder_for_the_type_nothing_moves(self):
        await self.settings(enabled_other_sub_types=["vae"])
        check = await self.check_of("misplaced_models")
        self.assertIn("no folder for that type is set or switched on", check["details"][1])
        self.assertEqual([item["id"] for item in check["actions"]], ["open-settings"])
        _, body = await self.post("doctor/move-misplaced-models")
        self.assertEqual((body["count"], body["skipped"]), (0, [{"path": f"{self.C}/sub/encoder.safetensors", "reason": "no_root"}]))
        self.assertTrue(os.path.exists(f"{self.C}/sub/encoder.safetensors"))


class DownloadTests(DownloadCase):
    def offer(self, data: bytes, page_type: str, file_type: str = "Model"):
        """Version 7950 of a page of `page_type` with one file."""
        body = json.loads(json.dumps(self.fake.exchanges["GET /model-versions/7002"]["body"]))
        body["id"], body["model"]["type"] = 7950, page_type
        body["files"] = [{"id": 9950, "name": "file.safetensors", "type": file_type, "primary": True, "sizeKB": len(data) / 1024, "hashes": {"SHA256": hashlib.sha256(data).hexdigest().upper()}}]
        self.fake.exchanges["GET /model-versions/7950"] = {"request": {"method": "GET", "url": "https://civitai.com/api/v1/model-versions/7950"}, "status": 200, "body": body}
        self.fake.files.contents[(7950, 9950)] = data

    async def download(self, **query):
        self.X = f"{self.T}/text"
        os.makedirs(self.X, exist_ok=True)
        self.folders["text_encoders"] = [self.X]
        await self.add(model_version_id=7950, **query)
        await self.run_worker()
        return self.final(await self.history(), "completed")

    async def test_a_text_encoder_on_a_checkpoint_page_goes_to_the_text_encoders(self):
        await self.settings(enable_other_models=True)
        self.offer(tensors(TEXT_ENCODER), "Checkpoint")
        row = await self.download(model_root=self.C, relative_path="sub")
        self.assertEqual(row["file_path"], f"{self.X}/sub/file.safetensors")
        self.assertIn("This file is a text encoder", row["error"])
        self.assertEqual(json.loads(Path(f"{self.X}/sub/file.metadata.json").read_text(encoding="utf-8"))["sub_type"], "text_encoder")
        self.assertFalse(os.path.exists(f"{self.C}/sub/file.safetensors"))

    async def test_a_model_sent_to_the_text_encoders_goes_to_the_diffusion_models(self):
        await self.settings(enable_other_models=True)
        self.offer(tensors(DIFFUSION), "Checkpoint")
        row = await self.download(model_root=f"{self.T}/text")
        self.assertEqual(row["file_path"], f"{self.U}/file.safetensors")

    async def test_it_stays_with_a_note_when_there_is_no_folder(self):
        self.offer(tensors(TEXT_ENCODER), "Checkpoint")
        row = await self.download(model_root=self.C)
        self.assertEqual(row["file_path"], f"{self.C}/file.safetensors")
        self.assertIn("could not be moved", row["error"])

    async def test_a_file_in_the_right_place_has_no_note(self):
        self.offer(tensors(LORA), "LORA")
        row = await self.download()
        self.assertEqual((os.path.dirname(row["file_path"]).startswith(self.L), row["error"]), (True, None))


if __name__ == "__main__":
    unittest.main()
