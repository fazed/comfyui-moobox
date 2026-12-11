"""Refresh metadata from Civitai: scope, skips, the merge, previews and ratings, one request per version, rate limits, cancel, failures, join and the guard. Fake transport and fake clock."""
import asyncio
import unittest

from library_support import fixture
from manager.fakes import Reply, preview
from sync_support import A, B, SyncCase

ROUTE = "loras/refresh-civitai-metadata"
EXCHANGES = fixture("civitai_api_responses.json", "civitai")["exchanges"]
VERSION_2002 = EXCHANGES["version_by_hash_a"]["body"]
VERSION_2001 = EXCHANGES["version_by_id_2001"]["body"]
EDITED = {"file_name": "fennec_style_v2", "sha256": A, "notes": "keep me", "tags": ["fox", "ears"], "favorite": True, "usage_tips": '{"strength": 0.7}',
          "modelDescription": "my words", "civitai": {"id": 2002, "modelId": 1001, "trainedWords": ["my trigger"]}, "from_civitai": True}


def batch(hashes, versions):
    return Reply(200, versions, url_has="model-versions/by-hash", json=hashes)


class RefreshMetadata(SyncCase):
    extra_sidecars = {"fennec_style_v1": {"file_name": "fennec_style_v1", "sha256": B, "civitai": {"id": 2001, "modelId": 1001}}}

    async def unhashed(self, *stems):
        """Models linked to version 2002 without a stored hash: only the version id can find them."""
        for stem in stems:
            (self.lib / f"{stem}.safetensors").write_bytes(bytes(1000))
            self.write_sidecar(stem, {"file_name": stem, "civitai": {"id": 2002, "modelId": 1001}})
        await self.rescan()

    async def test_the_library_scope_refreshes_linked_models_with_one_batched_lookup(self):
        self.assertEqual((await self.call("GET", "/api/lm/refresh-civitai-metadata/progress"))[1]["status"], "idle")
        self.fake.expect(batch([B, A], [VERSION_2001, VERSION_2002]), "model_1001")
        response, body = await self.post(ROUTE, {})
        self.assertEqual(response.status, 200)
        self.assertEqual((body["total"], body["processed"], body["updated"], body["skipped_count"], body["failure_count"], body["cancelled"]), (2, 2, 2, 1, 0, False))
        self.assertEqual(self.sidecar("fennec_style_v1")["civitai"]["name"], "v1.0")
        self.assertEqual(self.sidecar("fennec_style_v2")["metadata_source"], "civitai_api")
        self.assertFalse(self.sidecar_file("homemade").exists())
        progress = (await self.call("GET", "/api/lm/refresh-civitai-metadata/progress"))[1]
        self.assertEqual((progress["status"], progress["processed"], progress["total"]), ("completed", 2, 2))

    async def test_the_user_fields_keep_winning(self):
        self.write_sidecar("fennec_style_v2", EDITED)
        await self.rescan()
        self.fake.expect(batch([A], [VERSION_2002]), "model_1001")
        await self.post(ROUTE, {"file_paths": [self.path("fennec_style_v2")]})
        after = self.sidecar("fennec_style_v2")
        for key in ("notes", "tags", "favorite", "usage_tips", "modelDescription"):
            self.assertEqual(after[key], EDITED[key], key)
        self.assertEqual(after["civitai"]["trainedWords"], ["my trigger", "fennec girl", "big fluffy tail"])
        self.assertEqual((after["civitai"]["nsfwLevel"], after["civitai"]["model"]["nsfw"]), (3, False))

    async def refreshed(self, stored: dict, route=ROUTE) -> dict:
        """The name and base model of fennec_style_v2 after a refresh of a sidecar with `stored` (Civitai now says Fennec Style, Illustrious)."""
        self.write_sidecar("fennec_style_v2", {"file_name": "fennec_style_v2", "sha256": A, **stored})
        await self.rescan()
        if route == ROUTE:
            self.fake.expect(batch([A], [VERSION_2002]), "model_1001")
            await self.post(ROUTE, {"file_paths": [self.path("fennec_style_v2")]})
        else:
            self.fake.expect("version_by_hash_a", "model_1001")
            await self.post(route, {"file_path": self.path("fennec_style_v2")})
        after = self.sidecar("fennec_style_v2")
        return {"model_name": after.get("model_name"), "base_model": after.get("base_model")}

    async def test_names_and_base_models_edited_by_hand_are_kept(self):
        earlier = {"civitai": {"id": 2002, "modelId": 1001, "baseModel": "SD 1.5", "model": {"name": "Old Fennec"}}}
        self.assertEqual(await self.refreshed({**earlier, "model_name": "My Fennec", "base_model": "Pony"}), {"model_name": "My Fennec", "base_model": "Pony"})
        self.assertEqual(await self.refreshed({**earlier, "model_name": "Old Fennec", "base_model": "SD 1.5"}), {"model_name": "Fennec Style", "base_model": "Illustrious"})
        self.assertEqual(await self.refreshed({**earlier, "model_name": "", "base_model": ""}), {"model_name": "Fennec Style", "base_model": "Illustrious"})
        unknown = {"civitai": {"id": 2002, "modelId": 1001}, "model_name": "Mine", "base_model": "Pony"}
        self.assertEqual(await self.refreshed(unknown), {"model_name": "Mine", "base_model": "Pony"})

    async def test_the_single_refresh_still_takes_the_civitai_values(self):
        earlier = {"civitai": {"id": 2002, "modelId": 1001, "baseModel": "SD 1.5", "model": {"name": "Old Fennec"}}, "model_name": "My Fennec", "base_model": "Pony"}
        self.assertEqual(await self.refreshed(earlier, "loras/fetch-civitai"), {"model_name": "Fennec Style", "base_model": "Illustrious"})

    async def test_a_missing_preview_is_filled_with_its_rating(self):
        await self.no_preview("fennec_style_v2")
        self.fake.expect(batch([A], [VERSION_2002]), "model_1001", preview("first.jpeg"))
        body = (await self.post(ROUTE, {"file_paths": [self.path("fennec_style_v2")]}))[1]
        self.assertEqual(body["updated"], 1)
        after = self.sidecar("fennec_style_v2")
        self.assertEqual((after["preview_url"], after["preview_nsfw_level"]), ("fennec_style_v2.jpeg", 1))
        self.assertTrue((self.lib / "fennec_style_v2.jpeg").is_file())

    async def test_a_shared_version_is_asked_once(self):
        self.write_sidecar("fennec_style_v2", {"file_name": "fennec_style_v2", "civitai": {"id": 2002, "modelId": 1001}})
        await self.unhashed("fennec_copy")
        paths = [self.path("fennec_style_v2"), self.path("fennec_copy")]
        self.fake.expect("version_by_id_2002", "model_1001", preview("first.jpeg"))
        body = (await self.post(ROUTE, {"file_paths": paths}))[1]
        self.assertEqual((body["total"], body["updated"]), (2, 2))
        self.assertEqual(self.urls()[:2], ["GET https://civitai.com/api/v1/model-versions/2002", "GET https://civitai.com/api/v1/models/1001"])
        self.assertEqual(len(self.urls()), 3)

    async def test_skip_flag_excluded_and_unlinked_models_are_skipped(self):
        self.write_sidecar("fennec_style_v1", {**self.extra_sidecars["fennec_style_v1"], "skip_metadata_refresh": True})
        self.write_sidecar("homemade", {"file_name": "homemade", "civitai": {"id": 2001, "modelId": 1001}, "exclude": True})
        await self.rescan()
        paths = [self.path(stem) for stem in ("fennec_style_v2", "fennec_style_v1", "homemade")]
        self.assertEqual((await self.post(ROUTE, {"file_paths": paths, "dry_run": True}))[1], {"success": True, "total": 1, "skipped_count": 2, "counts": {"loras": 1}})
        self.assertEqual(self.fake.requests, [])
        self.fake.expect(batch([A], [VERSION_2002]), "model_1001")
        body = (await self.post(ROUTE, {"file_paths": paths}))[1]
        self.assertEqual((body["total"], body["updated"], body["skipped_count"]), (1, 1, 2))
        self.assertNotIn("model_name", self.sidecar("fennec_style_v1"))

    async def test_all_libraries_dry_run_counts_per_library(self):
        body = (await self.post(ROUTE, {"libraries": "all", "dry_run": True}))[1]
        self.assertEqual((body["total"], body["counts"]), (2, {"loras": 2, "checkpoints": 0, "embeddings": 0}))
        body = (await self.post("checkpoints/refresh-civitai-metadata", {"libraries": ["loras"], "dry_run": True}))[1]
        self.assertEqual(body["counts"], {"loras": 2})
        self.assertEqual(self.fake.requests, [])

    async def test_a_gone_version_counts_as_not_found(self):
        await self.unhashed("fennec_copy")
        self.write_sidecar("fennec_copy", {"file_name": "fennec_copy", "civitai": {"id": 9999, "modelId": 1001}})
        await self.rescan()
        self.fake.expect("version_404")
        body = (await self.post(ROUTE, {"file_paths": [self.path("fennec_copy")]}))[1]
        self.assertEqual((body["not_found_count"], body["updated"]), (1, 0))

    async def test_one_failure_does_not_stop_the_run(self):
        await self.unhashed("fennec_copy")
        self.write_sidecar("fennec_style_v2", {"file_name": "fennec_style_v2", "civitai": {"id": 2001, "modelId": 1001}})
        await self.rescan()
        self.fake.expect("not_json_200@model-versions/2002", "version_by_id_2001", "model_1001")
        body = (await self.post(ROUTE, {"file_paths": [self.path("fennec_copy"), self.path("fennec_style_v2")]}))[1]
        self.assertEqual((body["processed"], body["updated"], body["failure_count"]), (2, 1, 1))
        self.assertFalse(self.fake.script)

    async def test_429_waits_and_resumes(self):
        shots = []
        real = self.clock.sleep

        async def spy(seconds):
            shots.append(self.sync.refresh_progress())
            await real(seconds)
        self.sync.requester.sleep = spy
        self.fake.expect(Reply(429, {}, {"Retry-After": "3"}, url_has="model-versions/by-hash"), batch([B, A], [VERSION_2001, VERSION_2002]), "model_1001")
        body = (await self.post(ROUTE, {}))[1]
        self.assertEqual((body["updated"], body["failure_count"]), (2, 0))
        waiting = [shot for shot in shots if shot["status"] == "waiting"]
        self.assertTrue(waiting and waiting[0]["retry_after"] == 3, shots)

    async def test_cancel_task_of_a_library_in_the_scope_stops_the_run(self):
        real = self.clock.sleep
        cancelled = []

        async def spy(seconds):
            if not cancelled:
                cancelled.append(await self.post("embeddings/cancel-task", {}))
            await real(seconds)
        self.sync.requester.sleep = spy
        before = self.sidecar("fennec_style_v2")
        self.fake.expect(Reply(429, {}, {"Retry-After": "100"}, url_has="model-versions/by-hash"))
        response, body = await self.post(ROUTE, {"libraries": "all"})
        self.assertEqual((response.status, body["cancelled"], body["updated"]), (200, True, 0))
        self.assertEqual(self.sidecar("fennec_style_v2"), before)

    async def test_second_request_joins_the_run(self):
        pending = []
        real = self.clock.sleep

        async def spy(seconds):
            if not pending:
                pending.append(asyncio.ensure_future(self.post("checkpoints/refresh-civitai-metadata", {})))
            await real(seconds)
        self.sync.requester.sleep = spy
        self.fake.expect(Reply(429, {}, {"Retry-After": "2"}, url_has="model-versions/by-hash"), batch([B, A], [VERSION_2001, VERSION_2002]), "model_1001")
        first = (await self.post(ROUTE, {}))[1]
        second = (await pending[0])[1]
        self.assertNotIn("joined", first)
        self.assertEqual((second["joined"], second["updated"]), (True, 2))

    async def test_refusals(self):
        response = await self.client.post(f"/api/lm/{ROUTE}", json={}, headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual((response.status, (await response.json())["code"]), (403, "csrf_blocked"))
        for body in ({"file_paths": "all"}, {"libraries": ["workflows"]}, {"libraries": []}, {"libraries": "all", "file_paths": [self.path("homemade")]}):
            response, answer = await self.post(ROUTE, body)
            self.assertEqual((response.status, answer["code"]), (400, "invalid_parameter"), body)
        response, body = await self.post("other/refresh-civitai-metadata", {})
        self.assertEqual((response.status, body["code"]), (404, "not_found"))
        response, body = await self.post("workflows/refresh-civitai-metadata", {})
        self.assertEqual(response.status, 404)
        self.assertEqual(self.fake.requests, [])


if __name__ == "__main__":
    unittest.main()
