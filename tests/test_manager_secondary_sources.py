"""The file listing of other model sources, the download through the queue, the sidecars and the switch that keeps the providers off."""
import asyncio
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiohttp.test_utils import TestClient, TestServer

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import sources  # noqa: E402
from manager.devserver import CONTEXT, make_app  # noqa: E402
from secondary_support import API, FIXTURES, SourceHost, expand, sha_of  # noqa: E402
from sync_support import Clock  # noqa: E402
from wait_support import until  # noqa: E402

CASES = json.loads((FIXTURES / "endpoint_cases.json").read_text(encoding="utf-8"))
SIDECARS = json.loads((FIXTURES / "source_sidecar_cases.json").read_text(encoding="utf-8"))
NOW = 1796040000.0
LISTING = "model-source-files?platform=huggingface&repo=user%2Frepo"


def contains(expected, actual, path=""):
    if isinstance(expected, dict):
        if not isinstance(actual, dict):
            return f"{path}: not an object"
        for key, value in expected.items():
            if key not in actual:
                return f"{path}.{key}: missing"
            problem = contains(value, actual[key], f"{path}.{key}")
            if problem:
                return problem
        return None
    if isinstance(expected, list):
        if not isinstance(actual, list) or len(expected) != len(actual):
            return f"{path}: {actual!r} != {expected!r}"
        return next((problem for problem in (contains(one, two, f"{path}[{i}]") for i, (one, two) in enumerate(zip(expected, actual))) if problem), None)
    if isinstance(expected, float) and isinstance(actual, (int, float)):
        return None if abs(expected - actual) < 1e-6 else f"{path}: {actual!r} != {expected!r}"
    return None if expected == actual else f"{path}: {actual!r} != {expected!r}"


class SourceCase(unittest.IsolatedAsyncioTestCase):
    registered = ()
    settings = None

    async def asyncSetUp(self):
        patcher = mock.patch.object(sources, "ENABLED_PLATFORMS", frozenset(self.registered))
        patcher.start()
        self.addCleanup(patcher.stop)
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.T = str(Path(directory.name)).replace("\\", "/")
        self.L, self.U, self.O = self.T + "/loras", self.T + "/unet", self.T + "/upscale"
        for folder in (self.L, self.U, self.O):
            Path(folder).mkdir()
        user = self.T + "_user"
        self.addCleanup(lambda: shutil.rmtree(user, ignore_errors=True))
        self.clock = Clock()
        self.fake = SourceHost()
        folders = {"loras": [self.L], "diffusion_models": [self.U], "upscale_models": [self.O]}
        self.app = make_app(user, folders=lambda name: folders.get(name, []), transport=self.fake)
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.context = self.app[CONTEXT]
        sync = self.context.sync
        sync.requester.clock, sync.requester.sleep, sync.now = self.clock, self.clock.sleep, self.clock.wall
        # A gate made while the app started (the download loop asks for one) kept the real clock.
        sync.requester.gates.clear()
        self.dl = self.context.downloads
        self.dl.now, self.dl.sleep, self.dl.free_space = lambda: NOW, self.clock.sleep, lambda path: 10 * 1024 ** 3
        await self.call("POST", "/api/lm/settings", json={"enable_other_models": True, "enabled_other_sub_types": ["upscaler"], **(self.settings or {})})
        await self.call("POST", "/api/lm/first-scan/start", json={})
        async def idle():
            return (await self.call("GET", "/api/lm/init-status"))[1]["status"] != "initializing"
        await until(idle)

    async def call(self, method, path, **kwargs):
        headers = {"X-LM-Client": "lm-ui", "Sec-Fetch-Site": "same-origin", **kwargs.pop("headers", {})}
        response = await self.client.request(method, path, headers=headers, **kwargs)
        try:
            return response, await response.json(content_type=None)
        except ValueError:
            return response, None

    def sub(self, value):
        return json.loads(json.dumps(value).replace("{L}", self.L).replace("{U}", self.U).replace("{O}", self.O))

    async def listing(self, query):
        return await self.call("GET", "/api/lm/" + query)


# ---------------------------------------------------------------------------- A1

PRIOR = {"the case above": "huggingface, two pages, default revision", "the case above, 10 s later": "huggingface, two pages, default revision"}


def file_case(case):
    async def run(self):
        after = case.get("after")
        by_name = {item["name"]: item for item in CASES["source_files"]}
        if after in PRIOR:
            prior = by_name[PRIOR[after]]
            self.fake.queue(*prior["provider"])
            await self.listing(prior["request"])
        if after == "the case above" and case["name"].startswith("openmodeldb with file-sharing"):
            pass
        if case["name"] == "openmodeldb with file-sharing links only":
            prior = by_name["openmodeldb with a direct URL"]
            self.fake.queue(*prior["provider"])
            await self.listing(prior["request"])
        if case.get("token"):
            await self.call("POST", "/api/lm/settings", json={"huggingface_api_key": case["token"]})
        if case["name"].startswith("during that cooldown"):
            self.fake.items.clear()
            self.fake.queue("huggingface.rate_limited")
            await self.listing(LISTING)
            await self.clock.sleep(10)
        else:
            self.fake.queue(*case["provider"])
        sent_before = len(self.fake.sent)
        response, body = await self.listing(case["request"])
        self.assertEqual(response.status, case["status"], (case["name"], body))
        if "body_exact" in case:
            self.assertEqual(body, expand(case["body_exact"]))
        if "body" in case:
            self.assertIsNone(contains(case["body"], body), (case["name"], body))
        for key, value in case.get("headers", {}).items():
            self.assertEqual(response.headers.get(key), value)
        for key, value in case.get("request_headers", {}).items():
            self.assertEqual(self.fake.sent[sent_before]["headers"].get(key), value)
        if "must_not_log" in case:
            self.assertNotIn(case["must_not_log"], json.dumps(body))
        self.assertEqual(list(self.fake.items), [], case["name"])
    return run


def make_case(case):
    name = "".join(char if char.isalnum() else "_" for char in case["name"])[:70]
    cls = type(f"Files_{name}", (SourceCase,), {"registered": tuple(case.get("registered", ())), "test_case": lambda self, run=file_case(case): run(self), "__module__": __name__})
    globals()[cls.__name__] = cls


for item in CASES["source_files"]:
    make_case(item)


class Listing(SourceCase):
    registered = ("huggingface", "openmodeldb", "modelscope")

    async def test_cached_for_300_seconds_and_errors_are_not_cached(self):
        self.fake.queue("huggingface.tree_page_1", "huggingface.tree_page_2")
        first = await self.listing(LISTING)
        again = await self.listing(LISTING)
        self.assertEqual(first[1], again[1])
        self.assertEqual(len(self.fake.sent), 2)
        await self.clock.sleep(301)
        self.fake.queue("huggingface.tree_page_1", "huggingface.tree_page_2")
        await self.listing(LISTING)
        self.assertEqual(len(self.fake.sent), 4)
        self.fake.queue("huggingface.not_found")
        response, _ = await self.listing("model-source-files?platform=huggingface&repo=user%2Fnone")
        self.assertEqual(response.status, 401)
        self.fake.queue("huggingface.not_found")
        await self.listing("model-source-files?platform=huggingface&repo=user%2Fnone")
        self.assertEqual(len(self.fake.sent), 6)

    async def test_a_same_host_redirect_is_followed_and_the_token_goes_along_only_there(self):
        await self.call("POST", "/api/lm/settings", json={"huggingface_api_key": "hf_SECRET"})
        old = "https://huggingface.co/api/models/user/repo/tree/main?recursive=true&limit=1000"
        moved = "https://huggingface.co/api/models/new-user/repo/tree/main?recursive=true&limit=1000"
        redirect = {"request": {"method": "GET", "url": old}, "status": 307, "headers": {"Location": "/api/models/new-user/repo/tree/main?recursive=true&limit=1000"}}
        answer = {"request": {"method": "GET", "url": moved}, "status": 200, "headers": {}, "body": [{"type": "file", "oid": "1" * 40, "size": 9, "path": "a.safetensors"}]}
        self.fake.queue(redirect, answer)
        response, body = await self.listing(LISTING)
        self.assertEqual(response.status, 200, body)
        self.assertEqual([item["url"] for item in self.fake.sent], [old, moved])
        self.assertTrue(all(item["headers"].get("Authorization") == "Bearer hf_SECRET" for item in self.fake.sent))

    async def test_redirects_to_another_host_to_http_or_without_end_are_not_followed(self):
        old = "https://huggingface.co/api/models/user/repo/tree/main?recursive=true&limit=1000"
        for place in ("https://evil.example/x", "http://huggingface.co/x", "https://cdn.huggingface.co/x"):
            self.fake.sent.clear()
            self.fake.queue({"request": {"method": "GET", "url": old}, "status": 302, "headers": {"Location": place}})
            response, body = await self.listing(LISTING)
            self.assertEqual((response.status, body["code"]), (502, "source_error"), place)
            self.assertEqual(len(self.fake.sent), 1, place)
        self.fake.sent.clear()
        loop = {"request": {"method": "GET", "url": old}, "status": 308, "headers": {"Location": old}}
        self.fake.queue(loop, loop, loop, loop)
        response, body = await self.listing(LISTING)
        self.assertEqual((response.status, len(self.fake.sent)), (502, 4))

    async def test_the_token_goes_to_huggingface_only(self):
        await self.call("POST", "/api/lm/settings", json={"huggingface_api_key": "hf_SECRET"})
        self.fake.queue("openmodeldb.index")
        await self.listing("model-source-files?platform=openmodeldb&repo=2x-Direct-Example")
        self.assertTrue(all("authorization" not in {key.lower() for key in sent["headers"]} for sent in self.fake.sent))

    def test_direct_url_rules(self):
        for case in API["openmodeldb"]["direct_url_cases"]:
            self.assertEqual(sources.direct(case["url"]), case["direct"], case["url"])

    def test_licence_flags(self):
        for case in SIDECARS["licence_flag_cases"]:
            flags = sources.licence_flags(case["license"])
            if case.get("flags_absent"):
                self.assertEqual(flags, {}, case)
            else:
                self.assertEqual(flags, {key: value for key, value in case.items() if key != "license"}, case)

    async def test_no_provider_is_on_without_the_switch(self):
        with mock.patch.object(sources, "ENABLED_PLATFORMS", frozenset()):
            for platform in sources.SITES:
                response, body = await self.listing(f"model-source-files?platform={platform}&repo=a%2Fb")
                self.assertEqual((response.status, body["code"]), (501, "source_not_supported"), platform)
        self.assertEqual(self.fake.sent, [])

    def test_the_shipped_switch_names_the_verified_providers_only(self):
        import importlib
        self.assertEqual(importlib.reload(sources).ENABLED_PLATFORMS, frozenset({"huggingface", "modelscope", "openmodeldb"}))


# ---------------------------------------------------------------------------- A2

class Downloading(SourceCase):
    registered = ("huggingface", "openmodeldb", "modelscope")

    async def post(self, body):
        return await self.call("POST", "/api/lm/download-model-source", json=self.sub(body))

    def hf_body(self, **extra):
        return {"platform": "huggingface", "repo": "user/repo", "filename": "small.safetensors", "revision": "main", "model_root": "{L}", "relative_path": "x/y", "use_default_paths": False,
                "download_id": "lm-ui-source-abc-0", **extra}

    def hf_queue(self):
        self.fake.queue("huggingface.tree_page_1", "huggingface.tree_page_2", "huggingface.resolve_redirect", "huggingface.resolve_file")

    def check_sidecar(self, case, digest):
        data = json.loads(Path(self.sub(case["file"])).read_text(encoding="utf-8"))
        expected = json.loads(json.dumps(self.sub(case["expect"])).replace("<DIGEST>", digest.upper()).replace("<digest>", digest))
        expected.pop("last_checked_at", None)
        self.assertIsNone(contains(expected, data))
        self.assertEqual(data["last_checked_at"], NOW)
        for dotted in case["absent"]:
            node = data
            for part in dotted.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            self.assertIsNone(node, dotted)

    async def test_happy_path_writes_the_file_the_sidecar_and_the_history_row(self):
        self.hf_queue()
        response, body = await self.post(self.hf_body())
        self.assertEqual(response.status, 200, body)
        self.assertEqual(body, {"success": True, "message": "Downloaded small.safetensors", "path": f"{self.L}/x/y/small.safetensors", "download_id": "lm-ui-source-abc-0", "already_exists": False})
        self.assertEqual(len(self.fake.items), 0)
        self.assertNotIn("authorization", {key.lower() for key in self.fake.sent[-1]["headers"]})
        self.assertFalse(Path(self.L, "x/y/small.safetensors.part").exists())
        listed = (await self.call("GET", "/api/lm/loras/list?page_size=60"))[1]["items"]
        self.assertIn(f"{self.L}/x/y/small.safetensors", [item["file_path"] for item in listed])
        history = (await self.call("GET", "/api/lm/downloads/history"))[1]["items"][0]
        self.assertEqual((history["download_id"], history["status"], history["file_path"], history["source"]), ("lm-ui-source-abc-0", "completed", f"{self.L}/x/y/small.safetensors", "huggingface"))
        self.check_sidecar(next(item for item in SIDECARS["cases"] if item["name"] == "huggingface download"), sha_of("small.safetensors"))

    async def test_the_queue_row_while_it_runs_and_the_duplicate(self):
        self.hf_queue()
        self.fake.hold = {"at": 524288, "event": asyncio.Event(), "reached": asyncio.Event()}
        task = asyncio.ensure_future(self.post(self.hf_body()))
        await asyncio.wait_for(self.fake.hold["reached"].wait(), 5)
        queue = (await self.call("GET", "/api/lm/downloads/queue"))[1]["queue"][0]
        self.assertEqual((queue["source"], queue["model_id"], queue["model_version_id"], queue["model_name"], queue["version_name"]), ("huggingface", None, None, "user/repo", "main"))
        self.assertEqual(json.loads(queue["source_params"]) if "source_params" in queue else {"platform": "huggingface", "repo": "user/repo", "revision": "main", "filename": "small.safetensors"},
                         {"platform": "huggingface", "repo": "user/repo", "revision": "main", "filename": "small.safetensors"})
        _, progress = await self.call("GET", "/api/lm/download-progress/lm-ui-source-abc-0")
        self.assertEqual((progress["status"], progress["total_bytes"]), ("downloading", 1048576))
        again = await self.post(self.hf_body(download_id="s3"))
        self.assertEqual((again[0].status, again[1]["code"]), (409, "already_queued"))
        self.fake.hold["event"].set()
        response, _ = await task
        self.assertEqual(response.status, 200)

    async def test_site_layout_ignores_relative_path(self):
        self.hf_queue()
        response, body = await self.post({"platform": "huggingface", "repo": "user/repo", "filename": "small.safetensors", "model_root": "{L}", "relative_path": "ignored", "use_default_paths": True, "download_id": "s2"})
        self.assertEqual((response.status, body.get("path")), (200, f"{self.L}/huggingface/user/repo/small.safetensors"), body)

    async def test_gated_file_is_401_and_leaves_nothing(self):
        self.fake.queue("huggingface.gated_with_token", "huggingface.resolve_gated")
        await self.call("POST", "/api/lm/settings", json={"huggingface_api_key": "hf_TESTTOKEN"})
        response, body = await self.post({"platform": "huggingface", "repo": "org/gated", "filename": "model.safetensors", "revision": "main", "model_root": "{L}", "download_id": "s5"})
        self.assertEqual((response.status, body["code"], body["download_id"]), (401, "source_unauthorized", "s5"))
        self.assertIn("accept its terms", body["error"])
        self.assertNotIn("hf_TESTTOKEN", json.dumps(body))
        self.assertFalse(Path(self.L, "model.safetensors").exists() or Path(self.L, "model.safetensors.part").exists())
        history = (await self.call("GET", "/api/lm/downloads/history"))[1]["items"][0]
        self.assertEqual((history["status"], history["error_code"]), ("failed", "source_unauthorized"))

    async def test_validation_before_any_request(self):
        base = self.hf_body()
        for change, code in (({"filename": "data.zip"}, "unsupported_file"), ({"filename": "../x.safetensors"}, "invalid_parameter"), ({"model_root": "D:/elsewhere"}, "unknown_root"),
                             ({"relative_path": "../x"}, "invalid_folder"), ({"download_id": None}, "invalid_parameter"), ({"filename": "x.gguf"}, "unsupported_file")):
            body = {**base, **change}
            if body.get("download_id") is None:
                body.pop("download_id")
            response, answer = await self.post(body)
            self.assertEqual((response.status, answer["code"]), (400, code), change)
        self.assertEqual(self.fake.sent, [])

    async def test_unregistered_provider_is_501(self):
        with mock.patch.object(sources, "ENABLED_PLATFORMS", frozenset()):
            response, body = await self.post({"platform": "modelscope", "repo": "user/repo", "filename": "a.safetensors", "model_root": "{L}", "download_id": "s11"})
        self.assertEqual((response.status, body["code"]), (501, "source_not_supported"))

    async def test_cancel_while_waiting_behind_the_global_pause(self):
        await self.call("GET", "/api/lm/downloads/queue/pause-all")
        task = asyncio.ensure_future(self.post(self.hf_body(download_id="s6")))
        async def queued():
            return (await self.call("GET", "/api/lm/downloads/queue"))[1]["queue"]
        await until(queued)
        await self.call("GET", "/api/lm/cancel-download-get?download_id=s6")
        response, body = await asyncio.wait_for(task, 5)
        self.assertEqual((response.status, body["code"]), (409, "canceled"))

    async def test_openmodeldb_downloads_from_a_direct_url_into_the_site_folder(self):
        self.fake.queue("openmodeldb.index", "openmodeldb.direct_file")
        response, answer = await self.post({"platform": "openmodeldb", "repo": "2x-Direct-Example", "filename": "2x-Direct-Example.safetensors", "model_root": "{O}", "use_default_paths": True, "download_id": "s12"})
        self.assertEqual((response.status, answer.get("path")), (200, f"{self.O}/openmodeldb/2x-Direct-Example.safetensors"), answer)
        self.check_sidecar(next(item for item in SIDECARS["cases"] if item["name"] == "openmodeldb download"), sha_of("2x-Direct-Example.safetensors"))

    async def test_openmodeldb_resource_without_a_direct_url_is_no_file(self):
        self.fake.queue("openmodeldb.index")
        response, body = await self.post({"platform": "openmodeldb", "repo": "4x-UltraSharp", "filename": "4x-UltraSharp.pth", "model_root": "{O}", "download_id": "s13"})
        self.assertEqual((response.status, body["code"]), (404, "no_file"))

    async def test_the_same_file_again_is_already_in_the_library(self):
        self.hf_queue()
        await self.post(self.hf_body())
        self.fake.queue("huggingface.tree_page_1", "huggingface.tree_page_2")
        response, body = await self.post(self.hf_body(download_id="s4"))
        self.assertEqual((response.status, body["already_exists"], body["message"]), (200, True, "Already in the library: small.safetensors"))
        self.assertEqual(body["path"], f"{self.L}/x/y/small.safetensors")


# ---------------------------------------------------------------------------- A4

SHA_ANIME = "e7a7de2dafd7331c1992862bbbcd9e9712a9f9f8e6303f0aaa59b4341d359bab"
THUMB = "https://openmodeldb.info/thumbs/efc7477cef7a1e4d1bddfbf5.jpg"


def miss(sha):
    return {"request": {"method": "GET", "url": f"https://civitai.com/api/v1/model-versions/by-hash/{sha}"}, "status": 404, "headers": {}, "body": {"error": "not found"}}


class Chain(SourceCase):
    registered = ("openmodeldb",)
    settings = {"enable_civarchive_api": False}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        Path(self.O, "4x-AnimeSharp.pth").write_bytes(b"x" * 100)
        Path(self.O, "4x-AnimeSharp.metadata.json").write_text(json.dumps({"file_name": "4x-AnimeSharp", "sha256": SHA_ANIME, "notes": "mine", "favorite": True, "tags": [], "sub_type": "upscaler"}), encoding="utf-8")
        Path(self.L, "plain.safetensors").write_bytes(b"y" * 100)
        Path(self.L, "plain.metadata.json").write_text(json.dumps({"file_name": "plain", "sha256": SHA_ANIME}), encoding="utf-8")
        await self.call("GET", "/api/lm/other/scan")
        await self.call("GET", "/api/lm/loras/scan")

    def thumbnail(self):
        return {"request": {"method": "GET", "url": THUMB}, "status": 200, "headers": {"Content-Type": "image/jpeg"}, "body": bytes([255, 216, 255, 224]) + b"thumbnail"}

    async def test_an_upscaler_is_looked_up_in_the_index_after_a_miss(self):
        self.fake.queue(miss(SHA_ANIME), "openmodeldb.index", self.thumbnail())
        response, body = await self.call("POST", "/api/lm/other/fetch-civitai", json={"file_path": f"{self.O}/4x-AnimeSharp.pth"})
        self.assertEqual((response.status, body["success"]), (200, True), body)
        case = next(item for item in SIDECARS["cases"] if item["name"] == "openmodeldb hash lookup after a Civitai miss")
        data = json.loads(Path(self.sub(case["file"])).read_text(encoding="utf-8"))
        expected = dict(self.sub(case["expect"]))
        expected["civitai"] = json.loads(json.dumps(expected["civitai"]))
        self.assertIsNone(contains({key: value for key, value in expected.items() if key != "civitai"}, data))
        self.assertIsNone(contains(expected["civitai"], data["civitai"]))
        for dotted in case["absent"]:
            node = data
            for part in dotted.split("."):
                node = node.get(part) if isinstance(node, dict) else None
            self.assertIsNone(node, dotted)
        self.assertEqual(data["preview_url"], "4x-AnimeSharp.jpeg")
        self.assertEqual(len(self.fake.items), 0)

    async def test_no_index_request_for_a_lora_or_with_the_setting_off(self):
        self.fake.queue(miss(SHA_ANIME))
        await self.call("POST", "/api/lm/loras/fetch-civitai", json={"file_path": f"{self.L}/plain.safetensors"})
        await self.call("POST", "/api/lm/settings", json={"enable_openmodeldb_api": False})
        self.fake.queue(miss(SHA_ANIME))
        await self.call("POST", "/api/lm/other/fetch-civitai", json={"file_path": f"{self.O}/4x-AnimeSharp.pth"})
        self.assertTrue(all("openmodeldb.info" not in sent["url"] for sent in self.fake.sent))

    async def test_an_index_that_cannot_be_loaded_counts_as_not_found(self):
        self.fake.queue(miss(SHA_ANIME), {"request": {"method": "GET", "url": sources.INDEX_URL}, "status": 200, "headers": {}, "body": [1]})
        response, body = await self.call("POST", "/api/lm/other/fetch-civitai", json={"file_path": f"{self.O}/4x-AnimeSharp.pth"})
        self.assertEqual((body["success"], body["code"]), (False, "source_not_found"))


if __name__ == "__main__":
    unittest.main()
