"""Fetch missing previews: selection, the preview-only write, no-image versions, redirects, rate limits, cancel, join and the guard. Fake transport and fake clock."""
import asyncio
import unittest

from library_support import fixture
from manager.fakes import Reply, preview
from sync_support import A, SyncCase

ROUTE = "loras/fetch-missing-previews"
BLOB = "https://blobs.example.net/file/public/first.jpeg"
VERSION = fixture("civitai_api_responses.json", "civitai")["exchanges"]["version_by_hash_a"]["body"]
POSTER = "https://image.civitai.com/example/22222222-2222-4222-8222-222222222222/anim=false,width=450/second.mp4"
EDITED = {"file_name": "fennec_style_v2", "model_name": "My Fennec", "base_model": "Illustrious", "tags": ["fox", "ears"], "notes": "keep me",
          "civitai": {"id": 2002, "modelId": 1001, "trainedWords": ["fennec"]}, "from_civitai": True, "preview_url": "", "preview_nsfw_level": 0}


class FetchMissingPreviews(SyncCase):
    extra_sidecars = {"homemade": {"file_name": "homemade", "civitai": {"id": 2001, "modelId": 1001}, "preview_url": ""}}

    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.write_sidecar("fennec_style_v2", EDITED)
        for stem in ("fennec_style_v2", "fennec_style_v1", "homemade"):
            (self.lib / f"{stem}.jpeg").unlink()
        await self.rescan()

    async def test_only_models_with_a_version_id_and_no_preview(self):
        self.fake.expect("version_by_id_2002", preview("first.jpeg"), "version_by_id_2001")
        response, body = await self.post(ROUTE, {})
        self.assertEqual(response.status, 200)
        self.assertEqual((body["total"], body["processed"], body["updated"], body["skipped_count"], body["failure_count"], body["cancelled"]), (2, 2, 1, 1, 0, False))
        self.assertEqual(self.urls(), ["GET https://civitai.com/api/v1/model-versions/2002", f"GET {self.fake.requests[1]['url']}", "GET https://civitai.com/api/v1/model-versions/2001"])
        self.assertTrue((self.lib / "fennec_style_v2.jpeg").is_file())
        self.assertFalse(self.sidecar_file("fennec_style_v1").exists())
        self.assertTrue((await self.listed("fennec_style_v2"))["preview_url"])
        self.assertFalse((await self.listed("homemade"))["preview_url"])

    async def test_the_write_touches_only_the_preview_and_rating_fields(self):
        self.fake.expect("version_by_id_2002", preview("first.jpeg"))
        await self.post(ROUTE, {"file_paths": [self.path("fennec_style_v2")]})
        after = self.sidecar("fennec_style_v2")
        self.assertEqual((after["preview_url"], after["preview_nsfw_level"]), (self.L + "/fennec_style_v2.jpeg", 1))
        rated = {**EDITED, "civitai": {**EDITED["civitai"], "nsfwLevel": 3, "model": {"nsfw": False}}}
        self.assertEqual({key: value for key, value in after.items() if not key.startswith("preview_")}, {key: value for key, value in rated.items() if not key.startswith("preview_")})
        item = await self.listed("fennec_style_v2")
        self.assertEqual((item["model_name"], item["base_model"]), ("My Fennec", "Illustrious"))

    async def test_dry_run_counts_without_a_request(self):
        self.assertEqual((await self.post(ROUTE, {"dry_run": True}))[1], {"success": True, "total": 2})
        selected = {"dry_run": True, "file_paths": [self.path("homemade"), self.path("fennec_style_v1")]}
        self.assertEqual((await self.post(ROUTE, selected))[1]["total"], 1)
        self.assertEqual(self.fake.requests, [])

    async def test_a_selection_without_candidates_does_nothing(self):
        body = (await self.post(ROUTE, {"file_paths": [self.path("fennec_style_v1")]}))[1]
        self.assertEqual((body["total"], body["processed"]), (0, 0))
        self.assertEqual(self.fake.requests, [])

    async def test_models_with_a_preview_are_left_alone(self):
        (self.lib / "fennec_style_v2.jpeg").write_bytes(b"kept")
        await self.rescan()
        self.fake.expect("version_by_id_2001")
        body = (await self.post(ROUTE, {}))[1]
        self.assertEqual((body["total"], body["skipped_count"]), (1, 1))
        self.assertEqual((self.lib / "fennec_style_v2.jpeg").read_bytes(), b"kept")

    async def test_a_version_without_images_is_asked_once(self):
        self.write_sidecar("fennec_style_v1", {"file_name": "fennec_style_v1", "civitai": {"id": 2001, "modelId": 1001}})
        await self.rescan()
        self.fake.expect("version_by_id_2001", "version_by_id_2002", preview("first.jpeg"))
        body = (await self.post(ROUTE, {}))[1]
        self.assertEqual((body["total"], body["updated"], body["skipped_count"]), (3, 1, 2))
        self.assertEqual(len([url for url in self.urls() if "model-versions/2001" in url]), 1)
        self.assertEqual(self.sidecar("fennec_style_v1"), {"file_name": "fennec_style_v1", "civitai": {"id": 2001, "modelId": 1001}})

    async def test_a_gone_version_and_a_failed_image_count_as_failed(self):
        self.write_sidecar("homemade", {"file_name": "homemade", "civitai": {"id": 9999, "modelId": 1001}})
        await self.rescan()
        self.fake.expect("version_by_id_2002", preview(status=404), "version_404")
        body = (await self.post(ROUTE, {}))[1]
        self.assertEqual((body["updated"], body["failure_count"]), (0, 2))
        self.assertEqual(self.sidecar("fennec_style_v2")["preview_url"], "")

    async def test_the_image_host_redirect_is_followed(self):
        self.sync.resolver = lambda host: ["93.184.216.34"]
        self.fake.expect("version_by_id_2002", Reply(301, b"", {"Location": BLOB}, "first.jpeg"), preview("blobs.example.net"), "version_by_id_2001")
        body = (await self.post(ROUTE, {}))[1]
        self.assertEqual(body["updated"], 1)
        self.assertEqual(self.sidecar("fennec_style_v2")["preview_url"], self.L + "/fennec_style_v2.jpeg")

    async def test_an_original_with_a_generic_content_type_is_named_by_its_extension(self):
        self.fake.expect("version_by_id_2002", preview("original=true/first.jpeg", content_type="binary/octet-stream"), "version_by_id_2001")
        self.assertEqual((await self.post(ROUTE, {}))[1]["updated"], 1)
        self.assertEqual(self.sidecar("fennec_style_v2")["preview_url"], self.L + "/fennec_style_v2.jpeg")

    async def test_429_waits_and_resumes(self):
        shots = []
        real = self.clock.sleep

        async def spy(seconds):
            shots.append(self.sync.runs[("loras", "previews")].progress())
            await real(seconds)
        self.sync.requester.sleep = spy
        self.fake.expect(Reply(429, {}, {"Retry-After": "3"}, url_has="model-versions/2002"), "version_by_id_2002", preview("first.jpeg"), "version_by_id_2001")
        body = (await self.post(ROUTE, {}))[1]
        self.assertEqual((body["updated"], body["skipped_count"]), (1, 1))
        waiting = [shot for shot in shots if shot["status"] == "waiting"]
        self.assertTrue(waiting and waiting[0]["retry_after"] == 3, shots)

    async def test_five_429_in_a_row_stop_the_run(self):
        self.fake.expect(*[Reply(429, {}, {"Retry-After": "1"}, url_has="model-versions/2002")] * 5)
        response, body = await self.post(ROUTE, {})
        self.assertEqual((response.status, body["code"]), (429, "rate_limited"))
        self.fake.script.clear()
        self.fake.expect("version_by_id_2002", preview("first.jpeg"), *[Reply(429, {}, {"Retry-After": "1"}, url_has="model-versions/2001")] * 5)
        response, body = await self.post(ROUTE, {})
        self.assertEqual((response.status, body["stopped"], body["processed"], body["updated"]), (200, "rate_limited", 1, 1))

    async def test_cancel_task_stops_the_run(self):
        real = self.clock.sleep
        cancelled = []

        async def spy(seconds):
            if not cancelled:
                cancelled.append(await self.post("loras/cancel-task", {}))
            await real(seconds)
        self.sync.requester.sleep = spy
        self.fake.expect(Reply(429, {}, {"Retry-After": "100"}, url_has="model-versions/2002"))
        response, body = await self.post(ROUTE, {})
        self.assertEqual((response.status, body["cancelled"], body["updated"]), (200, True, 0))
        self.assertEqual(self.sidecar("fennec_style_v2"), EDITED)

    async def test_second_request_joins_the_run(self):
        pending = []
        real = self.clock.sleep

        async def spy(seconds):
            if not pending:
                pending.append(asyncio.ensure_future(self.post(ROUTE, {})))
            await real(seconds)
        self.sync.requester.sleep = spy
        self.fake.expect(Reply(429, {}, {"Retry-After": "2"}, url_has="model-versions/2002"), "version_by_id_2002", preview("first.jpeg"), "version_by_id_2001")
        first = (await self.post(ROUTE, {}))[1]
        second = (await pending[0])[1]
        self.assertNotIn("joined", first)
        self.assertEqual((second["joined"], second["updated"]), (True, first["updated"]))

    async def test_refusals(self):
        response = await self.client.post(f"/api/lm/{ROUTE}", json={}, headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual((response.status, (await response.json())["code"]), (403, "csrf_blocked"))
        response, body = await self.post(ROUTE, {"file_paths": "all"})
        self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))
        response, body = await self.post("other/fetch-missing-previews", {})
        self.assertEqual((response.status, body["code"]), (404, "not_found"))
        response, body = await self.post("workflows/fetch-missing-previews", {})
        self.assertEqual(response.status, 404)
        self.assertEqual(self.fake.requests, [])


class VideoPosters(SyncCase):
    """A model whose only preview is a video gets a still as `<stem>.poster.jpeg` for the node pickers; the video stays its preview."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        (self.lib / "fennec_style_v2.jpeg").unlink()
        (self.lib / "fennec_style_v2.mp4").write_bytes(b"video")
        self.before = self.sidecar("fennec_style_v2")
        await self.rescan()

    async def test_the_still_of_the_video_is_stored_as_the_poster(self):
        self.assertEqual((await self.post(ROUTE, {"dry_run": True}))[1], {"success": True, "total": 1})
        self.sync.resolver = lambda host: ["93.184.216.34"]
        self.fake.expect("version_by_id_2002", Reply(301, b"", {"Location": BLOB}, POSTER), preview("blobs.example.net"))
        body = (await self.post(ROUTE, {}))[1]
        self.assertEqual((body["total"], body["updated"], body["failure_count"]), (1, 1, 0))
        self.assertEqual(self.urls(), ["GET https://civitai.com/api/v1/model-versions/2002", f"GET {POSTER}", f"GET {BLOB}"])
        self.assertTrue((self.lib / "fennec_style_v2.poster.jpeg").read_bytes().startswith(b"\xff\xd8"))
        self.assertEqual((self.lib / "fennec_style_v2.mp4").read_bytes(), b"video")
        self.assertEqual(self.sidecar("fennec_style_v2"), self.before)
        await self.rescan()
        self.assertIn("fennec_style_v2.mp4&", (await self.listed("fennec_style_v2"))["preview_url"])
        self.assertEqual((await self.post(ROUTE, {"dry_run": True}))[1]["total"], 0)

    async def test_a_video_without_the_original_segment_takes_the_first_image(self):
        version = {**VERSION, "images": [{**VERSION["images"][1], "url": "https://image.civitai.com/example/clip.mp4"}, VERSION["images"][0]]}
        self.fake.expect(Reply(200, version, url_has="model-versions/2002"), preview("original=true/first.jpeg"))
        self.assertEqual((await self.post(ROUTE, {}))[1]["updated"], 1)
        self.assertTrue((self.lib / "fennec_style_v2.poster.jpeg").is_file())

    async def test_only_an_image_answer_becomes_a_poster(self):
        self.fake.expect("version_by_id_2002", preview(POSTER, content_type="video/mp4"))
        body = (await self.post(ROUTE, {}))[1]
        self.assertEqual((body["updated"], body["failure_count"]), (0, 1))
        self.assertEqual(sorted(path.name for path in self.lib.glob("fennec_style_v2.*")), ["fennec_style_v2.metadata.json", "fennec_style_v2.mp4", "fennec_style_v2.safetensors"])

    async def test_a_still_preview_gets_no_poster(self):
        (self.lib / "fennec_style_v2.mp4").unlink()
        (self.lib / "fennec_style_v2.webp").write_bytes(b"still")
        await self.rescan()
        self.assertEqual((await self.post(ROUTE, {"dry_run": True}))[1]["total"], 0)
        self.fake.expect("version_by_hash_a", "model_1001")
        self.assertTrue((await self.post("loras/fetch-civitai", {"file_path": self.path("fennec_style_v2")}))[1]["success"])
        self.assertFalse((self.lib / "fennec_style_v2.poster.jpeg").exists())

    async def test_the_metadata_refresh_adds_the_poster_once(self):
        refresh = {"file_paths": [self.path("fennec_style_v2")]}
        self.fake.expect(Reply(200, [VERSION], url_has="model-versions/by-hash", json=[A]), "model_1001", preview(POSTER))
        self.assertEqual((await self.post("loras/refresh-civitai-metadata", refresh))[1]["updated"], 1)
        self.assertTrue((self.lib / "fennec_style_v2.poster.jpeg").is_file())
        self.assertNotIn("poster", self.sidecar("fennec_style_v2").get("preview_url", ""))
        self.fake.expect(Reply(200, [VERSION], url_has="model-versions/by-hash", json=[A]), "model_1001")
        self.assertEqual((await self.post("loras/refresh-civitai-metadata", refresh))[1]["updated"], 1)
        self.assertFalse(self.fake.script)


if __name__ == "__main__":
    unittest.main()
