from __future__ import annotations

import json
import logging
import os
import struct
import types

import torch
import comfy.sd
import comfy.utils
import folder_paths
import nodes
from comfy_api.latest import io

from .logic import ANIMA_SIZES, COMPONENTS, anima_connector, anima_model_blocks, checkpoint_parts, component_kind, first_dimension, header_precision, listed_name, resolve_model_name, text_encoder_label, vae_label

# None on a ComfyUI without the Qwen3.5 and Anima code that the connector runs on; nodes.py takes it from here.
try:
    from . import anima_expanded
except (ImportError, AttributeError) as error:
    logging.warning("MooBox: the Qwen3.5 connector is off, this ComfyUI does not have what it needs (%s)", error)
    anima_expanded = None

MODEL_FOLDERS = ("checkpoints", "diffusion_models")


def model_name(folder: str, name: str) -> str:
    """The name ComfyUI lists for a saved one."""
    if folder not in MODEL_FOLDERS:
        raise ValueError(f"Unknown model folder: {folder}")
    return resolve_model_name(name, folder_paths.get_filename_list(folder))


def model_path(folder: str, name: str) -> str:
    return folder_paths.get_full_path_or_raise(folder, model_name(folder, name))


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


def combined_name(name: str) -> str:
    """The value Load Combined lists for a saved one."""
    checkpoint = checkpoint_entry(name)
    return model_name("diffusion_models", name) if checkpoint is None else CHECKPOINT_ENTRY + model_name("checkpoints", checkpoint)


def unet_path(name: str) -> str:
    checkpoint = checkpoint_entry(name)
    return model_path("diffusion_models", name) if checkpoint is None else model_path("checkpoints", checkpoint)


class HeaderShapes(dict):
    """A safetensors header as the state dict that comfy.sd.detect_te_model reads: it looks at the keys and at the shape of a few tensors."""

    def __getitem__(self, key):
        return types.SimpleNamespace(shape=super().__getitem__(key)["shape"])


def file_label(tensors: dict, kind: str) -> str | None:
    """What a file is as a text encoder or VAE, to show; None when nothing recognises it. Our own kinds first: ComfyUI does not know the Qwen3.5 files made for Anima."""
    if label := vae_label(tensors):
        return label
    if kind != "other":
        return text_encoder_label(kind.upper())
    # A ComfyUI version whose detection reads the contents of a tensor, which a header does not have, or a damaged file without a key it expects: no label.
    try:
        found = comfy.sd.detect_te_model(HeaderShapes(tensors))
    except (AttributeError, IndexError, KeyError, TypeError):
        return None
    # LLAMA3_8 is also its answer for any other language model with these keys; the real one is 4096 wide.
    if found and found.name == "LLAMA3_8" and first_dimension(tensors, "model.layers.0.post_attention_layernorm.weight") != 4096:
        return None
    return text_encoder_label(found and found.name)


# Header classifications by path, valid while size and mtime are unchanged; memory only.
_headers: dict[str, tuple[tuple[int, int], dict | None]] = {}


def header_info(path: str) -> dict | None:
    """What the safetensors header says about a file: the block count and connector of an Anima model, the checkpoint parts, the component kind with its
    label, and the precision; None for other files and unreadable headers."""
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
        info = None
        if isinstance(tensors, dict) and all(isinstance(value, dict) for value in tensors.values()):
            connector = anima_connector(tensors)
            if connector == "v2" and anima_expanded is None:
                connector = "unsupported"
            kind = component_kind(tensors)
            info = {"blocks": anima_model_blocks(tensors), "connector": connector, "kind": kind, "label": file_label(tensors, kind), "precision": header_precision(tensors), **checkpoint_parts(tensors)}
        cached = _headers[path] = (key, info)
    return cached[1]


def anima_blocks(path: str) -> int | None:
    info = header_info(path)
    return info and info["blocks"]


def anima_model(name: str) -> bool:
    return anima_blocks(unet_path(name)) is not None


def listed_info(folder: str, name: str) -> dict | None:
    """header_info of a listed file; a file that vanished since the listing counts as unknown."""
    try:
        return header_info(folder_paths.get_full_path_or_raise(folder, name))
    except OSError:
        return None


def checkpoint_options() -> list[str]:
    """Load Checkpoint lists the checkpoints with a text encoder and a VAE, and the files whose header says nothing."""
    return [name for name in folder_paths.get_filename_list("checkpoints") if (info := listed_info("checkpoints", name)) is None or (info["text_encoder"] and info["vae"])]


def unet_options() -> list[str]:
    """Load Combined lists the diffusion models and, after them, the checkpoints without a text encoder."""
    checkpoints = [name for name in folder_paths.get_filename_list("checkpoints") if (info := listed_info("checkpoints", name)) is not None and not info["text_encoder"]]
    return folder_paths.get_filename_list("diffusion_models") + [CHECKPOINT_ENTRY + name for name in checkpoints]


def anima_sizes(folder: str | None) -> dict[str, str | None]:
    """The size of every Anima model a loader lists, None for an unknown number of blocks. Without a folder the names are those of Load Combined."""
    if folder is None:
        names = unet_options()
    elif folder not in MODEL_FOLDERS:
        raise ValueError(f"Unknown model folder: {folder}")
    else:
        names = checkpoint_options() if folder == "checkpoints" else folder_paths.get_filename_list(folder)
    sizes = {}
    for name in names:
        checkpoint = checkpoint_entry(name) if folder is None else None
        info = listed_info(folder or "diffusion_models", name) if checkpoint is None else listed_info("checkpoints", checkpoint)
        if info is not None and info["blocks"] is not None:
            sizes[name] = ANIMA_SIZES.get(info["blocks"])
    return sizes


def text_encoder_name(name: str) -> str:
    return resolve_model_name(name, folder_paths.get_filename_list("text_encoders"))


def text_encoder_path(name: str) -> str:
    return folder_paths.get_full_path_or_raise("text_encoders", text_encoder_name(name))


def vae_entry(name: str) -> str:
    return resolve_model_name(name, nodes.VAELoader.vae_list(nodes.VAELoader))


def check_names(**fields) -> str | bool:
    """The answer of validate_inputs for {field: (saved name, function that finds its listed name)}. A linked or absent field has no name here."""
    problems = []
    for field, (name, find) in fields.items():
        try:
            if name is not None:
                find(name)
        except ValueError as error:
            problems.append(f"{field}: {error}")
    return "; ".join(problems) or True


def component_files(family: str) -> dict[str, dict]:
    """Per part of a family the wanted kind and the kind of every file Load Combined lists; None for unreadable headers and for VAE entries without a file in the vae folder."""
    encoders = ("text_encoders", folder_paths.get_filename_list("text_encoders"))
    listed = {"text_encoder": encoders, "vae": ("vae", nodes.VAELoader.vae_list(nodes.VAELoader)), "connector_encoder": encoders}
    parts = {}
    for part, (wanted, label) in COMPONENTS[family].items():
        folder, names = listed[part]
        parts[part] = {"wanted": wanted, "label": label, "files": {name: (info := listed_info(folder, name)) and info["kind"] for name in names}}
    return parts


def component_labels(folder: str | None) -> dict[str, dict]:
    """Per text encoder or VAE that Load Combined lists what kind of file it is and its precision, None for what the header does not say."""
    if folder not in ("text_encoders", "vae"):
        raise ValueError(f"Unknown model folder: {folder}")
    names = nodes.VAELoader.vae_list(nodes.VAELoader) if folder == "vae" else folder_paths.get_filename_list(folder)
    infos = {name: listed_info(folder, name) or {} for name in names}
    return {name: {"kind": info.get("label"), "precision": info.get("precision")} for name, info in infos.items()}


def misfits(family: str, clip_name: str, vae_name: str) -> list[str]:
    """The chosen files whose header says they do not fit the family, each with what it needs."""
    found = []
    for part, folder, name in (("text_encoder", "text_encoders", clip_name), ("vae", "vae", vae_name)):
        wanted, label = COMPONENTS[family][part]
        info = listed_info(folder, name)
        if info is not None and info["kind"] != wanted:
            found.append(f"{name} (needs {label})")
    return found


def log_misfits(family: str, clip_name: str, vae_name: str) -> None:
    """Names the files that do not fit in the log; nothing is blocked."""
    if found := misfits(family, clip_name, vae_name):
        logging.warning("MooBox Load Combined: does not fit %s: %s", family, ", ".join(found))


def runs_connector(unet_name: str, clip_name: str, qwen35_name: str) -> bool:
    """Whether the chosen Qwen3.5 encoder can be used, by the file headers. A log line says why not; a file that is no Qwen3.5 4B encoder is an error."""
    model = header_info(unet_path(unet_name))
    if model is None or model["connector"] != "v2":
        logging.warning("MooBox Load Combined: %s is not used, the model has no Qwen3.5 connector that can run here", qwen35_name)
        return False
    wanted, label = COMPONENTS["Anima"]["connector_encoder"]
    encoder = listed_info("text_encoders", qwen35_name)
    if encoder is None or encoder["kind"] != wanted:
        raise ValueError(f"{qwen35_name} is not a {label} encoder for the connector of this model")
    wanted, label = COMPONENTS["Anima"]["text_encoder"]
    encoder = listed_info("text_encoders", clip_name)
    if encoder is None or encoder["kind"] != wanted:
        logging.warning("MooBox Load Combined: the Qwen3.5 connector is not used, it needs %s as text encoder instead of %s", label, clip_name)
        return False
    return True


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

    # ComfyUI leaves the list check of the fields named here to this function; a saved name can have the folder of another system.
    @classmethod
    def validate_inputs(cls, ckpt_name=None):
        return check_names(ckpt_name=(ckpt_name, lambda name: listed_name(model_name("checkpoints", name), checkpoint_options())))

    @classmethod
    def execute(cls, ckpt_name):
        return io.NodeOutput(*nodes.CheckpointLoaderSimple().load_checkpoint(model_name("checkpoints", ckpt_name)))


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
    def validate_inputs(cls, unet_name=None):
        return check_names(unet_name=(unet_name, lambda name: model_name("diffusion_models", name)))

    @classmethod
    def execute(cls, unet_name, weight_dtype):
        return io.NodeOutput(nodes.UNETLoader().load_unet(model_name("diffusion_models", unet_name), weight_dtype)[0])


class MooBoxCombinedLoader(io.ComfyNode):
    @classmethod
    def define_schema(cls):
        return io.Schema(
            node_id="MooBoxCombinedLoader",
            display_name="Load Combined (MooBox)",
            category="MooBox/Loaders",
            description="Load Diffusion Model, Load CLIP and Load VAE in one node. The model list also holds the checkpoints without a text encoder, of which only the diffusion model is loaded. An Anima model also gets Model Sampling AuraFlow with shift and sampling, and one with a Qwen3.5 4B connector can use a Qwen3.5 encoder.",
            inputs=[
                io.Combo.Input("unet_name", options=unet_options(), extra_dict={"widgetType": "MOOBOX_MODEL", "modelFolder": "diffusion_models"}),
                io.Combo.Input("weight_dtype", options=nodes.UNETLoader.INPUT_TYPES()["required"]["weight_dtype"][0], advanced=True),
                io.Combo.Input("clip_name", options=folder_paths.get_filename_list("text_encoders"), extra_dict={"widgetType": "MOOBOX_COMPONENT", "modelFolder": "text_encoders"}),
                io.Combo.Input("type", options=nodes.CLIPLoader.INPUT_TYPES()["required"]["type"][0], advanced=True),
                io.Combo.Input("vae_name", options=nodes.VAELoader.vae_list(nodes.VAELoader), extra_dict={"widgetType": "MOOBOX_COMPONENT", "modelFolder": "vae"}),
                io.Combo.Input("device", options=["default", "cpu"], optional=True, advanced=True),
                io.Float.Input("shift", default=1.73, min=0.0, max=100.0, step=0.01, optional=True, tooltip="Model Sampling AuraFlow shift. Only shown and used for Anima models."),
                io.Combo.Input("sampling", options=["flow", "img_to_img_velocity"], default="flow", optional=True, advanced=True, tooltip="Model Sampling AuraFlow sampling. Only shown and used for Anima models."),
                io.Combo.Input("qwen35_name", options=["none", *folder_paths.get_filename_list("text_encoders")], default="none", optional=True,
                               tooltip="For an Anima 3.8B model with a Qwen3.5 4B connector: the Qwen3.5 4B encoder that the connector uses next to the text encoder. Only shown and used for such a model.",
                               extra_dict={"widgetType": "MOOBOX_COMPONENT", "modelFolder": "text_encoders"}),
            ],
            outputs=[io.Model.Output("MODEL"), io.Clip.Output("CLIP"), io.Vae.Output("VAE")],
        )

    @classmethod
    def validate_inputs(cls, unet_name=None, clip_name=None, vae_name=None, qwen35_name="none"):
        return check_names(unet_name=(unet_name, lambda name: listed_name(combined_name(name), unet_options())), clip_name=(clip_name, text_encoder_name),
                           vae_name=(vae_name, vae_entry), qwen35_name=(None if qwen35_name == "none" else qwen35_name, text_encoder_name))

    # The server reads the headers itself: the editor's hidden shift, sampling and qwen35_name do nothing for a model they are not meant for.
    @classmethod
    def execute(cls, unet_name, weight_dtype, clip_name, type, vae_name, device="default", shift=1.73, sampling="flow", qwen35_name="none"):
        unet_name, clip_name, vae_name = combined_name(unet_name), text_encoder_name(clip_name), vae_entry(vae_name)
        if qwen35_name != "none":
            qwen35_name = text_encoder_name(qwen35_name)
        connector = qwen35_name != "none" and runs_connector(unet_name, clip_name, qwen35_name)
        checkpoint = checkpoint_entry(unet_name)
        if checkpoint is None:
            model = nodes.UNETLoader().load_unet(unet_name, weight_dtype)[0]
        else:
            model = comfy.sd.load_diffusion_model(model_path("checkpoints", checkpoint), model_options=dict(WEIGHT_DTYPES[weight_dtype]))
        if anima_model(unet_name):
            model = nodes.NODE_CLASS_MAPPINGS["ModelSamplingAuraFlow"]().patch_aura(model, shift, sampling)[0]
            log_misfits("Anima", clip_name, vae_name)
        if connector:
            model = anima_expanded.add_connector(model, unet_path(unet_name))
            # The devices nodes.CLIPLoader.load_clip sets for "cpu".
            model_options = {"load_device": torch.device("cpu"), "offload_device": torch.device("cpu")} if device == "cpu" else {}
            clip = anima_expanded.load_expanded_clip(text_encoder_path(clip_name), text_encoder_path(qwen35_name), model_options)
        else:
            clip = nodes.CLIPLoader().load_clip(clip_name, type, device)[0]
        return io.NodeOutput(model, clip, nodes.VAELoader().load_vae(vae_name)[0])
