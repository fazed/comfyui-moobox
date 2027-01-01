"""Image analysis (upload, URL, server path), save and the pack's metadata reader in both module layouts. The transport, resolver and connector are fakes: no socket."""
import base64
import io
import json
import shutil
import sys
import types
import unittest
import importlib
from pathlib import Path

import aiohttp
from PIL import Image

from library_support import fixture
from manager.core import netfetch
from manager.core.provider import ConnectionFailure, Response
from recipes_support import IDS, IMAGES, RecipeCase, contains

ANALYSIS = fixture("analysis_cases.json", "recipes")
SAVES = fixture("save_cases.json", "recipes")


class Scripted:
    """Answers Civitai API and image requests from the listed exchanges only; records everything."""

    def __init__(self, case):
        self.exchanges = {ANALYSIS["civitai_answers"][name]["request"]: ANALYSIS["civitai_answers"][name] for name in case.get("civitai", [])}
        self.names = {ANALYSIS["civitai_answers"][name]["request"]: name for name in case.get("civitai", [])}
        self.offline = case.get("offline", False)
        self.requests = []
        self.resolves = case.get("resolves_to", {})

    def answer(self, exchange):
        if "file" in exchange:
            body = (IMAGES / exchange["file"]).read_bytes()
        elif "json" in exchange:
            body = json.dumps(exchange["json"]).encode()
        else:
            body = exchange.get("text", "").encode()
        headers = {key.lower(): value for key, value in exchange.get("headers", {}).items()}
        if "content_type" in exchange:
            headers["content-type"] = exchange["content_type"]
        return exchange["status"], headers, body

    async def __call__(self, method, url, headers, json_body, timeout, proxy, max_bytes=None):
        self.requests.append((f"{method} {url}", dict(headers)))
        if self.offline:
            raise ConnectionFailure("offline")
        exchange = self.exchanges.get(f"{method} {url}")
        if exchange is None:
            raise AssertionError(f"unexpected request {method} {url}")
        status, answered, body = self.answer(exchange)
        return Response(status, answered, body)

    def resolver(self, host):
        return [self.resolves.get(host, "93.184.216.34")]  # the fixture's 203.0.113.10 is a documentation address that the SSRF check rightly calls non-public

    def connector(self, scheme, host, address, path, headers, timeout):
        self.requests.append((f"GET {scheme}://{host}{path}", dict(headers)))
        if self.offline:
            raise ConnectionFailure("offline")
        exchange = self.exchanges.get(f"GET {scheme}://{host}{path}")
        if exchange is None:
            raise AssertionError(f"unexpected image request {scheme}://{host}{path}")
        status, answered, body = self.answer(exchange)
        return netfetch.Response(status, answered, iter([body]))


class Analysis(RecipeCase):
    async def arrange(self, case):
        script = Scripted(case)
        self.sync.transport = script
        self.context.detail.resolver, self.context.detail.connector = script.resolver, script.connector
        if "settings" in case:
            await self.call("POST", "/api/lm/settings", json=case["settings"])
        return script

    def expand(self, case, answer):
        entries = ANALYSIS["expected_entries"]
        expected = dict(answer)
        if "loras" in expected:
            expected["loras"] = [{**entries[item["lora"]], **({"weight": item["weight"]} if "weight" in item else {})} for item in expected["loras"]] if expected["loras"] and "lora" in expected["loras"][0] else expected["loras"]
        if isinstance(expected.get("checkpoint"), str):
            expected["checkpoint"] = entries[expected["checkpoint"]]
        return self.sub(expected)

    def check(self, case, response, body):
        self.assertEqual(response.status, case.get("status", 200), (case["name"], body))
        if "code" in case:
            self.assertEqual(body["code"], case["code"], case["name"])
            return
        if "answer_exact" in case:
            self.assertEqual(body, case["answer_exact"], case["name"])
        if "answer" in case:
            expected = self.expand(case, case["answer"])
            for key in ("image_base64",):
                if isinstance(expected.get(key), str) and expected[key].startswith("<base64"):
                    size = expected[key].split()[-1].replace(">", "")
                    data = base64.b64decode(body[key])
                    self.assertEqual("x".join(map(str, Image.open(io.BytesIO(data)).size)), size, case["name"])
                    self.assertEqual(Image.open(io.BytesIO(data)).format, "WEBP")
                    expected.pop(key)
            problem = contains(expected, body)
            self.assertIsNone(problem, (case["name"], problem))
        for key in case.get("answer_lacks_keys", []):
            self.assertNotIn(key, body, case["name"])
        for key in case.get("gen_params_lacks_keys", []):
            self.assertNotIn(key, body["gen_params"], case["name"])

    def upload_form(self, case):
        form = aiohttp.FormData()
        if "parts" in case:
            for key, value in case["parts"].items():
                form.add_field(key, value)
            return form
        if "file" in case:
            data = (IMAGES / case["file"]).read_bytes()
        elif "hex" in case:
            data = bytes.fromhex(case["hex"]) + bytes(case.get("pad", 0))
        else:
            data = case["bytes_text"].encode()
        form.add_field("image", data, filename=case.get("file_name", case.get("file", "x.png")), content_type="image/png")
        return form

    async def post(self, route, case, **kwargs):
        return await self.call("POST", f"/api/lm/{route}", headers=case.get("headers"), no_client=case.get("no_client_header", False), **kwargs)

    async def assert_clean(self, before):
        self.assertEqual(before, self.tree_snapshot())
        tmp = Path(self.context.detail.tmp_dir)
        self.assertEqual(list(tmp.glob("*")) if tmp.exists() else [], [])

    async def run_upload(self, case):
        script = await self.arrange(case)
        before = self.tree_snapshot()
        response, body = await self.post("recipes/analyze-image", case, data=self.upload_form(case))
        self.check(case, response, body)
        if case.get("civitai") == []:
            self.assertEqual(script.requests, [], case["name"])
        await self.assert_clean(before)

    async def run_url(self, case):
        script = await self.arrange(case)
        before = self.tree_snapshot()
        response, body = await self.post("recipes/analyze-image", case, json=case.get("body", {"url": case.get("url")}))
        self.check(case, response, body)
        for name, headers in case.get("request_headers", {}).items():
            key = ANALYSIS["civitai_answers"][name]["request"]
            sent = next(h for url, h in script.requests if url == key)
            for header, value in headers.items():
                self.assertEqual(sent.get(header), value, (case["name"], name, header))
        await self.assert_clean(before)

    async def run_local(self, case):
        outside = self.tmp / "pics"
        outside.mkdir(exist_ok=True)
        for image in IMAGES.iterdir():
            shutil.copy(image, outside / image.name)
        self.T = str(outside).replace("\\", "/")
        await self.arrange(case)
        if "before" in case:
            (outside / "fake.png").write_text(case["before"]["write_text"]["text"], encoding="utf-8")
        path = case.get("path")
        body = case.get("body", {"path": self.sub(path.replace("{T_BACKSLASH}", str(outside)).replace("{T}", self.T)) if path else None})
        before = self.tree_snapshot()
        response, answer = await self.post("recipes/analyze-local-image", case, json=body)
        self.check(case, response, answer)
        await self.assert_clean(before)


# The owner confirmed that a user-typed http(s) image URL of any public host is accepted (AGENTS.md); the cases that expected the old allow-list are adapted below.
POLICY = {"http", "host not allowed", "redirect to another host", "look-alike host"}


def make(runner, case):
    async def run(self):
        await runner(self, case)
    return run


for _index, _case in enumerate(ANALYSIS["upload"]):
    setattr(Analysis, f"test_upload_{_index:02d}", make(Analysis.run_upload, _case))
for _index, _case in enumerate(ANALYSIS["url"]):
    if _case["name"] not in POLICY:
        setattr(Analysis, f"test_url_{_index:02d}", make(Analysis.run_url, _case))
for _index, _case in enumerate(ANALYSIS["local"]):
    setattr(Analysis, f"test_local_{_index:02d}", make(Analysis.run_local, _case))


class AnyHost(RecipeCase):
    async def test_any_public_host_is_fetched_and_a_private_one_is_not(self):
        script = Scripted({"civitai": ["direct_png", "ghost_by_hash"]})
        script.exchanges["GET https://example.com/a.png"] = script.exchanges["GET https://image.civitai.com/fixture/a1111_text.png"]
        self.sync.transport = script
        self.context.detail.resolver, self.context.detail.connector = script.resolver, script.connector
        response, body = await self.call("POST", "/api/lm/recipes/analyze-image", json={"url": "https://example.com/a.png"})
        self.assertEqual((response.status, body["parser"]), (200, "a1111"))
        script.resolves = {"example.com": "10.0.0.5"}
        response, body = await self.call("POST", "/api/lm/recipes/analyze-image", json={"url": "https://example.com/a.png"})
        self.assertEqual((response.status, body["code"]), (400, "forbidden_url"))


class Save(RecipeCase):
    def form(self, parts):
        form = aiohttp.FormData()
        for part in parts:
            for key, value in part.items():
                if key == "image":
                    if "file" in value:
                        data = (IMAGES / value["file"]).read_bytes()
                    elif "hex" in value:
                        data = bytes.fromhex(value["hex"]) + bytes(value.get("pad", 0))
                    else:
                        data = value["text"].encode()
                    form.add_field("image", data, filename=value.get("file_name", value.get("file", "x.png")), content_type="image/png")
                elif key == "image_base64":
                    form.add_field(key, base64.b64encode((IMAGES / value["file"]).read_bytes()).decode())
                elif key == "image_base64_text":
                    form.add_field("image_base64", value)
                elif key.endswith("_text"):
                    form.add_field(key[:-5], value)
                elif key in ("tags", "metadata"):
                    form.add_field(key, json.dumps(self.sub(value)))
                else:
                    form.add_field(key, value)
        form._is_multipart = True
        return form

    def recipe_files(self, recipe_id):
        return Path(self.R) / f"{recipe_id}.webp", Path(self.R) / f"{recipe_id}.recipe.json"

    async def test_sequence(self):
        first_id = None
        for case in SAVES["sequence"]:
            self.now = float(case.get("clock", self.now))
            response, body = await self.call("POST", "/api/lm/recipes/save", data=self.form(case["parts"]))
            self.assertEqual(response.status, 200, (case["name"], body))
            recipe_id = body["recipe_id"]
            first_id = first_id or recipe_id
            image, record_path = self.recipe_files(recipe_id)
            record_text = record_path.read_text(encoding="utf-8")
            record = json.loads(record_text)
            if "answer_exact" in case:
                expected = self.sub(case["answer_exact"])
                expected = json.loads(json.dumps(expected).replace("<id>", recipe_id).replace("<uuid4, lower case>", recipe_id))
                self.assertEqual(body, expected, case["name"])
            if "answer" in case:
                expected = self.sub(json.loads(json.dumps(case["answer"]).replace("<id of step 1>", first_id)))
                self.assertIsNone(contains(expected, body), (case["name"], body))
            if "record_exact_keys" in case:
                self.assertEqual(list(record), case["record_exact_keys"])
            expected = json.loads(json.dumps(self.sub(case["record"])).replace("<id>", recipe_id))
            self.assertIsNone(contains(expected, record), (case["name"], record))
            for key in case.get("record_lora_lacks_keys", []):
                self.assertTrue(all(key not in entry for entry in record["loras"]), key)
            for key in case.get("record_checkpoint_lacks_keys", []):
                self.assertNotIn(key, record["checkpoint"])
            with Image.open(image) as picture:
                picture.load()
                self.assertEqual(picture.format, case["image"]["format"])
                if "width" in case["image"]:
                    self.assertEqual(picture.size, (case["image"]["width"], case["image"]["height"]))
                exif = dict(picture.getexif())
            for key, text in case["image"].get("exif", {}).items():
                if key == "0x0110_starts_with":
                    self.assertTrue(str(exif.get(0x0110)).startswith(text))
                elif key == "0x010F_starts_with":
                    self.assertTrue(str(exif.get(0x010F)).startswith(text))
                elif key == "usercomment_text":
                    from manager.core.genmeta import read_image
                    self.assertEqual(read_image(str(image))["parameters"], text)
            if "then" in case and "first_item" in case["then"]:
                response, listing = await self.get(case["then"]["url"])
                expected = json.loads(json.dumps(self.sub(case["then"]["first_item"])).replace("<id>", recipe_id))
                self.assertIsNone(contains(expected, listing["items"][0]), (case["name"], listing["items"][0]))
            if "then" in case and "contains_id" in case["then"]:
                response, listing = await self.get(case["then"]["url"])
                self.assertIn(recipe_id, [item["id"] for item in listing["items"]])
            self.assertEqual(self.tree_snapshot().keys() >= {f"{recipe_id}.webp", f"{recipe_id}.recipe.json"}, True)

    async def test_errors_create_nothing(self):
        for case in SAVES["errors"]:
            with self.subTest(case["name"]):
                if case.get("setup") == "no_root":
                    continue
                before = self.tree_snapshot()
                kwargs = {"json": case["json_body"]} if "json_body" in case else {"data": self.form(case["parts"])}
                response, body = await self.call("POST", "/api/lm/recipes/save", headers=case.get("headers"), no_client=case.get("no_client_header", False), **kwargs)
                self.assertEqual((response.status, body["code"]), (case["status"], case["code"]), (case["name"], body))
                self.assertEqual(before, self.tree_snapshot())
                tmp = Path(self.context.detail.tmp_dir)
                self.assertEqual(list(tmp.glob("*")) if tmp.exists() else [], [])

    async def test_round_trip(self):
        script = Scripted({"civitai": [], "offline": True})
        self.sync.transport = script
        response, analysis = await self.call("POST", "/api/lm/recipes/analyze-local-image", json={"path": str(IMAGES / "a1111_text.png").replace("\\", "/")})
        self.assertEqual(response.status, 200, analysis)
        metadata = {"loras": analysis["loras"], "checkpoint": analysis["checkpoint"], "base_model": analysis["base_model"], "gen_params": analysis["gen_params"], "raw_metadata": analysis["raw_metadata"]}
        form = aiohttp.FormData()
        form.add_field("image_base64", analysis["image_base64"])
        form.add_field("name", "Round trip")
        form.add_field("tags", "[]")
        form.add_field("metadata", json.dumps(metadata))
        form._is_multipart = True
        response, saved = await self.call("POST", "/api/lm/recipes/save", data=form)
        self.assertEqual(response.status, 200, saved)
        response, detail = await self.get(f"recipe/{saved['recipe_id']}")
        self.assertEqual([entry["inLibrary"] for entry in detail["loras"]], [True, True, False])
        self.assertTrue(detail["checkpoint"]["inLibrary"])

    async def test_an_import_before_the_hashes_are_computed_keeps_the_hashes_of_the_image(self):
        self.sync.transport = Scripted({"civitai": [], "offline": True})

        def work(change):
            connection = self.recipes.library.database.connect()
            try:
                result = change(connection)
                connection.commit()
                return result
            finally:
                connection.close()
        known = work(lambda c: [tuple(row) for row in c.execute("SELECT sha256, hash_status, autov3, civ_id, id FROM models")])
        work(lambda c: c.execute("UPDATE models SET sha256 = '', hash_status = 'pending', autov3 = '', civ_id = NULL"))
        response, analysis = await self.call("POST", "/api/lm/recipes/analyze-local-image", json={"path": str(IMAGES / "a1111_text.png").replace("\\", "/")})
        self.assertEqual(response.status, 200, analysis)
        self.assertEqual([entry["inLibrary"] for entry in analysis["loras"]], [True, True, False])  # found by file name
        response, saved = await self.call("POST", "/api/lm/recipes/save", data=self.form([{"image_base64": {"file": "a1111_text.png"}}, {"name_text": "Early"}, {"tags": []}, {"metadata": analysis}]))
        self.assertEqual(response.status, 200, saved)
        work(lambda c: c.executemany("UPDATE models SET sha256 = ?, hash_status = ?, autov3 = ?, civ_id = ? WHERE id = ?", known))
        response, detail = await self.get(f"recipe/{saved['recipe_id']}")
        self.assertEqual([(entry["hash"], entry["inLibrary"]) for entry in detail["loras"]], [("a1a1a1a1a1a1", True), ("", False), ("0123456789ab", False)])  # the image names no hash for the second
        self.assertEqual([entry["possiblePath"] for entry in detail["loras"]], [None, f"{self.L}/styles/detail_tweaker.safetensors", None])
        self.assertTrue(detail["checkpoint"]["inLibrary"])

    async def test_no_root_save(self):
        await self.call("POST", "/api/lm/settings", json={"recipes_path": ""})


class NoRootSave(RecipeCase):
    roots = False

    async def test_save_without_a_root(self):
        form = aiohttp.FormData()
        form.add_field("image", (IMAGES / "no_metadata.png").read_bytes(), filename="a.png", content_type="image/png")
        form.add_field("name", "x")
        form.add_field("tags", "[]")
        form.add_field("metadata", "{}")
        response, body = await self.call("POST", "/api/lm/recipes/save", data=form)
        self.assertEqual((response.status, body["code"]), (409, "no_recipes_root"))


class PackMetadata(unittest.TestCase):
    def test_dev_server_layout(self):
        from manager.core import genmeta
        self.assertTrue(genmeta.meta.__name__.startswith("moobox_pack_for_manager"))
        self.assertEqual(genmeta.meta.model_stem("a/b.safetensors"), "b")

    def test_comfyui_layout(self):
        """Inside ComfyUI the pack is the package above `manager`: a stand-in parent package gives the same layout."""
        root = Path(__file__).resolve().parents[1]
        parent = types.ModuleType("moobox_comfy_like_pack")
        parent.__path__ = [str(root)]
        sys.modules["moobox_comfy_like_pack"] = parent
        try:
            genmeta = importlib.import_module("moobox_comfy_like_pack.manager.core.genmeta")
            self.assertEqual(genmeta.meta.__name__, "moobox_comfy_like_pack.image_metadata")
            found = genmeta.read_image(str(IMAGES / "comfy_graph.png"))
            self.assertEqual(genmeta.collect(found)["sources"]["comfyui"]["gen"]["prompt"], "castle on a hill")
        finally:
            for name in [name for name in sys.modules if name.startswith("moobox_comfy_like_pack")]:
                del sys.modules[name]


if __name__ == "__main__":
    unittest.main()
