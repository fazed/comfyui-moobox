"""Fetch by hash, relink, the merge, misses, previews, errors and the outbound rules. The transport is a fake; nothing touches the network."""
import json
import re
import unittest
from unittest import mock

from library_support import fixture, matches
from manager.core.provider import ConnectionFailure
from manager.fakes import Reply, preview
from sync_support import A, B, C, EPOCH, SyncCase

NOT_ARCHIVED = "civarchive:by_hash_not_found@civarchive.com"
CASES = fixture("endpoint_cases.json", "civitai")["cases"]
MERGES = {case["name"]: case for case in fixture("sidecar_merge_cases.json", "civitai")["cases"]}
SIMPLE = ("fetch_ok", "fetch_not_found", "fetch_found_on_civarchive", "fetch_rate_limited", "fetch_offline", "fetch_unknown_file", "fetch_bad_body", "relink_ok",
          "relink_version_of_other_model", "relink_unknown_model", "versions_ok", "versions_type_mismatch", "versions_not_found", "versions_bad_id", "version_info_ok",
          "version_info_private", "progress_idle", "model_sources", "source_files_of_a_platform_that_is_off", "source_files_unknown_platform", "link_source", "link_source_unsupported",
          "link_source_outside_library")


class EndpointCases(SyncCase):
    def script(self, names):
        items = []
        for name in names:
            if name == "<connection error>":
                items.append(ConnectionFailure("down"))
            elif name.startswith("civarchive:"):
                items.append(name + "@civarchive.com/api/sha256/")
            else:
                items.append(name)
        self.fake.expect(*items)

    async def replay(self, case):
        request = case["request"]
        text = json.dumps(case.get("request", {})).replace("{L}", self.L)
        request = json.loads(text)
        self.script(case["provider"])
        before = len(self.fake.requests)
        response, body = await self.call(request["method"], request["path"], **({"json": request["json"]} if "json" in request else {}))
        self.assertEqual(response.status, case["status"], (case["name"], body))
        expected = json.loads(json.dumps(case["body"]).replace("{L}", self.L))
        if case["name"] in ("fetch_ok", "fetch_not_found", "fetch_found_on_civarchive", "relink_ok"):
            expected["metadata"] = body["metadata"]
            self.assertEqual(body["metadata"], await self.listed(body["metadata"]["file_name"]))
        problem = matches(expected, body)
        self.assertIsNone(problem, (case["name"], problem))
        for key in case.get("body_must_not_have", []):
            self.assertNotIn(key, body)
        for name, value in case.get("headers", {}).items():
            self.assertEqual(response.headers[name], value)
        self.assertEqual(len(self.fake.requests) - before, len(case["provider"]), case["name"])
        self.assertFalse(self.fake.script, case["name"])
        if "then" in case:
            second, _ = await self.call(request["method"], request["path"], **({"json": request["json"]} if "json" in request else {}))
            self.assertEqual(second.status, case["then"]["status"])
            if "versions" not in case["name"]:
                self.assertTrue(0 < int(second.headers["Retry-After"]) <= 17)
            self.assertEqual(len(self.fake.requests) - before, len(case["provider"]), "no request inside the window")


def case_test(case):
    async def run(self):
        await self.replay(case)
    return run

for _case in CASES:
    if _case["name"] in SIMPLE:
        setattr(EndpointCases, "test_" + _case["name"], case_test(_case))


class Merge(SyncCase):
    async def run_case(self, name, stem="fennec_style_v2"):
        case = MERGES[name]
        self.assertIsNotNone(case)
        return case

    async def test_refresh_keeps_user_edits(self):
        case = MERGES["refresh_keeps_user_edits"]
        before = json.loads(json.dumps(case["before"]).replace("{L}", self.L))
        self.write_sidecar("fennec_style_v2", before)
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        self.fake.expect("version_by_hash_a", "model_1001")
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("fennec_style_v2")})
        self.assertTrue(body["success"], body)
        after = self.sidecar("fennec_style_v2")
        self.check(case, after, before)
        self.assertEqual(self.urls(), case["expect_outbound"])
        self.assertEqual(body["metadata"]["model_name"], "Fennec Style")

    def check(self, case, after, before):
        now = EPOCH + self.clock.t
        for key, value in case["expect"].items():
            expected = json.loads(json.dumps(value).replace("{L}", self.L).replace('"{NOW}"', repr(now)))
            if value == "{NOW}":
                self.assertAlmostEqual(after[key], now, delta=5)
            else:
                self.assertEqual(after[key], expected, key)
        civitai = after["civitai"]
        for key, value in case.get("expect_civitai", {}).items():
            if isinstance(value, str) and value.startswith("<V:"):
                reference = re.match(r"<V:(\w+)>\.(\w+)", value)
                value = fixture("civitai_api_responses.json", "civitai")["exchanges"][reference.group(1)]["body"][reference.group(2)]
            self.assertEqual(civitai[key], value, key)
        for key in before:
            if key not in case["expect"] and key != "civitai":
                self.assertEqual(after[key], before[key], key)

    async def test_first_fetch_without_sidecar_downloads_the_preview(self):
        self.remember("homemade", A)
        await self.no_preview("homemade")
        self.fake.expect("version_by_hash_a", "model_1001", preview("first.jpeg"))
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertTrue(body["success"], body)
        data = self.sidecar("homemade")
        self.assertEqual((data["file_name"], data["size"], data["sha256"], data["hash_status"]), ("homemade", 1000, A, "completed"))
        self.assertEqual((data["notes"], data["usage_tips"], data["favorite"], data["tags"]), ("", "{}", False, ["style", "anime", "fennec"]))
        self.assertEqual((data["file_path"], data["preview_url"]), ("homemade.safetensors", "homemade.jpeg"))
        self.assertEqual(data["preview_nsfw_level"], 1)
        self.assertTrue((self.lib / "homemade.jpeg").is_file())
        self.assertEqual(data["civitai"]["trainedWords"], ["fennec girl", "big fluffy tail"])
        self.assertNotIn("Authorization", self.fake.requests[-1]["headers"])
        self.assertEqual(body["metadata"]["preview_url"].startswith("/api/lm/previews?path="), True)

    async def test_miss_marks(self):
        self.fake.expect("version_by_hash_unknown_404", NOT_ARCHIVED)
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertEqual((response.status, body["code"]), (200, "source_not_found"))
        self.assertFalse(self.sidecar_file("homemade").exists())
        self.assertEqual((await self.call("GET", "/api/lm/metadata-fetch-candidates"))[1]["counts"]["loras"], 1)
        self.clock.t += 31 * 86400
        self.assertEqual((await self.call("GET", "/api/lm/metadata-fetch-candidates"))[1]["counts"]["loras"], 2)

    async def test_miss_keeps_the_record_of_a_gone_model(self):
        case = MERGES["gone_from_civitai_keeps_old_record"]
        self.write_sidecar("homemade", case["before"])
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        self.fake.expect("version_by_hash_unknown_404", NOT_ARCHIVED)
        await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        after = self.sidecar("homemade")
        self.assertEqual((after["civitai_deleted"], after["from_civitai"], after["civitai"]["id"], after["model_name"]), (True, True, 2900, "Was There"))

    async def test_miss_without_civitai_id_sets_flags_off(self):
        case = MERGES["not_found_anywhere_with_sidecar"]
        self.write_sidecar("homemade", case["before"])
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        self.fake.expect("version_by_hash_unknown_404", NOT_ARCHIVED)
        await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        after = self.sidecar("homemade")
        self.assertEqual((after["from_civitai"], after["civitai_deleted"], after["notes"], after["civitai"]), (False, False, "trained by me", {}))

    async def test_relink_cases(self):
        for name, stem in (("relink_to_other_version", "fennec_style_v2"), ("relink_without_version_picks_by_hash", "fennec_style_v1")):
            case = MERGES[name]
            before = dict(case["before"])
            self.write_sidecar(stem, before)
            await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
            await self.wait_idle()
            self.fake.requests.clear()
            self.fake.expect(*(case["provider"][key] for key in ("version", "model")) if name.startswith("relink_to") else ("model_1001", "version_by_id_2001"))
            if name.startswith("relink_to"):
                self.fake.script.clear()
                self.fake.expect("version_by_id_2001", "model_1001")
            response, body = await self.post("loras/relink-civitai", {"file_path": self.path(stem), **case["request"]})
            self.assertTrue(body["success"], (name, body))
            self.check({"expect": case.get("expect", {}), "expect_civitai": case["expect_civitai"]}, self.sidecar(stem), before)
            self.assertEqual(self.urls(), case["expect_outbound"])

    async def test_model_lookup_failure_still_stores_the_version(self):
        case = MERGES["model_lookup_fails_version_is_stored"]
        self.write_sidecar("fennec_style_v2", {**case["before"], "file_name": "fennec_style_v2"})
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        self.fake.expect("version_by_hash_a", "server_error_500", "server_error_500", "server_error_500")
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("fennec_style_v2")})
        self.assertEqual((response.status, body["success"]), (200, True))
        after = self.sidecar("fennec_style_v2")
        self.assertEqual(after["civitai"]["creator"], {"username": "kept_name", "image": None})
        self.assertEqual(after["civitai"]["model"]["allowCommercialUse"], ["Sell"])
        self.assertEqual(after["model_name"], "Fennec Style")

    async def test_unreadable_sidecar_is_not_overwritten(self):
        self.sidecar_file("homemade").write_text("{not json", encoding="utf-8")
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertEqual((response.status, body["code"]), (409, "sidecar_unreadable"))
        self.assertEqual(self.sidecar_file("homemade").read_text(encoding="utf-8"), "{not json")
        self.assertEqual(self.fake.requests, [])

    async def test_preview_failures_leave_the_fetch_successful(self):
        self.remember("homemade", A)
        await self.no_preview("homemade")
        for failing in (preview(status=404), preview(content_type="text/html")):
            self.fake.script.clear()
            self.fake.expect("version_by_hash_a", "model_1001", failing)
            response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
            self.assertTrue(body["success"], body)
            self.assertEqual(sorted(p.name for p in self.lib.glob("homemade.*")), ["homemade.metadata.json", "homemade.safetensors"])
            self.sidecar_file("homemade").unlink()

    async def test_hash_first_and_file_missing(self):
        (self.lib / "homemade.safetensors").write_bytes(b"hello world")
        (self.lib / "fennec_style_v1.safetensors").unlink()
        import hashlib
        digest = hashlib.sha256(b"hello world").hexdigest()
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        self.fake.expect(Reply(404, {"error": "Model not found"}, url_has=digest), Reply(404, {"error": "x"}, url_has="civarchive.com/api/sha256/" + digest))
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertEqual(body["code"], "source_not_found")
        self.assertEqual(self.urls()[0].rsplit("/", 1)[1], digest)
        connection = __import__("sqlite3").connect(self.context.library.database.path)
        self.assertEqual(connection.execute("SELECT sha256 FROM hashes WHERE path = ?", (self.path("homemade"),)).fetchone()[0], digest)
        connection.close()
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("fennec_style_v1")})
        self.assertEqual((response.status, body["code"]), (404, "not_found"))
        (self.lib / "homemade.safetensors").unlink()
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertEqual((response.status, body["code"]), (409, "file_missing"))

    async def test_fallback_order(self):
        self.fake.expect("version_by_hash_unknown_404", "civarchive:by_hash_found")
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        after = self.sidecar("homemade")
        self.assertEqual((after["metadata_source"], after["civitai_deleted"], after["model_name"]), ("civarchive", True, "Lost Style"))
        self.assertNotIn("Authorization", self.fake.requests[-1]["headers"])
        self.sidecar_file("homemade").unlink()
        await self.settings(enable_civarchive_api=False)
        self.fake.requests.clear()
        self.fake.expect("version_by_hash_unknown_404")
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertEqual(body["error"], "Not found on Civitai.")
        self.assertEqual(len(self.fake.requests), 1)

    async def test_civarchive_record_for_another_hash_is_not_found(self):
        self.remember("homemade", "d" * 64)
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        archive = self.fake.exchanges["civarchive:by_hash_found"]
        self.fake.expect(Reply(404, {"error": "Model not found"}, url_has="d" * 64), Reply(200, archive["body"], url_has="d" * 64))
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertEqual(body["code"], "source_not_found")
        self.assertFalse(self.sidecar_file("homemade").exists())

    async def test_rate_limited_civitai_does_not_reach_civarchive(self):
        self.fake.expect("rate_limited_429_with_header@by-hash")
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertEqual((response.status, response.headers["Retry-After"], body["retry_after"], body["retryAfter"]), (429, "17", 17, 17))
        self.assertEqual(len(self.fake.requests), 1)
        self.clock.t += 5
        response, body = await self.call("GET", "/api/lm/loras/civitai/versions/1001")
        self.assertEqual((response.status, body["retry_after"]), (429, 12))
        self.clock.t += 12
        self.fake.expect("model_1001")
        self.assertEqual((await self.call("GET", "/api/lm/loras/civitai/versions/1001"))[0].status, 200)

    async def test_429_variants(self):
        waits = []
        for _ in range(3):
            self.fake.expect("rate_limited_429_without_hint")
            waits.append((await self.call("GET", "/api/lm/loras/civitai/versions/1001"))[1]["retry_after"])
            self.clock.t += waits[-1]
        self.assertEqual(waits, [1, 2, 4])
        self.fake.expect("model_1001")
        await self.call("GET", "/api/lm/loras/civitai/versions/1001")
        self.clock.t += 400
        self.fake.expect("rate_limited_429_without_hint")
        self.assertEqual((await self.call("GET", "/api/lm/loras/civitai/versions/1001"))[1]["retry_after"], 1)
        self.clock.t += 1
        self.fake.expect("rate_limited_429_body_only")
        self.assertEqual((await self.call("GET", "/api/lm/loras/civitai/versions/1001"))[1]["retry_after"], 9)
        self.clock.t += 9
        self.fake.expect(Reply(429, {}, {"Retry-After": "100000"}))
        self.assertEqual((await self.call("GET", "/api/lm/loras/civitai/versions/1001"))[1]["retry_after"], 600)

    async def test_retries_and_errors(self):
        self.fake.expect(ConnectionFailure("a"), ConnectionFailure("b"), "model_1001")
        self.assertEqual((await self.call("GET", "/api/lm/loras/civitai/versions/1001"))[0].status, 200)
        self.assertEqual(self.clock.slept[-2:], [1, 2])
        self.fake.expect(*["server_error_500@models/"] * 3)
        self.assertEqual((await self.call("GET", "/api/lm/loras/civitai/versions/1002"))[0].status, 502)
        self.fake.expect("not_json_200@models/")
        before = len(self.fake.requests)
        response, body = await self.call("GET", "/api/lm/loras/civitai/versions/1003")
        self.assertEqual((response.status, body["code"], len(self.fake.requests) - before), (502, "source_error", 1))
        self.fake.expect("model_404")
        self.assertEqual((await self.call("GET", "/api/lm/loras/civitai/versions/9999"))[0].status, 404)

    async def test_api_key_goes_only_to_civitai(self):
        await self.settings(civitai_api_key="secret-key")
        self.remember("homemade", A)
        await self.no_preview("homemade")
        self.fake.expect("version_by_hash_a", "model_1001", preview("first.jpeg"))
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        headers = [request["headers"].get("Authorization") for request in self.fake.requests]
        self.assertEqual(headers, ["Bearer secret-key", "Bearer secret-key", None])
        self.assertNotIn("secret-key", json.dumps(body))
        self.fake.expect("unauthorized_401")
        response, body = await self.call("GET", "/api/lm/loras/civitai/model/version/2600")
        self.assertEqual((response.status, body["error"]), (401, "Civitai rejected the API key."))
        await self.settings(civitai_api_key="")
        self.fake.expect("unauthorized_401")
        body = (await self.call("GET", "/api/lm/loras/civitai/model/version/2600"))[1]
        self.assertEqual(body["error"], "Civitai refused the request; set a Civitai API key in Settings.")
        self.assertNotIn("Authorization", self.fake.requests[-1]["headers"])

    async def test_proxy(self):
        await self.settings(proxy_enabled=True, proxy_host="proxy.local", proxy_port="8080", proxy_username="me", proxy_password="hunter2")
        self.fake.expect("model_1001")
        with self.assertLogs(level="DEBUG") as logs:
            import logging
            logging.getLogger().debug("probe")
            await self.call("GET", "/api/lm/loras/civitai/versions/1001")
        self.assertEqual(self.fake.requests[-1]["proxy"], "http://me:hunter2@proxy.local:8080")
        self.assertNotIn("hunter2", "".join(logs.output))
        await self.settings(proxy_host="")
        response, body = await self.call("GET", "/api/lm/loras/civitai/versions/1002")
        self.assertEqual((response.status, body["code"]), (503, "source_unavailable"))
        self.assertNotIn("hunter2", json.dumps(body))
        await self.settings(proxy_host="proxy.local", proxy_type="socks5")
        response, body = await self.call("GET", "/api/lm/loras/civitai/versions/1002")
        self.assertEqual(response.status, 503)
        self.assertIn("SOCKS", body["error"])
        await self.settings(proxy_enabled=False)
        self.fake.expect("model_404")
        await self.call("GET", "/api/lm/loras/civitai/versions/9999")
        self.assertIsNone(self.fake.requests[-1]["proxy"])

    async def test_no_connector_until_a_request(self):
        with mock.patch("aiohttp.ClientSession", side_effect=AssertionError("a session was created")):
            from manager.core.sync import SyncService
            service = SyncService(self.context.library, self.context.detail)
            self.assertEqual(service.progress("loras")["status"], "idle")

    async def test_source_link_and_registry(self):
        for url, platform, canonical in (("HTTP://www.HuggingFace.co/user/repo/tree/main?x=1", "huggingface", "https://huggingface.co/user/repo"),
                                         ("https://modelscope.com/models/a/b#c", "modelscope", "https://modelscope.cn/models/a/b"),
                                         ("https://modelscope.ai/models/a/b", "modelscope-ai", "https://www.modelscope.ai/models/a/b"),
                                         ("https://tusi.cn/models/123/x", "tensorart", "https://tensor.art/models/123"),
                                         ("http://openmodeldb.info/models/4x-UltraSharp/y", "openmodeldb", "https://openmodeldb.info/models/4x-UltraSharp")):
            response, body = await self.post("set-hf-url", {"file_path": self.path("homemade"), "source_url": url})
            self.assertEqual((body["source_url"], body["source_platform"], "hf_url" in body), (canonical, platform, platform == "huggingface"), url)
            self.assertEqual(("hf_url" in self.sidecar("homemade")), platform == "huggingface")
        item = await self.listed("homemade")
        self.assertEqual(item["source_platform"], "openmodeldb")
        self.assertEqual(self.fake.requests, [])
        self.assertEqual((await self.post("set-hf-url", {"file_path": self.path("homemade"), "source_url": ""}))[0].status, 400)

    async def test_no_model_file_changes(self):
        before = {p.name: (p.stat().st_size, p.stat().st_mtime_ns, p.read_bytes()) for p in self.lib.glob("*.safetensors")}
        self.fake.expect("version_by_hash_unknown_404", NOT_ARCHIVED)
        await self.post("loras/fetch-civitai", {"file_path": self.path("homemade")})
        self.assertEqual(before, {p.name: (p.stat().st_size, p.stat().st_mtime_ns, p.read_bytes()) for p in self.lib.glob("*.safetensors")})
        self.assertEqual(list(self.lib.glob("*.civitai.info")), [])

    async def test_versions_local_state_and_cache(self):
        self.fake.expect("model_1001")
        first = (await self.call("GET", "/api/lm/loras/civitai/versions/1001"))[1]
        self.assertEqual([item["existsLocally"] for item in first], [True, False])
        self.write_sidecar("fennec_style_v1", {"sha256": B, "civitai": {"id": 2001, "modelId": 1001}})
        await self.call("GET", "/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle()
        second = (await self.call("GET", "/api/lm/loras/civitai/versions/1001"))[1]
        self.assertEqual(len(self.fake.requests), 1)
        self.assertEqual([item["existsLocally"] for item in second], [True, True])
        self.assertEqual(second[1]["downloadedFiles"], [{"fileId": 3001, "fileName": "fennec_style_v1.safetensors", "filePath": self.path("fennec_style_v1")}])
        self.assertEqual((await self.call("GET", "/api/lm/checkpoints/civitai/versions/1001"))[0].status, 400)


IMAGE = "https://image.civitai.com/example/33333333-3333-4333-8333-333333333333/original=true/fox.jpeg"
BLOB = "https://blobs.example.net/file/public/fox.jpeg"


def moved(location, url_has=""):
    return Reply(301, b"", {"Location": location}, url_has)


class PreviewRedirects(SyncCase):
    """The image host answers 301 to its storage host; the preview follows a few https hops to public addresses, without any key."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.resolved = []
        addresses = {"blobs.example.net": ["93.184.216.34"], "internal.example.net": ["127.0.0.1"], "10.0.0.5": ["10.0.0.5"], "::1": ["::1"], "127.0.0.1": ["127.0.0.1"]}
        self.sync.resolver = lambda host: self.resolved.append(host) or addresses[host]
        (self.lib / "homemade.jpeg").unlink()

    async def fetch(self, *replies):
        self.fake.expect(*replies)
        before = len(self.fake.requests)
        row = {"preview_path": "", "file_path": self.path("homemade"), "stem": "homemade"}
        found = await self.sync.fetch_preview(row, {"images": [{"url": IMAGE, "type": "image", "nsfwLevel": 4}]}, 0)
        self.assertFalse(self.fake.script)
        return found, self.fake.requests[before:]

    async def test_direct_answer_still_works(self):
        found, requests = await self.fetch(preview("fox.jpeg"))
        self.assertEqual(found, (self.L + "/homemade.jpeg", 4))
        self.assertEqual((len(requests), self.resolved), (1, []))

    async def test_redirect_to_another_https_host_stores_the_preview(self):
        await self.settings(civitai_api_key="secret-key")
        found, requests = await self.fetch(moved(BLOB, "fox.jpeg"), preview("blobs.example.net"))
        self.assertEqual(found, (self.L + "/homemade.jpeg", 4))
        self.assertTrue((self.lib / "homemade.jpeg").read_bytes().startswith(b"\xff\xd8"))
        self.assertEqual([request["url"] for request in requests], [IMAGE, BLOB])
        self.assertEqual(self.resolved, ["blobs.example.net"])
        for request in requests:
            self.assertNotIn("Authorization", request["headers"])
            self.assertNotIn("secret-key", json.dumps(request))

    async def test_refused_redirects_leave_the_model_without_a_preview(self):
        for target in ("http://blobs.example.net/fox.jpeg", "https://10.0.0.5/fox.jpeg", "https://[::1]/fox.jpeg", "https://127.0.0.1/fox.jpeg",
                       "https://internal.example.net/fox.jpeg", "https://user:pw@blobs.example.net/fox.jpeg", "https://blobs.example.net:8443/fox.jpeg"):
            found, requests = await self.fetch(moved(target))
            self.assertIsNone(found, target)
            self.assertEqual(len(requests), 1, target)
        found, requests = await self.fetch(*(moved(f"{BLOB}?{hop}") for hop in range(4)))
        self.assertIsNone(found)
        self.assertEqual(len(requests), 4)
        self.assertEqual(sorted(p.name for p in self.lib.glob("homemade.*")), ["homemade.safetensors"])

    async def test_refresh_fills_the_missing_preview_of_a_synced_model(self):
        await self.no_preview("fennec_style_v2")
        self.fake.expect("version_by_hash_a", "model_1001", moved(BLOB, "first.jpeg"), preview("blobs.example.net"))
        response, body = await self.post("loras/fetch-civitai", {"file_path": self.path("fennec_style_v2")})
        self.assertTrue(body["success"], body)
        self.assertEqual(self.sidecar("fennec_style_v2")["preview_url"], "fennec_style_v2.jpeg")
        self.assertTrue((self.lib / "fennec_style_v2.jpeg").is_file())


if __name__ == "__main__":
    unittest.main()
