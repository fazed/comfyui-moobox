import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from logic import anima_connector, anima_model_blocks, component_kind, header_precision, text_encoder_label, vae_label, anima_to_illustrious, chain_stack, lora_stack_entries, stack_entries, stack_rows, stack_words, filter_groups, filter_words, format_tags, join_prompt, listed_name, preview_file, order_anima, order_illustrious, krea2_shift, read_categories, resolve_lora_name, resolve_model_name, lora_tag, merge_words, header_words, sidecar_words, split_sigmas, split_words
from migrate_workflow import convert_workflow


class LoraNameTests(unittest.TestCase):
    files = ["alpha.safetensors", "sub/beta.safetensors", "sub\\gamma.pt", "a/dup.safetensors", "b/dup.ckpt", "Case.safetensors"]

    def test_forms(self):
        for name, expected in (
            ("alpha.safetensors", "alpha.safetensors"),
            ("alpha", "alpha.safetensors"),
            ("sub/beta", "sub/beta.safetensors"),
            ("beta", "sub/beta.safetensors"),
            ("sub\\beta.safetensors", "sub/beta.safetensors"),
            ("sub/gamma", "sub\\gamma.pt"),
            ("case", "Case.safetensors"),
            ("ALPHA.SAFETENSORS", "alpha.safetensors"),
        ):
            self.assertEqual(resolve_lora_name(name, self.files), expected, name)

    def test_missing_names_the_lora(self):
        with self.assertRaisesRegex(ValueError, "'nothing'"):
            resolve_lora_name("nothing", self.files)

    def test_ambiguous_lists_candidates(self):
        with self.assertRaisesRegex(ValueError, "a/dup.safetensors.*b/dup.ckpt"):
            resolve_lora_name("dup", self.files)
        self.assertEqual(resolve_lora_name("b/dup", self.files), "b/dup.ckpt")

    def test_a_folder_that_does_not_exist_here_falls_back_to_the_file_name(self):
        for name in ("Illustrious\\anime\\beta.safetensors", "Illustrious/anime/beta", "x\\BETA.safetensors"):
            self.assertEqual(resolve_lora_name(name, self.files), "sub/beta.safetensors", name)
        self.assertEqual(resolve_lora_name("a\\dup.safetensors", self.files), "a/dup.safetensors")
        with self.assertRaisesRegex(ValueError, "ambiguous.*a/dup.safetensors.*b/dup.ckpt"):
            resolve_lora_name("Illustrious\\dup.safetensors", self.files)
        with self.assertRaisesRegex(ValueError, "not found"):
            resolve_lora_name("sub\\nothing.safetensors", self.files)

    def test_absolute_and_parent_paths_refused(self):
        for name in ("/etc/alpha", "\\alpha", "C:/alpha", "C:alpha", "../alpha", "sub\\..\\alpha"):
            with self.assertRaises(ValueError):
                resolve_lora_name(name, self.files)


class ModelNameTests(unittest.TestCase):
    names = ["flat.safetensors", "Here/one.safetensors", "a/dup.safetensors", "b/dup.safetensors", "b/one.gguf", "Win\\two.ckpt", "taesd", "pixel_space"]

    def test_a_listed_name_and_its_own_folder_win(self):
        for name in self.names:
            self.assertEqual(resolve_model_name(name, self.names), name)
        self.assertEqual(resolve_model_name("b\\dup.safetensors", self.names), "b/dup.safetensors")
        self.assertEqual(resolve_model_name("Win/two.ckpt", self.names), "Win\\two.ckpt")

    def test_another_folder_falls_back_to_the_file_name_with_its_extension(self):
        for name in ("one.safetensors", "Other/one.safetensors", "Other\\sub\\one.safetensors", "Other\\ONE.safetensors"):
            self.assertEqual(resolve_model_name(name, self.names), "Here/one.safetensors", name)
        self.assertEqual(resolve_model_name("Other/one.gguf", self.names), "b/one.gguf")

    def test_several_files_none_and_paths_are_errors(self):
        with self.assertRaisesRegex(ValueError, "ambiguous.*a/dup.safetensors, b/dup.safetensors"):
            resolve_model_name("Other\\dup.safetensors", self.names)
        for name in ("Here/gone.safetensors", "one", "taesdxl", ""):
            with self.assertRaisesRegex(ValueError, "not found", msg=name):
                resolve_model_name(name, self.names)
        for name in ("../one.safetensors", "/m/one.safetensors", "D:\\m\\one.safetensors"):
            with self.assertRaisesRegex(ValueError, "Choose a model", msg=name):
                resolve_model_name(name, self.names)


class LoraTextTests(unittest.TestCase):
    def test_tag_name_and_strengths(self):
        self.assertEqual(lora_tag("sub/alpha.safetensors", 1.0, 1.0), "<lora:alpha:1>")
        self.assertEqual(lora_tag("sub\\alpha.v2.pt", 0.8, 0.5), "<lora:alpha.v2:0.8:0.5>")

    def test_words(self):
        self.assertEqual(merge_words([["a", " b "], ["b", "c"], []]), "a,, b,, c")
        self.assertEqual(header_words(b'{"__metadata__": {"trainedWords": "x"}}'), ["x"])
        self.assertEqual(header_words(None), [])
        self.assertEqual(sidecar_words('{"civitai": {"trainedWords": ["a", 3]}}'), ["a"])
        self.assertEqual(sidecar_words('{"civitai": null}'), [])


class StackTests(unittest.TestCase):
    def test_snapshot_entries_rows_and_chaining(self):
        selection = {"groups": [{"text": "x", "active": False, "strength": 1, "items": []}]}
        snapshot = json.dumps({"id": "x", "name": "S", "revision": 2, "loras": [{"name": "a.safetensors", "strength": 0.8, "clipStrength": 0.5, "selection": selection}, {"name": "b", "strength": 0.3}, {"name": "off", "active": False}]})
        entries = stack_entries(snapshot)
        self.assertEqual(len(entries), 3)
        self.assertEqual(stack_rows(entries), [("a.safetensors", 0.8, 0.5, selection), ("b", 0.3, 0.3, None)])
        self.assertEqual(chain_stack([("first", 1.0, 1.0, None)], stack_rows(entries[:1])), [("first", 1.0, 1.0, None), ("a.safetensors", 0.8, 0.5, selection)])
        self.assertEqual(chain_stack(None, []), [])
        for value in ('{"id":"","name":"","revision":0,"loras":[]}', "[]", '{"loras":"x"}', {}):
            self.assertEqual(stack_entries(value), [])

    def test_lora_stack_rows_become_loader_entries(self):
        selection = {"groups": []}
        rows = [("a.safetensors", 0.8, 0.5, selection), ("sub/b", 1.0, 1.0, None)]
        self.assertEqual(lora_stack_entries(rows), [{"name": "a.safetensors", "strength": 0.8, "clipStrength": 0.5, "selection": selection}, {"name": "sub/b", "strength": 1.0, "clipStrength": 1.0, "selection": None}])
        self.assertEqual(stack_rows(lora_stack_entries(rows)), rows)
        self.assertEqual(lora_stack_entries(None), [])

    def test_stack_words_follow_the_saved_selection(self):
        words = ["a1", "a2, a3", "a4"]
        selection = {"groups": [
            {"text": "a1", "active": False, "strength": 1, "items": [{"text": "a1", "active": True}]},
            {"text": "a2, a3", "active": True, "strength": 1, "items": [{"text": "a2", "active": True}, {"text": "a3", "active": False}]},
            {"text": "gone", "active": True, "strength": 1, "items": [{"text": "gone", "active": True}]},
        ]}
        # Without a selection every word stays as the file has it; a group the selection does not know (a4) is on,
        # one the file no longer has (gone) is kept in the selection and outputs nothing.
        self.assertEqual(stack_words({"name": "a"}, words), words)
        self.assertEqual(stack_words({"name": "a", "selection": None}, words), words)
        self.assertEqual(stack_words({"name": "a", "selection": selection}, words), ["a2", "a4"])
        self.assertEqual(stack_words({"name": "a", "selection": {"groups": []}}, words), ["a1", "a2, a3", "a4"])
        self.assertEqual(filter_groups("a,, b", {"groups": [{"text": "b", "active": True, "strength": 0.5, "items": []}]}, True), ["a", "(b:0.5)"])


class TriggerTests(unittest.TestCase):
    def test_weighted_commas_and_escaping(self):
        self.assertEqual(split_words(r"alpha, (beta, gamma:0.8), cat \(ears\)"), ["alpha", "(beta, gamma:0.8)", r"cat \(ears\)"])

    def test_group_child_and_strength(self):
        state = {"groups": [{"text": "alpha, beta", "active": True, "strength": 0.8, "items": [{"text": "alpha", "active": True}, {"text": "beta", "active": False}]}]}
        original = copy.deepcopy(state)
        self.assertEqual(filter_words("alpha, beta,, gamma", state, False), "(alpha:0.8)")
        self.assertEqual(state, original)

    def test_all_disabled_is_empty(self):
        self.assertEqual(filter_words("alpha", {"groups": [{"text": "alpha", "active": False}]}, True), "")

    def test_duplicate_groups(self):
        state = {"groups": [{"text": "alpha", "active": False}, {"text": "alpha", "active": True}]}
        self.assertEqual(filter_words("alpha,, alpha", state, True), "alpha")

    def test_new_source_keeps_existing_choices(self):
        state = {"groups": [{"text": "alpha", "active": False}]}
        self.assertEqual(filter_words("beta,, alpha", state, True), "beta")

    def test_imported_individual_weight(self):
        state = {"groups": [{"text": "alpha, beta", "active": True, "items": [{"text": "alpha", "active": True, "strength": 0.6}]}]}
        self.assertEqual(filter_words("alpha, beta", state, True), "(alpha:0.6), beta")

    def test_trailing_comma_matches_saved_group(self):
        state = {"groups": [
            {"text": "alpha,", "active": True, "strength": 0.8},
            {"text": "beta, gamma", "active": True, "items": [{"text": "beta", "active": False}]},
        ]}
        self.assertEqual(filter_words("alpha,,, beta, gamma,", state, False), "(alpha:0.8), gamma")


class TagFormatTests(unittest.TestCase):
    def test_normalizes_separators_spacing_and_duplicates(self):
        self.assertEqual(format_tags("1girl,  long   hair,\n(solo, smile:1.2),, 1Girl, "), "1girl, long hair, (solo, smile:1.2)")
        self.assertEqual(format_tags(" ,\n"), "")


class PromptOrderTests(unittest.TestCase):
    categories = read_categories("hatsune_miku,4,100,\nvocaloid,3,50,\nwlop,1,10,\nlong_hair,0,900,\ntranslated,5,5,\n")

    def test_join_respects_sentence_end(self):
        self.assertEqual(join_prompt("1girl, solo", "A girl smiles."), "1girl, solo, A girl smiles.")
        self.assertEqual(join_prompt("A girl smiles.", "1girl, solo"), "A girl smiles. 1girl, solo")
        self.assertEqual(join_prompt("", "only text"), "only text")

    def test_join_with_and_without_trigger_words(self):
        self.assertEqual(join_prompt("a woman on a beach\n", "trig, other"), "a woman on a beach, trig, other")
        self.assertEqual(join_prompt("a woman on a beach", ""), "a woman on a beach")
        self.assertEqual(join_prompt("a woman on a beach", "  \n"), "a woman on a beach")
        self.assertEqual(join_prompt("", ""), "")

    def test_anima_order(self):
        text = "long hair, wlop, score_7, vocaloid, translated, hatsune miku, safe, 1girl, (smile:2), masterpiece, year 2025, mylora"
        self.assertEqual(order_anima(text, self.categories), "score_7, translated, safe, masterpiece, year 2025, 1girl, hatsune miku, vocaloid, @wlop, long hair, (smile:2), mylora")
        self.assertEqual(order_anima("long hair, (wlop:1.5), @someone new, mylora, vocaloid", self.categories, unknown_early=True), "vocaloid, mylora, (@wlop:1.5), @someone new, long hair")
        self.assertEqual(order_anima("long hair, wlop, 1girl", self.categories, sort=False), "long hair, @wlop, 1girl")
        self.assertEqual(order_anima("@wlop, 1girl", self.categories), "1girl, @wlop")
        # A tag of the tag list that starts with @ is no artist.
        self.assertEqual(order_anima("@_@, @wlop, 1girl", {**self.categories, "@_@": 0}), "1girl, @wlop, @_@")

    def test_anima_to_illustrious(self):
        categories = {**self.categories, "@_@": 0, "@shun": 1, "@est@": 1, "ebifurya_(x)": 1}
        convert = lambda text, **options: anima_to_illustrious(text, categories, **options)
        self.assertEqual(convert("score_7, masterpiece, safe, year 2025, 1girl, hatsune miku, vocaloid, @wlop, long hair, mylora"), "masterpiece, year 2025, 1girl, hatsune miku, vocaloid, general, wlop, long hair, mylora")
        # An artist the tag list does not know still goes where the artists go.
        self.assertEqual(convert("long hair, mylora, @someone new, 1girl"), "1girl, someone new, long hair, mylora")
        self.assertEqual(convert("long hair, @someone new, 1girl", artist_last=True), "1girl, long hair, someone new")
        self.assertEqual(convert("@someone new, mylora", unknown_early=True, quality_first=False), "mylora, someone new")
        # Weights, escaped brackets and groups.
        self.assertEqual(convert(r"long hair, (@someone new:1.5), ((@wlop)), (@ebifurya \(x\):0.8), (score_9:1.2), (safe:1.1)"), r"(general:1.1), (someone new:1.5), ((wlop)), (ebifurya \(x\):0.8), long hair")
        self.assertEqual(convert("(@wlop, @someone new:1.2)"), "(wlop, someone new:1.2)")
        # An @ that belongs to the tag stays; Anima Prompt writes the artist @est@ as @@est@.
        self.assertEqual(convert("@_@, (@_@:1.2), @shun, @@est@"), "@shun, @est@, @_@, (@_@:1.2)")
        self.assertEqual(anima_to_illustrious("@_@, @wlop, wlop", {}), "wlop, @_@")
        self.assertEqual(convert(" score_9, "), "")

    def test_anima_round_trip_keeps_the_artists(self):
        self.assertEqual(anima_to_illustrious(order_anima("long hair, (wlop:1.5), 1girl", self.categories), self.categories), "1girl, (wlop:1.5), long hair")

    def test_illustrious_order(self):
        text = "long hair, wlop, vocaloid, translated, hatsune miku, 1girl, (smile:1.2), masterpiece, solo, year 2024"
        self.assertEqual(
            order_illustrious(text, self.categories),
            "masterpiece, year 2024, 1girl, solo, hatsune miku, vocaloid, wlop, long hair, translated, (smile:1.2)",
        )
        self.assertEqual(order_illustrious("masterpiece, 1girl, long_hair", self.categories, quality_first=False), "1girl, long_hair, masterpiece")
        self.assertEqual(order_illustrious("(hatsune miku:1.1), 1girl", self.categories), "1girl, (hatsune miku:1.1)")
        self.assertEqual(order_illustrious("imonetstyle, masterpiece, long_hair", self.categories, quality_first=False), "long_hair, imonetstyle, masterpiece")
        # The quality, aesthetic and period tags of Illustrious and NoobAI stay together; a rating follows the series.
        self.assertEqual(order_illustrious("long hair, modern, very awa, sensitive, bad quality, wlop, lowres, vocaloid, worst aesthetic, 1girl", self.categories),
                         "modern, very awa, bad quality, lowres, worst aesthetic, 1girl, vocaloid, sensitive, wlop, long hair")
        self.assertEqual(order_illustrious("long hair, imonetstyle, wlop, translated, hatsune miku, explicit, 1girl, masterpiece", self.categories, unknown_early=True),
                         "masterpiece, 1girl, hatsune miku, explicit, imonetstyle, wlop, long hair, translated")
        self.assertEqual(order_illustrious("translated, wlop, long hair, 1girl, masterpiece", self.categories, quality_first=False, artist_last=True), "1girl, long hair, wlop, translated, masterpiece")


class FormatParityTests(unittest.TestCase):
    def test_shared_cases_match_the_javascript_format(self):
        cases = json.loads((Path(__file__).with_name("format_cases.json")).read_text(encoding="utf-8"))
        for text, expected in cases:
            self.assertEqual(format_tags(text), expected)


class MigrationTests(unittest.TestCase):
    def test_preserves_links_disabled_entries_and_original(self):
        workflow = {"nodes": [
            {"id": 1, "type": "Lora Loader (LoraManager)", "inputs": [{"name": "model", "link": 10}], "widgets_values": [{"version": 1}, "<lora:alpha:0.4>", [{"name": "alpha", "strength": 0.4, "active": False}]]},
            {"id": 2, "type": "TriggerWord Toggle (LoraManager)", "widgets_values": [True, True, True, [{"text": "(alpha:0.80)", "active": False, "strength": 0.8}], "alpha"]}], "links": [[11, 1, 2, 2, 0, "STRING"]]}
        original = copy.deepcopy(workflow)
        converted, count, _ = convert_workflow(workflow)
        self.assertEqual(workflow, original)
        self.assertEqual(count, 2)
        self.assertEqual(converted["links"], workflow["links"])
        loader, toggle = converted["nodes"]
        self.assertFalse(json.loads(loader["widgets_values"][0])[0]["active"])
        state = json.loads(toggle["widgets_values"][0])
        self.assertEqual(state["groups"][0]["text"], "alpha")
        self.assertEqual(filter_words("alpha", state, True), "")

    def test_nested_subgraph_and_flat_child_choices(self):
        node = {"type": "TriggerWord Toggle (LoraManager)", "widgets_values": [False, True, False, [{"text": "alpha", "active": False}, {"text": "beta", "active": True}], "alpha, beta"]}
        workflow = {"definitions": {"subgraphs": [{"nodes": [node]}]}}
        converted, count, _ = convert_workflow(workflow)
        state = json.loads(converted["definitions"]["subgraphs"][0]["nodes"][0]["widgets_values"][0])
        self.assertEqual(count, 1)
        self.assertEqual(filter_words("alpha, beta", state, True), "beta")

    def test_loader_value_is_removed_from_every_loader(self):
        inputs = [{"name": "model", "link": 1}, {"name": "clip", "link": 2}, {"name": "loras", "widget": {"name": "loras"}, "link": None},
                  {"name": "loader", "widget": {"name": "loader"}, "link": None}, {"name": "family", "widget": {"name": "family"}, "link": None}]
        nodes = [
            {"id": 1, "type": "MooBoxLoraLoader", "inputs": inputs, "widgets_values": ["[1]", "LoRA Manager", "SDXL"], "widgets_values_named": {"loras": "[1]", "loader": "LoRA Manager", "family": "SDXL"}},
            {"id": 2, "type": "MooBoxLoraLoader", "widgets_values": ["[2]", "ComfyUI"]},
            {"id": 3, "type": "MooBoxLoraLoader", "widgets_values": ["[3]", "MooBox", "Krea 2"]},
            {"id": 4, "type": "MooBoxLoraLoader", "widgets_values": ["[4]", "Any"]},
        ]
        workflow = {"nodes": nodes[:2], "definitions": {"subgraphs": [{"nodes": nodes[2:], "definitions": {"subgraphs": [{"nodes": [copy.deepcopy(nodes[0])]}]}}]}}
        original = copy.deepcopy(workflow)
        converted, count, _ = convert_workflow(workflow)
        self.assertEqual(workflow, original)
        self.assertEqual(count, 4)
        first, second = converted["nodes"]
        subgraph = converted["definitions"]["subgraphs"][0]
        self.assertEqual(first["widgets_values"], ["[1]", "SDXL"])
        self.assertEqual(first["widgets_values_named"], {"loras": "[1]", "family": "SDXL"})
        self.assertEqual([item["name"] for item in first["inputs"]], ["model", "clip", "loras", "family"])
        self.assertEqual(second["widgets_values"], ["[2]"])
        self.assertEqual([node["widgets_values"] for node in subgraph["nodes"]], [["[3]", "Krea 2"], ["[4]", "Any"]])
        self.assertEqual(subgraph["definitions"]["subgraphs"][0]["nodes"][0], first)
        again, count, _ = convert_workflow(converted)
        self.assertEqual((again, count), (converted, 0))

    def test_upscale_refine_gets_the_model_name_and_enabled_first(self):
        loader = {"id": 1, "type": "UpscaleModelLoader", "outputs": [{"links": [7]}], "widgets_values": ["4x.pth"]}
        refine = {"id": 2, "type": "MooBoxUpscaleRefine", "inputs": [{"name": "upscale_model", "type": "UPSCALE_MODEL", "link": 7}], "widgets_values": [0.5, "lanczos", True, False]}
        workflow = {"nodes": [loader, refine], "links": [[7, 1, 0, 2, 1, "UPSCALE_MODEL"]]}
        converted, count, _ = convert_workflow(workflow)
        self.assertEqual(count, 1)
        self.assertEqual(converted["links"], [])
        self.assertEqual(converted["nodes"][0]["outputs"], [{"links": None}])
        self.assertEqual(converted["nodes"][1]["widgets_values"], [False, "4x.pth", 0.5, "lanczos", True])
        self.assertEqual(converted["nodes"][1]["inputs"][0], {"name": "upscale_model", "type": "COMBO", "widget": {"name": "upscale_model"}, "link": None})
        self.assertEqual(convert_workflow(converted)[1], 0)

    def test_linked_input_after_the_loader_requires_manual_conversion(self):
        node = {"id": 5, "type": "MooBoxLoraLoader", "inputs": [{"name": "loader", "link": None}, {"name": "family", "link": 3}], "widgets_values": ["[]", "ComfyUI", "Any"]}
        with self.assertRaisesRegex(ValueError, "linked input after its loader input"):
            convert_workflow({"nodes": [node]})

    def test_converted_lora_manager_loader_has_no_loader_value(self):
        workflow = {"nodes": [{"type": "Lora Loader (LoraManager)", "widgets_values": ["", [{"name": "alpha", "strength": 1}]]}]}
        converted, count, _ = convert_workflow(workflow)
        node = converted["nodes"][0]
        self.assertEqual((node["type"], count), ("MooBoxLoraLoader", 1))
        self.assertEqual(len(node["widgets_values"]), 1)
        self.assertEqual(node["widgets_values_named"], {"loras": node["widgets_values"][0]})
        self.assertEqual(convert_workflow(converted)[1], 0)

    def test_linked_text_requires_manual_conversion(self):
        with self.assertRaisesRegex(ValueError, "linked text"):
            convert_workflow({"nodes": [{"type": "Lora Loader (LoraManager)", "inputs": [{"name": "text", "link": 1}]}]})

    def test_group_toggles_become_moobox_nodes(self):
        properties = {"matchTitle": "NAG", "matchColors": "", "sort": "custom alphabet", "showNav": True}
        workflow = {"nodes": [
            {"id": 1, "type": "Fast Groups Bypasser (rgthree)", "title": "Toggle: NAG", "inputs": [], "outputs": [{"name": "OPT_CONNECTION", "links": None}], "properties": properties},
            {"id": 2, "type": "Fast Groups Muter (rgthree)", "outputs": [{"name": "OPT_CONNECTION", "links": [5]}], "properties": {}}]}
        converted, count, _ = convert_workflow(workflow)
        self.assertEqual(count, 1)
        first, linked = converted["nodes"]
        self.assertEqual((first["type"], first["title"], first["widgets_values"]), ("MooBoxGroupsToggle", "Toggle: NAG", ["bypass", "NAG", "", "position", True, "(all)"]))
        self.assertEqual(linked["type"], "Fast Groups Muter (rgthree)")

    def test_linked_lora_stack_requires_manual_conversion(self):
        with self.assertRaisesRegex(ValueError, "linked lora_stack"):
            convert_workflow({"nodes": [{"type": "Lora Loader (LoraManager)", "inputs": [{"name": "lora_stack", "link": 4}]}]})
        converted, count, _ = convert_workflow({"nodes": [{"type": "Lora Loader (LoraManager)", "inputs": [{"name": "lora_stack", "link": None}], "widgets_values": []}]})
        self.assertEqual(count, 1)

    def test_dropped_rgthree_settings_are_listed(self):
        properties = {"sort": "custom alphabet", "customSortAlphabet": "z,a", "showNav": False, "toggleRestriction": "max one"}
        _, _, dropped = convert_workflow({"nodes": [{"id": 7, "type": "Fast Groups Bypasser (rgthree)", "properties": properties}]})
        self.assertEqual(len(dropped), 4)
        self.assertTrue(all(line.startswith("Fast Groups Bypasser (rgthree) (node 7): ") for line in dropped))
        self.assertIn("toggleRestriction = 'max one'", dropped[0])
        _, _, dropped = convert_workflow({"nodes": [{"type": "Fast Groups Muter (rgthree)", "properties": {"showNav": True, "toggleRestriction": "default"}}]})
        self.assertEqual(dropped, [])

    def test_rgthree_seed_becomes_moobox_seeds(self):
        workflow = {"nodes": [
            {"id": 1, "type": "Seed (rgthree)", "title": "Detail Seed", "pos": [10, 20], "inputs": [], "outputs": [{"name": "SEED", "type": "INT", "slot_index": 0, "links": [5, 6]}], "widgets_values": [123, "", "", "okay"], "properties": {"randomMin": 0, "randomMax": 1125899906842624}},
            {"id": 2, "type": "Seed (rgthree)", "outputs": [{"name": "SEED", "links": None}], "widgets_values": [-2, None, "", None], "properties": {"randomMax": 1000}},
            {"id": 3, "type": "Seed (rgthree)", "inputs": [{"name": "seed", "link": 7}], "widgets_values": [0]},
            {"id": 4, "type": "KSampler", "inputs": [{"name": "seed", "link": 5}]}],
            "definitions": {"subgraphs": [{"nodes": [{"id": 9, "type": "Seed (rgthree)", "widgets_values": [-1, "", "", "okay"]}]}]},
            "links": [[5, 1, 0, 4, 0, "INT"], [6, 1, 0, 4, 1, "INT"]]}
        converted, count, dropped = convert_workflow(workflow)
        self.assertEqual(count, 3)
        self.assertEqual(converted["links"], workflow["links"])
        seed, increment, linked, _ = converted["nodes"]
        self.assertEqual((seed["type"], seed["title"], seed["pos"]), ("MooBoxSeeds", "Detail Seed", [10, 20]))
        self.assertEqual(json.loads(seed["widgets_values"][0]), [{"seed": 123, "last": None}])
        self.assertEqual((seed["outputs"][0]["name"], seed["outputs"][0]["links"]), ("seed_1", [5, 6]))
        self.assertEqual(json.loads(increment["widgets_values"][0])[0]["seed"], -1)
        self.assertEqual(linked["type"], "Seed (rgthree)")
        nested = converted["definitions"]["subgraphs"][0]["nodes"][0]
        self.assertEqual(json.loads(nested["widgets_values"][0])[0]["seed"], -1)
        self.assertEqual(dropped, ["Seed (rgthree) (node 2): randomMax = 1000", "Seed (rgthree) (node 2): seed -2 (increment last seed) became -1 (random each time)"])

    def test_rgthree_image_comparer_becomes_image_compare(self):
        workflow = {"nodes": [
            {"id": 1, "type": "VAEDecode", "outputs": [{"name": "IMAGE", "links": [7]}]},
            {"id": 2, "type": "Image Comparer (rgthree)", "title": "Compare", "pos": [5, 6], "inputs": [{"name": "image_a", "type": "IMAGE", "link": None}, {"name": "image_b", "type": "IMAGE", "link": 7}],
             "outputs": [{"name": "images", "type": "IMAGE", "links": None}], "widgets_values": [[]], "widgets_values_named": {"rgthree_comparer": {"images": []}}, "properties": {"comparer_mode": "Click"}},
            {"id": 3, "type": "Image Comparer (rgthree)", "inputs": [], "outputs": [{"name": "images", "links": [8]}]}],
            "links": [[7, 1, 0, 2, 1, "IMAGE"]]}
        converted, count, _ = convert_workflow(workflow)
        self.assertEqual(count, 1)
        self.assertEqual(converted["links"], [[7, 1, 0, 2, 1, "IMAGE"]])
        compare, linked = converted["nodes"][1:]
        self.assertEqual((compare["type"], compare["title"], compare["pos"], compare["outputs"]), ("MooBoxImageCompare", "Compare", [5, 6], []))
        self.assertEqual([(item["name"], item["link"]) for item in compare["inputs"]], [("images.image0", None), ("images.image1", 7), ("images.image2", None)])
        self.assertNotIn("widgets_values_named", compare)
        self.assertEqual(compare["properties"]["compare"]["mode"], "ab")
        self.assertEqual(linked["type"], "Image Comparer (rgthree)")

    def test_lora_stack_loader_is_left_alone(self):
        stack = json.dumps({"id": "f" * 32, "name": "S", "revision": 1, "loras": [{"name": "a.safetensors", "strength": 1, "clipStrength": 1, "active": True}]})
        workflow = {"nodes": [{"id": 1, "type": "MooBoxLoraStackLoader", "inputs": [{"name": "model", "link": None}, {"name": "lora_stack", "link": 4}], "widgets_values": [stack]}],
                    "links": [[4, 2, 2, 1, 1, "LORA_STACK"]]}
        original = copy.deepcopy(workflow)
        converted, count, dropped = convert_workflow(workflow)
        self.assertEqual((converted, count, dropped), (original, 0, []))

    def test_loaders_with_or_without_a_lora_stack_socket_are_left_alone(self):
        # lora_stack is a socket, not a widget: widgets_values of saved loaders keep their meaning with and without it.
        loras = json.dumps([{"name": "a.safetensors", "strength": 1, "clipStrength": 1, "active": True}])
        sockets = [{"name": "model", "link": 1}, {"name": "clip", "link": 2}, {"name": "loras", "widget": {"name": "loras"}, "link": None}, {"name": "family", "widget": {"name": "family"}, "link": None}]
        workflow = {"nodes": [
            {"id": 1, "type": "MooBoxLoraLoader", "inputs": sockets, "widgets_values": [loras, "Any"]},
            {"id": 2, "type": "MooBoxLoraLoader", "inputs": [*sockets, {"name": "lora_stack", "type": "LORA_STACK", "link": 4}], "widgets_values": [loras, "SDXL"]},
            {"id": 3, "type": "MooBoxLoraTriggers", "inputs": [*sockets, {"name": "lora_stack", "type": "LORA_STACK", "link": None}], "widgets_values": [loras, "Any", True]}],
            "links": [[4, 9, 2, 2, 4, "LORA_STACK"]]}
        original = copy.deepcopy(workflow)
        self.assertEqual(convert_workflow(workflow), (original, 0, []))

    def test_cli_refuses_to_overwrite_and_reports_errors(self):
        script = Path(__file__).resolve().parents[1] / "migrate_workflow.py"
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            source = Path(folder) / "flow.json"
            source.write_text(json.dumps({"nodes": []}), encoding="utf-8")
            (Path(folder) / "flow-moobox.json").write_text("keep", encoding="utf-8")
            result = subprocess.run([sys.executable, str(script), str(source)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 1)
            self.assertIn("already exists", result.stderr)
            self.assertNotIn("Traceback", result.stderr)
            self.assertEqual((Path(folder) / "flow-moobox.json").read_text(encoding="utf-8"), "keep")
            source.write_text(json.dumps({"nodes": [{"type": "Lora Loader (LoraManager)", "inputs": [{"name": "lora_stack", "link": 1}]}]}), encoding="utf-8")
            result = subprocess.run([sys.executable, str(script), str(source), "--output", str(Path(folder) / "new.json")], capture_output=True, text=True)
            self.assertIn("Nothing written: A LoRA Loader has a linked lora_stack input", result.stderr)
            self.assertFalse((Path(folder) / "new.json").exists())


if __name__ == "__main__":
    unittest.main()


class SplitSigmasTests(unittest.TestCase):
    stage1 = [1.0, 0.8, 0.6, 0.4, 0.2, 0.0]
    stage2 = [1.0, 0.5, 0.25, 0.0]

    def test_stage_two_starts_at_the_nearest_sigma_above_the_boundary(self):
        # 40% of 5 steps ends stage 1 at index 2 (sigma 0.6); the nearest stage 2 sigma is 0.5, replaced by 0.6.
        first, second = split_sigmas(self.stage1, self.stage2, 40, False)
        self.assertEqual(first, [1.0, 0.8, 0.6])
        self.assertEqual(second, [0.6, 0.25, 0.0])

    def test_clean_ends_stage_one_at_zero(self):
        first, second = split_sigmas(self.stage1, self.stage2, 40, True)
        self.assertEqual(first, [1.0, 0.8, 0.0])
        self.assertEqual(second[0], 0.6)

    def test_handoff_stays_inside_the_schedule(self):
        self.assertEqual(split_sigmas(self.stage1, self.stage2, 1, False)[0], [1.0, 0.8])
        self.assertEqual(split_sigmas(self.stage1, self.stage2, 99, False)[0], [1.0, 0.8, 0.6, 0.4, 0.2])

    def test_stage_two_without_a_step_above_the_boundary_fails(self):
        with self.assertRaises(ValueError):
            split_sigmas(self.stage1, [1.0, 0.0], 40, False)


class AnimaTests(unittest.TestCase):
    adapter = "llm_adapter.blocks.0.cross_attn.q_proj.weight"
    block = "blocks.0.mlp.layer1.weight"

    def test_anima_under_every_key_prefix(self):
        for prefix in ("", "model.diffusion_model.", "net."):
            self.assertEqual(anima_model_blocks({prefix + self.block: {}, prefix + self.adapter: {}, "__metadata__": {}}), 1, prefix)

    def test_blocks_are_counted_without_the_adapter_and_a_bundled_text_encoder(self):
        keys = [f"model.diffusion_model.blocks.{index}.mlp.layer1.weight" for index in range(40)]
        keys += [f"model.diffusion_model.llm_adapter.blocks.{index}.cross_attn.q_proj.weight" for index in range(60)] + ["text_encoders.visual.blocks.70.mlp.weight"]
        self.assertEqual(anima_model_blocks(keys), 40)

    def test_not_anima(self):
        for keys in (
            [],
            [self.block],  # Cosmos Predict2 without the LLM adapter
            [self.adapter],  # adapter without a Predict2 block
            ["model.diffusion_model." + self.adapter, "net." + self.block],  # different prefixes
            ["xllm_adapter.blocks.0.cross_attn.q_proj.weight", "x" + self.block],  # prefix without a dot
            ["lora_unet_blocks_0_self_attn_q_proj.lora_down.weight"],  # an Anima LoRA
        ):
            self.assertIsNone(anima_model_blocks(keys), keys)


class AnimaConnectorTests(unittest.TestCase):
    bundle = {"architecture": "anima_3_8b_semantic_connector_v2_bundle", "anima_v2_bundle_format": "1"}

    def header(self, metadata=None, prefix="net.", dtypes=("BF16", "F16", "F32")):
        tensors = {f"{prefix}anima_v2_connector.layers.{index}.weight": {"dtype": dtype, "shape": [4]} for index, dtype in enumerate(dtypes)}
        return {**tensors, prefix + "blocks.0.mlp.layer1.weight": {"dtype": "I8", "shape": [4]}, **({"__metadata__": metadata} if metadata else {})}

    def test_bundle_under_both_key_prefixes(self):
        for prefix in ("net.", "model.diffusion_model."):
            self.assertEqual(anima_connector(self.header(self.bundle, prefix)), "v2", prefix)

    def test_any_other_dtype_is_quantised(self):
        for dtype in ("I8", "U8", "F8_E4M3"):
            self.assertEqual(anima_connector(self.header(self.bundle, dtypes=("BF16", dtype))), "quantised", dtype)

    def test_tensors_without_the_bundle_metadata_are_unverified(self):
        for metadata in (None, {"format": "pt"}, {**self.bundle, "anima_v2_bundle_format": "2"}, {**self.bundle, "architecture": "other"}, {"architecture": self.bundle["architecture"]}):
            self.assertEqual(anima_connector(self.header(metadata)), "unverified", metadata)
        self.assertEqual(anima_connector(self.header(dtypes=("I8",))), "unverified")

    def test_no_tensors_is_no_connector_whatever_the_metadata_says(self):
        self.assertIsNone(anima_connector(self.header(self.bundle, dtypes=())))
        self.assertIsNone(anima_connector({"net.not_anima_v2_connector.a.weight": {"dtype": "BF16", "shape": [4]}, "__metadata__": self.bundle}))


class ComponentKindTests(unittest.TestCase):
    qwen3 = {"model.layers.0.post_attention_layernorm.weight": [1024], "model.layers.0.self_attn.q_norm.weight": [128]}
    qwen35 = {"layers.0.linear_attn.A_log": [32], "norm.0.weight": [1024, 2560], "layers.0.input_layernorm.weight": [2560]}
    wan = {"decoder.middle.0.residual.0.gamma": [384, 1, 1, 1], "conv2.weight": [16, 16, 1, 1, 1]}

    def kind(self, shapes):
        return component_kind({key: {"dtype": "BF16", "shape": shape} for key, shape in shapes.items()})

    def test_each_kind(self):
        self.assertEqual(self.kind(self.qwen3), "qwen3_06b")
        self.assertEqual(self.kind(self.qwen35), "qwen35_4b")
        self.assertEqual(self.kind({**self.qwen35, "layers.0.input_layernorm.weight": [1024]}), "qwen35_08b")
        self.assertEqual(self.kind(self.wan), "wan21_vae")

    def test_near_misses_are_other(self):
        norm = "model.layers.0.post_attention_layernorm.weight"
        for name, shapes in {
            "empty": {},
            "Qwen3 4B": {**self.qwen3, norm: [2560]},
            "Qwen3-VL": {**self.qwen3, "model.visual.deepstack_merger_list.0.norm.weight": [4096]},
            "Qwen3-VL 32B": {**self.qwen3, "visual.deepstack_merger_list.0.norm.weight": [4096]},
            "Gemma 3": {**self.qwen3, "model.layers.0.post_feedforward_layernorm.weight": [1024]},
            "Qwen2.5": {**self.qwen3, "model.layers.0.self_attn.k_proj.bias": [256]},
            "full Qwen3.5": {f"model.language_model.{key}": shape for key, shape in self.qwen35.items()},
            "Qwen3.5 9B width": {**self.qwen35, "layers.0.input_layernorm.weight": [4096]},
            "Wan 2.2 VAE": {**self.wan, "conv2.weight": [48, 48, 1, 1, 1], "decoder.upsamples.0.upsamples.0.residual.2.weight": [1024, 1024, 3, 3, 3]},
            "Wan 2.2 layout": {**self.wan, "decoder.upsamples.0.upsamples.0.residual.2.weight": [1024, 1024, 3, 3, 3]},
            "2D VAE export": {"decoder.conv_in.weight": [384, 16, 3, 3], "post_quant_conv.weight": [16, 16, 1, 1]},
            "VAE inside a checkpoint": {f"vae.{key}": shape for key, shape in self.wan.items()},
        }.items():
            self.assertEqual(self.kind(shapes), "other", name)

    def test_a_missing_key_is_other_and_never_an_error(self):
        for shapes in (self.qwen3, self.qwen35, self.wan):
            for missing in shapes:
                self.assertEqual(self.kind({key: shape for key, shape in shapes.items() if key != missing}), "other", missing)
        self.assertEqual(component_kind({key: {} for key in self.qwen3}), "other")


class FileLabelTests(unittest.TestCase):
    def test_text_encoder_names(self):
        for name, label in {
            "QWEN3_06B": "Qwen3 0.6B", "QWEN35_08B": "Qwen3.5 0.8B", "QWEN35_4B": "Qwen3.5 4B", "QWEN35_9B": "Qwen3.5 9B", "QWEN25_7B": "Qwen2.5 7B", "QWEN3VL_4B": "Qwen3-VL 4B",
            "CLIP_L": "CLIP-L", "CLIP_G": "CLIP-G", "JINA_CLIP_2": "Jina CLIP 2", "T5_XXL": "T5 XXL", "T5_XXL_OLD": "T5 XXL Old", "T5_BASE": "T5 Base", "T5_GEMMA": "T5 Gemma", "BYT5_SMALL_GLYPH": "ByT5 Small Glyph",
            "LLAMA3_8": "Llama 3 8B", "GEMMA_3_4B": "Gemma 3 4B", "GEMMA_3_4B_VISION": "Gemma 3 4B Vision", "GEMMA_4_E4B": "Gemma 4 E4B", "MISTRAL3_24B": "Mistral 3 24B", "MINISTRAL_3_3B": "Ministral 3 3B",
            "MISTRAL3_24B_PRUNED_FLUX2": "Mistral 3 24B Pruned Flux 2", "GPT_OSS_20B": "GPT OSS 20B", "MING_IMAGE": "Ming Image",
        }.items():
            self.assertEqual(text_encoder_label(name), label)
        self.assertIsNone(text_encoder_label(None))

    def test_a_name_comfyui_adds_later_is_readable(self):
        for name, label in {"QWEN4_12B": "Qwen4 12B", "QWEN36_VL_4B": "Qwen3.6 VL 4B", "QWEN35VL_08B": "Qwen3.5-VL 0.8B", "NEWNET5_LARGE_7B": "Newnet 5 Large 7B"}.items():
            self.assertEqual(text_encoder_label(name), label)

    def test_vae_layouts(self):
        label = lambda **shapes: vae_label({key.replace("__", "."): {"dtype": "F32", "shape": shape} for key, shape in shapes.items()})
        wan = {"decoder__middle__0__residual__0__gamma": [384, 1, 1, 1], "conv2__weight": [16, 16, 1, 1, 1]}
        wan22 = {"decoder__middle__0__residual__0__gamma": [1024, 1, 1, 1], "decoder__upsamples__0__upsamples__0__residual__2__weight": [1024, 1024, 3, 3, 3]}
        self.assertEqual(label(**wan), "Qwen Image / Wan 2.1")
        self.assertEqual(label(**wan22, conv2__weight=[48, 48, 1, 1, 1]), "Wan 2.2")
        self.assertIsNone(label(**wan22, conv2__weight=[64, 64, 1, 1, 1]), "Qwen Image 2.1")
        for shape, expected in (([512, 32, 3, 3], "Flux.2"), ([384, 32, 3, 3], "Flux.2"), ([512, 16, 3, 3], "Flux / SD3"), ([512, 4, 3, 3], "SD / SDXL"),
                                ([384, 16, 3, 3], None), ([1024, 32, 3, 3, 3], None), ([512, 16, 3, 3, 3], None), ([512, 64, 3, 3], None), ([], None)):
            self.assertEqual(label(decoder__conv_in__weight=shape), expected, shape)
        self.assertIsNone(label(decoder__conv_in__weight=[512, 4, 3, 3], decoder__mid__block_1__mix_factor=[1]), "Stable Video Diffusion")
        self.assertIsNone(vae_label({}))

    def test_precision_is_the_dtype_with_most_elements(self):
        scales = {f"{index}.scale": {"dtype": "F32", "shape": [1]} for index in range(9)}
        for dtype, precision in {"F32": "fp32", "F16": "fp16", "BF16": "bf16", "F8_E4M3": "fp8", "F8_E5M2": "fp8", "I8": "int8", "U8": "u8"}.items():
            self.assertEqual(header_precision({"__metadata__": {"format": "pt"}, "a.weight": {"dtype": dtype, "shape": [64, 64]}, **scales}), precision)
        for header in ({}, {"__metadata__": {}}, {"a.weight": {}}):
            self.assertIsNone(header_precision(header))


class ModelPreviewTests(unittest.TestCase):
    def test_first_existing_suffix_wins(self):
        files = {"/m/a.preview.png", "/m/a.jpg"}
        self.assertEqual(preview_file("/m/a.safetensors", files.__contains__), "/m/a.preview.png")
        self.assertEqual(preview_file("/m/sub/b.ckpt", {"/m/sub/b.webp"}.__contains__), "/m/sub/b.webp")
        self.assertIsNone(preview_file("/m/c.safetensors", files.__contains__))
        self.assertEqual(preview_file("/m/v.safetensors", {"/m/v.mp4", "/m/v.poster.jpeg"}.__contains__), "/m/v.poster.jpeg")

    def test_only_listed_names_pass_the_boundary(self):
        names = ["a.safetensors", "sub\\b.safetensors"]
        self.assertEqual(listed_name("sub\\b.safetensors", names), "sub\\b.safetensors")
        for name in ("", "sub/b.safetensors", "..\\..\\secret.png", "C:\\models\\a.safetensors", "A.safetensors"):
            with self.assertRaises(ValueError, msg=name):
                listed_name(name, names)

class Krea2ShiftTests(unittest.TestCase):
    def test_raw_shift_follows_the_image_size(self):
        self.assertAlmostEqual(krea2_shift("raw_dynamic", 256, 256, 9), 0.5)
        self.assertAlmostEqual(krea2_shift("raw_dynamic", 1280, 1280, 9), 1.15)
        self.assertAlmostEqual(krea2_shift("raw_dynamic", 1024, 1024, 9), 0.5 + 0.65 * (4096 - 256) / (6400 - 256))
        self.assertEqual(krea2_shift("raw_dynamic", 1000, 1000, 9), krea2_shift("raw_dynamic", 1008, 1008, 9))

    def test_turbo_and_manual(self):
        self.assertEqual(krea2_shift("turbo_fixed", 2048, 2048, 9), 1.15)
        self.assertEqual(krea2_shift("manual", 2048, 2048, 0.8), 0.8)
