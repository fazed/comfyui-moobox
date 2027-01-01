"""The whole pack loaded against the real ComfyUI, without a server and with its manager off, and a small set of model files for it to find."""
import importlib
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import web

from comfy_support import add_comfy_to_path

try:
    import psutil  # noqa: F401  routes.py imports it
    import torch  # noqa: F401
except ModuleNotFoundError as missing:
    raise unittest.SkipTest(f"{missing.name} is not installed")

ROOT = Path(__file__).resolve().parents[1]
SCRATCH = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
add_comfy_to_path()
try:
    from comfy.cli_args import args
    args.cpu = True
    import comfy.samplers
    import folder_paths
    import nodes as comfy_nodes
except ModuleNotFoundError as missing:
    raise unittest.SkipTest(f"{missing.name} is not installed (run inside ComfyUI)")


def prompt_server():
    return types.SimpleNamespace(routes=web.RouteTableDef(), app=web.Application(), send_sync=lambda *_: None, sockets={})


SCHEDULERS = list(comfy.samplers.SCHEDULER_NAMES)
server = types.ModuleType("server")
server.PromptServer = types.SimpleNamespace(instance=prompt_server())
with patch.dict(sys.modules, {"server": server}), patch.dict(os.environ, {"MOOBOX_MANAGER": "0"}), patch.object(folder_paths, "user_directory", SCRATCH.name), \
        patch.dict(comfy.samplers.SCHEDULER_HANDLERS):
    spec = importlib.util.spec_from_file_location("moobox_agent_pack", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)])
    pack = importlib.util.module_from_spec(spec)
    sys.modules["moobox_agent_pack"] = pack
    spec.loader.exec_module(pack)
# The pack adds its schedulers to ComfyUI; test_schedulers adds them itself.
comfy.samplers.SCHEDULER_NAMES[:] = SCHEDULERS
agent_nodes = pack.agent_nodes

INK, EYES, ANIMA_LORA, BIG_LORA, KREA_LORA = "styles/ink_sketch.safetensors", "detail/eyes.safetensors", "anima/line.safetensors", "anima/big.safetensors", "krea/soft.safetensors"
INK_WORDS = ["inksketch", "pen lines, hatching"]


def listed(name: str) -> str:
    """The name that ComfyUI lists for a LoRA, with the slashes of this system; the nodes accept both."""
    return name.replace("/", os.sep)


def tensors(names, shape=(4, 4)) -> dict:
    return {name: {"dtype": "BF16", "shape": list(shape), "data_offsets": [0, 0]} for name in names}


def anima_lora(blocks) -> dict:
    return tensors((f"diffusion_model.blocks.{index}.cross_attn.q_proj.lora_A.weight" for index in range(blocks)), (4, 2048))


def anima_model(blocks) -> dict:
    return tensors(["llm_adapter.blocks.0.cross_attn.q_proj.weight", *(f"blocks.{index}.mlp.layer1.weight" for index in range(blocks))])


SDXL_LORA = tensors(["lora_unet_input_blocks_4_1_proj_in.lora_down.weight"])
FILES = {
    "loras": {INK: SDXL_LORA, EYES: SDXL_LORA, ANIMA_LORA: anima_lora(28), BIG_LORA: anima_lora(40), KREA_LORA: tensors(["diffusion_model.blocks.0.attn.wq.lora_A.weight"], (4, 6144))},
    "checkpoints": {"base_xl.safetensors": {**tensors(["conditioner.embedders.0.weight", "first_stage_model.decoder.weight"]), **tensors(["model.diffusion_model.label_emb.0.0.weight"], (4, 2816))},
                    "anima_only.safetensors": anima_model(28)},
    "diffusion_models": {"anima_base.safetensors": anima_model(28), "krea_turbo.safetensors": tensors(["blocks.0.attn.wq.weight"], (6144, 6144))},
    "text_encoders": {"qwen3_06b.safetensors": {**tensors(["model.layers.0.self_attn.q_norm.weight"]), **tensors(["model.layers.0.post_attention_layernorm.weight"], (1024,))},
                      "other_encoder.safetensors": tensors(["a.weight"])},
    "vae": {"qwen_image_vae.safetensors": {**tensors(["decoder.middle.0.residual.0.gamma"]), **tensors(["conv2.weight"], (16, 16))}},
    "upscale_models": {"upscaler_4x.safetensors": tensors(["a.weight"])},
    "controlnet": {"union.safetensors": tensors(["a.weight"])},
}
SIDECARS = {INK: {"model_name": "Ink Sketch", "base_model": "SDXL 1.0", "usage_tips": "{\"strength\": \"0.75\"}", "civitai": {"trainedWords": INK_WORDS}}}


def write_model(path: Path, header: dict, sidecar: dict | None = None) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = json.dumps(header).encode()
    path.write_bytes(len(data).to_bytes(8, "little") + data)
    if sidecar is not None:
        path.with_suffix(".metadata.json").write_text(json.dumps(sidecar), encoding="utf-8")


def add_models(case: unittest.TestCase, root: Path) -> None:
    """Write FILES below `root` and let ComfyUI find only those until the test ends."""
    for folder, files in FILES.items():
        for name, header in files.items():
            write_model(root / folder / name, header, SIDECARS.get(name) if folder == "loras" else None)
    known = {folder: ([str(root / folder)], {".safetensors"}) for folder in (*FILES, "vae_approx")}
    for change in (patch.dict(folder_paths.folder_names_and_paths, known), patch.dict(folder_paths.filename_list_cache, clear=True)):
        change.start()
        case.addCleanup(change.stop)
