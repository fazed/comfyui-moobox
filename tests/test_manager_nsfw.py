"""The NSFW level of a model: the preview level, the Civitai version level and the model flag; stored by the merges, used by show_only_sfw."""
import asyncio
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

from aiohttp.test_utils import TestClient, TestServer

from manager.fakes import preview
from sync_support import SyncCase
from wait_support import until

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import merge  # noqa: E402
from manager.core.library import FileInfo, build_row, nsfw_level  # noqa: E402
from manager.devserver import CONTEXT, make_app  # noqa: E402


class EffectiveLevel(unittest.TestCase):
    def test_each_source_and_their_highest(self):
        cases = [
            ({}, 0),
            ({"preview_nsfw_level": 1, "civitai": {"id": 1}}, 1),
            ({"preview_nsfw_level": 8}, 8),
            ({"civitai": {"nsfwLevel": 60}}, 32),
            ({"civitai": {"nsfwLevel": 3}}, 2),
            ({"civitai": {"nsfwLevel": 12}}, 8),
            ({"civitai": {"nsfwLevel": 128}}, 32),
            ({"civitai": {"model": {"nsfw": True}}}, 4),
            ({"civitai": {"model": {"nsfw": False}, "nsfwLevel": 1}}, 1),
            ({"preview_nsfw_level": 16, "civitai": {"nsfwLevel": 4, "model": {"nsfw": True}}}, 16),
            ({"preview_nsfw_level": 1, "civitai": {"nsfwLevel": 28, "model": {"nsfw": True}}}, 16),
            ({"preview_nsfw_level": True, "civitai": {"nsfwLevel": "60", "model": {"nsfw": "yes"}}}, 0),
            ({"civitai": "broken"}, 0),
        ]
        for data, expected in cases:
            self.assertEqual(nsfw_level(data), expected, data)

    def test_the_row_column_and_the_list_item(self):
        info = FileInfo(path="/m/loras/a.safetensors", folder="", stem="a", ext=".safetensors", size=1, mtime_ns=1, sidecar=None, sidecar_size=0, sidecar_mtime_ns=0, preview=None, preview_mtime_ns=0)
        row = build_row(info, "loras", "/m/loras", "lora", {"preview_nsfw_level": 1, "civitai": {"id": 2, "nsfwLevel": 60}})
        self.assertEqual((row["nsfw"], json.loads(row["item"])["preview_nsfw_level"]), (32, 1))
        self.assertEqual(build_row(info, "loras", "/m/loras", "lora", {"preview_nsfw_level": 4, "civitai": {"id": 2}})["nsfw"], 4)


class StoredRating(unittest.TestCase):
    def test_merge_keeps_the_version_level_and_the_model_flag(self):
        version = {"id": 2, "modelId": 1, "nsfwLevel": 60, "model": {"name": "m", "type": "LORA", "nsfw": True}}
        new = merge.merge_record({"file_name": "a"}, version, None, source="civitai_api", deleted=False, now=1)
        self.assertEqual((new["civitai"]["nsfwLevel"], new["civitai"]["model"]["nsfw"]), (60, True))
        from_model = merge.merge_record({}, {"id": 2, "modelId": 1}, {"nsfw": True}, source="civitai_api", deleted=False, now=1, defaults={"file_name": "a"})
        self.assertIs(from_model["civitai"]["model"]["nsfw"], True)

    def test_fill_rating_changes_only_the_rating(self):
        data = {"file_name": "a", "civitai": {"id": 2, "model": {"name": "m"}}}
        new = merge.fill_rating(data, {"id": 2, "nsfwLevel": 8, "model": {"nsfw": True, "name": "other"}, "baseModel": "x"})
        self.assertEqual(new, {"file_name": "a", "civitai": {"id": 2, "nsfwLevel": 8, "model": {"name": "m", "nsfw": True}}})
        self.assertEqual(merge.fill_rating(data, {"id": 2}), data)


class HiddenModels(unittest.IsolatedAsyncioTestCase):
    """plain (no sidecar), rated (version level 60, no preview), flagged (model flag) and safe (version level 1)."""

    async def asyncSetUp(self):
        directory = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(directory.cleanup)
        self.tmp = Path(directory.name)
        self.lib = self.tmp / "loras"
        self.lib.mkdir()
        sidecars = {"rated": {"civitai": {"id": 2, "modelId": 1, "nsfwLevel": 60}}, "flagged": {"civitai": {"id": 3, "modelId": 1, "model": {"nsfw": True}}},
                    "safe": {"civitai": {"id": 4, "modelId": 1, "nsfwLevel": 1}}}
        for stem in ("plain", "rated", "flagged", "safe"):
            (self.lib / f"{stem}.safetensors").write_bytes(bytes(100))
            if stem in sidecars:
                (self.lib / f"{stem}.metadata.json").write_text(json.dumps({"file_name": stem, **sidecars[stem]}), encoding="utf-8")
        await self.start()
        await self.call("POST", "/api/lm/first-scan/start", json={})
        await self.wait_idle()

    async def start(self):
        self.app = make_app(str(self.tmp / "user"), folders=lambda name: [str(self.lib)] if name == "loras" else [])
        self.client = TestClient(TestServer(self.app))
        await self.client.start_server()
        self.addAsyncCleanup(self.client.close)
        self.service = self.app[CONTEXT].library

    async def call(self, method, path, **kwargs):
        response = await self.client.request(method, path, **kwargs)
        return response, await response.json(content_type=None)

    async def wait_idle(self):
        await asyncio.sleep(0.05)
        async def idle():
            return (await self.call("GET", "/api/lm/init-status?page=loras"))[1]["status"] != "initializing"
        await until(idle)

    async def shown(self, sfw):
        await self.call("POST", "/api/lm/settings", json={"show_only_sfw": sfw})
        items = (await self.call("GET", "/api/lm/loras/list?page_size=50"))[1]["items"]
        facets = (await self.call("GET", "/api/lm/loras/facets"))[1]
        return sorted(item["file_name"] for item in items), facets["total"]

    async def test_show_only_sfw_hides_models_rated_by_civitai(self):
        self.assertEqual(await self.shown(True), (["plain", "safe"], 2))
        self.assertEqual(await self.shown(False), (["flagged", "plain", "rated", "safe"], 4))

    async def test_the_node_lists_keep_every_model_with_its_levels(self):
        await self.call("POST", "/api/lm/settings", json={"show_only_sfw": True})
        index = (await self.call("GET", "/api/lm/loras/folder-index"))[1]["root"]["items"]
        found = (await self.call("GET", "/api/lm/loras/relative-paths?search=&limit=10&include_model_name=true"))[1]
        expected = {"flagged.safetensors": (4, 0), "plain.safetensors": (0, 0), "rated.safetensors": (32, 0), "safe.safetensors": (1, 0)}
        self.assertEqual({item["relative_path"]: (item["nsfw"], item["preview_nsfw_level"]) for item in index}, expected)
        self.assertEqual({item["relative_path"]: (item["nsfw"], item["preview_nsfw_level"]) for item in found["items"]}, expected)
        self.assertEqual(sorted(found["relative_paths"]), sorted(expected))

    async def test_an_older_cache_is_derived_again_after_the_upgrade(self):
        db = self.tmp / "user" / "moobox" / "manager.db"
        await self.service.close()
        await self.client.close()
        connection = sqlite3.connect(db)
        connection.execute("UPDATE models SET nsfw = 0")
        connection.execute("PRAGMA user_version = 4")
        connection.commit()
        connection.close()
        await self.start()
        await self.call("GET", "/api/lm/init-status")
        await self.wait_idle()
        self.assertEqual(await self.shown(True), (["plain", "safe"], 2))
        connection = sqlite3.connect(db)
        self.assertEqual(dict(connection.execute("SELECT stem, nsfw FROM models")), {"plain": 0, "rated": 32, "flagged": 4, "safe": 1})
        self.assertEqual(connection.execute("PRAGMA user_version").fetchone()[0], 5)
        connection.close()


class FetchedPreviewRating(SyncCase):
    async def test_fetch_missing_previews_stores_the_version_level(self):
        self.write_sidecar("fennec_style_v2", {"file_name": "fennec_style_v2", "civitai": {"id": 2002, "modelId": 1001}, "preview_url": ""})
        await self.no_preview("fennec_style_v2")
        self.fake.expect("version_by_id_2002", preview("first.jpeg"))
        await self.post("loras/fetch-missing-previews", {"file_paths": [self.path("fennec_style_v2")]})
        civitai = self.sidecar("fennec_style_v2")["civitai"]
        self.assertEqual((civitai["nsfwLevel"], civitai["model"]), (3, {"nsfw": False}))

    async def test_a_synced_model_without_a_preview_is_hidden_by_its_version_level(self):
        self.write_sidecar("fennec_style_v2", {"file_name": "fennec_style_v2", "civitai": {"id": 2002, "modelId": 1001, "nsfwLevel": 60}})
        await self.no_preview("fennec_style_v2")
        await self.settings(show_only_sfw=True)
        items = (await self.call("GET", "/api/lm/loras/list?page_size=50"))[1]["items"]
        self.assertNotIn("fennec_style_v2", [item["file_name"] for item in items])
        await self.settings(show_only_sfw=False)
        self.assertEqual((await self.listed("fennec_style_v2"))["preview_nsfw_level"], 0)


if __name__ == "__main__":
    unittest.main()
