"""Anima 3.8B with its Qwen3.5 connector: the Qwen3.5 encoder, a CLIP with both text encoders, the conditioning and the connector on the model."""
import json

import safetensors
import torch

import comfy.conds
import comfy.model_management
import comfy.model_patcher
import comfy.ops
import comfy.patcher_extension
import comfy.sd
import comfy.supported_models_base
import comfy.text_encoders.anima
import comfy.text_encoders.qwen35
import comfy.utils
import folder_paths
from comfy import sd1_clip

from .anima_connector import SemanticConnector
from .logic import ANIMA_CONNECTOR

ARCHITECTURE = "anima_qwen35_quality_anchored_semantic_connector_v2"
CONNECTOR_KEY = "moobox_anima_connector"
# The Qwen3.5 layers whose output the connector was trained on.
LAYERS = [7, 15, 23, 31]
# What the connector reads from the conditioning, in the order of SemanticConnector.forward.
CONDS = ("moobox_qwen3", "moobox_qwen35", "moobox_qwen35_mask", "moobox_t5xxl_ids", "moobox_t5xxl_weights")


class NoMLP(torch.nn.Module):
    def forward(self, x, norm=None):
        return 0


class Qwen35Backbone(torch.nn.Module):
    def __init__(self, config_dict, dtype, device, operations):
        super().__init__()
        config = comfy.text_encoders.qwen35._make_config("qwen35_4b", {**config_dict, "final_norm": False})
        self.num_layers = config.num_hidden_layers
        # Not `model`: LoRA names such as transformer.model.layers.0 have to keep meaning Qwen3 0.6B.
        self.qwen35 = comfy.text_encoders.qwen35.Qwen35Transformer(config, device=device, dtype=dtype, ops=operations)
        # The encoder file made for Anima ends at the attention of the last layer.
        self.qwen35.layers[-1].mlp = NoMLP()
        self.qwen35.layers[-1].post_attention_layernorm = None
        self.dtype = dtype

    def get_input_embeddings(self):
        return self.qwen35.embed_tokens

    def forward(self, input_ids, *args, **kwargs):
        return self.qwen35(input_ids, *args, **kwargs)


class Qwen35Encoder(sd1_clip.SDClipModel):
    def __init__(self, device="cpu", dtype=None, model_options={}):
        super().__init__(device=device, textmodel_json_config={}, dtype=dtype, special_tokens={}, layer_norm_hidden_state=False, model_class=Qwen35Backbone,
                         enable_attention_masks=True, return_attention_masks=True, model_options=model_options)
        self.special_tokens = {"pad": self.transformer.qwen35.config.stop_tokens[0]}

    def load_sd(self, sd):
        # norm.* is a projection head that the connector does not use.
        return super().load_sd({"qwen35." + key: value for key, value in sd.items() if not key.startswith("norm.")})

    def encode_layers(self, token_weight_pairs):
        """The outputs of LAYERS as [batch, layer, token, width] and the attention mask."""
        tokens = [[token[0] for token in section] for section in token_weight_pairs]
        embeds, mask, num_tokens, embeds_info = self.process_tokens(tokens, self.execution_device)
        # ComfyUI counts the input of each layer, so the output of layer 7 is number 8.
        _, states = self.transformer(None, mask, embeds=embeds, num_tokens=num_tokens, intermediate_output=[layer + 1 for layer in LAYERS], dtype=torch.float32, embeds_info=embeds_info)
        return states, mask


class ExpandedTokenizer(comfy.text_encoders.anima.AnimaTokenizer):
    def __init__(self, embedding_directory=None, tokenizer_data={}):
        super().__init__(embedding_directory=embedding_directory, tokenizer_data=tokenizer_data)
        self.qwen35_4b = comfy.text_encoders.qwen35.Qwen35Tokenizer(embedding_directory=embedding_directory, tokenizer_data=tokenizer_data, embedding_size=2560, embedding_key="qwen35_4b")

    def tokenize_with_weights(self, text, return_word_ids=False, qwen35=False, **kwargs):
        out = super().tokenize_with_weights(text, return_word_ids, **kwargs)
        if qwen35:
            sections = self.qwen35_4b.tokenize_with_weights(text, return_word_ids, **kwargs)
            out["qwen35_4b"] = [[(token[0], 1.0, *token[2:]) for token in section] for section in sections]  # as AnimaTokenizer does for Qwen3
        return out


def expanded_te(qwen3_detect, dtype_qwen35, qwen35_quantization_metadata=None):
    class ExpandedTEModel(comfy.text_encoders.anima.te(**qwen3_detect)):
        def __init__(self, device="cpu", dtype=None, model_options={}):
            super().__init__(device=device, dtype=dtype, model_options=model_options)
            if qwen35_quantization_metadata is not None:
                model_options = {**model_options, "quantization_metadata": qwen35_quantization_metadata}
            # Inside qwen3_06b, because ComfyUI maps kohya's lora_te_ names only for a CLIP whose keys all start with one encoder.
            self.qwen3_06b.qwen35_4b = Qwen35Encoder(device=device, dtype=dtype_qwen35, model_options={**model_options, "model_name": "qwen35_4b"})
            self.dtypes.add(dtype_qwen35)

        def set_clip_options(self, options):
            super().set_clip_options(options)
            self.qwen3_06b.qwen35_4b.set_clip_options(options)

        def reset_clip_options(self):
            super().reset_clip_options()
            self.qwen3_06b.qwen35_4b.reset_clip_options()

        def encode_token_weights(self, token_weight_pairs):
            cond, pooled, extra = super().encode_token_weights(token_weight_pairs)
            if "qwen35_4b" in token_weight_pairs:
                states, mask = self.qwen3_06b.qwen35_4b.encode_layers(token_weight_pairs["qwen35_4b"])
                device = comfy.model_management.intermediate_device()
                extra["moobox_qwen35"] = states.to(device)
                extra["moobox_qwen35_mask"] = mask.to(device)
            return cond, pooled, extra

        def load_sd(self, sd):
            if "layers.0.linear_attn.A_log" in sd:
                return self.qwen3_06b.qwen35_4b.load_sd(sd)
            return super().load_sd(sd)
    return ExpandedTEModel


def load_expanded_clip(qwen3_path, qwen35_path, model_options={}, disable_dynamic=False):
    """A CLIP that is a normal Anima text encoder and also holds Qwen3.5 4B, for `encode_expanded`."""
    state_dicts, tokenizer_data = [], {}
    for path in (qwen3_path, qwen35_path):
        sd, metadata = comfy.utils.load_torch_file(path, safe_load=True, return_metadata=True)
        if model_options.get("custom_operations", None) is None:
            sd, metadata = comfy.utils.convert_old_quants(sd, model_prefix="", metadata=metadata)
        tokenizer_data.update({key: value for key, value in (metadata or {}).items() if key.endswith("_tokenizer_json")})
        state_dicts.append(sd)
    qwen3_sd, qwen35_sd = state_dicts
    te = expanded_te(comfy.sd.llama_detect([qwen3_sd]), qwen35_sd["layers.0.input_layernorm.weight"].dtype, comfy.utils.detect_layer_quantization(qwen35_sd, ""))
    clip = comfy.sd.CLIP(comfy.supported_models_base.ClipTarget(ExpandedTokenizer, te), embedding_directory=folder_paths.get_folder_paths("embeddings"),
                         tokenizer_data=tokenizer_data, parameters=sum(comfy.utils.calculate_parameters(sd) for sd in state_dicts), state_dict=state_dicts,
                         model_options=model_options, disable_dynamic=disable_dynamic)
    clip.patcher.cached_patcher_init = (load_expanded_clip_patcher, (qwen3_path, qwen35_path, model_options))
    return clip


def load_expanded_clip_patcher(qwen3_path, qwen35_path, model_options={}, disable_dynamic=False):
    return load_expanded_clip(qwen3_path, qwen35_path, model_options, disable_dynamic).patcher


def is_expanded_clip(clip):
    """Whether `clip` comes from `load_expanded_clip`; clones, such as those of a LoRA loader, share its tokenizer."""
    return isinstance(getattr(clip, "tokenizer", None), ExpandedTokenizer)


def encode_expanded(clip, text):
    """Conditioning for a model with the connector. Its normal fields are those of a plain Anima encoding, for a model without."""
    conditioning = clip.encode_from_tokens_scheduled(clip.tokenize(text, qwen35=True))
    for cond, fields in conditioning:
        states, mask = fields.pop("moobox_qwen35"), fields.pop("moobox_qwen35_mask")
        # An empty prompt is one masked padding token, and attention over masked tokens only gives NaN: leave it native.
        if mask.any():
            values = (cond, states, mask, fields["t5xxl_ids"].unsqueeze(0), fields["t5xxl_weights"].unsqueeze(0).unsqueeze(-1))
            fields["model_conds"] = {name: comfy.conds.CONDRegular(value) for name, value in zip(CONDS, values)}
    return conditioning


def native_conditioning(conditioning):
    """Conditioning from `encode_expanded` without what the connector reads."""
    return [[cond, {name: value for name, value in fields.items() if name != "model_conds"}] for cond, fields in conditioning]


def release(clip):
    """Takes both text encoders out of VRAM; ComfyUI loads them again when something encodes with the CLIP."""
    comfy.model_management.unload_model_and_clones(clip.patcher, unload_additional_models=False)


def load_connector(path, llm_adapter, device):
    with safetensors.safe_open(path, framework="pt") as file:
        metadata = file.metadata() or {}
        keys = [key for key in file.keys() if ANIMA_CONNECTOR in key]
        if not keys:
            raise ValueError(f"No Qwen3.5 connector in {path}")
        if metadata.get("anima_v2_adapter_architecture") != ARCHITECTURE or json.loads(metadata["anima_v2_adapter_layer_indices"]) != LAYERS:
            raise ValueError(f"Unsupported Qwen3.5 connector in {path}")
        sd = {key.partition(ANIMA_CONNECTOR)[2]: file.get_tensor(key) for key in keys}

    def size(name):
        return int(metadata["anima_v2_adapter_semantic_" + name])

    attention = llm_adapter.blocks[0].self_attn
    connector = SemanticConnector(
        num_blocks=len(llm_adapter.blocks), model_dim=attention.query_dim, num_heads=attention.n_heads,
        source_dim=comfy.text_encoders.qwen35.QWEN35_MODELS["qwen35_4b"]["hidden_size"], num_layers=len(LAYERS), num_queries=size("query_tokens"),
        resampler_blocks=size("resampler_blocks"), resampler_dim=size("resampler_dim"), resampler_heads=size("resampler_heads"), mlp_hidden_dim=size("resampler_mlp_hidden_dim"),
        device=device, dtype=comfy.utils.weight_dtype(sd), operations=comfy.ops.manual_cast)
    return connector, sd


def connector_wrapper(connector):
    def wrapper(executor, x, timesteps, context, *args, **kwargs):
        if CONDS[0] in kwargs:
            context = connector(executor.class_obj.llm_adapter, timesteps, *[kwargs.pop(name) for name in CONDS])
        return executor(x, timesteps, context, *args, **kwargs)
    return wrapper


def add_connector(model, path):
    """A clone of the loaded Anima `model` that runs the connector of its model file `path` for conditioning from `encode_expanded`."""
    offload_device = comfy.model_management.unet_offload_device()
    connector, sd = load_connector(path, model.model.diffusion_model.llm_adapter, offload_device)
    patcher = comfy.model_patcher.CoreModelPatcher(connector, load_device=model.load_device, offload_device=offload_device)
    connector.load_state_dict(sd, assign=patcher.is_dynamic())
    model = model.clone()
    model.set_additional_models(CONNECTOR_KEY, [patcher])
    model.add_wrapper_with_key(comfy.patcher_extension.WrappersMP.DIFFUSION_MODEL, CONNECTOR_KEY, connector_wrapper(connector))
    return model
