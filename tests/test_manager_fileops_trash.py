"""Kept trash: delete with retention, list, restore, purge and the folder rules."""
import json
import sys
import unittest
from pathlib import Path

from fileops_support import FileopsCase, snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


class TrashTests(FileopsCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        await self.settings(trash_retention_days=30)

    async def delete(self, name):
        _, body = await self.post("loras/delete", {"file_path": "{L}/" + name})
        return body["batch_id"]

    async def test_delete_lists_restores_and_survives_the_undo_window(self):
        batch = await self.delete("beta.safetensors")
        self.now += 3600
        _, trash = await self.call("GET", "/api/lm/trash?kind=model&model_type=loras")
        self.assertEqual((trash["retention_days"], [item["file_name"] for item in trash["items"]], trash["items"][0]["restorable"]), (30, ["beta"], True))
        response, body = await self.post("trash/restore", {"items": [{"batch_id": batch}]})
        self.assertEqual((response.status, body["results"][0]["restored"]), (200, True))
        self.assertEqual(snapshot(self.tmp), self.fresh)
        self.assertEqual((await self.call("GET", "/api/lm/trash"))[1]["items"], [])

    async def test_the_manifest_holds_the_file_name_and_an_absolute_original_of_either_os_restores(self):
        for original in ("C:\\shared\\loras\\beta.safetensors", "/mnt/shared/loras/beta.safetensors"):
            with self.subTest(original):
                batch = await self.delete("beta.safetensors")
                manifest = self.lib / ".lm-pending-delete" / batch / "manifest.json"
                data = json.loads(manifest.read_text(encoding="utf-8"))
                self.assertEqual(data["items"][0]["original"], "beta.safetensors")
                data["items"][0]["original"] = original
                manifest.write_text(json.dumps(data), encoding="utf-8")
                _, trash = await self.call("GET", "/api/lm/trash")
                self.assertEqual([item["original_path"] for item in trash["items"]], [self.L + "/beta.safetensors"])
                response, body = await self.post("trash/restore", {"items": [{"batch_id": batch}]})
                self.assertEqual((response.status, body["results"][0]["restored"]), (200, True))
                self.assertEqual(snapshot(self.tmp), self.fresh)

    async def test_restore_errors(self):
        batch = await self.delete("beta.safetensors")
        (self.lib / "beta.safetensors").write_bytes(b"new")
        _, body = await self.post("trash/restore", {"items": [{"batch_id": batch}, {"batch_id": "0" * 32}, {"batch_id": batch, "paths": ["{L}/nope.safetensors"]}]})
        self.assertEqual([result["error"] for result in body["results"]], ["target_occupied", "not_found", "not_in_batch"])
        response, body = await self.post("trash/restore", {"items": [{"batch_id": "0" * 32}]})
        self.assertEqual((response.status, body["results"][0]["error"]), (404, "not_found"))

    async def test_purge_by_id_all_and_folder_and_the_folder_rule(self):
        first, second = await self.delete("beta.safetensors"), await self.delete("chars/gamma.safetensors")
        response, body = await self.post("loras/rename-folder", {"folder_path": "{L}/chars", "new_name": "people"})
        self.assertEqual((response.status, body["code"], body["trash_count"] if "trash_count" in body else None), (409, "trash_not_empty", 1))
        _, purged = await self.post("trash/purge", {"folder": "{L}/chars"})
        self.assertEqual(purged["purged"], 1)
        response, _ = await self.post("loras/rename-folder", {"folder_path": "{L}/chars", "new_name": "people"})
        self.assertEqual(response.status, 200)
        _, purged = await self.post("trash/purge", {"batch_ids": [first]})
        self.assertEqual(purged["purged"], 1)
        response, body = await self.post("trash/purge", {"batch_ids": [first]})
        self.assertEqual((response.status, body["code"]), (404, "unknown_batch"))
        response, body = await self.post("trash/purge", {"all": True, "folder": "{L}"})
        self.assertEqual(response.status, 400)
        self.assertEqual(second in [item["batch_id"] for item in (await self.call("GET", "/api/lm/trash"))[1]["items"]], False)

    async def test_expired_trash_is_purged(self):
        await self.delete("beta.safetensors")
        self.now += 31 * 86400
        self.assertEqual((await self.call("GET", "/api/lm/trash"))[1]["items"], [])
        self.assertFalse((self.lib / ".lm-pending-delete").exists())


if __name__ == "__main__":
    unittest.main()
