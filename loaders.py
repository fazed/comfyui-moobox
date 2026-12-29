from __future__ import annotations

import json
import os
import struct

import torch
import comfy.sd
import comfy.utils
import folder_paths
import nodes
from comfy_api.latest import io

from .logic import anima_model_blocks, checkpoint_parts, listed_name

MODEL_FOLDERS = ("checkpoints", "diffusion_models")


def model_path(folder: str, name: str) -> str:
    if folder not in MODEL_FOLDERS:
        raise ValueError(f"Unknown model folder: {folder}")
    return folder_paths.get_full_path_or_raise(folder, listed_name(name, folder_paths.get_filename_list(folder)))


# Load Combined lists checkpoints after the diffusion models under this prefix; Windows names cannot contain the colon.
CHECKPOINT_ENTRY = "checkpoints:"
# nodes.UNETLoader.load_unet's model_options per weight_dtype, for a diffusion model read from a checkpoint.
WEIGHT_DTYPES = {
    "default": {},
    "fp8_e4m3fn": {"dtype": torch.float8_e4m3fn},
    "fp8_e4m3fn_fast": {"dtype": torch.float8_e4m3fn, "fp8_optimizations": True},
    "fp8_e5m2": {"dtype": torch.float8_e5m2},
}


def checkpoint_entry(name: str) -> str | None:
    """The checkpoints name of a Load Combined value, or None for a diffusion_models name (which wins if it also starts with the prefix)."""
    if name.startswith(CHECKPOINT_ENTRY) and name not in folder_paths.get_filename_list("diffusion_models"):
        return name[len(CHECKPOINT_ENTRY):]
    return None


def unet_path(name: str) -> str:
    checkpoint = checkpoint_entry(name)
    return model_path("diffusion_models", name) if checkpoint is None else model_path("checkpoints", checkpoint)


# Header classifications by path, valid while size and mtime are unchanged; memory only.
_headers: dict[str, tuple[tuple[int, int], dict | None]] = {}


def header_info(path: str) -> dict | None:
    """The block count of an Anima model and the checkpoint parts as the safetensors header names them; None for other files and unreadable headers."""
    if not path.lower().endswith(".safetensors"):
        return None
    stat = os.stat(path)
    key = (stat.st_size, stat.st_mtime_ns)
    cached = _headers.get(path)
    if cached is None or cached[0] != key:
        try:
            header = comfy.utils.safetensors_header(path)
            tensors = json.loads(header) if header else None
        except (OSError, struct.error, ValueError):
            tensors = None
        info = {"blocks": anima_model_blocks(tensors), **checkpoint_parts(tensors)} if isinstance(tensors, dict) else None
        cached = _headers[path] = (key, info)
    return cached[1]


def anima_blocks(path: str) -> int | None:
    info = header_info(path)
    return info and info["blocks"]


def anima_model(name: str) -> bool:
    return anima_blocks(unet_path(name)) is not None


def checkpoint_info(name: str) -> dict | None:
    """header_info of a listed checkpoint; a file that vanished since the listing counts as unknown."""
    try:
        return header_info(folder_paths.get_full_path_or_raise("checkpoints", name))
    except OSError:
        return None


def checkpoint_options() -> list[str]:
    """Load Checkpoint lists the checkpoints with a text encoder and a VAE, and the files whose header says nothing."""
    return [name for name in folder_paths.get_filename_list("checkpoints") if (info := checkpoint_info(name)) is None or (info["text_encoder"] and info["vae"])]


def unet_options() -> list[str]:
    """Load Combined lists the diffusion models and, after them, the checkpoints without a text encoder."""
    checkpoints = [name for name in folder_paths.get_filename_list("checkpoints") if (info := checkpoint_info(name)) is not None and not info["text_encoder"]]
    return folder_paths.get_filename_list("diffusion_models") + [CHECKPOINT_ENTRY + name for name in checkpoints]


class MooBoxCheckpointLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxCheckpointLoader",
            display_name="Load Checkpoint (MooBox)",
            category="MooBox/Loaders",
            description="Load Checkpoint with a preview of each checkpoint in the list. Only checkpoints with a text encoder and a VAE are listed.",
            inputs=[io.Combo.Input("ckpt_name", options=checkpoint_options(), tooltip="The name of the checkpoint (model) to load.",
                                   extra_dict={"widgetType": "MOOBOX_MODEL", "modelFolder": "checkpoints"})],
            outputs=[io.Model.Output("MODEL"), io.Clip.Output("CLIP"), io.Vae.Output("VAE")],
        )

    @classmethod
    def execute(cls, ckpt_name):
        return io.NodeOutput(*nodes.CheckpointLoaderSimple().load_checkpoint(ckpt_name))


class MooBoxDiffusionModelLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxDiffusionModelLoader",
            display_name="Load Diffusion Model (MooBox)",
            category="MooBox/Loaders",
            description="Load Diffusion Model with a preview of each model in the list.",
            inputs=[
                io.Combo.Input("unet_name", options=folder_paths.get_filename_list("diffusion_models"), extra_dict={"widgetType": "MOOBOX_MODEL", "modelFolder": "diffusion_models"}),
                io.Combo.Input("weight_dtype", options=nodes.UNETLoader.INPUT_TYPES()["required"]["weight_dtype"][0], advanced=True),
            ],
            outputs=[io.Model.Output("MODEL")],
        )

    @classmethod
    def execute(cls, unet_name, weight_dtype):
        return io.NodeOutput(nodes.UNETLoader().load_unet(unet_name, weight_dtype)[0])


class MooBoxCombinedLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxCombinedLoader",
            display_name="Load Combined (MooBox)",
            category="MooBox/Loaders",
            description="Load Diffusion Model, Load CLIP and Load VAE in one node. The model list also holds the checkpoints without a text encoder, of which only the diffusion model is loaded. An Anima model also gets Model Sampling AuraFlow with shift and sampling.",
            inputs=[
                io.Combo.Input("unet_name", options=unet_options(), extra_dict={"widgetType": "MOOBOX_MODEL", "modelFolder": "diffusion_models"}),
                io.Combo.Input("weight_dtype", options=nodes.UNETLoader.INPUT_TYPES()["required"]["weight_dtype"][0], advanced=True),
                io.Combo.Input("clip_name", options=folder_paths.get_filename_list("text_encoders")),
                io.Combo.Input("type", options=nodes.CLIPLoader.INPUT_TYPES()["required"]["type"][0], advanced=True),
                io.Combo.Input("vae_name", options=nodes.VAELoader.vae_list(nodes.VAELoader)),
                io.Combo.Input("device", options=["default", "cpu"], optional=True, advanced=True),
                io.Float.Input("shift", default=1.73, min=0.0, max=100.0, step=0.01, optional=True, tooltip="Model Sampling AuraFlow shift. Only shown and used for Anima models."),
                io.Combo.Input("sampling", options=["flow", "img_to_img_velocity"], default="flow", optional=True, advanced=True, tooltip="Model Sampling AuraFlow sampling. Only shown and used for Anima models."),
            ],
            outputs=[io.Model.Output("MODEL"), io.Clip.Output("CLIP"), io.Vae.Output("VAE")],
        )

    # The server reads the model header itself: the editor's hidden shift and sampling never patch a model that is not Anima.
    @classmethod
    def execute(cls, unet_name, weight_dtype, clip_name, type, vae_name, device="default", shift=1.73, sampling="flow"):
        checkpoint = checkpoint_entry(unet_name)
        if checkpoint is None:
            model = nodes.UNETLoader().load_unet(unet_name, weight_dtype)[0]
        else:
            model = comfy.sd.load_diffusion_model(model_path("checkpoints", checkpoint), model_options=dict(WEIGHT_DTYPES[weight_dtype]))
        if anima_model(unet_name):
            model = nodes.NODE_CLASS_MAPPINGS["ModelSamplingAuraFlow"]().patch_aura(model, shift, sampling)[0]
        clip = nodes.CLIPLoader().load_clip(clip_name, type, device)[0]
        return io.NodeOutput(model, clip, nodes.VAELoader().load_vae(vae_name)[0])
