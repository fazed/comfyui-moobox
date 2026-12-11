"""The layout, the derived settings, the routes of the central folder, and the other features in centralized mode."""
import asyncio
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from aiohttp import FormData
from PIL import Image

from library_support import LibraryTestCase, fixture

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from manager.core import legacy, sidecar  # noqa: E402
from manager.core.library import Root, walk  # noqa: E402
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
        for key, entry in MARKER["marker"]["roots"].items():
            library, name = key.split("/")
            self.assertEqual((entry, bool(sidecar.PORTABLE_KEY.fullmatch(name))), ({"library": library}, True))

    def root_with_file(self, folder: Path, text: str) -> str:
        folder.mkdir(parents=True)
        (folder / sidecar.ROOT_FILE).write_text(text, encoding="utf-8")
        return folder.as_posix()

    def test_a_root_file_names_the_mirror_on_every_path(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        central = (tmp / "central").as_posix()
        text = json.dumps({"app": "moobox-lm", "key": "loras-0a1b2c3d"})
        # One shared folder as a Windows and a Linux install spell it: here two folders that carry the same root file.
        for path, folded in ((self.root_with_file(tmp / "one" / "loras", text), True), (self.root_with_file(tmp / "two" / "loras", text), False)):
            with self.subTest(folded=folded):
                keys = sidecar.portable_keys({"loras": [Root(path, "lora", False)]}, {path: sidecar.read_root_key(path)}, folded)
                layout = Layout("centralized", central, (("loras", path),), folded, keys)
                self.assertNotEqual(root_key(path, folded), "loras-0a1b2c3d")
                self.assertEqual(sidecar.mirror_of(f"{path}/styles", layout), f"{central}/loras/loras-0a1b2c3d/styles")
                self.assertEqual(sidecar.mirror_root(f"{path}/styles", layout), f"{central}/loras/loras-0a1b2c3d")
                self.assertEqual(sidecar.model_dir_of(f"{central}/loras/loras-0a1b2c3d/styles", layout), f"{path}/styles")

    def test_invalid_root_files_are_ignored(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))

        def body(key, app="moobox-lm"):
            return json.dumps({"app": app, "key": key})
        cases = {"..": body(".."), ".": body("."), "slash": body("a/b"), "backslash": body("a\\b"), "too long": body("x" * 50), "newline": body("a\n"),
                 "empty": body(""), "number": body(5), "other app": body("fine", "other"), "not JSON": "{", "a list": "[]"}
        for index, (why, text) in enumerate(cases.items()):
            with self.subTest(why):
                self.assertIsNone(sidecar.read_root_key(self.root_with_file(tmp / str(index), text)))
        self.assertEqual(sidecar.read_root_key(self.root_with_file(tmp / "fine", body("x" * 49))), "x" * 49)
        self.assertIsNone(sidecar.read_root_key((tmp / "missing").as_posix()))

    def test_two_roots_never_share_a_mirror(self):
        first, copy, other = "D:/a/loras", "D:/b/loras", "D:/c/loras"
        roots = {"loras": [Root(first, "lora", False), Root(copy, "lora", False), Root(other, "lora", False)], "embeddings": [Root("D:/a/embeddings", "embedding", False)]}
        files = {first: "copied", copy: "COPIED", other: root_key(first, True), "D:/a/embeddings": "copied"}
        self.assertEqual(sidecar.portable_keys(roots, files, True), {("loras", first): "copied", ("embeddings", "D:/a/embeddings"): "copied"})

    def test_the_root_file_is_no_item(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        for library, sub_type in (("workflows", "workflow"), ("wildcards", "wildcard")):
            with self.subTest(library):
                root = self.root_with_file(tmp / library, json.dumps({"app": "moobox-lm", "key": "files"}))
                Path(root, "a.json").write_text("{}", encoding="utf-8")
                layout = Layout("centralized", (tmp / "central").as_posix(), ((library, root),), keys={(library, root): "files"})
                listed = [os.path.basename(info.path) for listing in walk(root, "", Root(root, sub_type, False).holds, set(), layout) for info in listing.files]
                self.assertEqual(listed, ["a.json"])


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
        self.assertEqual(json.loads(Path(self.mirror, "omega.metadata.json").read_text(encoding="utf-8"))["file_path"], "omega.safetensors")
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


class RootFileTests(SidecarCase):
    """The root file keeps the mirror of a root for a second system that reaches the root by another path."""

    def root_file(self):
        path = self.lib / sidecar.ROOT_FILE
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    async def test_centralizing_records_the_key_the_root_has(self):
        await self.centralize()
        self.assertEqual(self.root_file(), {"app": "moobox-lm", "key": root_key(self.root)})
        self.assertIn("alpha.metadata.json", self.mirrored())
        self.assertEqual(sidecar.read_marker(self.central)["roots"], {self.key: {"library": "loras"}})

    async def test_an_existing_mirror_gets_the_file_at_start_and_stays_in_use(self):
        await self.centralize()
        (self.lib / sidecar.ROOT_FILE).unlink()
        await self.start()
        await self.get("/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle("loras")
        self.assertEqual(self.root_file(), {"app": "moobox-lm", "key": root_key(self.root)})
        self.assertEqual((await self.row("alpha.safetensors"))["preview_path"], f"{self.mirror}/alpha.webp")

    async def test_a_key_from_another_system_is_used(self):
        (self.lib / sidecar.ROOT_FILE).write_text(json.dumps({"app": "moobox-lm", "key": "shared-loras"}), encoding="utf-8")
        await self.centralize()
        self.mirror = f"{self.central}/loras/shared-loras"
        self.assertIn("alpha.metadata.json", self.mirrored())
        self.assertEqual(os.listdir(f"{self.central}/loras"), ["shared-loras"])
        self.assertEqual(self.root_file()["key"], "shared-loras")
        self.assertEqual(set(sidecar.read_marker(self.central)["roots"]), {"loras/shared-loras"})
        self.assertEqual((await self.row("alpha.safetensors"))["preview_path"], f"{self.mirror}/alpha.webp")

    async def test_the_mirror_made_before_the_root_file_is_merged_into_the_named_one(self):
        await self.centralize()
        own, shared = Path(self.mirror), Path(self.central) / "loras" / "shared-loras"
        (shared / "styles").mkdir(parents=True)
        # The other system has an older sidecar of alpha, a newer preview of it and a file this one lacks.
        (shared / "alpha.metadata.json").write_text('{"notes": "older"}', encoding="utf-8")
        os.utime(shared / "alpha.metadata.json", (1, 1))
        (shared / "alpha.webp").write_bytes(b"newer")
        os.utime(shared / "alpha.webp", (4102444800, 4102444800))
        (shared / "styles" / "only-there.metadata.json").write_text("{}", encoding="utf-8")
        mine = sorted(str(path.relative_to(own)).replace("\\", "/") for path in own.rglob("*") if path.is_file())
        sidecar_before = (own / "alpha.metadata.json").read_bytes()
        (self.lib / sidecar.ROOT_FILE).write_text(json.dumps({"app": "moobox-lm", "key": "shared-loras"}), encoding="utf-8")
        await self.start()
        await self.get("/api/lm/loras/scan?full_rebuild=true")
        await self.wait_idle("loras")
        self.assertEqual(os.listdir(f"{self.central}/loras"), ["shared-loras"])
        self.mirror = str(shared).replace("\\", "/")
        self.assertEqual(self.mirrored(), sorted({*mine, "styles/only-there.metadata.json"}))
        self.assertEqual((shared / "alpha.metadata.json").read_bytes(), sidecar_before)
        self.assertEqual((shared / "alpha.webp").read_bytes(), b"newer")
        self.assertEqual(sidecar.read_marker(self.central)["roots"], {"loras/shared-loras": {"library": "loras"}})
        self.assertEqual((await self.row("alpha.safetensors"))["preview_path"], f"{self.mirror}/alpha.webp")

    async def test_an_unwritable_root_keeps_its_hash_key(self):
        write = sidecar.atomic_write

        def refuse(path, content):
            if os.path.basename(path) == sidecar.ROOT_FILE:
                raise PermissionError(13, "Permission denied")
            write(path, content)
        with mock.patch.object(sidecar, "atomic_write", refuse):
            await self.centralize()
        self.assertIsNone(self.root_file())
        self.assertIn("alpha.metadata.json", self.mirrored())

    async def test_alongside_writes_no_root_file(self):
        await self.first_scan()
        response, body = await self.post("/api/lm/loras/save-metadata", {"file_path": f"{self.root}/alpha.safetensors", "notes": "n"})
        self.assertEqual(response.status, 200, body)
        await self.settings(sidecar_storage_path=self.central)
        self.service.mark_roots(await self.context.settings.get())
        self.assertIsNone(self.root_file())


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
