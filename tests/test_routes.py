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
pack_loaders = types.ModuleType("moobox_routes_pack.loaders")
pack_loaders.model_path = Mock()
pack_loaders.anima_model = Mock()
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


def write_lora(path, tensors):
    header = json.dumps({"__metadata__": {"ss_output_name": "x"}, **{key: {"dtype": "F16", "shape": shape, "data_offsets": [0, 0]} for key, shape in tensors.items()}}).encode()
    with open(path, "wb") as file:
        file.write(len(header).to_bytes(8, "little") + header)


def read_header(path):
    with open(path, "rb") as file:
        return file.read(int.from_bytes(file.read(8), "little"))


class FamilySearchTests(unittest.TestCase):
    def setUp(self):
        self.loras = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.loras)
        write_lora(os.path.join(self.loras, "anima_style.safetensors"), {"lora_unet_blocks_0_self_attn_q_proj.lora_down.weight": [16, 2048]})
        write_lora(os.path.join(self.loras, "sdxl_style.safetensors"), {"lora_unet_input_blocks_4_1_proj_in.lora_down.weight": [8, 640]})
        write_lora(os.path.join(self.loras, "krea_style.safetensors"), {"diffusion_model.blocks.0.attn.wq.lora_A.weight": [16, 6144]})
        write_lora(os.path.join(self.loras, "odd_style.safetensors"), {"something.weight": [4, 4]})
        with open(os.path.join(self.loras, "broken_style.safetensors"), "wb") as file:
            file.write(b"\x01")
        names = sorted(os.listdir(self.loras))
        routes._families.clear()
        patches = [
            patch.object(paths, "get_filename_list", Mock(return_value=names), create=True),
            patch.object(paths, "get_full_path", Mock(side_effect=lambda folder, name: os.path.join(self.loras, name)), create=True),
            patch.object(utils, "safetensors_header", Mock(side_effect=read_header)),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def search(self, **query):
        return json.loads(asyncio.run(routes.search(types.SimpleNamespace(query=query))).text)

    def test_any_or_absent_family_keeps_every_match_without_reading_headers(self):
        self.assertEqual(self.search(q="style")["total"], 5)
        self.assertEqual(self.search(q="style", family="Any")["total"], 5)
        utils.safetensors_header.assert_not_called()

    def test_family_filters_by_header_and_unknown_keeps_the_rest(self):
        self.assertEqual(self.search(q="style", family="SDXL"), {"names": ["sdxl_style.safetensors"], "total": 1})
        self.assertEqual(self.search(q="style", family="Anima")["names"], ["anima_style.safetensors"])
        self.assertEqual(self.search(q="style", family="Krea 2")["names"], ["krea_style.safetensors"])
        self.assertEqual(self.search(q="style", family="MOSS")["names"], [])
        self.assertEqual(self.search(q="style", family="Unknown")["names"], ["broken_style.safetensors", "odd_style.safetensors"])

    def test_only_query_matches_are_read_and_cached_until_the_file_changes(self):
        self.search(q="anima", family="SDXL")
        self.assertEqual(utils.safetensors_header.call_count, 1)
        self.search(q="anima", family="Anima")
        self.assertEqual(utils.safetensors_header.call_count, 1)
        path = os.path.join(self.loras, "anima_style.safetensors")
        write_lora(path, {"lora_unet_output_blocks_0_proj_in.lora_down.weight": [8, 1280], "pad": [1, 1]})
        self.assertEqual(self.search(q="anima", family="SDXL")["names"], ["anima_style.safetensors"])
        self.assertEqual(utils.safetensors_header.call_count, 2)


class SearchPagingTests(unittest.TestCase):
    def setUp(self):
        self.names = [f"style_{index:03}.safetensors" for index in range(120)] + ["other.safetensors"]
        routes._families.clear()
        patches = [
            patch.object(paths, "get_filename_list", Mock(return_value=self.names), create=True),
            patch.object(routes, "file_family", Mock(side_effect=lambda name: "SDXL" if int(name[6:9]) % 2 else "Anima")),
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
        pack_loaders.anima_model.reset_mock(side_effect=True)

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

    def test_family_answers_whether_the_model_is_anima(self):
        pack_loaders.anima_model.return_value = True
        response = asyncio.run(routes.model_family(types.SimpleNamespace(query={"name": "anima.safetensors"})))
        self.assertEqual(json.loads(response.text), {"anima": True})
        pack_loaders.anima_model.assert_called_once_with("anima.safetensors")
        pack_loaders.anima_model.side_effect = ValueError("Not in the model list: x")
        with self.assertRaises(web.HTTPBadRequest):
            asyncio.run(routes.model_family(types.SimpleNamespace(query={"name": "x"})))

    def test_parts_answer_for_one_listed_checkpoint(self):
        pack_loaders.model_path.side_effect = lambda folder, name: f"/m/{folder}/{name}"
        pack_loaders.header_info.side_effect = {"/m/checkpoints/anima.safetensors": {"anima": True, "text_encoder": False, "vae": True}}.get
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
