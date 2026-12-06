"""Safety: tampered manifests, races, rollbacks, cross-device moves and crash recovery."""
import errno
import json
import os
import shutil
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from fileops_support import FileopsCase, fileops, snapshot

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import fsops

MANIFESTS = fileops("safety_cases.json")["manifests"]["cases"]


class ManifestTests(FileopsCase):
    async def delete_beta(self):
        _, body = await self.post("loras/delete", {"file_path": "{L}/beta.safetensors"})
        folder = self.lib / ".lm-pending-delete" / body["batch_id"]
        return body["batch_id"], folder, folder / "manifest.json"

    def tamper(self, case, manifest_path, folder):
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        change = case["change"]
        if change.startswith("items[0].original ="):
            data["items"][0]["original"] = self.expand(change.split("= ", 1)[1])
        elif change.startswith("items[0].files[0].staged ="):
            data["items"][0]["files"][0]["staged"] = self.expand(change.split("= ", 1)[1])
        elif change.startswith("items[0].files[0].name ="):
            data["items"][0]["files"][0]["name"] = change.split("= ", 1)[1]
        elif change.startswith("replace the manifest"):
            manifest_path.write_text("x", encoding="utf-8")
            return
        elif change.startswith("delete manifest"):
            manifest_path.unlink()
            return
        elif change.startswith("add "):
            (folder / "keep.txt").write_text("keep")
            return
        else:
            return False
        manifest_path.write_text(json.dumps(data), encoding="utf-8")

    async def test_tampered_manifests_move_and_delete_nothing(self):
        for case in MANIFESTS:
            with self.subTest(case["name"]):
                await self.reset()
                batch, folder, manifest = await self.delete_beta()
                if self.tamper(case, manifest, folder) is False:
                    continue
                before = {path: data for path, data in snapshot(self.tmp).items() if not path.startswith("loras/.lm-pending-delete")}
                if "restore_error" in case:
                    response, body = await self.post("undo-delete", {"batch_id": batch})
                    self.assertEqual((response.status, body["code"]), (404, "not_restorable"))
                self.now += 21
                await self.ops.purge_expired()
                after = {path: data for path, data in snapshot(self.tmp).items() if not path.startswith("loras/.lm-pending-delete")}
                self.assertEqual(after, before)
                if "restore_error" in case:
                    self.assertTrue(folder.exists(), "the batch stays for the owner to look at")
                    response, body = await self.post("loras/rename-folder", {"folder_path": "{L}/chars", "new_name": "people"})
                    self.assertTrue(response.status in (200, 409))
                else:
                    self.assertFalse((folder / "beta.safetensors.lmtrash").exists() or manifest.exists())
                    self.assertTrue((folder / "keep.txt").exists())
                self.assertFalse((self.tmp / "outside" / "planted.safetensors").exists())


class RaceAndRollbackTests(FileopsCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.addCleanup(lambda: setattr(fsops, "rename_hook", None))

    def hook(self, function):
        fsops.rename_hook = function

    async def test_name_taken_between_check_and_rename(self):
        def late(source, target):
            if target.endswith("omega.safetensors"):
                (self.lib / "omega.safetensors").write_bytes(b"123")
        self.hook(late)
        response, body = await self.post("loras/rename", {"file_path": "{L}/alpha.safetensors", "new_file_name": "omega"})
        self.assertIn(response.status, (409, 500))
        self.assertEqual((self.lib / "omega.safetensors").read_bytes(), b"123")
        for name in ("alpha.safetensors", "alpha.metadata.json", "alpha.preview.png", "alpha.webp"):
            self.assertTrue((self.lib / name).exists(), name)
        self.assertFalse((self.lib / "omega.metadata.json").exists())

    async def test_name_taken_between_check_and_move(self):
        def late(source, target):
            if target.endswith("chars/beta.safetensors") or target.endswith("chars\\beta.safetensors"):
                (self.lib / "chars" / "beta.safetensors").write_bytes(b"123")
        self.hook(late)
        await self.post("loras/move_model", {"file_path": "{L}/beta.safetensors", "target_path": "{L}/chars"})
        self.assertEqual((self.lib / "chars" / "beta.safetensors").read_bytes(), b"123")
        self.assertTrue((self.lib / "beta.safetensors").exists())

    async def test_second_file_fails_while_staging(self):
        def fail(source, target):
            if source.endswith("alpha.metadata.json"):
                raise OSError("disk says no")
        self.hook(fail)
        response, body = await self.post("loras/delete", {"file_path": "{L}/alpha.safetensors"})
        self.assertEqual((response.status, body["code"]), (500, "io_error"))
        self.hook(None)
        self.assertEqual(snapshot(self.tmp), self.fresh)
        self.assertFalse((self.lib / ".lm-pending-delete").exists())
        self.assertEqual((await self.listed("&search=alpha"))["total"], 3)

    async def test_second_file_fails_while_renaming(self):
        def fail(source, target):
            if source.endswith("alpha.preview.png"):
                raise OSError("disk says no")
        self.hook(fail)
        response, body = await self.post("loras/rename", {"file_path": "{L}/alpha.safetensors", "new_file_name": "omega"})
        self.assertEqual((response.status, body["code"]), (500, "io_error"))
        self.hook(None)
        self.assertEqual(snapshot(self.tmp), self.fresh)

    async def test_model_file_fails_while_moving(self):
        def fail(source, target):
            if source.endswith("alpha.safetensors"):
                raise OSError("disk says no")
        self.hook(fail)
        response, body = await self.post("loras/move_model", {"file_path": "{L}/alpha.safetensors", "target_path": "{L}/styles"})
        self.assertEqual((response.status, body["code"]), (500, "io_error"))
        self.hook(None)
        self.assertEqual(snapshot(self.tmp), self.fresh)

    def cross_device(self):
        real_rename, real_link = os.rename, os.link

        def crossing(source, target):
            return str(target).replace("\\", "/").startswith(self.L + "/styles/") and not str(source).replace("\\", "/").startswith(self.L + "/styles/")

        def rename(source, target):
            if crossing(source, target):
                raise OSError(errno.EXDEV, "cross-device")
            return real_rename(source, target)

        def link(source, target, **kwargs):
            if crossing(source, target):
                raise OSError(errno.EXDEV, "cross-device")
            return real_link(source, target, **kwargs)
        return patch.multiple("manager.core.fsops.os", rename=rename, link=link)

    async def test_copy_across_devices_succeeds(self):
        with self.cross_device():
            response, body = await self.post("loras/move_model", {"file_path": "{L}/alpha.safetensors", "target_path": "{L}/styles"})
        self.assertEqual(response.status, 200, body)
        moved = self.lib / "styles" / "alpha.safetensors"
        self.assertEqual((moved.stat().st_size, moved.stat().st_mtime_ns), (1000, 1700000100 * 10**9))
        self.assertFalse((self.lib / "alpha.safetensors").exists())
        self.assertEqual(list(self.lib.rglob("*.moobox-part")), [])
        _, scan = await self.call("GET", "/api/lm/loras/scan")
        self.assertEqual((scan["added"], scan["removed"], scan["updated"]), (0, 0, 0))
        item = (await self.listed("&search=alpha&search_modelname=false"))["items"][0]
        self.assertEqual(item["sha256"], "a" * 64)

    async def test_copy_across_devices_fails_halfway(self):
        def broken(source, target, *args, **kwargs):
            with open(target, "wb") as file:
                file.write(bytes(500))
            raise OSError("disk full")
        with self.cross_device(), patch("manager.core.fsops.shutil.copyfile", broken):
            response, body = await self.post("loras/move_model", {"file_path": "{L}/alpha.safetensors", "target_path": "{L}/styles"})
        self.assertEqual((response.status, body["code"]), (500, "io_error"))
        self.assertEqual(snapshot(self.tmp), self.fresh)
        self.assertEqual(list(self.lib.rglob("*.moobox-part")), [])

    async def test_a_batch_cut_off_mid_staging_is_restorable_for_the_files_present(self):
        batch = "0123456789abcdef0123456789abcdef"
        folder = self.lib / ".lm-pending-delete" / batch
        folder.mkdir(parents=True)
        files = [("alpha.safetensors.lmtrash", "alpha.safetensors"), ("alpha.metadata.json", "alpha.metadata.json"), ("alpha.preview.png", "alpha.preview.png"), ("alpha.webp", "alpha.webp")]
        manifest = {"version": 1, "batch_id": batch, "kind": "model", "library": "loras", "deleted_at": self.now, "expires_at": self.now + 20, "retention": "undo",
                    "items": [{"original": self.L + "/alpha.safetensors", "name": "Alpha Style", "file_name": "alpha", "base_model": "SDXL 1.0", "folder": "",
                               "files": [{"staged": staged, "name": name, "size": 1} for staged, name in files]}]}
        (folder / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        shutil.move(str(self.lib / "alpha.metadata.json"), str(folder / "alpha.metadata.json"))
        self.ops.batches.adopt((self.L + "/.lm-pending-delete/" + batch), [self.L])
        response, body = await self.post("undo-delete", {"batch_id": batch})
        self.assertEqual((response.status, body["restored"]), (200, [self.L + "/alpha.safetensors"]))
        for name in ("alpha.safetensors", "alpha.metadata.json", "alpha.preview.png", "alpha.webp"):
            self.assertTrue((self.lib / name).exists(), name)
        self.assertFalse((self.lib / ".lm-pending-delete").exists())


class NeverWriteTests(FileopsCase):
    async def test_no_model_file_is_ever_opened_for_writing(self):
        real = open

        def guard(file, mode="r", *args, **kwargs):
            name = str(file)
            if any(c in mode for c in "wax+") and name.lower().endswith((".safetensors", ".pt", ".ckpt", ".lmtrash")) and ".moobox-part" not in name:
                raise AssertionError(f"model file opened for writing: {name}")
            return real(file, mode, *args, **kwargs)
        with patch("builtins.open", guard):
            await self.post("loras/rename", {"file_path": "{L}/alpha.safetensors", "new_file_name": "omega"})
            await self.post("loras/move_model", {"file_path": "{L}/omega.safetensors", "target_path": "{L}/styles"})
            _, body = await self.post("loras/delete", {"file_path": "{L}/styles/omega.safetensors"})
            await self.post("undo-delete", {"batch_id": body["batch_id"]})
            await self.post("loras/exclude", {"file_path": "{L}/beta.safetensors"})


if __name__ == "__main__":
    unittest.main()
