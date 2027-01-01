import asyncio
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from aiohttp import web
from aiohttp.test_utils import TestServer
from multidict import CIMultiDict

try:
    import psutil  # noqa: F401  routes.py imports it
except ModuleNotFoundError:
    raise unittest.SkipTest("psutil is not installed")

root = Path(__file__).resolve().parents[1]
folder = tempfile.mkdtemp()
package = types.ModuleType("moobox_routes_pack")
package.__path__ = [str(root)]
utils = types.ModuleType("comfy.utils")
utils.safetensors_header = Mock()
management = types.ModuleType("comfy.model_management")
comfy = types.ModuleType("comfy")
comfy.utils = utils
comfy.model_management = management
torch = types.ModuleType("torch")
torch.device = lambda kind: types.SimpleNamespace(type=kind)
paths = types.ModuleType("folder_paths")
server = types.ModuleType("server")
server.PromptServer = types.SimpleNamespace(instance=types.SimpleNamespace(routes=web.RouteTableDef()))
jobs = types.ModuleType("moobox_routes_pack.jobs")
jobs.install = Mock()
pack_nodes = types.ModuleType("moobox_routes_pack.nodes")
pack_nodes.TAGS_FILE = os.path.join(folder, "moobox", "tags.csv")
pack_nodes.resolve_lora = Mock(side_effect=lambda name: f"/loras/{name}")
pack_nodes.tag_categories = Mock(return_value={"wlop": 1, "hatsune_miku": 4})
pack_nodes.in_family = Mock()
pack_nodes.file_fit = Mock()
pack_nodes.set_free_encoders = Mock()
pack_loaders = types.ModuleType("moobox_routes_pack.loaders")
pack_loaders.anima_sizes = Mock()
pack_loaders.model_path = Mock()
pack_loaders.model_name = Mock()
pack_loaders.combined_name = Mock()
pack_loaders.component_files = Mock()
pack_loaders.component_labels = Mock()
pack_loaders.unet_path = Mock()
pack_loaders.header_info = Mock()
modules = {"moobox_routes_pack": package, "comfy": comfy, "comfy.utils": utils, "comfy.model_management": management, "torch": torch,
           "folder_paths": paths, "server": server,
           "moobox_routes_pack.jobs": jobs, "moobox_routes_pack.nodes": pack_nodes, "moobox_routes_pack.loaders": pack_loaders}
# The manager installs itself when routes.py is imported; its routes have their own tests (test_manager_*).
with patch.dict(sys.modules, modules), patch.dict(os.environ, {"MOOBOX_MANAGER": "0"}):
    spec = importlib.util.spec_from_file_location("moobox_routes_pack.routes", root / "routes.py")
    routes = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(routes)


def tearDownModule():
    shutil.rmtree(folder)


class Upload:
    def __init__(self, data, content_length):
        self.data = data
        self.content_length = content_length

    async def read(self):
        return self.data


class TagRouteTests(unittest.TestCase):
    def test_put_saves_atomically(self):
        response = asyncio.run(routes.put_tags(Upload(b"1girl,0,5\n", 10)))
        self.assertEqual(json.loads(response.text), {"bytes": 10})
        with open(pack_nodes.TAGS_FILE, "rb") as file:
            self.assertEqual(file.read(), b"1girl,0,5\n")
        self.assertFalse(os.path.exists(pack_nodes.TAGS_FILE + ".tmp"))

    def test_put_is_capped_like_the_download(self):
        with patch.object(routes, "MAX_TAGS_BYTES", 4):
            with self.assertRaises(web.HTTPRequestEntityTooLarge):
                asyncio.run(routes.put_tags(Upload(b"12345", 5)))
            with self.assertRaises(web.HTTPRequestEntityTooLarge):
                asyncio.run(routes.put_tags(Upload(b"12345", None)))


class OrderRequest:
    def __init__(self, body):
        self.body = body

    async def json(self):
        return self.body


class TagOrderTests(unittest.TestCase):
    def order(self, **body):
        response = asyncio.run(routes.order_tags(OrderRequest(body)))
        return response.status, json.loads(response.body)

    def test_orders_like_the_node_with_its_settings(self):
        tags = "wlop, mylora, 1girl, masterpiece, hatsune miku"
        self.assertEqual(self.order(node="MooBoxIllustriousTags", tags=tags, quality_tags="end", unknown_tags="after series"),
                         (200, {"tags": "1girl, hatsune miku, mylora, wlop, masterpiece"}))
        self.assertEqual(self.order(node="MooBoxAnimaPrompt", tags=tags, unknown_tags="end"), (200, {"tags": "masterpiece, 1girl, hatsune miku, @wlop, mylora"}))

    def test_refuses_another_node_or_missing_tags(self):
        self.assertEqual(self.order(node="MooBoxTagPrompt", tags="1girl")[0], 400)
        self.assertEqual(self.order(node="MooBoxAnimaPrompt")[0], 400)


class FreeEncodersTests(unittest.TestCase):
    def setUp(self):
        pack_nodes.set_free_encoders.reset_mock()

    def send(self, body, site="same-origin"):
        request = OrderRequest(body)
        request.headers = CIMultiDict({"Sec-Fetch-Site": site, "Origin": "https://evil.example"})
        return asyncio.run(routes.free_encoders(request)).status

    def test_sets_and_clears_the_option(self):
        for enabled in (True, False):
            self.assertEqual(self.send({"enabled": enabled}), 200)
            pack_nodes.set_free_encoders.assert_called_with(enabled)

    def test_refuses_another_site_and_a_malformed_body(self):
        self.assertEqual(self.send({"enabled": True}, "cross-site"), 403)
        for body in ({}, {"enabled": "true"}, [True]):
            self.assertEqual(self.send(body), 400)
        pack_nodes.set_free_encoders.assert_not_called()


class DownloadRequest:
    def __init__(self, url, headers=None):
        self.url = url
        self.headers = CIMultiDict(headers or {"Sec-Fetch-Site": "same-origin"})

    async def json(self):
        return {"url": self.url}


class TagDownloadTests(unittest.TestCase):
    def setUp(self):
        os.makedirs(os.path.dirname(pack_nodes.TAGS_FILE), exist_ok=True)
        with open(pack_nodes.TAGS_FILE, "wb") as file:
            file.write(b"kept,0,1\n")

    def saved(self):
        with open(pack_nodes.TAGS_FILE, "rb") as file:
            return file.read()

    def test_a_cross_site_request_is_refused_before_any_fetch(self):
        with patch.object(routes.aiohttp, "ClientSession", Mock(side_effect=AssertionError("fetched"))):
            response = asyncio.run(routes.download_tags(DownloadRequest("https://example.com/tags.csv", {"Sec-Fetch-Site": "cross-site", "Origin": "https://evil.example"})))
        self.assertEqual((response.status, json.loads(response.text)["code"]), (403, "csrf_blocked"))
        self.assertEqual(self.saved(), b"kept,0,1\n")

    def test_private_addresses_are_refused(self):
        for url in ("http://127.0.0.1:8188/api/prompt", "http://[::1]/x", "http://169.254.169.254/latest", "http://10.0.0.1/tags.csv"):
            with self.assertRaises(web.HTTPBadRequest, msg=url):
                asyncio.run(routes.download_tags(DownloadRequest(url)))
        async def resolve(host):
            return await routes.PublicResolver().resolve(host)
        with self.assertRaises(routes.DetailError):
            asyncio.run(resolve("localhost"))
        self.assertEqual(self.saved(), b"kept,0,1\n")

    def test_downloads_a_list_and_checks_every_redirect(self):
        async def tags(request):
            return web.Response(body=b"1girl,0,5\n")

        async def hop(request):
            raise web.HTTPFound("http://10.0.0.1/tags.csv")

        async def run():
            app = web.Application()
            app.router.add_get("/tags.csv", tags)
            app.router.add_get("/hop", hop)
            async with TestServer(app, host="127.0.0.1") as server:
                base = f"http://127.0.0.1:{server.port}"
                with self.assertRaises(web.HTTPBadRequest):
                    await routes.download_tags(DownloadRequest(f"{base}/hop"))
                self.assertEqual(self.saved(), b"kept,0,1\n")
                return await routes.download_tags(DownloadRequest(f"{base}/tags.csv"))
        # The test server listens on loopback, which the real check refuses.
        check = routes.check_addresses
        allow_loopback = Mock(side_effect=lambda hosts: hosts if hosts == ["127.0.0.1"] else check(hosts))
        with patch.object(routes, "check_addresses", allow_loopback):
            response = asyncio.run(run())
        self.assertEqual(json.loads(response.text), {"bytes": 10})
        self.assertEqual(self.saved(), b"1girl,0,5\n")


class EmbeddedWordsTests(unittest.TestCase):
    def test_reads_known_metadata_keys(self):
        utils.safetensors_header.return_value = json.dumps({"__metadata__": {"ss_trigger_words": ["alpha", " ", 3]}}).encode()
        self.assertEqual(routes.embedded_words("a.safetensors"), ["alpha"])
        utils.safetensors_header.return_value = json.dumps({"__metadata__": {"trainedWords": "beta"}}).encode()
        self.assertEqual(routes.embedded_words("a.safetensors"), ["beta"])
        utils.safetensors_header.return_value = None
        self.assertEqual(routes.embedded_words("a.safetensors"), [])
        self.assertEqual(routes.embedded_words("a.ckpt"), [])


class FamilySearchTests(unittest.TestCase):
    def setUp(self):
        families = {"anima_style.safetensors": "Anima", "sdxl_style.safetensors": "SDXL", "odd_style.safetensors": "Unknown"}
        for item in (patch.object(paths, "get_filename_list", Mock(return_value=sorted(families)), create=True), patch.object(routes, "in_family", Mock(side_effect=lambda name, family: families[name] == family))):
            item.start()
            self.addCleanup(item.stop)

    def search(self, **query):
        return json.loads(asyncio.run(routes.search(types.SimpleNamespace(query=query))).text)

    def test_any_or_absent_family_keeps_every_match_without_reading_headers(self):
        self.assertEqual(self.search(q="style")["total"], 3)
        self.assertEqual(self.search(q="style", family="Any")["total"], 3)
        routes.in_family.assert_not_called()

    def test_family_filters_and_only_reads_query_matches(self):
        self.assertEqual(self.search(q="style", family="SDXL"), {"names": ["sdxl_style.safetensors"], "total": 1})
        self.assertEqual(self.search(q="style", family="Unknown")["names"], ["odd_style.safetensors"])
        routes.in_family.reset_mock()
        self.assertEqual(self.search(q="anima", family="SDXL")["names"], [])
        routes.in_family.assert_called_once_with("anima_style.safetensors", "SDXL")


class FitRouteTests(unittest.TestCase):
    names = ["a_partial.safetensors", "b_sdxl.safetensors", "c_remap.safetensors", "d_same.safetensors", "sub/e_same.safetensors"]

    def setUp(self):
        self.file_fit = Mock(side_effect=lambda name, model_blocks, auto_remap=True: {"fit": None if "sdxl" in name else name.split("_")[1].split(".")[0]})
        for item in (patch.object(paths, "get_filename_list", Mock(return_value=self.names), create=True), patch.object(routes, "file_fit", self.file_fit)):
            item.start()
            self.addCleanup(item.stop)

    def fit(self, body):
        response = asyncio.run(routes.fit(OrderRequest(body)))
        return response.status, json.loads(response.body)

    def test_search_puts_what_fits_first_only_when_asked(self):
        search = lambda **query: json.loads(asyncio.run(routes.search(types.SimpleNamespace(query=query))).text)["names"]
        self.assertEqual(search(q=""), self.names)
        self.assertEqual(search(q="", model_blocks="x"), self.names)
        self.file_fit.assert_not_called()
        self.assertEqual(search(q="", model_blocks="52"), [self.names[index] for index in (3, 4, 2, 0, 1)])

    def test_answers_by_the_name_that_was_asked_and_skips_unknown_ones(self):
        status, body = self.fit({"names": ["e_same", "c_remap.safetensors", "gone", "../c_remap"], "model_blocks": 52, "auto_remap": False})
        self.assertEqual((status, body), (200, {"loras": {"e_same": {"file": "sub/e_same.safetensors", "fit": "same"}, "c_remap.safetensors": {"file": "c_remap.safetensors", "fit": "remap"}}}))
        self.assertEqual([call.args for call in self.file_fit.call_args_list], [("sub/e_same.safetensors", 52, False), ("c_remap.safetensors", 52, False)])
        self.fit({"names": ["c_remap"], "model_blocks": None})
        self.assertEqual(self.file_fit.call_args.args, ("c_remap.safetensors", None, True))

    def test_finds_a_lora_saved_with_the_folder_of_another_system(self):
        self.assertEqual(self.fit({"names": ["Win\\anime\\e_same.safetensors"], "model_blocks": 52})[1],
                         {"loras": {"Win\\anime\\e_same.safetensors": {"file": "sub/e_same.safetensors", "fit": "same"}}})

    def test_refuses_a_malformed_body(self):
        for body in ([], {}, {"names": "a"}, {"names": [1]}, {"names": [], "model_blocks": "52"}):
            self.assertEqual(self.fit(body)[0], 400, body)


class SearchPagingTests(unittest.TestCase):
    def setUp(self):
        self.names = [f"style_{index:03}.safetensors" for index in range(120)] + ["other.safetensors"]
        patches = [
            patch.object(paths, "get_filename_list", Mock(return_value=self.names), create=True),
            patch.object(routes, "in_family", Mock(side_effect=lambda name, family: ("SDXL" if int(name[6:9]) % 2 else "Anima") == family)),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def search(self, **query):
        return json.loads(asyncio.run(routes.search(types.SimpleNamespace(query=query))).text)

    def test_offset_slices_pages_of_fifty_with_the_full_total(self):
        self.assertEqual(self.search(q="style"), {"names": self.names[:50], "total": 120})
        self.assertEqual(self.search(q="style", offset="50"), {"names": self.names[50:100], "total": 120})
        self.assertEqual(self.search(q="style", offset="100"), {"names": self.names[100:120], "total": 120})

    def test_family_total_is_exact_and_pages_follow_the_filtered_list(self):
        sdxl = [name for name in self.names[:120] if int(name[6:9]) % 2]
        self.assertEqual(self.search(q="style", family="SDXL"), {"names": sdxl[:50], "total": 60})
        self.assertEqual(self.search(q="style", family="SDXL", offset="50"), {"names": sdxl[50:], "total": 60})

    def test_offset_past_the_end_returns_no_names(self):
        self.assertEqual(self.search(q="style", offset="500"), {"names": [], "total": 120})

    def test_garbage_offset_behaves_as_zero(self):
        for offset in ("", "abc", "-5", "1.5", " 3"):
            self.assertEqual(self.search(q="style", offset=offset)["names"], self.names[:50], offset)


class ModelRouteTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.folder)
        pack_loaders.model_path.reset_mock(side_effect=True)
        pack_loaders.unet_path.reset_mock(side_effect=True)
        pack_loaders.model_name.side_effect = lambda folder, name: name
        pack_loaders.combined_name.side_effect = lambda name: name

    def test_preview_serves_the_sidecar_image_of_a_listed_model(self):
        model = os.path.join(self.folder, "sub", "a.safetensors")
        os.makedirs(os.path.dirname(model))
        Path(model[:-len(".safetensors")] + ".preview.webp").write_bytes(b"webp")
        pack_loaders.model_path.side_effect = lambda folder, name: model
        response = asyncio.run(routes.model_preview(types.SimpleNamespace(query={"folder": "checkpoints", "name": "sub\\a.safetensors"})))
        self.assertEqual(str(response._path), model[:-len(".safetensors")] + ".preview.webp")
        pack_loaders.model_path.assert_called_once_with("checkpoints", "sub\\a.safetensors")

    def test_preview_without_image_is_not_found_and_unlisted_names_are_refused(self):
        pack_loaders.model_path.side_effect = lambda folder, name: os.path.join(self.folder, "b.safetensors")
        with self.assertRaises(web.HTTPNotFound):
            asyncio.run(routes.model_preview(types.SimpleNamespace(query={"folder": "checkpoints", "name": "b.safetensors"})))
        pack_loaders.model_path.side_effect = ValueError("Not in the model list: ..\\x.png")
        with self.assertRaises(web.HTTPBadRequest):
            asyncio.run(routes.model_preview(types.SimpleNamespace(query={"folder": "checkpoints", "name": "..\\x.png"})))

    def test_family_answers_the_size_and_connector_of_an_anima_model(self):
        family = lambda **query: json.loads(asyncio.run(routes.model_family(types.SimpleNamespace(query=query))).text)
        pack_loaders.unet_path.side_effect = lambda name: f"/m/unet/{name}"
        pack_loaders.model_path.side_effect = lambda folder, name: f"/m/{folder}/{name}"
        info = lambda blocks, connector=None, kind="other": {"blocks": blocks, "connector": connector, "kind": kind, "text_encoder": False, "vae": False}
        pack_loaders.header_info.side_effect = {"/m/unet/a.safetensors": info(52, "v2"), "/m/checkpoints/a.safetensors": info(28), "/m/unet/b.safetensors": info(40),
                                                "/m/unet/odd.safetensors": info(30), "/m/unet/encoder.safetensors": info(None, kind="qwen35_4b")}.get
        self.assertEqual(family(name="a.safetensors"), {"file": "a.safetensors", "anima": True, "blocks": 52, "family": "Anima", "size": "3.8B", "connector": "v2", "kind": "other"})
        self.assertEqual(family(name="a.safetensors", folder="checkpoints"), {"file": "a.safetensors", "anima": True, "blocks": 28, "family": "Anima", "size": "2B", "connector": None, "kind": "other"})
        self.assertEqual(family(name="b.safetensors")["size"], "2.9B")
        self.assertEqual(family(name="odd.safetensors"), {"file": "odd.safetensors", "anima": True, "blocks": 30, "family": "Anima", "size": None, "connector": None, "kind": "other"})
        self.assertEqual(family(name="encoder.safetensors"), {"file": "encoder.safetensors", "anima": False, "blocks": None, "family": None, "size": None, "connector": None, "kind": "qwen35_4b"})
        # An unreadable header is unknown.
        self.assertEqual(family(name="old.ckpt", folder="checkpoints"), {"file": "old.ckpt", "anima": False, "blocks": None, "family": None, "size": None, "connector": None, "kind": None})
        # A saved folder of another system: the answer names the listed file and is about that file.
        pack_loaders.combined_name.side_effect = {"Win\\a.safetensors": "a.safetensors"}.get
        pack_loaders.model_name.side_effect = lambda folder, name: {"Win\\a.safetensors": "a.safetensors"}[name]
        self.assertEqual([(found["file"], found["size"]) for found in (family(name="Win\\a.safetensors"), family(name="Win\\a.safetensors", folder="checkpoints"))],
                         [("a.safetensors", "3.8B"), ("a.safetensors", "2B")])
        pack_loaders.combined_name.side_effect = pack_loaders.model_name.side_effect = ValueError("Not in the model list: x")
        for query in ({"name": "x"}, {"name": "x", "folder": "checkpoints"}):
            with self.assertRaises(web.HTTPBadRequest):
                family(**query)

    def test_sizes_answer_for_a_folder_or_the_names_of_load_combined(self):
        sizes = lambda **query: json.loads(asyncio.run(routes.model_sizes(types.SimpleNamespace(query=query))).text)
        with patch.object(routes, "anima_sizes", Mock(side_effect=[{"a.safetensors": "2B", "odd.safetensors": None}, {}, ValueError("Unknown model folder: x")])) as anima_sizes:
            self.assertEqual(sizes(folder="checkpoints"), {"sizes": {"a.safetensors": "2B", "odd.safetensors": None}})
            self.assertEqual(sizes(), {"sizes": {}})
            with self.assertRaises(web.HTTPBadRequest):
                sizes(folder="x")
        self.assertEqual([call.args for call in anima_sizes.call_args_list], [("checkpoints",), (None,), ("x",)])

    def test_kinds_answer_for_the_text_encoder_and_vae_folders_only(self):
        kinds = lambda **query: json.loads(asyncio.run(routes.model_kinds(types.SimpleNamespace(query=query))).text)
        answer = {"ae.safetensors": {"kind": "Flux / SD3", "precision": "fp32"}, "pixel_space": {"kind": None, "precision": None}}
        with patch.object(routes, "component_labels", Mock(side_effect=[answer, ValueError("Unknown model folder: loras"), ValueError("Unknown model folder: None")])) as labels:
            self.assertEqual(kinds(folder="vae"), {"kinds": answer})
            for query in ({"folder": "loras"}, {}):
                with self.assertRaises(web.HTTPBadRequest):
                    kinds(**query)
        self.assertEqual([call.args for call in labels.call_args_list], [("vae",), ("loras",), (None,)])

    def test_components_answer_for_a_known_family_only(self):
        answer = {"text_encoder": {"wanted": "qwen3_06b", "label": "Qwen3 0.6B", "files": {"a.safetensors": "qwen3_06b", "c.gguf": None}},
                  "vae": {"wanted": "wan21_vae", "label": "Qwen Image VAE", "files": {"pixel_space": None}},
                  "connector_encoder": {"wanted": "qwen35_4b", "label": "Qwen3.5 4B", "files": {"a.safetensors": "qwen3_06b", "c.gguf": None}}}
        with patch.object(routes, "component_files", Mock(return_value=answer)) as component_files:
            response = asyncio.run(routes.model_components(types.SimpleNamespace(query={"family": "Anima"})))
            self.assertEqual((response.status, json.loads(response.text)), (200, answer))
            for query in ({}, {"family": ""}, {"family": "SDXL"}, {"family": "anima"}):
                response = asyncio.run(routes.model_components(types.SimpleNamespace(query=query)))
                self.assertEqual(response.status, 400, query)
                self.assertTrue(json.loads(response.text)["error"])
        component_files.assert_called_once_with("Anima")

    def test_parts_answer_for_one_listed_checkpoint(self):
        pack_loaders.model_path.side_effect = lambda folder, name: f"/m/{folder}/{name}"
        pack_loaders.header_info.side_effect = {"/m/checkpoints/anima.safetensors": {"blocks": 28, "text_encoder": False, "vae": True}}.get
        parts = lambda name: json.loads(asyncio.run(routes.model_parts(types.SimpleNamespace(query={"name": name}))).text)
        self.assertEqual(parts("anima.safetensors"), {"text_encoder": False, "vae": True})
        self.assertIsNone(parts("old.ckpt"))
        pack_loaders.model_path.side_effect = ValueError("Not in the model list: x")
        with self.assertRaises(web.HTTPBadRequest):
            parts("x")

class SystemRouteTests(unittest.TestCase):
    def system(self, device):
        memory = {"cpu": (32, 20), "cuda": (24, 6)}
        with patch.object(management, "get_torch_device", Mock(return_value=types.SimpleNamespace(type=device)), create=True), \
                patch.object(management, "get_total_memory", Mock(side_effect=lambda dev: memory[dev.type][0]), create=True), \
                patch.object(management, "get_free_memory", Mock(side_effect=lambda dev: memory[dev.type][1]), create=True), \
                patch.object(routes.psutil, "cpu_percent", Mock(return_value=12.5)) as cpu:
            result = json.loads(asyncio.run(routes.system(None)).text)
        cpu.assert_called_once_with(interval=None)
        return result

    def test_reports_cpu_ram_and_vram_of_the_primary_device(self):
        self.assertEqual(self.system("cuda"), {"cpu": 12.5, "ram": {"used": 12, "total": 32}, "vram": {"used": 18, "total": 24}})

    def test_cpu_device_has_no_vram(self):
        self.assertEqual(self.system("cpu")["vram"], None)


class JsonRequest:
    def __init__(self, body):
        self.body = body

    async def json(self):
        return self.body


class SaveExportRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp, self.output = tempfile.mkdtemp(), tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.temp)
        self.addCleanup(shutil.rmtree, self.output)
        for item in (patch.object(paths, "get_temp_directory", Mock(return_value=self.temp), create=True),
                     patch.object(paths, "get_output_directory", Mock(return_value=self.output), create=True)):
            item.start()
            self.addCleanup(item.stop)
        self.image = {"filename": "MooBoxSave_0123456789ab_00000.png", "subfolder": "", "type": "temp"}
        with open(os.path.join(self.temp, self.image["filename"]), "wb") as file:
            file.write(b"png bytes")
        with open(os.path.join(self.temp, self.image["filename"] + ".export.json"), "w") as file:
            json.dump({"run": "0123456789ab", "index": 0, "folder": [], "name": "Pic", "digits": 5, "counter": False, "overwrite": False, "caption": None, "workflow": None}, file)

    def export(self, body):
        return asyncio.run(routes.export_saved(JsonRequest(body)))

    def test_saves_the_preview_and_returns_the_output_files(self):
        self.assertEqual(json.loads(self.export({"images": [self.image]}).text), {"saved": [{"filename": "Pic.png", "subfolder": "", "type": "output"}]})
        with open(os.path.join(self.output, "Pic.png"), "rb") as file:
            self.assertEqual(file.read(), b"png bytes")

    def test_bad_requests_and_traversal_are_rejected(self):
        for body in ({}, [], {"images": "x"}, {"images": [{**self.image, "filename": "..\\..\\secret.png"}]}, {"images": [{**self.image, "type": "output"}]}):
            response = self.export(body)
            self.assertEqual(response.status, 400, body)
            self.assertTrue(json.loads(response.text)["error"])
        self.assertEqual(os.listdir(self.output), [])

    # Returned instead of raised, so ComfyUI's middleware keeps the message.
    def test_gone_preview_is_not_found_with_a_clear_message(self):
        os.remove(os.path.join(self.temp, self.image["filename"]))
        response = self.export({"images": [self.image]})
        self.assertEqual(response.status, 404)
        self.assertIn("Run the workflow again", json.loads(response.text)["error"])


if __name__ == "__main__":
    unittest.main()
