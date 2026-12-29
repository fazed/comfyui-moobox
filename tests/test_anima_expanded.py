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
except ModuleNotFoundError:
    raise unittest.SkipTest("torch is not installed")

add_comfy_to_path()
try:
    import comfy.options
    comfy.options.enable_args_parsing(False)
    from comfy.cli_args import args
    args.cpu = True
    import comfy.lora
    import comfy.model_patcher
    import comfy.ops
    import comfy.sample
    import comfy.sd
    import comfy.supported_models
    import comfy.supported_models_base
    import comfy.text_encoders.anima
    from comfy.ldm.anima.model import Anima, LLMAdapter
    from comfy.patcher_extension import WrapperExecutor, WrappersMP
    from comfy.text_encoders import qwen35
except ModuleNotFoundError as missing:
    raise unittest.SkipTest(f"{missing.name} is not installed (run inside ComfyUI)")
from safetensors.torch import load_file, save_file

package = types.ModuleType("moobox_expanded_pack")
package.__path__ = [str(Path(__file__).resolve().parents[1])]
sys.modules["moobox_expanded_pack"] = package
from moobox_expanded_pack import anima_connector, anima_expanded

FIXTURE = Path(__file__).parent / "fixtures" / "anima_connector_keys.json"
WIDTH, SOURCE = 32, 16
SMALL_QWEN35 = {"qwen35_4b": dict(hidden_size=SOURCE, intermediate_size=24, num_hidden_layers=32, num_attention_heads=2, num_key_value_heads=1, head_dim=256,
                                  linear_num_key_heads=2, linear_num_value_heads=2, linear_key_head_dim=8, linear_value_head_dim=8)}
SMALL_QWEN3 = {"qwen3_06b_model_config": dict(hidden_size=WIDTH, intermediate_size=48, num_hidden_layers=2, num_attention_heads=2, num_key_value_heads=1)}
METADATA = {
    "anima_v2_adapter_architecture": anima_expanded.ARCHITECTURE,
    "anima_v2_adapter_layer_indices": "[7, 15, 23, 31]",
    "anima_v2_adapter_semantic_query_tokens": "5",
    "anima_v2_adapter_semantic_resampler_blocks": "2",
    "anima_v2_adapter_semantic_resampler_dim": "24",
    "anima_v2_adapter_semantic_resampler_heads": "4",
    "anima_v2_adapter_semantic_resampler_mlp_hidden_dim": "20",
}
PREFIX = "net.anima_v2_connector."
TEXT = "1girl, (blue hair:1.3), a cat on the table"


def setUpModule():
    global scratch, small_qwen35, gradients
    gradients = torch.is_grad_enabled()
    torch.set_grad_enabled(False)
    torch.manual_seed(1)
    scratch = tempfile.TemporaryDirectory()
    small_qwen35 = patch.dict(qwen35.QWEN35_MODELS, SMALL_QWEN35)
    small_qwen35.start()


def tearDownModule():
    small_qwen35.stop()
    scratch.cleanup()
    torch.set_grad_enabled(gradients)


def fill(module, std=0.2):
    for parameter in module.parameters():
        parameter.normal_(std=std)
    return module


def small_adapter():
    return fill(LLMAdapter(source_dim=WIDTH, target_dim=WIDTH, model_dim=WIDTH, num_layers=2, num_heads=4, device="cpu", dtype=torch.float32, operations=comfy.ops.manual_cast))


def small_connector():
    return fill(anima_connector.SemanticConnector(num_blocks=2, model_dim=WIDTH, num_heads=4, source_dim=SOURCE, num_layers=4, num_queries=5, resampler_blocks=2, resampler_dim=24,
                                                  resampler_heads=4, mlp_hidden_dim=20, device="cpu", dtype=torch.float32, operations=comfy.ops.manual_cast))


def connector_inputs(batch=1):
    """timesteps, Qwen3 output, Qwen3.5 layers, mask, T5 ids, T5 weights."""
    return (torch.full((batch,), 0.4), torch.randn(batch, 9, WIDTH), torch.randn(batch, 4, 11, SOURCE), torch.ones(batch, 11, dtype=torch.long),
            torch.randint(0, 32128, (batch, 7), dtype=torch.int), torch.linspace(0.5, 1.5, 7).reshape(1, 7, 1).repeat(batch, 1, 1))


def connector_file(name, change=None, metadata=METADATA, prefix=PREFIX):
    """A model file with a small connector and one tensor of the model itself."""
    sd = {prefix + key: value.to(torch.bfloat16).clone() for key, value in small_connector().state_dict().items()}
    sd["net.x_embedder.proj.1.weight"] = torch.zeros(2, 2)
    if change is not None:
        change(sd)
    path = f"{scratch.name}/{name}.safetensors"
    save_file(sd, path, metadata=metadata)
    return path


def small_model():
    config = comfy.supported_models.Anima(dict(
        image_model="anima", max_img_h=240, max_img_w=240, max_frames=128, in_channels=16, out_channels=16, patch_spatial=2, patch_temporal=1, model_channels=48, num_blocks=1, num_heads=2,
        concat_padding_mask=True, crossattn_emb_channels=WIDTH, pos_emb_cls="rope3d", pos_emb_learnable=True, pos_emb_interpolation="crop", min_fps=1, max_fps=30,
        use_adaln_lora=True, adaln_lora_dim=8))
    config.set_inference_dtype(torch.float32, None)
    adapter = small_adapter()
    with patch("comfy.ldm.anima.model.LLMAdapter", return_value=adapter):
        model = config.get_model({}, device="cpu")
    fill(model.diffusion_model)
    return comfy.model_patcher.ModelPatcher(model, load_device=torch.device("cpu"), offload_device=torch.device("cpu"))


def qwen35_file_sd():
    """Bare keys, FP8 Linear weights, a projection head and a last layer that ends at the attention, as in the real file."""
    config = qwen35._make_config("qwen35_4b", dict(final_norm=False))
    sd = fill(qwen35.Qwen35Transformer(config, device="cpu", dtype=torch.bfloat16, ops=comfy.ops.manual_cast), std=0.1).state_dict()
    for key in list(sd):
        if key.startswith("layers.31.mlp.") or key == "layers.31.post_attention_layernorm.weight":
            del sd[key]
        elif key.endswith("_proj.weight"):
            sd[key] = sd[key].to(torch.float8_e4m3fn)
    sd["norm.0.weight"] = sd["norm.0.bias"] = sd["norm.3.bias"] = torch.zeros(SOURCE, dtype=torch.bfloat16)
    sd["norm.1.weight"] = sd["norm.3.weight"] = torch.zeros(SOURCE, SOURCE, dtype=torch.bfloat16)
    return {key: value.clone() for key, value in sd.items()}


def small_encoder():
    return anima_expanded.Qwen35Encoder(device="cpu", dtype=torch.bfloat16)


class Connector(unittest.TestCase):
    def test_state_dict_is_that_of_the_published_model(self):
        connector = anima_connector.SemanticConnector(num_blocks=6, model_dim=1024, num_heads=16, source_dim=2560, num_layers=4, num_queries=64, resampler_blocks=6, resampler_dim=2048,
                                                      resampler_heads=16, mlp_hidden_dim=5632, device="meta", dtype=torch.bfloat16, operations=comfy.ops.manual_cast)
        self.assertEqual({key: list(value.shape) for key, value in connector.state_dict().items()}, json.loads(FIXTURE.read_text()))

    def test_adds_nothing_when_its_outputs_are_zero(self):
        connector, adapter, inputs = small_connector(), small_adapter(), connector_inputs(batch=2)
        for attention in [*connector.quality_anchor.semantic_attentions, *connector.v2_attentions]:
            attention.o_proj.weight.zero_()
        _, qwen3, _, _, ids, weights = inputs
        native = Anima.preprocess_text_embeds(types.SimpleNamespace(llm_adapter=adapter), qwen3, ids, t5xxl_weights=weights)
        self.assertEqual(native.shape, (2, 512, WIDTH))
        self.assertTrue(torch.equal(connector(adapter, *inputs), native))

    def test_changes_the_result_and_follows_the_timestep(self):
        connector, adapter, (timesteps, *inputs) = small_connector(), small_adapter(), connector_inputs()
        qwen3, _, _, ids, weights = inputs
        native = Anima.preprocess_text_embeds(types.SimpleNamespace(llm_adapter=adapter), qwen3, ids, t5xxl_weights=weights)
        early, late = connector(adapter, timesteps, *inputs), connector(adapter, timesteps + 0.4, *inputs)
        self.assertTrue(early.isfinite().all())
        self.assertGreater((early - native).abs().max().item(), 1e-3)
        self.assertGreater((early - late).abs().max().item(), 1e-4)

    def test_masked_tokens_do_not_count(self):
        connector, adapter, (timesteps, qwen3, states, mask, ids, weights) = small_connector(), small_adapter(), connector_inputs()
        mask[:, 8:] = 0
        other = states.clone()
        other[:, :, 8:] = 5.0
        self.assertTrue(torch.equal(connector(adapter, timesteps, qwen3, states, mask, ids, weights), connector(adapter, timesteps, qwen3, other, mask, ids, weights)))

    def test_longer_prompts_are_not_cut(self):
        timesteps, qwen3, states, mask, _, _ = connector_inputs()
        out = small_connector()(small_adapter(), timesteps, qwen3, states, mask, torch.zeros(1, 600, dtype=torch.int), torch.ones(1, 600, 1))
        self.assertEqual(out.shape, (1, 600, WIDTH))


class ConnectorOnModel(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = small_model()

    def conds(self, batch=1):
        timesteps, *values = connector_inputs(batch)
        return dict(zip(anima_expanded.CONDS, values))

    def test_loads_every_tensor_of_the_file(self):
        for prefix in (PREFIX, "model.diffusion_model.anima_v2_connector."):
            path = connector_file("loads", prefix=prefix)
            sd = load_file(path)
            [patcher] = anima_expanded.add_connector(self.model, path).get_additional_models_with_key(anima_expanded.CONNECTOR_KEY)
            loaded = patcher.model.state_dict()
            self.assertEqual({prefix + key for key in loaded}, {key for key in sd if key.startswith(prefix)})
            self.assertTrue(all(torch.equal(value, sd[prefix + key]) for key, value in loaded.items()))
            self.assertEqual({value.dtype for value in loaded.values()}, {torch.bfloat16})

    def test_refuses_a_file_that_does_not_fit(self):
        def no_connector(sd):
            for key in [key for key in sd if key.startswith(PREFIX)]:
                del sd[key]
        cases = {
            "missing": (RuntimeError, "Missing key", dict(change=lambda sd: sd.pop(PREFIX + "v2_attentions.1.q_proj.weight"))),
            "missing_raw": (RuntimeError, "Missing key", dict(change=lambda sd: sd.pop(PREFIX + "semantic_resampler.query_tokens"))),
            "unexpected": (RuntimeError, "Unexpected key", dict(change=lambda sd: sd.update({PREFIX + "extra.weight": torch.zeros(2)}))),
            "none": (ValueError, "No Qwen3.5 connector", dict(change=no_connector)),
            "architecture": (ValueError, "Unsupported", dict(metadata={**METADATA, "anima_v2_adapter_architecture": "anima_progressive_qwen35_cross_adapter_v1"})),
            "layers": (ValueError, "Unsupported", dict(metadata={**METADATA, "anima_v2_adapter_layer_indices": "[6, 14, 22, 30]"})),
            "no_metadata": (ValueError, "Unsupported", dict(metadata=None)),
        }
        for name, (error, message, options) in cases.items():
            with self.subTest(name), self.assertRaisesRegex(error, message):
                anima_expanded.add_connector(self.model, connector_file(name, **options))

    def test_only_the_clone_carries_the_connector(self):
        before = set(self.model.model.state_dict())
        expanded = anima_expanded.add_connector(self.model, connector_file("clone"))
        key, diffusion = anima_expanded.CONNECTOR_KEY, WrappersMP.DIFFUSION_MODEL
        self.assertEqual(self.model.get_additional_models(), [])
        self.assertNotIn(key, self.model.wrappers.get(diffusion, {}))
        self.assertEqual(set(self.model.model.state_dict()), before)
        for patcher in (expanded, expanded.clone()):
            self.assertEqual(len(patcher.get_additional_models_with_key(key)), 1)
            self.assertEqual(len(patcher.wrappers[diffusion][key]), 1)
            self.assertIs(patcher.model, self.model.model)

    def test_wrapper_passes_a_call_without_the_extras_through(self):
        connector, original = Mock(), Mock()
        x, timesteps, context, options = torch.randn(1), torch.randn(1), torch.randn(1), {}
        WrapperExecutor.new_class_executor(original, object(), [anima_expanded.connector_wrapper(connector)]).execute(x, timesteps, context, None, "mask", transformer_options=options)
        connector.assert_not_called()
        (*positional,), named = original.call_args
        self.assertTrue(all(got is sent for got, sent in zip(positional, (x, timesteps, context, None, "mask"), strict=True)))
        self.assertEqual(list(named), ["transformer_options"])
        self.assertIs(named["transformer_options"], options)

    def test_wrapper_replaces_the_context(self):
        connector, original, adapter = Mock(return_value="expanded"), Mock(), object()
        executor = WrapperExecutor.new_class_executor(original, types.SimpleNamespace(llm_adapter=adapter), [anima_expanded.connector_wrapper(connector)])
        executor.execute("x", "t", "native", None, None, **{name: name for name in anima_expanded.CONDS}, other=1)
        connector.assert_called_once_with(adapter, "t", *anima_expanded.CONDS)
        original.assert_called_once_with("x", "t", "expanded", None, None, other=1)

    def sample(self, model, positive):
        negative = [[torch.zeros(1, 4, WIDTH), {"t5xxl_ids": torch.zeros(3, dtype=torch.int), "t5xxl_weights": torch.ones(3)}]]
        noise = torch.randn(2, 16, 1, 8, 8, generator=torch.manual_seed(5))
        with torch.inference_mode():
            return comfy.sample.sample(model, noise, 2, 3.0, "euler", "simple", positive, negative, torch.zeros_like(noise), disable_pbar=True, seed=5)

    def test_sampling_runs_the_connector_for_expanded_conditioning_only(self):
        expanded_model = anima_expanded.add_connector(self.model, connector_file("sample")).clone()
        conds = self.conds()
        fields = {"t5xxl_ids": conds["moobox_t5xxl_ids"][0], "t5xxl_weights": conds["moobox_t5xxl_weights"][0, :, 0]}
        native = [[conds["moobox_qwen3"], fields]]
        expanded = [[conds["moobox_qwen3"], {**fields, "model_conds": {name: comfy.conds.CONDRegular(value) for name, value in conds.items()}}]]
        want = self.sample(self.model, native)
        self.assertTrue(want.isfinite().all())
        self.assertTrue(torch.equal(self.sample(expanded_model, native), want))
        # The extras keep the positive and the negative prompt out of one batch, which only changes the rounding.
        self.assertLess((self.sample(self.model, expanded) - want).abs().max().item(), 1e-4)
        got = self.sample(expanded_model, expanded)
        self.assertTrue(got.isfinite().all())
        self.assertGreater((got - want).abs().max().item(), 1e-2)


class Encoder(unittest.TestCase):
    def test_loads_a_file_with_a_head_and_a_short_last_layer(self):
        sd, encoder = qwen35_file_sd(), small_encoder()
        for parameter in encoder.transformer.parameters():
            parameter.fill_(float("nan"))
        result = encoder.load_sd(sd)
        self.assertEqual((result.missing_keys, result.unexpected_keys), ([], []))
        encoder.set_clip_options({"execution_device": torch.device("cpu")})
        states, mask = encoder.encode_layers([[(token, 1.0) for token in range(100, 170)]])
        self.assertEqual((states.shape, states.dtype), ((1, 4, 70, SOURCE), torch.float32))
        self.assertTrue(states.isfinite().all())
        self.assertEqual(mask.tolist(), [[1] * 70])

    def test_returns_the_layers_that_core_computes(self):
        sd, encoder = qwen35_file_sd(), small_encoder()
        encoder.load_sd(sd)
        encoder.set_clip_options({"execution_device": torch.device("cpu")})
        tokens = list(range(100, 170))
        states, mask = encoder.encode_layers([[(token, 1.0) for token in tokens]])
        core = qwen35.Qwen35Transformer(qwen35._make_config("qwen35_4b", dict(final_norm=False)), device="cpu", dtype=torch.bfloat16, ops=comfy.ops.manual_cast)
        result = core.load_state_dict({key: value for key, value in sd.items() if not key.startswith("norm.")}, strict=False)
        self.assertEqual({key.rsplit(".", 2)[0] for key in result.missing_keys}, {"layers.31.mlp", "layers.31"})
        for parameter in [*core.layers[-1].mlp.parameters(), core.layers[-1].post_attention_layernorm.weight]:
            parameter.zero_()
        _, want = core(torch.tensor([tokens]), attention_mask=mask, intermediate_output=[8, 16, 24, 32], dtype=torch.float32)
        self.assertTrue(torch.equal(states, want))
        self.assertGreater((states[:, 3] - states[:, 2]).abs().max().item(), 1e-3)


class Clip(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        model = comfy.text_encoders.anima.AnimaTEModel(dtype=torch.float32, model_options=SMALL_QWEN3)
        cls.qwen3 = {key: value.clone() for key, value in fill(model.qwen3_06b.transformer, std=0.1).state_dict().items()}
        cls.qwen35 = qwen35_file_sd()
        cls.paths = [f"{scratch.name}/qwen3.safetensors", f"{scratch.name}/qwen35.safetensors"]
        save_file(cls.qwen3, cls.paths[0])
        save_file(cls.qwen35, cls.paths[1], metadata={"format": "pt"})
        cls.clip = anima_expanded.load_expanded_clip(*cls.paths, model_options=SMALL_QWEN3)
        target = comfy.supported_models_base.ClipTarget(comfy.text_encoders.anima.AnimaTokenizer, comfy.text_encoders.anima.te(**comfy.sd.llama_detect([cls.qwen3])))
        cls.plain = comfy.sd.CLIP(target, state_dict=[dict(cls.qwen3)], model_options=SMALL_QWEN3)

    def assertSameFields(self, got, want):
        self.assertEqual(got.keys(), want.keys())
        for key, value in want.items():
            if torch.is_tensor(value):
                self.assertTrue(torch.equal(got[key], value) and got[key].dtype == value.dtype, key)
            else:
                self.assertEqual(got[key], value)

    def test_routes_each_file_to_its_encoder(self):
        model = self.clip.cond_stage_model
        for part, sd in ((model.qwen3_06b, self.qwen3), (model.qwen3_06b.qwen35_4b, {key: value for key, value in self.qwen35.items() if not key.startswith("norm.")})):
            for parameter in part.transformer.parameters():
                parameter.fill_(float("nan"))
            missing, unexpected = self.clip.load_sd(dict(sd))
            self.assertEqual((missing, unexpected), ([], []))
            loaded = part.transformer.state_dict()
            self.assertTrue(all(torch.equal(loaded[key if key.startswith("model.") else "qwen35." + key].float(), value.float()) for key, value in sd.items()))
        self.assertEqual(model.dtypes, {torch.float32, torch.bfloat16})
        self.assertEqual(model.qwen3_06b.qwen35_4b.transformer.dtype, torch.bfloat16)

    def test_keeps_the_names_that_loras_patch(self):
        want = comfy.lora.model_lora_keys_clip(self.plain.cond_stage_model, {})
        got = comfy.lora.model_lora_keys_clip(self.clip.cond_stage_model, {})
        self.assertEqual(got["lora_te_layers_0_self_attn_q_proj"], "qwen3_06b.transformer.model.layers.0.self_attn.q_proj.weight")
        self.assertEqual({name: got.get(name) for name in want}, want)

    def test_is_a_normal_anima_clip_by_default(self):
        tokens = self.clip.tokenize(TEXT)
        self.assertEqual(tokens, self.plain.tokenize(TEXT))
        with patch.object(anima_expanded.Qwen35Encoder, "encode_layers") as encode_layers:
            [[cond, fields]] = self.clip.encode_from_tokens_scheduled(tokens)
        encode_layers.assert_not_called()
        [[want, want_fields]] = self.plain.encode_from_tokens_scheduled(tokens)
        self.assertTrue(torch.equal(cond, want))
        self.assertSameFields(fields, want_fields)

    def test_runs_qwen35_when_asked(self):
        tokens = self.clip.tokenize(TEXT, qwen35=True)
        want = comfy.text_encoders.qwen35.Qwen35Tokenizer().tokenize_with_weights(TEXT)
        self.assertEqual([token for token, _ in tokens["qwen35_4b"][0]], [token for token, _ in want[0]])
        self.assertEqual({weight for _, weight in tokens["qwen35_4b"][0]}, {1.0})
        self.assertEqual({key: value for key, value in tokens.items() if key != "qwen35_4b"}, self.plain.tokenize(TEXT))
        fields = self.clip.encode_from_tokens(tokens, return_dict=True)
        count = len(tokens["qwen35_4b"][0])
        self.assertEqual((fields["moobox_qwen35"].shape, fields["moobox_qwen35_mask"].tolist()), ((1, 4, count, SOURCE), [[1] * count]))
        self.assertEqual(len(self.clip.tokenize(TEXT, return_word_ids=True, qwen35=True)["qwen35_4b"][0][0]), 3)

    def test_options_reach_both_encoders(self):
        model = self.clip.cond_stage_model
        model.set_clip_options({"execution_device": "somewhere"})
        self.assertEqual((model.qwen3_06b.execution_device, model.qwen3_06b.qwen35_4b.execution_device), ("somewhere", "somewhere"))
        model.reset_clip_options()
        self.assertEqual((model.qwen3_06b.execution_device, model.qwen3_06b.qwen35_4b.execution_device), (None, None))

    def test_conditioning_carries_what_the_connector_needs(self):
        [[cond, fields]] = anima_expanded.encode_expanded(self.clip, TEXT)
        [[want, want_fields]] = self.plain.encode_from_tokens_scheduled(self.plain.tokenize(TEXT))
        conds = {name: value.cond for name, value in fields.pop("model_conds").items()}
        self.assertTrue(torch.equal(cond, want))
        self.assertSameFields(fields, want_fields)
        self.assertEqual(tuple(conds), anima_expanded.CONDS)
        self.assertIs(conds["moobox_qwen3"], cond)
        count, t5 = len(self.clip.tokenize(TEXT, qwen35=True)["qwen35_4b"][0]), len(want_fields["t5xxl_ids"])
        self.assertEqual({name: (tuple(value.shape), value.dtype) for name, value in conds.items() if name != "moobox_qwen3"}, {
            "moobox_qwen35": ((1, 4, count, SOURCE), torch.float32), "moobox_qwen35_mask": ((1, count), torch.int64),
            "moobox_t5xxl_ids": ((1, t5), torch.int32), "moobox_t5xxl_weights": ((1, t5, 1), torch.float32)})
        self.assertIn(1.3, [round(weight, 4) for weight in conds["moobox_t5xxl_weights"].flatten().tolist()])

    def test_only_the_clip_with_both_encoders_and_its_clones_are_recognised(self):
        self.assertTrue(anima_expanded.is_expanded_clip(self.clip))
        self.assertTrue(anima_expanded.is_expanded_clip(self.clip.clone()))
        for other in (self.plain, None, object()):
            self.assertFalse(anima_expanded.is_expanded_clip(other))

    def test_the_native_part_is_the_plain_encoding_and_leaves_the_source_alone(self):
        expanded = anima_expanded.encode_expanded(self.clip, TEXT)
        [[cond, fields]] = anima_expanded.native_conditioning(expanded)
        [[want, want_fields]] = self.plain.encode_from_tokens_scheduled(self.plain.tokenize(TEXT))
        self.assertTrue(torch.equal(cond, want))
        self.assertSameFields(fields, want_fields)
        self.assertEqual(tuple(expanded[0][1]["model_conds"]), anima_expanded.CONDS)

    def test_an_empty_prompt_stays_native(self):
        [[cond, fields]] = anima_expanded.encode_expanded(self.clip, "")
        [[want, want_fields]] = self.plain.encode_from_tokens_scheduled(self.plain.tokenize(""))
        self.assertTrue(torch.equal(cond, want))
        self.assertSameFields(fields, want_fields)

    def test_release_unloads_the_patcher_of_the_clip_only(self):
        with patch("comfy.model_management.unload_model_and_clones") as unload:
            anima_expanded.release(self.clip)
        unload.assert_called_once_with(self.clip.patcher, unload_additional_models=False)

    def test_patcher_can_be_loaded_again(self):
        load, arguments = self.clip.patcher.cached_patcher_init
        patcher = load(*arguments, disable_dynamic=True)
        self.assertIsInstance(patcher.model.qwen3_06b.qwen35_4b, anima_expanded.Qwen35Encoder)
        self.assertEqual(set(patcher.model.state_dict()), set(self.clip.cond_stage_model.state_dict()))


class Modules(unittest.TestCase):
    def test_keep_no_tensors(self):
        for module in (anima_connector, anima_expanded):
            for name, value in vars(module).items():
                if name.startswith("__"):
                    continue
                values = value.values() if isinstance(value, dict) else value if isinstance(value, (list, tuple, set)) else [value]
                self.assertFalse(any(isinstance(item, (torch.Tensor, torch.nn.Module)) for item in values), f"{module.__name__}.{name}")


if __name__ == "__main__":
    unittest.main()
