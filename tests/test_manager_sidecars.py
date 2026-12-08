"""The layout, the derived settings, the routes of the central folder, and the other features in centralized mode."""
import asyncio
import io
import json
import os
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import FormData
from PIL import Image

from library_support import LibraryTestCase, fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import legacy, sidecar  # noqa: E402
from manager.core.sidecar import Layout, companion_dir, preview_target, root_key, sidecar_path  # noqa: E402
from manager.devserver import CONTEXT  # noqa: E402

LAYOUT = fixture("layout_cases.json", "sidecars")
ENDPOINTS = fixture("endpoint_cases.json", "sidecars")
MARKER = fixture("marker.json", "sidecars")
PAYLOADS = fixture("ui_test_payloads.json", "sidecars")
UI = {"X-LM-Client": "lm-ui"}


def png() -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", (4, 4), "white").save(buffer, "PNG")
    return buffer.getvalue()


PNG = png()


def case(name, group="cases"):
    return next(item for item in ENDPOINTS[group] if item["name"] == name)


class LayoutTests(unittest.TestCase):
    def test_layout_cases(self):
        for row in LAYOUT["cases"]:
            with self.subTest(row["model"], mode=row["mode"]):
                folded = row["platform"] == "windows"
                layout = Layout(row["mode"], row["central"] or "", ((row["library"], row["root"]),), folded)
                self.assertEqual(root_key(row["root"], folded), row["root_key"])
                self.assertEqual(companion_dir(row["model"], layout), row["companion_dir"])
                self.assertEqual(sidecar_path(row["model"], layout), row["sidecar"])
                self.assertEqual(preview_target(row["model"], ".webp", layout), row["preview_target_for_.webp"])
                if row["mode"] == "centralized":
                    self.assertEqual(sidecar.model_dir_of(row["companion_dir"], layout), os.path.dirname(row["model"]))

    def test_comparison_keys(self):
        for row in LAYOUT["comparison_key_examples"]:
            self.assertEqual(sidecar.comparison_key(row["root"], row["platform"] == "windows"), row["comparison_key"])

    def test_central_folder_rule(self):
        home = "D:/user/moobox"
        blocked = ["D:/models/loras", "D:/recipes"]
        refused = {"meta": "relative", "D:/models/loras/meta": "inside", "D:/models": "parent", "D:/models/loras": "root", home: "own",
                   "D:/meta/../x": "dots", "D:/recipes/meta": "recipes", "D:/user": "parent of own", "D:/user/moobox/tmp": "inside own"}
        for path, why in refused.items():
            with self.subTest(why), self.assertRaises(ValueError):
                sidecar.check_central(path, blocked, home, windows=True)
        for path in ("E:/meta", f"{home}/sidecars", "//nas/share/meta", "E:/meta/"):
            self.assertEqual(sidecar.check_central(path, blocked, home, windows=True), path.rstrip("/"))

    def test_marker_shape(self):
        self.assertEqual(MARKER["marker"]["app"], sidecar.MARKER_APP)
        self.assertEqual(set(MARKER["marker"]["roots"]), {f"{entry['library']}/{root_key(entry['path'], True)}" for entry in MARKER["marker"]["roots"].values()})


class LegacyTests(unittest.TestCase):
    def test_the_earlier_managers_keys_are_not_imported(self):
        rule = case("the earlier manager's two keys are not imported", "reversal_of_commit_6a80b1a")
        self.assertEqual(legacy.settings_patch(rule["legacy_settings"], {}, lambda name: []), rule["imported"])


class SidecarCase(LibraryTestCase):
    async def asyncSetUp(self):
        await super().asyncSetUp()
        self.context = self.app[CONTEXT]
        self.central = str(self.tmp / "central").replace("\\", "/")
        self.key = f"loras/{root_key(self.root)}"
        self.mirror = f"{self.central}/{self.key}"

    async def post(self, path, body=None, headers=None):
        return await self.call("POST", path, json=body if body is not None else {}, headers={**UI, **(headers or {})})

    async def settings(self, **values):
        response, body = await self.post("/api/lm/settings", values)
        self.assertEqual(response.status, 200, body)

    async def centralize(self):
        await self.settings(sidecar_storage_mode="centralized", sidecar_storage_path=self.central)
        await self.first_scan()
        response, body = await self.post("/api/lm/sidecars/migrate", {"direction": "to_centralized", "force": True})
        self.assertEqual(response.status, 200, body)

    def beside(self):
        """Owned companions next to the models of the loras root."""
        return sorted(str(path.relative_to(self.lib)).replace("\\", "/") for path in self.lib.rglob("*") if path.is_file() and sidecar.is_companion_name(path.name))

    def mirrored(self):
        return sorted(str(path.relative_to(self.mirror)).replace("\\", "/") for path in Path(self.mirror).rglob("*") if path.is_file())

    async def row(self, relative):
        path = f"{self.root}/{relative}"
        return await self.service.read(lambda connection: connection.execute("SELECT * FROM models WHERE file_path = ?", (path,)).fetchone())


class SettingsTests(SidecarCase):
    async def test_derived_keys_default(self):
        expected = json.loads(json.dumps(case("settings answer carries the derived keys (default)")["body"]).replace("{U}", str(self.tmp / "user").replace("\\", "/")))
        _, body = await self.get("/api/lm/settings")
        self.assertEqual({key: body["settings"][key] for key in expected["settings"]}, expected["settings"])

    async def test_save_centralized_creates_the_marker_and_takes_effect(self):
        await self.settings(sidecar_storage_mode="centralized", sidecar_storage_path=self.central)
        _, body = await self.get("/api/lm/settings")
        shown = body["settings"]
        self.assertEqual((shown["sidecar_storage_mode"], shown["sidecar_storage_path"], shown["sidecar_storage_root"], shown["sidecar_storage_root_is_default"]),
                         ("centralized", self.central, self.central, False))
        self.assertEqual(sidecar.read_marker(self.central)["roots"], {})
        settings = await self.context.settings.get()
        with mock.patch.object(sidecar, "unmarked", side_effect=AssertionError("a layout looked at the disk")):
            self.assertEqual(self.service.layout(settings).mode, "centralized")

    async def test_refused_paths(self):
        recipes = self.context.recipes.root_of(await self.context.settings.get())
        for path in (f"{self.root}/meta", str(self.lib.parent).replace("\\", "/"), "meta", str(self.tmp / "user" / "moobox"), f"{recipes}/meta", f"{self.central}/../x"):
            with self.subTest(path):
                response, body = await self.post("/api/lm/settings", {"sidecar_storage_path": path})
                self.assertEqual((response.status, body["code"]), (400, "invalid_parameter"))
        response, body = await self.post("/api/lm/settings", {"sidecar_storage_root": "E:/x"})
        self.assertEqual((response.status, body), (400, {"success": False, **case("a derived key is not a setting")["body"]}))
        self.assertEqual((await self.context.settings.get())["sidecar_storage_path"], "")

    async def test_in_repo_flag(self):
        await self.settings(sidecar_storage_path=f"{sidecar.PACK_DIR}/sidecars")
        _, body = await self.get("/api/lm/settings")
        self.assertTrue(body["settings"]["sidecar_storage_root_in_repo"])
        self.assertFalse(Path(sidecar.PACK_DIR, "sidecars").exists())

    async def test_first_scan_start(self):
        stored = case("first-scan/start stores the choice")
        body = {**stored["request"]["body"], "sidecar_storage_path": self.central}
        response, answer = await self.post("/api/lm/first-scan/start", body)
        self.assertEqual((response.status, answer["status"]), (200, "deferred"))
        _, info = await self.get("/api/lm/first-run-info")
        self.assertEqual((info["sidecar_storage_mode"], info["sidecar_storage_path"]), ("centralized", self.central))
        response, _ = await self.post("/api/lm/first-scan/start", case("first-scan/start with centralized and an empty path uses the default folder")["request"]["body"])
        self.assertEqual(response.status, 200)
        self.assertIsNotNone(sidecar.read_marker(str(self.tmp / "user" / "moobox" / "sidecars")))
        relative = case("first-scan/start with a relative path")
        response, answer = await self.post("/api/lm/first-scan/start", relative["request"]["body"])
        self.assertEqual((response.status, answer["code"], answer["error"]), (400, relative["body"]["code"], relative["body"]["error"]))

    async def test_a_stored_centralized_without_a_marker_reads_as_alongside(self):
        rule, marked = ENDPOINTS["reversal_of_commit_6a80b1a"][1:3]
        settings_file = self.tmp / "user" / "moobox" / "settings.json"
        settings_file.parent.mkdir(parents=True, exist_ok=True)
        settings_file.write_text(json.dumps({**rule["settings_file"], "sidecar_storage_path": self.central}), encoding="utf-8")
        os.makedirs(self.central)
        self.context.settings._values = None
        settings = await self.context.settings.get()
        self.assertEqual((settings["sidecar_storage_mode"], self.service.layout(settings).mode), (rule["settings_answer_mode"], rule["effective_mode"]))
        # Saving the setting again writes the marker.
        self.service.ensure_central(settings)
        self.assertEqual(self.service.layout(settings).mode, marked["effective_mode"])


class RouteTests(SidecarCase):
    async def test_status_before_any_run(self):
        idle = case("status before any run")
        response, body = await self.get("/api/lm/sidecars/migrate/status", headers={"Sec-Fetch-Site": "cross-site"})
        self.assertEqual((response.status, body), (idle["status"], idle["body_exact"]))

    async def test_cross_site_posts_are_blocked(self):
        foreign = case("migrate from a foreign page")["request"]["headers"]
        for path in ("/api/lm/sidecars/migrate", "/api/lm/sidecars/open-location"):
            response, body = await self.call("POST", path, json={"direction": "to_centralized"}, headers=foreign)
            self.assertEqual((response.status, body["success"], body["code"]), (403, False, "csrf_blocked"), path)
        self.assertFalse(Path(self.central).exists())

    async def test_open_location(self):
        response, body = await self.post("/api/lm/sidecars/open-location")
        self.assertEqual((response.status, body["code"]), (400, "no_central_folder"))
        await self.centralize()
        self.context.detail.peer_of = lambda request: "192.168.1.20"
        response, body = await self.post("/api/lm/sidecars/open-location")
        self.assertEqual((response.status, body), (200, {"success": True, "mode": "clipboard", "path": self.central}))
        response, body = await self.post("/api/lm/models/open-sidecar-location", {"file_path": f"{self.root}/alpha.safetensors"})
        self.assertEqual((response.status, body["mode"], body["path"]), (200, "clipboard", self.mirror))

    async def test_previews_serve_the_mirror_only(self):
        await self.centralize()
        response, _ = await self.get(f"/api/lm/previews?path={self.mirror}/alpha.webp")
        self.assertEqual(response.status, 200)
        (self.tmp / "secret.jpeg").write_bytes(b"x")
        response, _ = await self.get(f"/api/lm/previews?path={self.tmp.as_posix()}/secret.jpeg")
        self.assertEqual(response.status, 404)


class CentralizedTests(SidecarCase):
    """Every write leaves no owned companion next to a model; a .civitai.info never moves."""

    async def asyncSetUp(self):
        await super().asyncSetUp()
        (self.lib / "alpha.civitai.info").write_text("{}", encoding="utf-8")
        (self.lib / "alpha.poster.jpeg").write_bytes(b"still")
        await self.centralize()

    async def test_scan_finds_the_mirror(self):
        self.assertEqual(self.beside(), [])
        self.assertTrue({"alpha.metadata.json", "alpha.poster.jpeg"} <= set(self.mirrored()))
        self.assertTrue((self.lib / "alpha.civitai.info").exists())
        await self.get("/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle("loras")
        row = await self.row("alpha.safetensors")
        self.assertEqual(row["preview_path"], f"{self.mirror}/alpha.webp")
        _, body = await self.get("/api/lm/loras/list?page=1&page_size=60")
        self.assertIn("alpha", {item["file_name"] for item in body["items"]})

    async def test_an_unreachable_central_folder_keeps_the_mode_and_writes_nothing_beside(self):
        offline = f"{self.central}-offline"
        os.rename(self.central, offline)
        settings = await self.context.settings.get()
        self.assertEqual(self.service.layout(settings).mode, "centralized")
        response, body = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "notes": "n"})
        self.assertEqual((response.status, body["code"]), (500, "storage_error"))
        self.assertEqual(self.beside(), [])
        self.assertFalse(Path(self.central).exists())
        os.rename(offline, self.central)
        response, body = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "notes": "n"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(json.loads(Path(self.mirror, "alpha.metadata.json").read_text(encoding="utf-8"))["notes"], "n")

    async def test_edit_hash_and_preview_write_the_mirror(self):
        response, body = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "notes": "n"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(json.loads(Path(self.mirror, "alpha.metadata.json").read_text(encoding="utf-8"))["notes"], "n")
        response, body = await self.post("/api/lm/loras/calculate-hash", {"file_path": f"{self.root}/beta2.safetensors"})
        self.assertEqual(response.status, 200, body)
        self.assertTrue(json.loads(Path(self.mirror, "beta2.metadata.json").read_text(encoding="utf-8"))["sha256"])
        form = FormData()
        form.add_field("preview_file", io.BytesIO(PNG), filename="x.png", content_type="image/png")
        form.add_field("model_path", f"{self.root}/beta2.safetensors")
        response, body = await self.call("POST", "/api/lm/loras/replace-preview", data=form, headers=UI)
        self.assertEqual(response.status, 200, body)
        self.assertEqual([name for name in self.mirrored() if name.startswith("beta2.") and not name.endswith(".json")], ["beta2.webp"])
        self.assertEqual(self.beside(), [])

    async def test_fetched_preview_goes_to_the_mirror(self):
        sync = self.context.sync

        class Reply:
            headers = {"content-type": "image/png"}
            body = PNG

        async def send(*args, **kwargs):
            return 200, Reply()
        sync.requester.send = send
        target, _ = await sync.fetch_preview({"preview_path": "", "file_path": f"{self.root}/styles/9lives.pt", "stem": "9lives"},
                                             {"images": [{"url": "https://image.civitai.com/a.png", "type": "image"}]}, 1)
        self.assertEqual(target, f"{self.mirror}/styles/9lives.png")
        self.assertTrue(Path(target).exists())
        video = {"preview_path": f"{self.mirror}/styles/9lives.mp4", "file_path": f"{self.root}/styles/9lives.pt", "stem": "9lives"}
        self.assertTrue(await sync.fetch_poster(video, {"images": [{"url": "https://image.civitai.com/x/original=true/a.mp4", "type": "video"}]}, 1))
        self.assertTrue(Path(self.mirror, "styles", "9lives.poster.jpeg").exists())
        self.assertEqual(self.beside(), [])

    async def test_rename_move_delete_undo_and_restore(self):
        response, body = await self.post("/api/lm/loras/rename", {"file_path": f"{self.root}/alpha.safetensors", "new_file_name": "omega"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual(body["new_preview_path"], f"{self.mirror}/omega.webp")
        self.assertTrue({"omega.metadata.json", "omega.webp", "omega.poster.jpeg"} <= set(self.mirrored()))
        self.assertTrue((self.lib / "alpha.civitai.info").exists())
        self.assertEqual(json.loads(Path(self.mirror, "omega.metadata.json").read_text(encoding="utf-8"))["file_path"], f"{self.root}/omega.safetensors")
        response, body = await self.post("/api/lm/loras/move_model", {"file_path": f"{self.root}/omega.safetensors", "target_path": f"{self.root}/moved"})
        self.assertEqual(response.status, 200, body)
        self.assertTrue({"moved/omega.metadata.json", "moved/omega.webp", "moved/omega.poster.jpeg"} <= set(self.mirrored()))
        self.assertEqual(self.beside(), [])
        response, body = await self.post("/api/lm/loras/delete", {"file_path": f"{self.root}/moved/omega.safetensors"})
        self.assertEqual(response.status, 200, body)
        self.assertFalse(any(name.startswith("moved/omega") for name in self.mirrored()))
        response, body = await self.post("/api/lm/undo-delete", {"batch_id": body["batch_id"]})
        self.assertEqual(response.status, 200, body)
        self.assertTrue({"moved/omega.metadata.json", "moved/omega.webp", "moved/omega.poster.jpeg"} <= set(self.mirrored()))
        self.assertEqual(self.beside(), [])
        await self.settings(trash_retention_days=30)
        response, body = await self.post("/api/lm/loras/delete", {"file_path": f"{self.root}/beta2.safetensors"})
        self.assertEqual(response.status, 200, body)
        response, body = await self.post("/api/lm/trash/restore", {"items": [{"batch_id": body["batch_id"]}]})
        self.assertEqual(response.status, 200, body)
        self.assertTrue({"beta2.metadata.json", "beta2.png", "beta2.preview.png"} <= set(self.mirrored()))
        self.assertEqual(self.beside(), [])

    async def test_a_move_keeps_the_civitai_info_next_to_the_model(self):
        response, body = await self.post("/api/lm/loras/move_model", {"file_path": f"{self.root}/alpha.safetensors", "target_path": f"{self.root}/moved"})
        self.assertEqual(response.status, 200, body)
        self.assertTrue((self.lib / "moved" / "alpha.civitai.info").exists())
        self.assertTrue({"moved/alpha.metadata.json", "moved/alpha.webp"} <= set(self.mirrored()))
        self.assertEqual(self.beside(), [])

    async def test_rename_folder_takes_the_mirror(self):
        response, body = await self.post("/api/lm/loras/rename-folder", {"folder_path": f"{self.root}/styles", "new_name": "looks"})
        self.assertEqual(response.status, 200, body)
        self.assertIn("looks/ink.metadata.json", self.mirrored())
        self.assertFalse(Path(self.mirror, "styles").exists())
        row = await self.row("looks/ink.safetensors")
        self.assertEqual(row["preview_path"], f"{self.mirror}/looks/ink.jpeg")


class FallbackTests(SidecarCase):
    """4.4: centralized mode reads a sidecar still next to the model; its first edit writes the mirror and leaves the old file."""

    async def test_fallback_read_and_first_write(self):
        await self.settings(sidecar_storage_mode="centralized", sidecar_storage_path=self.central)
        await self.first_scan()
        row = await self.row("alpha.safetensors")
        self.assertEqual(row["preview_path"], f"{self.root}/alpha.webp")
        old = (self.lib / "alpha.metadata.json").read_bytes()
        response, body = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "notes": "x"})
        self.assertEqual(response.status, 200, body)
        self.assertEqual((self.lib / "alpha.metadata.json").read_bytes(), old)
        written = json.loads(Path(self.mirror, "alpha.metadata.json").read_text(encoding="utf-8"))
        self.assertEqual({**json.loads(old), "notes": "x"}, written)

    async def test_alongside_never_reads_the_central_folder(self):
        Path(self.mirror).mkdir(parents=True)
        Path(self.mirror, "beta2.metadata.json").write_text(json.dumps({"model_name": "Mirror"}), encoding="utf-8")
        await self.settings(sidecar_storage_path=self.central)
        await self.first_scan()
        self.assertNotEqual((await self.row("beta2.safetensors"))["model_name"], "Mirror")


class ProgressTests(SidecarCase):
    async def test_status_during_a_run(self):
        await self.settings(sidecar_storage_mode="centralized", sidecar_storage_path=self.central)
        await self.first_scan()
        service = self.context.sidecars
        held, reached = threading.Event(), threading.Event()

        def hook(processed):
            if processed == 2:
                reached.set()
                held.wait(15)
        service.step_hook = hook
        run = asyncio.create_task(self.post("/api/lm/sidecars/migrate", {"direction": "to_centralized", "force": True}))
        await asyncio.to_thread(reached.wait, 15)
        expected = case("status during a run")
        _, body = await self.get("/api/lm/sidecars/migrate/status")
        self.assertEqual((body["running"], body["progress"]["status"], body["progress"]["processed"]), (True, expected["body"]["progress"]["status"], 2))
        self.assertEqual(body["progress"]["total"], len(await self.service.read(lambda c: c.execute("SELECT 1 FROM models").fetchall())))
        response, answer = await self.post("/api/lm/sidecars/migrate", {"direction": "to_centralized"})
        self.assertEqual((response.status, answer["code"]), (409, "busy"))
        held.set()
        response, answer = await run
        self.assertEqual(response.status, 200, answer)
        _, body = await self.get("/api/lm/sidecars/migrate/status")
        self.assertEqual((body["running"], body["progress"]["status"]), (False, "completed"))


if __name__ == "__main__":
    unittest.main()
