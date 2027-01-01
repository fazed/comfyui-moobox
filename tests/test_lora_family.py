import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from logic import ANIMA_NEXT_SIZE, ANIMA_SIZES, SD_FAMILY, anima_block_map, anima_lora_blocks, anima_lora_fit, anima_lora_size, lora_family, model_family, remap_anima_lora


def tensor(*shape):
    return {"dtype": "F16", "shape": list(shape), "data_offsets": [0, 0]}


class LoraFamilyTests(unittest.TestCase):
    def test_each_family_by_key_and_width(self):
        self.assertEqual(lora_family({"diffusion_model.blocks.3.attn.wq.lora_A.weight": tensor(16, 6144)}), "Krea 2")
        self.assertEqual(lora_family({"lora_unet_layers_0_proj_q.lora_down.weight": tensor(32, 3072)}), "MOSS")
        self.assertEqual(lora_family({"lora_unet_blocks_7_self_attn_q_proj.lora_down.weight": tensor(32, 2048)}), "Anima")
        self.assertEqual(lora_family({"lora_unet_blocks_7_cross_attn_q_proj.lora_down.weight": tensor(32, 2048)}), "Anima")
        self.assertEqual(lora_family({"lora_unet_input_blocks_4_1_proj_in.lora_down.weight": tensor(8, 640)}), "SDXL")
        self.assertEqual(lora_family({"lora_unet_down_blocks_1_attentions_0_proj_in.lora_down.weight": tensor(8, 640)}), "SDXL")

    def test_older_stable_diffusion_by_its_text_width_in_every_lora_format(self):
        for layer in ("lora_unet_input_blocks_4_1_transformer_blocks_0_attn2_to_k", "lora_unet_down_blocks_1_attentions_0_transformer_blocks_0_attn2_to_v"):
            for width, family in ((768, SD_FAMILY), (1024, SD_FAMILY), (2048, "SDXL"), (1280, "SDXL")):
                for header in ({layer + ".lora_down.weight": tensor(8, width)}, {layer + ".hada_w1_b": tensor(8, width)}, {layer + ".lokr_w1": tensor(8, 8), layer + ".lokr_w2": tensor(160, width // 8)},
                               {layer + ".lokr_w1_b": tensor(2, 8), layer + ".lokr_w2_a": tensor(160, 4), layer + ".lokr_w2_b": tensor(4, width // 8)}):
                    self.assertEqual(lora_family(header), family, (width, header))

    def test_older_stable_diffusion_by_attention_where_sdxl_has_none(self):
        for block in ("input_blocks_1_1", "input_blocks_2_1", "output_blocks_9_1", "output_blocks_11_1", "down_blocks_0_attentions_0", "up_blocks_3_attentions_2"):
            self.assertEqual(lora_family({f"lora_unet_{block}_proj_in.lora_down.weight": tensor(8, 320)}), SD_FAMILY, block)

    def test_sdxl_by_any_sign_of_its_own(self):
        for key in ("lora_unet_input_blocks_7_1_transformer_blocks_9_ff_net_2.lora_down.weight", "lora_unet_mid_block_attentions_0_transformer_blocks_1_attn1_to_q.lora_down.weight",
                    "lora_te2_text_model_encoder_layers_0_mlp_fc1.lora_down.weight"):
            self.assertEqual(lora_family({key: tensor(8, 1280), "lora_unet_mid_block_attentions_0_transformer_blocks_0_attn2_to_k.lora_down.weight": tensor(8, 768)}), "SDXL", key)

    def test_a_header_that_does_not_tell_stays_sdxl(self):
        layer = "lora_unet_mid_block_attentions_0_transformer_blocks_0_"
        for header in ({layer + "attn1_to_q.lora_down.weight": tensor(8, 1280)}, {layer + "attn2_to_k.lokr_w1": tensor(8, 96)}, {layer + "attn2_to_k.lora_down.weight": "broken"},
                       {"lora_unet_input_blocks_1_0_in_layers_2.lora_down.weight": tensor(8, 320, 3, 3)}, {"lora_unet_up_blocks_0_resnets_0_conv1.lora_down.weight": tensor(8, 2560, 3, 3)},
                       {layer + "attn2_to_q.lora_down.weight": tensor(8, 1024), "lora_te_text_model_encoder_layers_0_mlp_fc1.lora_down.weight": tensor(8, 768)}):
            self.assertEqual(lora_family(header), "SDXL", header)

    def test_anima_in_every_lora_format(self):
        for key, shape in (
            ("diffusion_model.blocks.7.cross_attn.q_proj.lora_A.weight", (32, 2048)),
            ("diffusion_model.blocks.7.self_attn.q_proj.lora_down.weight", (32, 2048)),
            ("lora_unet_blocks_7_self_attn_q_proj.hada_w1_b", (32, 2048)),
        ):
            self.assertEqual(lora_family({"diffusion_model.blocks.7.self_attn.q_proj.alpha": tensor(), key: tensor(*shape)}), "Anima", key)
        layer = "lora_unet_blocks_7_self_attn_q_proj"
        self.assertEqual(lora_family({layer + ".lokr_w1": tensor(8, 8), layer + ".lokr_w2_a": tensor(256, 32), layer + ".lokr_w2_b": tensor(32, 256)}), "Anima")
        self.assertEqual(lora_family({layer + ".lokr_w1": tensor(4, 4), layer + ".lokr_w2": tensor(512, 512)}), "Anima")
        self.assertEqual(lora_family({layer + ".lokr_w1": tensor(4, 4), layer + ".lokr_w2": tensor(256, 256)}), "Unknown")
        self.assertEqual(lora_family({layer + ".lokr_w1": tensor(8, 8)}), "Unknown")

    def test_other_models_with_numbered_blocks_are_not_anima(self):
        self.assertEqual(lora_family({"diffusion_model.blocks.0.attn.wq.lora_A.weight": tensor(16, 6144), "diffusion_model.blocks.0.mlp.up.lora_A.weight": tensor(16, 2048)}), "Krea 2")
        self.assertEqual(lora_family({"diffusion_model.layers.0.proj.q.lora_A.weight": tensor(16, 3072)}), "Unknown")
        for key in ("blocks.0.self_attn.q.lora_A.weight", "blocks.0.cross_attn.q.lora_A.weight", "blocks.0.ffn.0.lora_A.weight"):
            self.assertEqual(lora_family({"diffusion_model." + key: tensor(16, 2048)}), "Unknown", key)
        # The LLM adapter alone is 1024 wide.
        self.assertEqual(lora_family({"diffusion_model.llm_adapter.blocks.0.self_attn.q_proj.lora_A.weight": tensor(16, 1024)}), "Unknown")

    def test_specific_layouts_win_over_shared_unet_names(self):
        header = {"lora_unet_up_blocks_0.lora_down.weight": tensor(8, 320), "lora_unet_blocks_0_self_attn_q_proj.lora_down.weight": tensor(8, 2048)}
        self.assertEqual(lora_family(header), "Anima")

    def test_wrong_width_or_missing_shape_is_unknown(self):
        self.assertEqual(lora_family({"lora_unet_blocks_0_self_attn_q_proj.lora_down.weight": tensor(8, 1024)}), "Unknown")
        self.assertEqual(lora_family({"diffusion_model.blocks.0.attn.wq.lora_A.weight": {"dtype": "F16"}}), "Unknown")
        self.assertEqual(lora_family({"lora_unet_layers_0_proj_q.lora_down.weight": tensor(3072)}), "Unknown")
        self.assertEqual(lora_family({"lora_unet_layers_0_proj_q.lora_down.weight": "broken"}), "Unknown")

    def test_empty_and_unrelated_headers_are_unknown(self):
        self.assertEqual(lora_family({}), "Unknown")
        self.assertEqual(lora_family({"lora_te_text_model_encoder_layers_0_mlp_fc1.lora_down.weight": tensor(8, 768)}), "Unknown")

    def test_the_family_of_a_model(self):
        for prefix in ("", "model.diffusion_model.", "net."):
            self.assertEqual(model_family({prefix + "llm_adapter.blocks.0.cross_attn.q_proj.weight": tensor(1024, 1024), prefix + "blocks.0.mlp.layer1.weight": tensor(8192, 2048)}), "Anima", prefix)
            self.assertEqual(model_family({prefix + "blocks.0.attn.wq.weight": tensor(6144, 6144)}), "Krea 2", prefix)
        self.assertEqual(model_family({"model.diffusion_model.label_emb.0.0.weight": tensor(1280, 2816)}), "SDXL")
        self.assertIsNone(model_family({"blocks.0.attn.wq.weight": tensor(2048, 2048)}))
        attention = "input_blocks.1.1.transformer_blocks.0.attn2.to_k.weight"
        for prefix in ("", "model.diffusion_model."):
            self.assertEqual([model_family({prefix + attention: tensor(320, width)}) for width in (768, 1024, 2048)], [SD_FAMILY, SD_FAMILY, None])
        # Stable Video Diffusion has the same layers and another size embedding.
        self.assertIsNone(model_family({"model.diffusion_model." + attention: tensor(320, 1024), "model.diffusion_model.label_emb.0.0.weight": tensor(1280, 768)}))
        self.assertIsNone(model_family({"model.diffusion_model.input_blocks.0.0.weight": tensor(320, 4, 3, 3)}))


FROM_2B_TO_3_8B = [0, 1, 4, 5, 8, 9, 12, 13, 16, 17, 20, 21, 24, 25, 26, 29, 30, 33, 34, 37, 38, 41, 42, 45, 46, 49, 50, 51]


def places(source, target):
    return set(anima_block_map(source, target).values())


class AnimaSizeTests(unittest.TestCase):
    def test_tables_keep_the_block_order_and_combine(self):
        for source, target in ((28, 40), (40, 52)):
            table = ANIMA_NEXT_SIZE[source]
            self.assertEqual((len(table), table[0], table[-1]), (source, 0, target - 1))
            self.assertEqual(list(table), sorted(set(table)))
            self.assertEqual(anima_block_map(source, target), dict(enumerate(table)))
        self.assertEqual(anima_block_map(28, 52), dict(enumerate(FROM_2B_TO_3_8B)))
        self.assertEqual(anima_block_map(52, 28), {new: old for old, new in enumerate(FROM_2B_TO_3_8B)})

    def test_blocks_come_from_both_key_styles_without_the_adapter(self):
        self.assertEqual(anima_lora_blocks([
            "diffusion_model.blocks.12.self_attn.q_proj.lora_A.weight", "lora_unet_blocks_3_mlp_layer1.alpha", "diffusion_model.llm_adapter.blocks.5.mlp.0.lora_A.weight",
            "lora_unet_llm_adapter_blocks_4_mlp_0.alpha", "lora_te_layers_20_mlp_up_proj.alpha", "diffusion_model.final_layer.linear.lora_A.weight", "__metadata__",
        ]), {12, 3})

    def test_size_is_the_smallest_that_holds_every_block(self):
        self.assertEqual([anima_lora_size({top}) for top in (0, 16, 27, 28, 39, 40, 51, 52)], [28, 28, 28, 40, 40, 52, 52, None])

    def test_fit_of_every_pair_of_sizes(self):
        fits = {(size, model): anima_lora_fit(set(range(size)), model, True) for size in ANIMA_SIZES for model in ANIMA_SIZES}
        self.assertEqual({pair: (fit["fit"], fit["applied"], fit["used"]) for pair, fit in fits.items()}, {
            (28, 28): ("same", 28, 28), (28, 40): ("remap", 28, 28), (28, 52): ("remap", 28, 28),
            (40, 28): ("partial", 28, 40), (40, 40): ("same", 40, 40), (40, 52): ("remap", 40, 40),
            (52, 28): ("partial", 28, 52), (52, 40): ("partial", 40, 52), (52, 52): ("same", 52, 52),
        })

    def test_a_lora_that_was_remapped_before_goes_back_without_loss(self):
        for source, target in ((28, 40), (28, 52), (40, 52)):
            self.assertEqual(anima_lora_fit(places(source, target), source, True), {"fit": "remap", "applied": source, "used": source})

    def test_without_remapping_another_size_is_a_mismatch(self):
        self.assertEqual(anima_lora_fit(set(range(28)), 52, False), {"fit": "mismatch", "applied": 28, "used": 28})
        self.assertEqual(anima_lora_fit(set(range(52)), 28, False), {"fit": "mismatch", "applied": 28, "used": 52})
        self.assertEqual(anima_lora_fit(set(range(28)), 28, False)["fit"], "same")
        # No table for a model or LoRA of an unknown size.
        self.assertEqual(anima_lora_fit(set(range(28)), 36, True)["fit"], "mismatch")
        self.assertEqual(anima_lora_fit(set(range(60)), 52, True), {"fit": "mismatch", "applied": 52, "used": 60})

    def test_only_the_number_of_a_main_block_changes(self):
        lora = {
            "diffusion_model.blocks.2.mlp.layer1.lora_A.weight": "a", "diffusion_model.blocks.27.adaln_modulation_mlp.1.lora_B.weight": "b",
            "lora_unet_blocks_14_cross_attn_q_proj.alpha": "c", "lora_unet_blocks_2_self_attn_q_proj.lokr_w1": "d",
            "diffusion_model.llm_adapter.blocks.2.mlp.0.lora_A.weight": "e", "lora_unet_llm_adapter_blocks_2_mlp_0.alpha": "f",
            "lora_te_layers_2_mlp_up_proj.alpha": "g", "diffusion_model.final_layer.adaln_modulation.1.lora_A.weight": "h",
        }
        bigger = remap_anima_lora(lora, 28, 52)
        self.assertEqual(bigger, {
            "diffusion_model.blocks.4.mlp.layer1.lora_A.weight": "a", "diffusion_model.blocks.51.adaln_modulation_mlp.1.lora_B.weight": "b",
            "lora_unet_blocks_26_cross_attn_q_proj.alpha": "c", "lora_unet_blocks_4_self_attn_q_proj.lokr_w1": "d",
            **{key: value for key, value in lora.items() if value in "efgh"},
        })
        self.assertEqual(remap_anima_lora(bigger, 52, 28), lora)

    def test_blocks_the_smaller_model_does_not_have_are_dropped(self):
        self.assertEqual(remap_anima_lora({"lora_unet_blocks_2_mlp_layer1.alpha": 1, "lora_unet_blocks_4_mlp_layer1.alpha": 2, "lora_unet_blocks_51_mlp_layer1.alpha": 3}, 52, 28),
                         {"lora_unet_blocks_2_mlp_layer1.alpha": 2, "lora_unet_blocks_27_mlp_layer1.alpha": 3})


if __name__ == "__main__":
    unittest.main()
